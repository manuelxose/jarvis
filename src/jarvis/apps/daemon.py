"""Background sentinel: sleep cheaply, wake Jarvis on a gesture, go back to sleep.

Activation state machine (``Sentinel.state``)::

    sentinel ──1st clap──► candidate ──2nd clap / hotkey / wake word──► starting ──► active
       ▲                      │ no 2nd clap in time (speculative voice load undone)   │
       └──────────────────────┘                     "a dormir" / idle timeout / sleep ◄┘

The first clap only starts a speculative load of the shared voice model; the
second confirms and triggers the chime, music, workspace and welcome. Claps
during an activation are ignored (the mic is closed and the detector is in
cooldown); activations queued meanwhile are dropped. The voice model outlives
sessions (see :mod:`jarvis.application.voice_manager`).

Only one daemon runs per user: the control socket bind on 127.0.0.1 doubles as
the single-instance lock, and ``jarvis activate`` / ``jarvis sleep`` talk to
it. Runs headless under ``pythonw.exe`` (see :mod:`jarvis.apps.autostart`),
logging to ``%LOCALAPPDATA%\\jarvis\\logs\\daemon.log``.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import secrets
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from jarvis.adapters.audio.claps import ClapDetector, ClapTuning, calibration_path, load_calibration
from jarvis.application.runtime import JarvisRuntime, _build_routed_model, _data_dir, build_runtime
from jarvis.application.supervision import EXIT_RESTART, LoopSupervisor, derive_state
from jarvis.application.voice_manager import VoiceModelManager, VoicePolicy, VoiceState
from jarvis.observability import event_stream
from jarvis.observability.core_signals import CoreSignals
from jarvis.observability.event_hub import VERSION, JsonlSink, hub
from jarvis.adapters.tts.ack_cache import bytes_to_stream, join_wavs
from jarvis.application.startup import StartupOptions, StartupSequence, welcome_texts
from jarvis.core.turn import TurnContext
from jarvis.config import RuntimeConfig

logger = logging.getLogger("jarvis.daemon")

DEFAULT_PORT = 47811
DEFAULT_UI_EVENTS_PORT = 47812  # token-protected SSE stream for the UI (0 disables it)
_BLOCK = 320  # 20 ms at 16 kHz


def _skip_high_rate(sink):
    """Keep level telemetry, snapshots and host metrics out of the JSONL log; lifecycle kinds are still logged."""

    def write(event: dict) -> None:
        name = event.get("name")
        if name in ("core.snapshot", "system.metrics", "conversation.turn", "tasks.snapshot", "routing.state", "records.snapshot", "approval.pending", "command.output",
                    "vision.observation") or (name == "core.signal" and event.get("kind") in ("output", "microphone")):
            return
        sink(event)

    return write


def clap_tuning(config: RuntimeConfig) -> ClapTuning:
    """Clap detector settings: config values over the saved calibration."""
    values = {k: v for k, v in config.claps.items() if k != "enabled"}
    tuning = ClapTuning(**values)
    # A saved calibration refines thresholds unless the owner pinned them in config.
    calibrated = load_calibration(tuning, calibration_path(_data_dir()))
    return replace(calibrated, **{k: values[k] for k in ("min_peak_dbfs", "sensitivity") if k in values})


_INPUT_VETO_SECONDS = 0.5  # a 20 ms block plus a clap's 120 ms decay, with room for the key-up click


def user_input_just_now() -> bool:
    """True when the keyboard or mouse of this session was used within the last half second (Windows only)."""
    if sys.platform != "win32":
        return False
    import ctypes  # noqa: PLC0415

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return False
    idle_ms = (ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF  # both wrap at 2**32 ms
    return idle_ms < _INPUT_VETO_SECONDS * 1000


def startup_options(config: RuntimeConfig) -> StartupOptions:
    """Welcome sequence options from the ``welcome`` config section."""
    values = dict(config.welcome)
    if "essential" in values:
        values["essential"] = tuple(values["essential"])
    return StartupOptions(**values)


# -- global hotkey ------------------------------------------------------------------

_MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'ctrl+alt+j' -> (modifiers, virtual-key code)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    *mods, key = parts
    modifiers = 0
    for mod in mods:
        if mod not in _MODS:
            raise ValueError(f"unknown modifier {mod!r}")
        modifiers |= _MODS[mod]
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    else:
        raise ValueError(f"unsupported key {key!r}")
    return modifiers | 0x4000, vk  # MOD_NOREPEAT


def start_hotkey_thread(spec: str, on_press: Callable[[], None]) -> Optional[threading.Thread]:
    """RegisterHotKey on a dedicated message-loop thread (documented Win32 API)."""
    if sys.platform != "win32" or not spec:
        return None
    modifiers, vk = parse_hotkey(spec)

    def _loop() -> None:
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, 1, modifiers, vk):
            logger.warning("hotkey %s is taken by another application", spec)
            return
        msg = ctypes.wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                on_press()

    import ctypes.wintypes  # noqa: F401,PLC0415 - registers ctypes.wintypes

    thread = threading.Thread(target=_loop, name="jarvis-hotkey", daemon=True)
    thread.start()
    return thread


# -- sentinel ---------------------------------------------------------------------

class Sentinel:
    """Background daemon that waits for an activation and runs one voice session at a time.

    Listens for claps, the hotkey, the optional wake word and control-socket
    commands; on activation it plays the startup sequence, runs the voice loop
    until the owner sends it to sleep, then returns to listening.
    """

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        runtime_factory: Optional[Callable[..., JarvisRuntime]] = None,
        mixer_factory: Optional[Callable[[], Any]] = None,
        open_mic: Optional[Callable[[Callable[[Any], None]], Any]] = None,
    ) -> None:
        self.config = config
        self.signals = CoreSignals()  # process-owned: one UI session across every runtime
        self._candidate_n, self._candidate_id = 0, "clap-0"
        self._apps_published = False
        if runtime_factory is None:
            # Before anything that can execute exists: a stop left by a previous process is still in force.
            from jarvis.adapters.tools.gateway import HALT  # noqa: PLC0415
            if HALT.attach(_data_dir() / "emergency-stop.json"):
                logger.warning("emergency stop still engaged from a previous run: %s", HALT.reason)
        # One scheduler for the whole process: tasks outlive every voice session and runtime rebuild.
        self.tasks = _build_tasks(config) if runtime_factory is None and config.daemon.get("agents", True) else None
        # One routing model per process: a mode chosen while asleep holds, and provider connections stay warm.
        self.model = _build_routed_model(config) if runtime_factory is None else None
        self._runtime_factory = runtime_factory or functools.partial(build_runtime, signals=self.signals, tasks=self.tasks,
                                                                      model=self.model)
        self._mixer_factory = mixer_factory or self._default_mixer
        self._open_mic = open_mic or self._default_mic
        self.detector = ClapDetector(clap_tuning(config))
        self.detector.on_candidate = lambda clap: self._threadsafe(self._on_candidate, clap)
        self.detector.on_candidate_expired = lambda reason: self._threadsafe(self._on_candidate_expired, reason)
        if open_mic is None:  # the real microphone: typing next to it must never count as claps
            self.detector.is_user_input = user_input_just_now
        self.voice = VoiceModelManager(self._clone_factory, VoicePolicy.from_config(config.voice))
        self._tasks: set[asyncio.Task[Any]] = set()
        self._after_session = ""  # "restart" | "shutdown": requested by voice
        self._voice_gate: Optional[asyncio.Event] = None
        self.restart_requested = False
        self._claps_enabled = bool(config.claps.get("enabled", True))
        self._wake = self._make_wake_detector()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._activation: Optional[asyncio.Queue[str]] = None
        self.state = "idle"
        self.runtime: Optional[JarvisRuntime] = None
        self.sequence: Optional[StartupSequence] = None
        self.last_report: dict[str, Any] = {}
        self._stop = asyncio.Event()
        self._last_gesture: dict[str, Any] = {}
        self._mixer: Any = None
        self._processes: Any = None
        self._repos: list[dict[str, Any]] = []
        self._repos_at: Optional[float] = None
        self._git: dict[str, Any] = {}
        self._git_at: Optional[float] = None
        self._git_wall = 0.0
        self._sessions: dict[str, Any] = {}
        self._sessions_at: Optional[float] = None
        self._session_meta: dict[str, Any] = {}
        self._session_usage: dict[str, Any] = {}  # session file -> its metadata; first lines never change
        self._output_prime: Optional[asyncio.Task[None]] = None
        self._output_status = "pending"
        self._prepared: Optional[asyncio.Task[JarvisRuntime]] = None
        self.welcome_cache = self.welcome_cache_for(config)
        self._voice_stale = False  # the loaded clone may still hold a replaced profile
        self.ui_endpoint: Optional[dict[str, str]] = None  # {"url", "token"} once the event stream is up
        # Unattended control plane: one gateway, scheduler and emergency stop for the whole process.
        self.background: Any = None
        self.automations: Any = None
        self.emergency: Any = None
        self.remote: Any = None
        self._alert_sampler: Any = None
        # Runtime supervision: the explicit state is derived from these facts, never set by hand.
        self.supervisor = LoopSupervisor()
        self._runtime_state, self._state_since = "STARTING", time.time()
        self._activity: dict[str, Any] = {}  # what is executing right now (from the gateway's own events)
        self._mic_error = ""
        self._ui_listeners = 0
        if runtime_factory is None and config.daemon.get("control_plane", True):
            self._build_control()

    def _build_control(self) -> None:
        from jarvis.adapters.tools.control import (  # noqa: PLC0415
            AgentTaskTool, EmergencyControl, EmergencyResumeTool, EmergencyStopTool, NotifyTool, RemoteAccessTool, StatusTool,
            build_automation_tools)
        from jarvis.application.automations import AutomationEngine, AutomationStore  # noqa: PLC0415
        from jarvis.application.remote_access import RemoteAccess  # noqa: PLC0415
        from jarvis.application.runtime import build_background_tools  # noqa: PLC0415

        self.background = gateway = build_background_tools(self.config)

        def runner(origin: str) -> Any:
            async def execute(tool: str, arguments: dict[str, Any]) -> Any:
                return await gateway.execute(tool, arguments, TurnContext.fresh(origin), origin=origin)
            return execute

        self.automations = AutomationEngine(
            AutomationStore(_data_dir() / "automations.db"), runner("automation"),
            validate=lambda tool, arguments: gateway.preflight(tool, arguments, origin="automation"),
            publish=hub.publish, notify=self._automation_notice, metrics=self._automation_metrics)
        self.emergency = EmergencyControl(tasks=self.tasks, automations=self.automations, publish=hub.publish, audit=gateway._audit,
                                          interrupt=self._interrupt_speech)
        self.remote = RemoteAccess(_data_dir() / "remote-devices.json", execute=runner("remote"), publish=hub.publish, audit=gateway._audit)
        self._control_tools = [NotifyTool(self._say, hub.publish), EmergencyStopTool(self.emergency), EmergencyResumeTool(self.emergency),
                               RemoteAccessTool(self.remote), *build_automation_tools(self.automations), StatusTool(self.describe_activity),
                               *([AgentTaskTool(self.tasks)] if self.tasks is not None else [])]
        for tool in self._control_tools:
            gateway.register(tool)
        if self.tasks is not None:
            self.tasks.on_finished = self._task_finished
        self.emergency.restore()

    def _say(self, text: str) -> bool:
        """Speak *text* when a session is awake; False when nobody would hear it."""
        if self.runtime is None or self.state != "active":
            return False
        self._spawn(self.runtime.components.turn_manager.speak_text(text))
        return True

    def _interrupt_speech(self) -> None:
        if self.runtime is not None:
            self._spawn(self.runtime.interrupt())

    def _notice(self, message: str) -> None:
        """Tell the owner: on the Command Center always, spoken when a session is awake, else a Windows notification."""
        from jarvis.adapters.tools.control import toast  # noqa: PLC0415

        hub.publish("notice.posted", message=message)
        if not self._say(message):
            self._spawn(asyncio.to_thread(toast, message))

    def _automation_notice(self, automation: Any, status: str, detail: str) -> None:
        self._notice(f"La automatización {automation.name} ha fallado: {detail}" if status != "completed"
                     else f"{automation.name}: {detail or 'completada'}")

    def _welcome_notes(self) -> list[str]:
        """What the welcome must also say to be true: none when the control plane is in its normal state."""
        from jarvis.adapters.tools.gateway import HALT  # noqa: PLC0415

        notes = []
        if HALT.engaged:
            notes.append("La parada de emergencia sigue activa: no ejecutaré nada hasta que usted la levante.")
        elif self.automations is not None and self.automations.paused:
            notes.append("Las automatizaciones están en pausa.")
        waiting = len(self.tasks.store.in_states("waiting_approval")) if self.tasks is not None else 0
        if waiting:
            notes.append(f"Hay {waiting} tarea{'s' if waiting > 1 else ''} de agente esperando su aprobación.")
        if self.supervisor.failed:
            notes.append(f"Un servicio interno se ha detenido: {', '.join(self.supervisor.failed)}.")
        return notes

    def describe_activity(self) -> str:
        """«¿Qué estás haciendo?» / «¿qué ha pasado?», answered from the supervisor's own facts."""
        snapshot = self.runtime_snapshot()
        activity, parts = snapshot["activity"], []
        if snapshot["state"] == "EMERGENCY_STOP":
            parts.append("Estoy detenido por la parada de emergencia.")
        if activity.get("tool"):
            parts.append(f"Estoy ejecutando {activity['tool']['tool']}.")
        if activity.get("automation"):
            parts.append(f"Está en curso la automatización {activity['automation']['name']}.")
        if activity.get("agent_tasks"):
            parts.append(f"Hay {len(activity['agent_tasks'])} tarea(s) de agente en marcha.")
        if not parts:
            parts.append("Ahora mismo no estoy ejecutando nada.")
        last = activity.get("last")
        if last:
            parts.append(f"Lo último fue {last['tool']}: {'correcto' if last['status'] == 'ok' else last['status']}"
                         + (", verificado." if last.get("verified") else "."))
        recent = self.tasks.store.recent(1) if self.tasks is not None else []
        if recent and recent[0].state in ("completed", "failed", "cancelled", "waiting_approval"):
            what = {"completed": "terminó", "failed": "falló", "cancelled": "se canceló", "waiting_approval": "espera su aprobación"}[recent[0].state]
            parts.append(f"La última tarea de {recent[0].agent} {what}.")
        parts.extend(snapshot["faults"][:2])
        return " ".join(parts)

    def _task_finished(self, task: Any) -> None:
        """An agent task ended: say so (a cancellation the owner asked for needs no announcement) and let automations react."""
        label = self.tasks.capability(task.agent).label
        if task.state == "completed":
            self._notice(f"{label} ha terminado la tarea, señor.")
        elif task.state == "failed":
            self._notice(f"La tarea de {label} ha fallado: {(task.error or 'sin detalle')[:160]}")
        if self.automations is not None:
            self.automations.emit("task_completed", agent=task.agent, status=task.state)

    def _automation_metrics(self) -> dict[str, float]:
        """Values a metric trigger can watch (called off the loop, only while some automation uses one)."""
        if self._alert_sampler is None:
            self._alert_sampler = HostMetrics()
        sample = self._alert_sampler.sample()
        gpu, host = sample.get("gpu") or {}, sample["host"]
        values = {"cpu": sample["cpu_percent"], "ram": sample["ram_percent"], "gpu": gpu.get("util_percent"), "gpu_temp": gpu.get("temperature_c"),
                  "disk": round(100 * (1 - host["disk_free"] / max(host["disk_total"], 1)), 1)}
        return {name: float(value) for name, value in values.items() if value is not None}

    def request_emergency_stop(self, source: str) -> None:
        if self.emergency is not None:
            self._spawn(self.emergency.stop(source))

    # -- runtime supervision ---------------------------------------------------------
    def _supervise(self, name: str, factory: Callable[[], Any]) -> None:
        task = self.supervisor.run(name, factory)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _track(self, event: dict[str, Any]) -> None:
        """Hub subscriber: remember what is executing, from the same events the interface receives."""
        name = event["name"]
        if name == "tool.started":
            self._activity["tool"] = {key: event.get(key) for key in ("execution_id", "tool", "provider", "category", "origin", "foreground")}
        elif name in ("tool.completed", "tool.failed"):
            if (self._activity.get("tool") or {}).get("execution_id") == event.get("execution_id"):
                self._activity.pop("tool", None)
            self._activity["last"] = {"tool": event["tool"], "status": event["status"], "ms": event["ms"], "verified": bool(event.get("verified"))}
        elif name == "automation.triggered":
            self._activity["automation"] = {"id": event["automation_id"], "name": event["automation"]}
        elif name in ("automation.completed", "automation.failed"):
            self._activity.pop("automation", None)

    def _components(self) -> dict[str, dict[str, Any]]:
        """Health of every supervised part, read from the part itself. `critical` ones make the runtime DEGRADED."""
        def row(status: str, detail: str = "", critical: bool = False) -> dict[str, Any]:
            return {"status": status, "detail": detail[:200], "critical": critical}

        def loop(name: str, critical: bool = False) -> dict[str, Any]:
            entry = self.supervisor.health.get(name)
            if entry is None:
                return row("off", "no iniciado")
            status = {"running": "ok", "restarting": "degraded", "failed": "down", "stopped": "off"}[entry["status"]]
            return row(status, entry["detail"] or (f"{entry['restarts']} reinicio(s)" if entry["restarts"] else ""), critical)

        rows = {"core": row("ok", f"pid {os.getpid()}", True)}
        if self.emergency is None:
            rows["control_plane"] = row("off", "daemon.control_plane desactivado")
        else:
            rows["control_plane"] = row("ok", f"{len(self.background.names)} herramientas", True)
            rows["automations"] = loop("automations", True)
            if rows["automations"]["status"] == "ok" and self.automations.paused:
                rows["automations"] = row("paused", "en pausa")
            remote = self.remote.snapshot()
            rows["remote"] = row("ok" if remote["enabled"] else "off",
                                 f"{sum(1 for d in remote['devices'] if not d['revoked'])} dispositivo(s)" if remote["enabled"] else "desactivado")
        voice = self.voice.snapshot()
        rows["voice"] = row("ok", f"{voice['state']} ({voice['last_reason']})" if voice.get("last_reason") else voice["state"])
        rows["claps"] = (row("off", "desactivadas") if not self._claps_enabled
                         else row("down", self._mic_error, True) if self._mic_error else row("ok"))
        rows["audio_output"] = row("down", "sin dispositivo de salida", True) if self._output_status == "unavailable" else row("ok", self._output_status)
        if self.tasks is not None:
            rows["agents"] = loop("tasks")
            for cap in self.tasks._caps.values():  # optional integrations: unavailable is `off`, not a fault
                rows[f"agent:{cap.name}"] = row("ok" if cap.available else "off", cap.reason)
        rows["interface"] = row("ok" if self._ui_listeners > 0 else "off", f"{max(self._ui_listeners, 0)} cliente(s)")
        return rows

    def runtime_snapshot(self) -> dict[str, Any]:
        """The authoritative runtime state and what backs it; `status`, the welcome and the interface all read this."""
        from jarvis.adapters.tools.gateway import HALT  # noqa: PLC0415

        components = self._components()
        agent_tasks = list(self.tasks._running) if self.tasks is not None else []
        session_tools = getattr(getattr(self.runtime, "components", None), "tools", None)
        executing = bool(self._activity.get("tool") or self._activity.get("automation") or agent_tasks
                         or (self.background is not None and self.background.running_operations)
                         or (session_tools is not None and session_tools.running_operations))
        faults = sorted(name for name, entry in components.items() if entry["critical"] and entry["status"] in ("down", "degraded"))
        state = derive_state(shutting_down=self._stop.is_set(), halted=HALT.engaged, starting=self.state == "idle",
                             recovering=bool(self.supervisor.restarting), executing=executing,
                             paused=self.automations is not None and self.automations.paused, degraded=bool(faults))
        if state != self._runtime_state:
            self._runtime_state, self._state_since = state, time.time()
        activity = {"session": self.state, "agent_tasks": agent_tasks,
                    **{key: self._activity[key] for key in ("tool", "automation", "last") if key in self._activity}}
        return {"state": state, "since": round(self._state_since, 3), "faults": faults, "components": components, "activity": activity}

    async def _watch_state(self) -> None:
        """Publish `runtime.state` when it changes (checked twice a second) and every 10 s for late listeners."""
        last, beats = "", 0
        while True:
            try:
                snapshot = self.runtime_snapshot()
                beats += 1
                signature = snapshot["state"] + "|" + ",".join(snapshot["faults"]) + "|" + str(snapshot["activity"].get("tool", {}).get("execution_id"))
                if signature != last or beats % 20 == 0:
                    last = signature
                    hub.publish("runtime.state", **snapshot)
            except Exception:  # noqa: BLE001 - the watcher never kills the sentinel
                logger.debug("runtime state watch failed", exc_info=True)
            await asyncio.sleep(0.5)

    def _control_snapshot(self) -> dict[str, Any]:
        from jarvis.adapters.tools.browser import shared_session  # noqa: PLC0415
        from jarvis.adapters.tools.uia import available  # noqa: PLC0415
        from jarvis.application.procedures import ProcedureStore  # noqa: PLC0415

        usable, reason = available()
        tools = [{key: row[key] for key in ("id", "description", "provider", "category", "riskLevel", "foreground", "availability")}
                 for row in self.background.definitions()]
        return {"halt": self.emergency.state(), "tools": tools,
                "computer": {"provider": "uia", "available": usable, "detail": reason,
                             "browser_running": shared_session(_data_dir() / "browser-profile").running},
                "remote": self.remote.snapshot(),
                "procedures": [{"name": p["name"], "steps": len(p["steps"]), "runs": p.get("runs", 0)}
                               for p in ProcedureStore(_data_dir() / "procedures.json").list()]}

    @staticmethod
    def welcome_cache_for(config: RuntimeConfig) -> Any:
        """Versioned cache shared with the fast-command acks (re-enrolling invalidates it)."""
        from jarvis.adapters.tts.voice_cache import VoiceCache, voice_identity  # noqa: PLC0415

        return VoiceCache(_data_dir() / "cache" / "voice", voice_identity(config))

    async def _refresh_voice_identity(self) -> None:
        """Pick up a re-enrolled profile: new welcome/ack cache, fresh runtime, clone reloaded."""
        from jarvis.adapters.tts.voice_cache import voice_identity  # noqa: PLC0415
        from jarvis.core.errors import ProviderConfigError  # noqa: PLC0415

        try:
            identity = voice_identity(self.config)
        except (ProviderConfigError, OSError) as error:
            logger.warning("voice identity unavailable; keeping the current voice cache: %s", error)
            return
        if identity != self.welcome_cache.identity:
            self.welcome_cache = self.welcome_cache_for(self.config)
            self.welcome_cache.drop_other_voices()  # a re-enrolled voice leaves no audio of the old one on disk
            self._voice_stale = True
            logger.info("voice profile changed: cache identity now %s", self.welcome_cache.identity_hash)
            old, self._prepared = self._prepared, None
            if old is not None and not self._stop.is_set():
                # The prebuilt runtime's ack cache still carries the old identity.
                self._prepared = asyncio.create_task(self._prepare_runtime())
                old.cancel()
                stale = (await asyncio.gather(old, return_exceptions=True))[0]
                if isinstance(stale, JarvisRuntime):
                    await stale.stop()
        if self._voice_stale and (await self.voice.invalidate("voice profile changed") or self.voice.state is VoiceState.COLD):
            self._voice_stale = False

    async def _speculate(self, reason: str) -> None:
        await self._refresh_voice_identity()
        await self.voice.speculate(reason)

    def _clone_factory(self) -> Any:
        from jarvis.adapters.tts.resolve import build_qwen_clone, tts_provider  # noqa: PLC0415

        return build_qwen_clone(self.config) if tts_provider(self.config) == "qwen_clone" else None

    # -- activation sources (thread-safe) --------------------------------------
    def _threadsafe(self, callback: Callable[..., Any], *args: Any) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(callback, *args)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def request_activation(self, source: str) -> None:
        if self._loop is None or self._activation is None:
            return
        self._loop.call_soon_threadsafe(self._activation.put_nowait, (source, time.perf_counter()))

    def _on_candidate(self, clap: Any) -> None:
        """First clap: speculative warm-up only (no chime, no music, no startup)."""
        if self.state != "sentinel":
            return
        self.state = "candidate"
        hub.publish("activation.started", source="first_clap")
        self._candidate_n += 1
        self._candidate_id = f"clap-{self._candidate_n}"
        self.signals.candidate(self._candidate_id, True, self.detector.tuning.window_seconds * 1000)
        self._spawn(self._speculate("first clap"))

    async def _prime_output(self) -> None:
        """Open one silent stream off-loop before activation; failure does not block input."""
        mixer = None
        try:
            mixer = self._get_mixer()
            await asyncio.to_thread(mixer.prime)
        except Exception as error:  # noqa: BLE001 - keep hotkey/socket and mic alive
            self._output_status = "unavailable"
            logger.warning("sentinel output prime failed; activation will continue: %s", error)
            if mixer is not None:
                await asyncio.to_thread(mixer.stop)  # discard a partially opened stream
        else:
            self._output_status = "ready"
            logger.info("sentinel output primed")

    def _on_candidate_expired(self, reason: str) -> None:
        if self.state != "candidate":
            return
        self.state = "sentinel"
        last = self.detector.rejected[-1] if self.detector.rejected else None
        recent = last if last and self.detector.now - last["time"] < 2.0 else None
        logger.info("activation candidate cancelled: %s%s", reason, f" (last rejected sound: {recent})" if recent else "")
        hub.publish("activation.cancelled", reason=reason)
        self.signals.candidate(self._candidate_id, False, 0)
        self._spawn(self._cancel_speculation(reason))

    async def _cancel_speculation(self, reason: str) -> None:
        # The cancel queues behind the speculative load's lock; a real activation that
        # began meanwhile owns the worker now (seen live: it was evicted mid-start,
        # so the welcome went out degraded through SAPI).
        if self.state == "sentinel":
            await self.voice.cancel_speculation(reason)

    def _on_audio(self, block: Any) -> None:
        """PortAudio callback thread: cheap feature extraction only."""
        mono = block[:, 0] if getattr(block, "ndim", 1) > 1 else block
        if self._claps_enabled:
            gesture = self.detector.feed(mono)
            if gesture is not None:
                self._last_gesture = {"confidence": gesture.confidence, "latency_s": round(gesture.latency_seconds, 3), "at": time.time()}
                logger.info("%d claps: confidence %.2f, confirmed %.0f ms after the last clap, peaks %s dBFS", len(gesture.claps), gesture.confidence,
                            gesture.latency_seconds * 1000, [clap.peak_dbfs for clap in gesture.claps])
                self.request_activation("claps")
        if self._wake is not None:
            self._wake_buffer.append(mono.copy())
            if sum(len(b) for b in self._wake_buffer) >= 1280:
                import numpy as np  # noqa: PLC0415

                frame = np.concatenate(self._wake_buffer)
                self._wake_buffer.clear()
                pcm = (np.clip(frame, -1, 1) * 32767).astype(np.int16).tobytes()
                try:
                    if self._wake.detected(pcm):
                        if self.voice.policy.predictive_on_wake_word:
                            self._threadsafe(lambda: self._spawn(self._speculate("wake word")))
                        self.request_activation("wake_word")
                except Exception as error:  # noqa: BLE001 - disable a broken detector, keep claps
                    logger.warning("wake word disabled: %s", error)
                    self._wake = None

    def _make_wake_detector(self) -> Any:
        if not self.config.daemon.get("wake_word", False):
            return None
        from jarvis.adapters.audio.wake import OpenWakeWordDetector, openwakeword_available  # noqa: PLC0415

        if not openwakeword_available():
            logger.warning("openwakeword not installed; voice activation disabled")
            return None
        self._wake_buffer: list[Any] = []
        return OpenWakeWordDetector(model_name=str(self.config.daemon.get("wake_word_model", "hey_jarvis")), threshold=0.5)

    # -- device factories ---------------------------------------------------------
    def _default_mixer(self) -> Any:
        from jarvis.adapters.audio.mixer import Mixer  # noqa: PLC0415

        return Mixer(device=self.config.audio.output_device)

    def _default_mic(self, callback: Callable[[Any], None]) -> Any:
        import sounddevice as sd  # noqa: PLC0415

        def _cb(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            try:
                callback(indata)
            except Exception:  # noqa: BLE001 - never kill the audio thread
                logger.exception("clap listener callback failed")

        device = self.config.daemon.get("input_device", self.config.audio.input_device)
        stream = sd.InputStream(samplerate=self.detector.tuning.sample_rate, channels=1, dtype="float32", blocksize=_BLOCK, device=device, callback=_cb)
        stream.start()
        return stream

    # -- main loop ------------------------------------------------------------------
    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._activation = asyncio.Queue()
        start_hotkey_thread(str(self.config.daemon.get("hotkey", "ctrl+alt+j")), lambda: self.request_activation("hotkey"))
        if self.emergency is not None:
            start_hotkey_thread(str(self.config.daemon.get("emergency_hotkey", "ctrl+alt+f12")),
                                lambda: self._threadsafe(self.request_emergency_stop, "hotkey"))
            self._supervise("automations", self.automations.run_forever)
        preload = asyncio.create_task(self._preload_music())
        self._prepared = asyncio.create_task(self._prepare_runtime())
        if self.config.daemon.get("events_log", True):
            unsubscribe = hub.subscribe(_skip_high_rate(JsonlSink(_data_dir() / "logs" / "events.jsonl")))
        else:
            unsubscribe = lambda: None  # noqa: E731
        untrack = hub.subscribe(self._track)
        # the log and the tracker are ours; anything beyond these is an interface
        own_listeners = (1 if self.config.daemon.get("events_log", True) else 0) + 1
        self._spawn(self.voice.start_always())
        self._supervise("maintenance", self._maintenance)
        if self.tasks is not None:
            self._supervise("tasks", self.tasks.run_forever)
        self._supervise("metrics", lambda: self._publish_metrics(own_listeners))
        self._spawn(self._watch_state())
        try:
            while not self._stop.is_set():
                self._output_status = "warming"
                self._output_prime = asyncio.create_task(self._prime_output())
                activation = await self._listen()
                if activation is None:
                    break
                await self._session(*activation)
                if self._after_session:
                    self.restart_requested = self._after_session == "restart"
                    logger.info("%s requested by voice", self._after_session)
                    self._stop.set()
                    break
                if not self._stop.is_set():
                    self._prepared = asyncio.create_task(self._prepare_runtime())
        finally:
            self._stop.set()
            hub.publish("runtime.state", **self.runtime_snapshot())  # SHUTTING_DOWN, before anything is torn down
            untrack()
            # to_thread cannot stop an in-flight PortAudio open; wait before closing it.
            if self._output_prime is not None:
                await self._output_prime
            if self._mixer is not None:
                await asyncio.to_thread(self._mixer.stop)
            preload.cancel()
            for task in list(self._tasks):
                task.cancel()
            if self._prepared is not None:
                self._prepared.cancel()
                runtime = await asyncio.gather(self._prepared, return_exceptions=True)
                if isinstance(runtime[0], JarvisRuntime):
                    await runtime[0].stop()
            if self.tasks is not None:
                await self.tasks.shutdown()  # running tasks become «recovering» and resume next start
            if self.automations is not None:
                await self.automations.shutdown()
            await self.voice.shutdown()
            unsubscribe()

    def _build_runtime(self) -> JarvisRuntime:
        shared = self.voice.tts
        return self._runtime_factory(self.config, voice_clone=shared) if shared is not None else self._runtime_factory(self.config)

    async def _prepare_runtime(self) -> JarvisRuntime:
        """Build the next session's runtime while idle (the build takes seconds)."""
        return await asyncio.to_thread(self._build_runtime)

    async def _maintenance(self) -> None:
        """Every 30 s: GPU-pressure eviction."""
        while True:
            await asyncio.sleep(30.0)
            try:
                await self.voice.check_pressure()
            except Exception:  # noqa: BLE001 - maintenance never kills the sentinel
                logger.debug("maintenance failed", exc_info=True)

    async def _publish_metrics(self, own_listeners: int) -> None:
        """Host metrics for the interface, sampled only while something besides our own log is listening."""
        every = float(self.config.daemon.get("metrics_interval_seconds", 2))
        if every <= 0:
            return
        sampler = HostMetrics()
        ticks = 0
        while True:
            await asyncio.sleep(every)
            self._ui_listeners = hub.listeners - own_listeners
            if hub.listeners <= own_listeners:
                continue
            ticks += 1
            if self.model is not None and ticks % 5 == 1:  # a newly opened interface learns the routing mode
                self.model.publish_state()
            if ticks % 5 == 1 and self.emergency is not None:
                try:
                    hub.publish("control.snapshot", **self._control_snapshot())
                    hub.publish("automations.snapshot", **self.automations.snapshot())
                except Exception:  # noqa: BLE001 - the control panel never kills the sentinel
                    logger.debug("control snapshot failed", exc_info=True)
            if ticks % 5 == 1:
                try:
                    hub.publish("records.snapshot", **await asyncio.to_thread(self._records))
                except Exception:  # noqa: BLE001 - the Command Center's records never kill the sentinel
                    logger.debug("records snapshot failed", exc_info=True)
            try:
                hub.publish("system.metrics", **await asyncio.to_thread(sampler.sample))
            except Exception:  # noqa: BLE001 - metrics never kill the sentinel
                logger.debug("host metrics failed", exc_info=True)

    def _records(self) -> dict[str, Any]:
        """Spend, tool audit, remembered facts and busy processes for the Command Center (runs off the loop)."""
        from jarvis.adapters.memory.store import MemoryStore  # noqa: PLC0415
        from jarvis.application.runtime import _model_pricing  # noqa: PLC0415
        from jarvis.observability import records  # noqa: PLC0415

        if self._processes is None:
            self._processes = records.ProcessSampler()
        store = MemoryStore(self.config.memory.db_path)  # opened per read: the session's store lives only while awake
        try:
            memory = records.memory(store)
        finally:
            store.close()
        processes = self._processes.sample()
        windows, development = self._windows(records), self._development(records)
        development["terminals"] = records.terminals(_data_dir() / "desktop_context.json", windows)
        return {"usage": records.usage(_data_dir() / "spend.json", self.config.models.max_daily_usd,
                                       _model_pricing(self.config)),
                "audit": records.audit(_data_dir() / "audit.jsonl"), "memory": memory,
                "processes": processes, "windows": windows, "development": development}

    def _windows(self, records: Any) -> dict[str, Any]:
        from jarvis.application.workspace import window_titles  # noqa: PLC0415

        try:
            import win32gui  # noqa: PLC0415

            foreground = win32gui.GetWindowText(win32gui.GetForegroundWindow())
            titles = [window for window in window_titles() if not records.cloaked(window[0])]
        except ImportError:  # not Windows, or pywin32 missing: say so instead of an empty desktop
            return {"available": False, "foreground": "", "count": 0, "apps": []}
        return records.windows(titles, self._processes.names, foreground)

    def _development(self, records: Any) -> dict[str, Any]:
        """Repositories every minute from .git alone; `git status` for the five most active every five minutes."""
        from jarvis.adapters.tools.desktop import recent_vscode_folders  # noqa: PLC0415
        from jarvis.application.tasks import workspace_root  # noqa: PLC0415

        now = time.monotonic()
        vscode = recent_vscode_folders()
        if self._repos_at is None or now - self._repos_at >= 60:
            self._repos, self._repos_at = records.repositories([str(workspace_root()), *vscode]), now
        # Every 20 s, to follow running sessions: ~31 ms each time once the first read (~1.4 s CPU here) is done.
        if self._sessions_at is None or now - self._sessions_at >= 20:
            self._sessions = records.agent_sessions(Path.home(), self._session_meta, usage=self._session_usage)
            self._sessions_at = now
        if self._git_at is None or now - self._git_at >= 300:
            self._git = {repo["path"]: records.git_status(repo["path"]) for repo in self._repos[:5]}
            self._git_at, self._git_wall = now, time.time()
        return {"root": str(workspace_root()), "vscode_folders": vscode[:5], "tools": records.dev_tools(self._processes.names),
                "status_at": round(self._git_wall, 3), "agent_sessions": self._sessions,
                "repositories": [{**repo, "status": self._git.get(repo["path"])} for repo in self._repos]}

    def _get_mixer(self) -> Any:
        if self._mixer is None:
            self._mixer = self._mixer_factory()
        return self._mixer

    async def _preload_music(self) -> None:
        """Decode the startup track while idle so activation plays it at once."""
        path = startup_options(self.config).music_path
        if not path:
            return
        try:
            await asyncio.to_thread(self._get_mixer().load, path)
            logger.info("startup music preloaded: %s", path)
        except Exception as error:  # noqa: BLE001 - reported again at activation
            logger.warning("startup music not preloaded: %s", error)

    async def _listen(self) -> Optional[tuple[str, float]]:
        self.state = "sentinel"
        while not self._activation.empty():  # presses made while Jarvis was awake
            self._activation.get_nowait()
        stream = None
        try:
            stream = self._open_mic(self._on_audio)
            self._mic_error = ""
        except Exception as error:  # noqa: BLE001 - hotkey/socket still work without a mic
            logger.warning("clap listener unavailable: %s", error)
            self._mic_error = f"micrófono no disponible: {str(error)[:120]}"
        self.detector.resume(cooldown=True)
        logger.info("sentinel listening (claps=%s, wake_word=%s, output=%s)", self._claps_enabled, self._wake is not None, self._output_status)
        stop = asyncio.ensure_future(self._stop.wait())
        get = asyncio.ensure_future(self._activation.get())
        try:
            done, _ = await asyncio.wait({stop, get}, return_when=asyncio.FIRST_COMPLETED)
            return get.result() if get in done else None
        finally:
            for fut in (stop, get):
                if not fut.done():
                    fut.cancel()
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
            self.detector.suspend()  # our own music and voice must never re-trigger

    async def _session(self, source: str, gesture_at: float) -> None:
        self.state = "starting"
        # An activation during speaker warm-up waits for the single in-flight open.
        # Failure is logged by _prime_output; input and silent startup still proceed.
        if self._output_prime is not None:
            await self._output_prime
        if self._stop.is_set():
            return
        hub.publish("activation.confirmed", source=source, confidence=self._last_gesture.get("confidence") if source == "claps" else None)
        self.signals.begin_activation()
        self._apps_published = False
        await self._refresh_voice_identity()  # no-op unless the profile was re-enrolled since the last activation
        welcome_cache = self.welcome_cache
        # Pin the shared voice for the whole session (loads it if still cold). Started
        # once the music plays: spawning the worker must never delay chime or music.
        self._voice_gate = asyncio.Event()
        acquire = asyncio.create_task(self._acquire_voice_after(self._voice_gate))
        mixer = None
        try:
            mixer = self._get_mixer()
        except Exception as error:  # noqa: BLE001 - no output device: continue silently
            logger.warning("mixer unavailable: %s", error)
        holder: dict[str, JarvisRuntime] = {}

        async def start_services() -> list[Any]:
            # Built off the loop (~3 s of imports/model setup) so the chime and the
            # music are not held back; the runtime owns no thread-bound resources.
            prepared, self._prepared = self._prepared, None
            runtime = await prepared if prepared is not None else await asyncio.to_thread(self._build_runtime)
            holder["runtime"] = self.runtime = runtime
            await runtime.start()
            return list(runtime.supervisor.health_snapshot())

        async def speak(text: str) -> None:
            await holder["runtime"].components.turn_manager.speak_text(text)

        async def wait_voice() -> bool:
            if self.voice.tts is not None:
                await asyncio.shield(acquire)  # the acquisition spawns the worker: asked before that, a loading voice read as failed
            return await _wait_voice(holder["runtime"])

        async def speak_fallback(text: str) -> None:
            # Truthful warning without waiting for the clone: the chain's last provider (SAPI).
            runtime = holder["runtime"]
            tts = runtime.components.turn_manager._tts
            fallback = getattr(tts, "providers", (tts,))[-1]

            async def _one() -> Any:
                yield text

            await runtime.components.audio_output.play(fallback.synthesize(_one(), TurnContext.fresh("warning")), TurnContext.fresh("warning"))

        sequence = self.sequence = StartupSequence(
            startup_options(self.config),
            mixer=mixer,
            speak=speak,
            start_services=start_services,
            wait_voice=wait_voice,
            start_workspace=self._workspace_starter(),
            on_phase=self._on_startup_phase,
            speak_fallback=speak_fallback,
            cached_welcome=welcome_cache.get,
            notes=self._welcome_notes,
            play_audio=lambda audio: holder["runtime"].components.audio_output.play(bytes_to_stream(audio), TurnContext.fresh("welcome")),
        )
        offset_ms = (time.perf_counter() - gesture_at) * 1000
        try:
            report = await sequence.trigger(source)
            if sequence.workspace_task is not None:
                sequence.workspace_task.add_done_callback(lambda _t: self._publish_apps(sequence.report.workspace))
            runtime = holder.get("runtime")
            timings = {k: round(v + offset_ms, 1) for k, v in report.timings_ms.items()}
            self.last_report = {**report.as_dict(), "timings_ms_since_gesture": timings, "gesture": self._last_gesture if source == "claps" else None}
            self._write_report()
            if not report.issues and report.phase.value == "ready":
                hub.publish("startup.completed", welcome_source=report.welcome_source, timings_ms=timings)
            if runtime is None:
                return
            self.state = "active"
            self._register_session_tools(runtime, mixer)
            # The owner may answer the welcome ("para la música") without the wake word.
            if hasattr(runtime, "activation"):
                runtime.activation.note_turn_complete()
            if mixer is not None:
                # Startup music masks the mic: the first accepted command cuts it.
                runtime.voice_loop.on_speech_accepted = lambda: mixer.music_playing and mixer.fade_out(1.0)
            recorder = asyncio.create_task(self._record_welcomes(runtime, sequence.options, welcome_cache))
            watchdog = asyncio.create_task(self._idle_watchdog(runtime))
            ducker = asyncio.create_task(_duck_during_speech(mixer, runtime, sequence.options)) if mixer and mixer.music_playing else None
            await runtime.run_until_stopped()
            watchdog.cancel()
            recorder.cancel()
            if ducker is not None:
                ducker.cancel()
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                await sequence.cancel()
                raise  # the daemon itself is shutting down
            logger.info("startup interrupted by the owner")  # sleep() cancelled the sequence
        except Exception:  # noqa: BLE001 - a failed session must not kill the sentinel
            logger.exception("voice session failed")
        finally:
            if sequence.workspace_task is not None:
                await asyncio.gather(sequence.workspace_task, return_exceptions=True)
                self.last_report["workspace"] = sequence.report.workspace
                self.last_report["timings_ms_since_gesture"] = {k: round(v + offset_ms, 1) for k, v in sequence.report.timings_ms.items()}
                self._write_report()
                self._publish_apps(sequence.report.workspace)
            runtime = holder.get("runtime")
            self.signals.stop()  # idempotent for a cancelled startup, which already stopped
            if runtime is not None:
                await runtime.stop()
            if mixer is not None:
                mixer.stop()
            await asyncio.gather(acquire, return_exceptions=True)
            await self.voice.release("session")  # warm -> cooldown (reused by the next session)
            if runtime is not None:
                _release_models(runtime)
            self.signals.cleaned_up()
            self.runtime = None
            self.sequence = None  # its closures hold the finished runtime
            logger.info("voice session ended; back to sentinel")

    def _register_session_tools(self, runtime: JarvisRuntime, mixer: Any) -> None:
        """Voice control of this session's music and of the daemon itself."""
        from jarvis.adapters.tools.desktop import AssistantControlTool, MusicTool  # noqa: PLC0415

        tools = getattr(runtime.components, "tools", None)
        if tools is None:
            return
        tools.register(MusicTool(mixer, media_key=lambda: tools.execute("media_play_pause", {}, TurnContext.fresh("music"))))
        tools.register(AssistantControlTool("restart", lambda: self._end_session("restart")))
        tools.register(AssistantControlTool("shutdown", lambda: self._end_session("shutdown")))
        if self.emergency is not None:
            for tool in self._control_tools:  # the process-wide stop, scheduler and remote switch, by voice
                tools.register(tool)
            self.automations.emit("activation")

    def _end_session(self, then: str) -> None:
        self._after_session = then
        if self.runtime is not None:
            self.runtime.voice_loop.request_stop_after_turn()

    def request_restart(self) -> None:
        """Control socket / CLI: restart now (ends a session, or the idle sentinel)."""
        self._after_session = "restart"
        if self.runtime is not None and self.state == "active":
            self.runtime.voice_loop.request_stop()
        else:
            self.restart_requested = True
            self._stop.set()

    async def _acquire_voice_after(self, gate: asyncio.Event) -> None:
        try:
            await asyncio.wait_for(gate.wait(), 5.0)
        except asyncio.TimeoutError:
            pass
        await self.voice.acquire("session")

    def _on_startup_phase(self, phase: Any, detail: dict[str, Any]) -> None:
        hub.publish("startup.progress", phase=phase.value)
        self.signals.startup(phase.value, partial=bool(detail.get("issues")))
        if phase.value != "acknowledged" and self._voice_gate is not None:
            self._voice_gate.set()  # chime and music are out: now load the voice
        issues = detail.get("issues")
        if issues and phase.value in ("announcing", "failed"):
            # Visible even if no voice ever speaks: published and logged before the warning.
            logger.warning("startup degraded: %s", ", ".join(issues))
            hub.publish("startup.degraded", issues=list(issues), phase=phase.value)

    def _publish_apps(self, workspace: Any) -> None:
        if self._apps_published or not isinstance(workspace, dict):
            return
        pairs = [(name, info.get("status")) for name, info in workspace.items() if isinstance(info, dict)]
        if pairs:
            self._apps_published = True
            self.signals.apps(pairs)

    async def _idle_watchdog(self, runtime: JarvisRuntime) -> None:
        """End a session nobody is talking to (it otherwise transcribes noise all night)."""
        limit = float(self.config.daemon.get("session_idle_seconds", 900))
        if limit <= 0:
            return
        while True:
            await asyncio.sleep(min(30.0, limit / 4))
            last = getattr(runtime.voice_loop, "last_activity", None)
            if last is not None and time.monotonic() - last > limit:
                logger.info("no interaction for %.0f s: going back to sleep", limit)
                runtime.voice_loop.request_stop()
                return

    async def _record_welcomes(self, runtime: JarvisRuntime, options: StartupOptions, cache: Any) -> None:
        """Once the clone is ready, record the 'all operational' welcomes in its voice."""
        clone = _clone(runtime)
        missing = [text for text in welcome_texts(options) if cache.get(text) is None]
        if clone is None or not missing:
            return
        try:
            if not await _wait_voice(runtime):
                return
            # Never file audio under an identity it was not synthesized with: the clone may still hold the old profile.
            if cache is not self.welcome_cache or self._voice_stale:
                logger.info("welcome recording skipped: voice profile changed under a loaded clone")
                return
            for text in missing:
                async def _one(value: str = text) -> Any:
                    yield value

                chunks = [chunk async for chunk in clone.synthesize(_one(), TurnContext.fresh("welcome-cache"))]
                if chunks:
                    cache.put(text, join_wavs(chunks))
                    logger.info("recorded cloned-voice welcome: %s", text[:40])
        except Exception as error:  # noqa: BLE001 - retried next session
            logger.warning("welcome recording failed: %s", error)

    def _write_report(self) -> None:
        _write_json(_data_dir() / "startup-report.json", self.last_report)

    def _workspace_starter(self) -> Optional[Callable[[], Any]]:
        from jarvis.application.runtime import build_workspace  # noqa: PLC0415

        profile = self.config.workspace.get("startup_profile") or self.config.workspace.get("default_profile")
        workspace = build_workspace(self.config) if profile else None
        if workspace is None:
            return None

        async def _start() -> Any:
            results = await workspace.start(profile)
            return {r.name: {"status": r.status, "ms": r.elapsed_ms, "detail": r.detail} for r in results}

        return _start

    # -- control -------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        detector = self.detector
        listener = {
            "listened_seconds": round(detector.now, 1),
            "noise_floor_dbfs": round(20 * __import__("math").log10(max(detector._floor, 1e-9)), 1),
            "claps_accepted": [{"time": c.time, **c.features} for c in detector.accepted[-6:]],
            "transients_rejected": detector.rejected[-3:],
        }
        control = {} if self.emergency is None else {"emergency": self.emergency.state(), "automations": len(self.automations.list()),
                                                     "tools": len(self.background.names)}
        return {**control, "runtime": self.runtime_snapshot(), "state": self.state, "output_prime": self._output_status, "voice": self.voice.snapshot(), "voice_cache_entries": self.welcome_cache.stats()["entries"], "voice_cache": self.welcome_cache.identity_hash, "listener": listener, "last_gesture": self._last_gesture, "last_report": self.last_report}

    def sleep(self) -> None:
        """Stop talking: ends the session, or interrupts a startup in progress."""
        if self.state == "starting" and self.sequence is not None and self.sequence.running:
            self._spawn(self.sequence.cancel())  # music fades, no welcome
        if self.runtime is not None:
            # Also covers a startup that finishes right now: the loop exits at once.
            self.runtime.voice_loop.request_stop()

    def shutdown(self) -> None:
        self._stop.set()
        self.sleep()


class HostMetrics:
    """``system.metrics`` payloads. CPU load and the rates cover the time since the previous sample (the first: since boot)."""

    GPU_SECONDS = 10.0  # nvidia-smi is a process launch, and it wakes a sleeping laptop GPU
    VOLUME_SECONDS = 30.0  # free space moves slowly, and asking a sleeping drive may wake it

    def __init__(self) -> None:
        self._volumes: list[dict[str, Any]] = []
        self._volumes_at = float("-inf")
        self._counters: Optional[tuple[float, Any, Any]] = None
        self._cpu: Optional[list[tuple[float, float]]] = None
        self._gpu: Optional[dict[str, Any]] = None
        self._gpu_at = float("-inf")

    def sample(self) -> dict[str, Any]:
        import psutil  # noqa: PLC0415

        from jarvis.adapters.tools.desktop import gpu_status  # noqa: PLC0415

        now = time.monotonic()
        battery = psutil.sensors_battery()
        if battery is not None and not battery.power_plugged:
            self._gpu = None
        elif now - self._gpu_at >= self.GPU_SECONDS:
            self._gpu, self._gpu_at = gpu_status(), now
        # Not psutil.cpu_percent: it remembers the previous reading per thread, and to_thread changes threads.
        cpu = [(sum(core), core.idle) for core in psutil.cpu_times(percpu=True)]
        cores = [round(100 * min(1.0, max(0.0, 1 - (idle - old_idle) / max(total - old_total, 0.001))), 1)
                 for (total, idle), (old_total, old_idle) in zip(cpu, self._cpu or [(0.0, 0.0)] * len(cpu))]
        self._cpu = cpu
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage(Path.home().anchor)
        if now - self._volumes_at >= self.VOLUME_SECONDS:
            self._volumes, self._volumes_at = _volumes(psutil), now
        swap = psutil.swap_memory()
        host: dict[str, Any] = {
            "cores": cores, "ram_used": memory.used, "ram_total": memory.total,
            "disk_free": disk.free, "disk_total": disk.total, "uptime_s": round(time.time() - psutil.boot_time()),
            "swap_used": swap.used, "swap_total": swap.total, "processes": len(psutil.pids()), "volumes": self._volumes,
        }
        charge = getattr(battery, "percent", None)
        if charge is not None:
            host["battery_percent"], host["battery_plugged"] = round(charge), bool(battery.power_plugged)
        frequency = psutil.cpu_freq()
        if frequency:
            host["cpu_mhz"] = round(frequency.current)
        io, net = psutil.disk_io_counters(), psutil.net_io_counters()
        if net:
            host["net_down_total"], host["net_up_total"] = net.bytes_recv, net.bytes_sent
        if self._counters is not None:
            then, last_io, last_net = self._counters
            seconds = max(now - then, 0.001)
            rate = lambda new, old: round(max(0, new - old) / seconds)  # noqa: E731 - counters restart when a device goes away
            if io and last_io:
                host["disk_read_bps"], host["disk_write_bps"] = rate(io.read_bytes, last_io.read_bytes), rate(io.write_bytes, last_io.write_bytes)
            if net and last_net:
                host["net_down_bps"], host["net_up_bps"] = rate(net.bytes_recv, last_net.bytes_recv), rate(net.bytes_sent, last_net.bytes_sent)
        self._counters = (now, io, net)
        return {"cpu_percent": round(sum(cores) / max(1, len(cores)), 1), "ram_percent": memory.percent, "gpu": self._gpu, "host": host}


def _volumes(psutil: Any) -> list[dict[str, Any]]:
    """Free and total bytes of each fixed volume. One that does not answer is left out, never guessed."""
    rows = []
    for part in psutil.disk_partitions(all=False):
        if not part.fstype or "cdrom" in part.opts:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        rows.append({"mount": part.mountpoint, "free": usage.free, "total": usage.total})
    return rows[:6]


def _release_models(runtime: JarvisRuntime) -> None:
    """Free the finished session's Whisper model (RAM + ~1 GB VRAM) right away."""
    import gc  # noqa: PLC0415

    stt = getattr(runtime.voice_loop, "_stt", None)
    for provider in getattr(stt, "providers", (stt,)):
        if hasattr(provider, "_model"):
            provider._model = None
    gc.collect()


def _clone(runtime: JarvisRuntime) -> Any:
    from jarvis.adapters.tts.qwen_clone import QwenCloneTTS  # noqa: PLC0415

    tts = getattr(runtime.components.turn_manager, "_tts", None)
    return next((p for p in getattr(tts, "providers", (tts,)) if isinstance(p, QwenCloneTTS)), None)


async def _wait_voice(runtime: JarvisRuntime) -> bool:
    clone = _clone(runtime)
    if clone is None:
        return True  # no clone configured: the configured voice is the voice
    info = await clone.wait_ready()
    return bool(info.get("profile"))


# Mic RMS (int16) per unit of music gain through the laptop speakers, measured
# p95 on the target laptop (music at gain 0.8 -> -20.7 dBFS at the mic).
MUSIC_MIC_COUPLING = 3800.0


async def _duck_during_speech(mixer: Any, runtime: JarvisRuntime, options: StartupOptions) -> None:
    """While the music plays: duck it under Jarvis's voice and keep the VAD above it.

    ponytail: the energy VAD threshold is raised by the music's expected level at
    the mic (measured coupling), so the music is not mistaken for the owner still
    talking. Upgrade path: acoustic echo cancellation with the mixer as reference.
    """
    vad = getattr(runtime.voice_loop, "_vad", None)
    base = getattr(vad, "threshold", None)
    ducked = False
    try:
        while mixer.music_playing:
            speaking = runtime.components.audio_output.state().get("current_turn") is not None
            if speaking != ducked:
                mixer.ramp(options.background_volume * 0.4 if speaking else options.background_volume, options.duck_seconds)
                ducked = speaking
            if base is not None:
                vad.threshold = base + 1.5 * MUSIC_MIC_COUPLING * mixer.gain
            await asyncio.sleep(0.05)
    finally:
        if base is not None:
            vad.threshold = base


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    except OSError:
        logger.warning("could not write %s", path)


# -- control socket (single instance + CLI) ------------------------------------------

async def serve(sentinel: Sentinel, port: int) -> asyncio.AbstractServer:
    """Bind the control socket; raises OSError when another daemon owns it."""

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            command = (await asyncio.wait_for(reader.readline(), 5)).decode("utf-8", "replace").strip()
            if command == "activate":
                sentinel.request_activation("control")
                reply: Any = {"ok": True}
            elif command == "sleep":
                sentinel.sleep()
                reply = {"ok": True}
            elif command == "status":
                reply = sentinel.status()
            elif command == "quit":
                sentinel.shutdown()
                reply = {"ok": True}
            elif command == "restart":
                sentinel.request_restart()
                reply = {"ok": True}
            elif command in ("stop", "resume") and sentinel.emergency is not None:
                reply = (await sentinel.emergency.stop("cli")) if command == "stop" else {"ok": sentinel.emergency.resume("cli")}
            elif command == "ui":  # the token lives only here: never in `status`, which may be logged
                endpoint = sentinel.ui_endpoint
                reply = {"ok": True, **endpoint, "protocol": VERSION} if endpoint else {"ok": False, "error": "ui events disabled"}
            else:
                reply = {"ok": False, "error": "unknown command"}
            writer.write((json.dumps(reply, default=str) + "\n").encode("utf-8"))
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(_handle, "127.0.0.1", port)


def send_command(command: str, port: int = DEFAULT_PORT, timeout: float = 5.0) -> dict[str, Any]:
    """Send one command to the running daemon's control socket and return its JSON reply."""
    import socket  # noqa: PLC0415

    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as conn:
        conn.sendall((command + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data.decode("utf-8") or "{}")


def configure_file_logging() -> Path:
    """Log to a rotating ``daemon.log`` in the data directory; return its path."""
    log_dir = _data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "daemon.log"
    from logging.handlers import RotatingFileHandler  # noqa: PLC0415

    handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("jarvis")
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return path


def _build_tasks(config: RuntimeConfig) -> Any:
    from jarvis.adapters.agents import default_agents  # noqa: PLC0415
    from jarvis.application.runtime import _hermes_env  # noqa: PLC0415
    from jarvis.application.tasks import TaskScheduler, TaskStore  # noqa: PLC0415

    # Hermes Agent thinks with the DeepSeek model Jarvis already uses; it reads the key from the same environment variable.
    deepseek = next((p for p in config.models.providers if "deepseek" in (p.base_url or "")), None)
    hermes_agent_args = ["--provider", "deepseek", "-m", deepseek.model] if deepseek else None
    return TaskScheduler(TaskStore(_data_dir() / "tasks.db"), default_agents(_hermes_env(config), hermes_agent_args),
                         worktrees=_data_dir() / "worktrees", publish=hub.publish)


async def run_daemon(config: RuntimeConfig) -> int:
    """Run the sentinel and its control socket until ``quit``; refuses a second instance."""
    sentinel = Sentinel(config)
    port = int(config.daemon.get("control_port", DEFAULT_PORT))
    try:
        server = await serve(sentinel, port)
    except OSError:
        logger.info("another Jarvis daemon owns port %d; exiting", port)
        return 3
    events_server = await _start_event_stream(sentinel, config)
    try:
        async with server:
            await sentinel.run()
    finally:
        if events_server is not None:
            events_server.close()
            try:  # py>=3.12 waits for open SSE clients: bound it so restart is never held up
                await asyncio.wait_for(events_server.wait_closed(), 2)
            except asyncio.TimeoutError:
                logger.warning("events stream still has open clients; continuing shutdown")
    if sentinel.restart_requested:
        if os.environ.get("JARVIS_SUPERVISED"):
            return EXIT_RESTART  # the watchdog that started this daemon starts the next one
        # The port is free now: start a fresh daemon exactly as this one was started.
        relaunch()
    return 0


async def _start_event_stream(sentinel: Sentinel, config: RuntimeConfig) -> Optional[asyncio.AbstractServer]:
    """Start the UI event stream on loopback; a busy port or disabled config just means no stream."""
    port = int(config.daemon.get("ui_events_port", DEFAULT_UI_EVENTS_PORT))
    if not port:
        logger.info("ui event stream disabled (ui_events_port=0)")
        return None
    token = secrets.token_urlsafe(32)
    configured = config.daemon.get("ui_dist_dir")
    dist = Path(configured) if configured else Path(__file__).resolve().parents[3] / "ui" / "dist"
    static_dir = dist if dist.is_dir() else None
    async def on_ui_action(action: str, argument: str = "") -> None:
        if sentinel._loop is None or sentinel._activation is None or sentinel._stop.is_set():
            raise RuntimeError("daemon unavailable")
        if action == "activate":
            sentinel.request_activation("ui")
        elif action == "sleep":
            can_cancel_start = (sentinel.state == "starting" and sentinel.sequence is not None
                                and sentinel.sequence.running)
            if sentinel.runtime is None and not can_cancel_start:
                raise RuntimeError("no active session")
            sentinel.sleep()
        elif action == "routing.mode" and sentinel.model is not None and argument:
            sentinel.model.set_mode(argument)  # allowlisted by the control endpoint
        elif action.startswith("task.") and sentinel.tasks is not None and argument:
            control = {"task.approve": sentinel.tasks.approve, "task.cancel": sentinel.tasks.cancel,
                       "task.pause": sentinel.tasks.pause, "task.resume": sentinel.tasks.resume}.get(action)
            if control is None:
                raise ValueError("unsupported UI action")
            control(argument)  # the task id; a refused control (TaskError) answers 503
        elif action in ("emergency.stop", "emergency.resume") and sentinel.emergency is not None:
            if action == "emergency.stop":
                await sentinel.emergency.stop("ui")
            else:
                sentinel.emergency.resume("ui")
        elif action in ("automations.pause", "automations.resume") and sentinel.automations is not None:
            sentinel.automations.pause_all(action == "automations.pause")
        elif action in event_stream.AUTOMATION_ACTIONS and sentinel.automations is not None and argument:
            engine = sentinel.automations  # the automation id; an unknown one (AutomationError) answers 503
            if action == "automation.run":
                engine.run_now(argument)
            elif action == "automation.delete":
                engine.delete(argument)
            else:
                engine.set_enabled(argument, action == "automation.resume")
        elif action in event_stream.APPROVAL_ACTIONS and argument:
            if sentinel.runtime is None:
                raise RuntimeError("no active session")
            # a stale or unknown id raises ToolDeclined: 503, and the voice question stands
            sentinel.runtime.voice_loop.confirmer.decide(argument, action == "approval.approve")
        else:
            raise ValueError("unsupported UI action")

    try:
        server = await event_stream.serve_events(hub, token, port=port, static_dir=static_dir, on_action=on_ui_action,
                                                  snapshot=sentinel.signals.snapshot,
                                                  on_remote=sentinel.remote.handle if sentinel.remote is not None else None)
    except OSError as error:
        logger.warning("ui event stream unavailable on port %d: %s", port, error)
        return None
    if static_dir is not None:
        logger.info("serving UI from %s on http://127.0.0.1:%d/", static_dir, port)
    else:
        logger.info("UI build not found at %s; serving the event stream only (npm --prefix ui run build)", dist)
    sentinel.ui_endpoint = {
        "url": f"http://127.0.0.1:{port}/events",
        "token": token,
        "app_url": f"http://127.0.0.1:{port}/#token={token}",
    }
    return server


def relaunch_argv(executable: str, argv: list[str]) -> list[str]:
    """Command that starts this daemon again (pythonw launcher or `python -m jarvis daemon`)."""
    if argv and argv[0].lower().endswith(".pyw"):
        return [executable, *argv]
    return [executable, "-m", "jarvis", *argv[1:]]


def relaunch() -> None:
    """Start a detached copy of this daemon (used by the voice ``reiníciate`` command)."""
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    command = relaunch_argv(sys.executable, list(sys.argv))
    logger.info("restarting: %s", command)
    subprocess.Popen(command, cwd=os.getcwd(), creationflags=flags, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
