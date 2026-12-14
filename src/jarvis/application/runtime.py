"""Compose the full Jarvis runtime from real or fake adapters.

The runtime wires the supervisor (lifecycle/health), the turn manager
(routing/cancellation), and all cross-cutting services. Real adapters are used
by default and degrade cleanly when dependencies or credentials are missing;
``use_fakes=True`` produces a deterministic, fully-healthy runtime for offline
acceptance and benchmarking.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from jarvis.adapters.audio import EnergyVAD
from jarvis.adapters.audio.activation import ActivationManager
from jarvis.adapters.audio.input import MicCapture
from jarvis.observability.core_signals import CoreSignals
from jarvis.observability.event_hub import hub
from jarvis.adapters.audio.output import AudioOutputQueue, make_sounddevice_render
from jarvis.adapters.fakes import (
    EchoTTS,
    ScriptedAudioInput,
    ScriptedHermes,
    ScriptedModel,
    ScriptedSTT,
    SimulatedTool,
)
from jarvis.adapters.hermes.child import HermesChildAdapter
from jarvis.adapters.memory.service import MemoryService
from jarvis.adapters.memory.store import MemoryStore
from jarvis.adapters.models.fallback import ProviderChain
from jarvis.adapters.models.ollama import FALLBACK_KEEP_ALIVE, KEEP_ALIVE, OllamaProvider
from jarvis.adapters.models.openai_compat import OpenAICompatProvider
from jarvis.adapters.stt import resolve_stt, stt_available, stt_provider
from jarvis.adapters.stt.fallback import STTChain
from jarvis.adapters.stt.whisper import WhisperSTT
from jarvis.adapters.tts import resolve_tts, tts_available, tts_provider
from jarvis.adapters.tts.fallback import TTSChain, order_tts_candidates
from jarvis.adapters.tts.pyttsx3 import Pyttsx3TTS
from jarvis.adapters.tts.qwen_clone import QwenCloneTTS
from jarvis.adapters.tts.voice_cache import VoiceCache, voice_identity
from jarvis.core.circuit_breaker import CircuitBreaker
from jarvis.adapters.tools.desktop import (
    AssistantControlTool,
    DesktopContext,
    MusicTool,
    SleepTool,
    build_desktop_tools,
    gpu_free_mb,
    windows_path_for,
)
from jarvis.adapters.tools.browser import build_browser_tools, shared_session
from jarvis.adapters.tools.control import (
    EmergencyControl, EmergencyResumeTool, EmergencyStopTool, MemoryTool, NotifyTool, ProcedureTool, ReposStatusTool)
from jarvis.adapters.tools.gateway import HALT, AuditLog, ToolGateway
from jarvis.adapters.tools.power import build_power_tools
from jarvis.adapters.tools.system import build_system_tools
from jarvis.adapters.tools.uia import build_ui_tools
from jarvis.adapters.tools.vision import build_vision_tools
from jarvis.adapters.tools.windows import build_windows_tools, register_apps
from jarvis.config import RuntimeConfig
from jarvis.core.contracts import (
    HealthReport,
    HealthStatus,
    ManagedComponent,
    ModelProvider,
    Transcript,
    TurnContext,
)
from jarvis.core.lifecycle import Supervisor
from jarvis.core.state import RuntimeState
from jarvis.observability.metrics import LatencyMetrics

from .model_routing import RoutedModel
from .procedures import ProcedureStore
from .planner import DesktopPlanner, VoiceConfirmer
from .routing import Router
from .turn_manager import TurnManager, TurnResult
from .voice_loop import VoiceLoop
from .workspace import WorkspaceManager, parse_profiles

logger = logging.getLogger("jarvis.runtime")


@dataclass
class RuntimeComponents:
    """The wired adapters of one runtime, exposed for diagnostics and tests."""
    memory: Optional[MemoryService]
    model: ModelProvider
    hermes: Any
    tools: ToolGateway
    audio_output: AudioOutputQueue
    turn_manager: TurnManager
    voice_loop: VoiceLoop
    workspace: Optional[WorkspaceManager] = None
    desktop: Optional[DesktopContext] = None
    core_signals: Optional[CoreSignals] = None


class JarvisRuntime:
    """The launchable Jarvis application runtime."""

    def __init__(
        self,
        config: RuntimeConfig,
        supervisor: Supervisor,
        components: RuntimeComponents,
        *,
        activation: ActivationManager,
        voice_loop: VoiceLoop,
        metrics: LatencyMetrics | None = None,
    ) -> None:
        self.config = config
        self.supervisor = supervisor
        self.components = components
        self.activation = activation
        self.voice_loop = voice_loop
        self.metrics = metrics or LatencyMetrics()
        self._warm_up_task: asyncio.Task[None] | None = None

    @property
    def core_signals(self) -> Optional[CoreSignals]:
        return self.components.core_signals

    @property
    def state(self) -> RuntimeState:
        return self.supervisor.state

    async def start(self) -> None:
        await self.supervisor.start()
        self._begin_warm_up()  # the daemon's welcome takes ~15 s: load Whisper meanwhile

    async def stop(self) -> None:
        self.voice_loop.request_stop()
        await self.supervisor.stop()

    def _begin_warm_up(self) -> None:
        # Fire-and-forget: listening starts immediately while models load.
        if self._warm_up_task is None:
            self._warm_up_task = asyncio.create_task(
                asyncio.to_thread(
                    _warm_up,
                    self.components.model,
                    getattr(self.voice_loop, "_stt", None),
                    _min_free_vram_for_ollama(self.config),
                )
            )

    async def run_until_stopped(self, max_turns: int | None = None) -> None:
        await self.supervisor.start()
        self._begin_warm_up()
        try:
            await self.voice_loop.run(max_turns=max_turns)
        finally:
            self._warm_up_task.cancel()
            self._warm_up_task = None
            await self.supervisor.stop()

    async def handle(self, text: str, conversation_id: str = "demo") -> TurnResult:
        started = time.monotonic()
        result = await self.components.turn_manager.handle(text, conversation_id=conversation_id)
        elapsed_ms = (time.monotonic() - started) * 1000
        self.metrics.record("turn_latency_ms", elapsed_ms)
        self.metrics.record("speech_end_to_first_audio_ms", elapsed_ms)
        return result

    async def interrupt(self) -> None:
        await self.components.turn_manager.interrupt()

    def diagnostics(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "model": _model_diagnostics(self.components.model),
            "components": {
                report.name: {
                    "status": report.status.value,
                    "detail": report.detail,
                    "required": report.required,
                }
                for report in self.supervisor.health_snapshot()
            },
            "metrics": self.metrics.summary(),
            "audio_queue": self.components.audio_output.state(),
            "voice_loop": self.voice_loop.state(),
            "tts": _tts_diagnostics(self.components.turn_manager),
        }


def _tts_diagnostics(turn_manager: Any) -> dict[str, Any]:
    tts = getattr(turn_manager, "_tts", None)
    providers = getattr(tts, "providers", (tts,))
    result: dict[str, Any] = {
        "providers": [getattr(p, "name", type(p).__name__) for p in providers],
        "last_provider": getattr(getattr(tts, "last_provider", None), "name", None),
    }
    for provider in providers:
        if isinstance(provider, QwenCloneTTS):
            result["voice_clone"] = provider.state()
    return result


def build_runtime(
    config: RuntimeConfig,
    *,
    use_fakes: bool = False,
    fake_stt: Any = None,
    voice_clone: Any = None,
    signals: Optional[CoreSignals] = None,
    tasks: Any = None,
    model: Any = None,
) -> JarvisRuntime:
    """Compose the runtime. ``use_fakes=True`` yields a fully-healthy offline runtime.

    ``signals`` is the process-owned CoreSignals (the daemon's, so the UI session
    survives runtime restarts); one is created when omitted.

    ``fake_stt`` overrides the scripted STT transcript when ``use_fakes=True``,
    so the hardware-acceptance harness can drive a specific utterance through
    the voice loop without audio hardware or provider credentials.
    """
    if use_fakes:
        return _build_fake_runtime(config, stt=fake_stt, signals=signals)
    return _build_real_runtime(config, voice_clone=voice_clone, signals=signals, tasks=tasks, model=model)


def _build_real_runtime(config: RuntimeConfig, voice_clone: Any = None, signals: Optional[CoreSignals] = None,
                        tasks: Any = None, model: Any = None) -> JarvisRuntime:
    """``voice_clone``: a shared, externally managed QwenCloneTTS (daemon) or None. ``model``: the daemon's
    RoutedModel, so a routing mode and warm provider connections outlive a sleep; built here when omitted."""
    memory = _build_memory(config)
    model = model or _build_routed_model(config)
    hermes = HermesChildAdapter(
        list(config.hermes.command) if config.hermes.command else None,
        timeout_seconds=config.hermes.timeout_seconds,
        restart_max=config.hermes.restart_max,
        env=_hermes_env(config),
    )
    desktop = DesktopContext(_data_dir() / "desktop_context.json")
    workspace = build_workspace(config)
    confirmer = VoiceConfirmer(lambda name, args: tools.describe(name, args), timeout_seconds=config.tools.confirmation_timeout_seconds,
                               publish=hub.publish)
    tools = _build_tools(config, confirmer=confirmer)
    _register_desktop_tools(config, tools, desktop, workspace, hermes)
    # Chunks are written in short slices, so a long SAPI sentence needs a
    # timeout above its duration rather than the 5 s per-chunk default.
    signals = signals or CoreSignals()
    audio_output = AudioOutputQueue(
        render=make_sounddevice_render(device=config.audio.output_device, signals=signals),
        render_timeout_seconds=60.0,
        signals=signals,
    )
    tts = _build_tts_chain(config, shared_clone=voice_clone)
    stt = _build_stt_chain(config)
    audio_input = MicCapture(
        sample_rate=config.audio.sample_rate,
        channels=config.audio.channels,
        device=config.audio.input_device,
    )

    router = Router()
    turn_manager = TurnManager(
        router=router,
        tools=tools.execute,
        model=model,
        tts=tts,
        audio=audio_output,
        hermes=hermes,
        memory=memory,
        ack_cache=VoiceCache(_data_dir() / "cache" / "voice", voice_identity(config)),
        agent_tools=functools.partial(tools.execute, origin="agent"),
        pricing=_model_pricing(config),
        signals=signals,
        tasks=tasks,
    )
    turn_manager.planner = DesktopPlanner(
        model=model,
        gateway=tools,
        context=lambda: {**desktop.summary(), "profiles": sorted(workspace.profiles) if workspace else []},
        speak=turn_manager._speak_text,
    )
    confirmer.speak = turn_manager._speak_text

    health_components = _real_health_components(config, memory, model, hermes, audio_input, audio_output)
    if voice_clone is not None:
        # The daemon's VoiceModelManager owns the model: report health only.
        health_components.append(_SharedComponent(voice_clone))
    else:
        own_clone = next((p for p in getattr(tts, "providers", (tts,)) if isinstance(p, QwenCloneTTS)), None)
        if own_clone is not None:
            # Supervised worker: started with the runtime (non-blocking; SAPI speaks
            # until the model is warm) and stopped with it.
            health_components.append(own_clone)
    supervisor = Supervisor(health_components)
    activation = ActivationManager(
        mode=config.activation.mode,
        wake_word=config.activation.wake_word,
        cooldown_seconds=config.activation.cooldown_seconds,
        conversation_timeout_seconds=config.activation.conversation_timeout_seconds,
    )
    vad = EnergyVAD()
    voice_loop = VoiceLoop(
        audio=audio_input,
        vad=vad,
        stt=stt,
        turn_manager=turn_manager,
        activation=activation,
        # ponytail: barge-in is opt-in (audio.barge_in) — without acoustic echo
        # cancellation Jarvis's own voice from the speakers cancels its reply.
        # Upgrade path: AEC (e.g. WebRTC APM), then default it on.
        barge_in_frames=5 if config.audio.barge_in else 0,
        echo_tail_frames=3,
        confirmer=confirmer,
        signals=signals,
    )
    tools.register(SleepTool(voice_loop.request_stop_after_turn))
    tools.register(MusicTool(media_key=lambda: tools.execute("media_play_pause", {}, TurnContext.fresh("music"))))
    tools.register(AssistantControlTool("restart"))  # only the daemon can restart itself
    tools.register(AssistantControlTool("shutdown", voice_loop.request_stop_after_turn))
    components = RuntimeComponents(memory, model, hermes, tools, audio_output, turn_manager, voice_loop, workspace, desktop, signals)
    return JarvisRuntime(config, supervisor, components, activation=activation, voice_loop=voice_loop)


def _build_fake_runtime(config: RuntimeConfig, *, stt: Any = None, signals: Optional[CoreSignals] = None) -> JarvisRuntime:
    injected_stt = stt is not None
    memory = _build_memory(config)
    model = ScriptedModel({"": "Respuesta de demostracion."}, default="Respuesta de demostracion.")
    hermes = ScriptedHermes()
    tools = _build_tools(config, confirmer=_auto_approve, offline=True)
    signals = signals or CoreSignals()
    audio_output = AudioOutputQueue(render=_recording_render([]))
    tts = EchoTTS()
    stt = stt or ScriptedSTT([Transcript("Jarvis, hola", is_final=True)])
    audio_input = ScriptedAudioInput(
        frames=[b"\xff\x7f" * 8] + [b"\x00\x00" * 8] * 6
    )

    router = Router()
    turn_manager = TurnManager(
        router=router,
        tools=tools.execute,
        model=model,
        tts=tts,
        audio=audio_output,
        hermes=hermes,
        memory=memory,
        signals=signals,
    )

    health_components = _fake_health_components(config, memory)
    supervisor = Supervisor(health_components)
    activation = ActivationManager(
        mode="continuous" if injected_stt else config.activation.mode,
        wake_word=config.activation.wake_word,
        cooldown_seconds=config.activation.cooldown_seconds,
        conversation_timeout_seconds=config.activation.conversation_timeout_seconds,
    )
    vad = EnergyVAD()
    voice_loop = VoiceLoop(
        audio=audio_input,
        vad=vad,
        stt=stt,
        turn_manager=turn_manager,
        activation=activation,
        signals=signals,
    )
    components = RuntimeComponents(memory, model, hermes, tools, audio_output, turn_manager, voice_loop, core_signals=signals)
    return JarvisRuntime(config, supervisor, components, activation=activation, voice_loop=voice_loop)


def _build_memory(config: RuntimeConfig) -> MemoryService:
    store = MemoryStore(config.memory.db_path)
    return MemoryService(store, max_recall=config.memory.max_recall)


def _build_tts_chain(config: RuntimeConfig, shared_clone: Any = None):
    """Resolve the configured TTS provider, with a local fallback when cloud is primary."""
    primary = shared_clone if shared_clone is not None and tts_provider(config) == "qwen_clone" else resolve_tts(config)
    candidates = [primary]
    if tts_provider(config) in ("alibaba_qwen", "qwen_clone"):
        candidates.append(Pyttsx3TTS())
    ordered, reason = order_tts_candidates(candidates, config.tts.profile, config.tts.routing_evidence)
    logger.info("TTS routing profile=%s providers=%s reason=%s", config.tts.profile,
                [provider.name for provider in ordered], reason)
    if len(ordered) == 1:
        return ordered[0]
    # Keep the existing breaker and replay/commit behavior; only the input order changes.
    return TTSChain(ordered, breaker=CircuitBreaker(cooldown_seconds=5.0))


def _build_stt_chain(config: RuntimeConfig):
    """Resolve the configured STT provider, with a local fallback when cloud is primary."""
    primary = resolve_stt(config)
    if stt_provider(config) != "alibaba_qwen":
        return primary
    fallback = WhisperSTT(
        model=config.stt.model,
        language=config.stt.language,
        device=config.stt.device,
        sample_rate=config.audio.sample_rate,
        hotwords=config.activation.wake_word,
    )
    return STTChain([primary, fallback])


def _build_model_chain(config: RuntimeConfig) -> ModelProvider:
    from jarvis.observability.cost import ProviderRate, SpendLedger  # noqa: PLC0415

    ledger = SpendLedger(_data_dir() / "spend.json", config.models.max_daily_usd)
    providers: list[ModelProvider] = []
    for spec in config.models.providers:
        if spec.kind == "ollama":
            providers.append(
                OllamaProvider(
                    base_url=spec.base_url or "http://127.0.0.1:11434",
                    model=spec.model,
                    timeout_seconds=spec.timeout_seconds,
                    temperature=spec.temperature,
                    name=spec.name or "ollama",
                    keep_alive=_ollama_keep_alive(spec, is_primary=not providers),
                    extra_body=dict(spec.extra_body),
                )
            )
        else:
            providers.append(
                OpenAICompatProvider(
                    base_url=spec.base_url or "",
                    model=spec.model,
                    api_key=spec.api_key,
                    timeout_seconds=spec.timeout_seconds,
                    temperature=spec.temperature,
                    name=spec.name or "openai_compat",
                    rate=ProviderRate(spec.input_usd_per_million, spec.output_usd_per_million),
                    ledger=ledger,
                    extra_body=dict(spec.extra_body),
                )
            )
    return ProviderChain(providers)


def _build_routed_model(config: RuntimeConfig, *, persist: bool = True) -> RoutedModel:
    """The same providers as _build_model_chain, grouped by routing tier and ordered per turn by the mode.
    ``persist=False`` (benchmarks): the config's mode only, nothing read from or written to the data dir, no events."""
    from jarvis.observability.event_hub import hub  # noqa: PLC0415

    chain = _build_model_chain(config)
    roles = [spec.role or ("local" if spec.kind == "ollama" else "conversation") for spec in config.models.providers]
    return RoutedModel(zip(roles, chain.providers), mode=config.models.mode,
                       store=_data_dir() / "routing_mode.json" if persist else None, publish=hub.publish if persist else None)


def _ollama_options(spec: Any) -> dict[str, Any]:
    options = (spec.extra_body or {}).get("options")
    return dict(options) if isinstance(options, dict) else {}


def _ollama_keep_alive(spec: Any, is_primary: bool) -> str:
    """Primary stays resident (D024). A fallback unloads at once (D043) unless it
    is pinned CPU-only (num_gpu 0): it then uses no VRAM and stays warm in RAM."""
    if is_primary or _ollama_options(spec).get("num_gpu") == 0:
        return KEEP_ALIVE
    return FALLBACK_KEEP_ALIVE


def _hermes_env(config: RuntimeConfig) -> dict[str, str]:
    """Non-secret Ollama env for the Hermes child, so it follows D024's VRAM policy.

    The child gets the resident 30m keep-alive only when Ollama is the model
    chain's primary provider; when it sits behind a cloud provider, the child
    uses the short fallback keep-alive so the resident voice-clone TTS keeps
    its VRAM. Never includes api_key or other secret fields.
    """
    providers = config.models.providers
    spec = next((p for p in providers if p.kind == "ollama"), None)
    if spec is None:
        return {}
    keep_alive = _ollama_keep_alive(spec, is_primary=bool(providers) and providers[0] is spec)
    env = {
        "JARVIS_OLLAMA_BASE_URL": spec.base_url or "http://127.0.0.1:11434",
        "JARVIS_OLLAMA_MODEL": spec.model,
        "JARVIS_OLLAMA_KEEP_ALIVE": keep_alive,
    }
    options = _ollama_options(spec)
    if options:
        env["JARVIS_OLLAMA_OPTIONS"] = json.dumps(options)
    return env


def _model_pricing(config: RuntimeConfig) -> dict[str, ProviderRate]:
    """Provider-name -> rate for every openai_compat spec, matching the names
    given to OpenAICompatProvider in _build_model_chain. Ollama specs are never
    priced. TTS rates come only from operator-configured evidence, keyed by
    the serving adapter name rather than by the preferred routing profile."""
    from jarvis.observability.cost import ProviderRate  # noqa: PLC0415

    pricing = {
        spec.name or "openai_compat": ProviderRate(spec.input_usd_per_million, spec.output_usd_per_million)
        for spec in config.models.providers
        if spec.kind != "ollama"
    }
    for row in config.tts.routing_evidence:
        if row.usd_per_character is not None:
            pricing[row.provider] = ProviderRate(character=row.usd_per_character)
    return pricing


def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "jarvis"


def _model_diagnostics(
    model: ModelProvider, probe: Callable[[str], bool] | None = None
) -> dict[str, Any]:
    """Describe the resolved model chain without exposing credential material.

    The resolved primary and ordered fallbacks are emitted with name, kind,
    model, base URL, and API-key presence only; the key value itself is never
    included. Local fallback readiness is computed with the existing bounded
    Ollama probe so ``jarvis doctor`` reports truthfully without probing any
    cloud endpoint (D014).
    """
    if not isinstance(model, (ProviderChain, RoutedModel)):
        return {
            "provider_order": [],
            "providers": [],
            "primary": None,
            "fallbacks": [],
            "local_fallback_ready": False,
        }
    reachable = probe or _ollama_reachable
    providers: list[dict[str, Any]] = []
    for provider in model.providers:
        if isinstance(provider, OllamaProvider):
            kind = "ollama"
        elif isinstance(provider, OpenAICompatProvider):
            kind = "openai_compat"
        else:
            kind = type(provider).__name__
        providers.append(
            {
                "name": getattr(provider, "name", kind),
                "kind": kind,
                "model": getattr(provider, "model", ""),
                "base_url": getattr(provider, "base_url", None),
                "has_api_key": bool(getattr(provider, "api_key", None)),
            }
        )
        ledger = getattr(provider, "ledger", None)
        if ledger is not None:
            rate = getattr(provider, "rate", None)
            providers[-1]["priced"] = bool(rate and (rate.input_token_per_million or rate.output_token_per_million))
            providers[-1]["spent_today_usd"] = ledger.spent_today()
            providers[-1]["max_daily_usd"] = ledger.max_daily_usd
    ollama_providers = [
        provider
        for provider in model.providers
        if isinstance(provider, OllamaProvider) and provider.base_url
    ]
    local_fallback_ready = bool(ollama_providers) and any(
        reachable(provider.base_url) for provider in ollama_providers
    )
    return {
        "provider_order": [provider["name"] for provider in providers],
        "providers": providers,
        "primary": providers[0] if providers else None,
        "fallbacks": providers[1:],
        "local_fallback_ready": local_fallback_ready,
    }


# Tools the fake runtime runs for real; any other one could act on the owner's PC.
_OFFLINE_TOOLS = frozenset({"calculate", "time", "date", "system_info", "file", "stop", "repeat"})


def _build_tools(config: RuntimeConfig, confirmer: Any, *, offline: bool = False) -> ToolGateway:
    register_apps(config.desktop.get("apps", {}))
    tools = build_windows_tools()
    if offline:
        tools = [tool if tool.name in _OFFLINE_TOOLS else SimulatedTool(tool) for tool in tools]
    else:
        HALT.attach(_data_dir() / "emergency-stop.json")  # `jarvis run` without the sentinel honours a persisted stop too
    gateway = ToolGateway(
        tools,
        allowlist=config.tools.allowlist if config.tools.allowlist else None,
        confirmer=confirmer,
        confirmation_timeout_seconds=config.tools.confirmation_timeout_seconds,
        authorized_scopes=[windows_path_for(p) for p in config.desktop.get("authorized_scopes", [])],
        trusted=config.desktop.get("trusted_operations", []) if config.desktop.get("autonomy", "balanced") != "assisted" else [],
        audit=AuditLog(None if offline else _data_dir() / "audit.jsonl"),
        blocked=config.desktop.get("disabled_tools", []),
        confirm_reversible=config.desktop.get("autonomy") == "assisted",
    )
    if not offline:
        gateway.observers.append(lambda kind, record, _arguments: hub.publish(kind, **record))  # tool.started/completed/failed
    return gateway


def build_background_tools(config: RuntimeConfig) -> ToolGateway:
    """The daemon's gateway for unattended work (automations, remote devices): the same tools and policy but no
    confirmer, so a call that needs the owner's «sí» is refused instead of asked."""
    tools = _build_tools(config, confirmer=None)
    _register_desktop_tools(config, tools, DesktopContext(None), build_workspace(config), None)
    return tools


def build_workspace(config: RuntimeConfig) -> Optional[WorkspaceManager]:
    """Workspace manager for the configured profiles, or None when there are none."""
    profiles = parse_profiles(config.workspace.get("profiles", {}))
    if not profiles:
        return None
    return WorkspaceManager(profiles, state_path=_data_dir() / "workspace-state.json", log_dir=_data_dir() / "logs")


def _register_desktop_tools(
    config: RuntimeConfig, tools: ToolGateway, desktop: DesktopContext, workspace: Optional[WorkspaceManager], hermes: Any
) -> None:
    async def restart_hermes() -> None:
        await hermes.stop()
        await hermes.start()

    default_profile = config.workspace.get("default_profile") or (next(iter(workspace.profiles)) if workspace else "dev")
    for tool in build_desktop_tools(
        scopes=tools.scopes,
        data_dir=_data_dir(),
        memory=desktop,
        cancel_operations=tools.cancel_operations,
        workspace=workspace,
        default_profile=default_profile,
        restarters={"hermes": restart_hermes} if hermes is not None else {},
    ):
        tools.register(tool)
    data = _data_dir()
    procedures = ProcedureStore(data / "procedures.json")
    tools.observers.append(procedures.observe)
    emergency = EmergencyControl(publish=hub.publish, audit=tools._audit)  # the daemon replaces it with one that also stops agents
    for tool in (
        *build_system_tools(files={"scopes": tools.scopes, "backup_dir": data / "backups", "memory": desktop}, data_dir=data),
        *build_power_tools(data),
        *build_ui_tools(),
        *build_vision_tools(),
        *build_browser_tools(shared_session(data / "browser-profile")),
        NotifyTool(publish=hub.publish), ReposStatusTool(tools.scopes), MemoryTool(config.memory.db_path, data / "exports"),
        ProcedureTool(procedures, functools.partial(tools.execute, origin="procedure")),
        EmergencyStopTool(emergency), EmergencyResumeTool(emergency),
    ):
        tools.register(tool)


def _min_free_vram_for_ollama(config: RuntimeConfig) -> Optional[float]:
    """VRAM an Ollama preload needs when the local voice clone shares the GPU."""
    if config.tts.provider != "qwen_clone":
        return None
    return float(config.daemon.get("min_free_vram_mb_for_ollama", 5000))


async def _auto_approve(name: str, arguments: Any, context: TurnContext) -> bool:
    return True


def _recording_render(recorder: list) -> Callable[[str, bytes], Any]:
    async def _render(turn_id: str, chunk: bytes) -> None:
        recorder.append((turn_id, chunk))

    return _render


def _storage_report(config: RuntimeConfig) -> HealthReport:
    path = Path(config.memory.db_path).parent
    ok = path.is_dir() and os.access(path, os.W_OK)
    return HealthReport(
        "storage path",
        HealthStatus.HEALTHY if ok else HealthStatus.FAILED,
        "" if ok else "storage path is unavailable",
        required=True,
    )


def _stt_report(config: RuntimeConfig) -> HealthReport:
    provider = stt_provider(config)
    available = stt_available(config)
    if provider == "sapi":
        healthy_detail = "sapi adapter"
        degraded_detail = "sapi adapter unavailable (comtypes)"
    elif provider == "alibaba_qwen":
        healthy_detail = "alibaba_qwen (cloud, faster-whisper fallback)"
        degraded_detail = "alibaba_qwen api_key or workspace_id not configured"
    else:
        healthy_detail = "whisper (faster-whisper)"
        degraded_detail = "adapter dependency unavailable"
    if available:
        return HealthReport("STT", HealthStatus.HEALTHY, healthy_detail)
    return HealthReport("STT", HealthStatus.DEGRADED, degraded_detail, required=False)


def _tts_report(config: RuntimeConfig) -> HealthReport:
    provider = tts_provider(config)
    available = tts_available(config)
    if provider == "sapi":
        healthy_detail = "pyttsx3 adapter"
        degraded_detail = "pyttsx3 adapter unavailable"
    elif provider == "alibaba_qwen":
        healthy_detail = "alibaba_qwen (cloud, cloned voice, sapi fallback)"
        degraded_detail = "alibaba_qwen api_key, voice, or workspace_id not configured"
    elif provider == "qwen_clone":
        healthy_detail = "qwen_clone (local Faster Qwen3-TTS worker, sapi fallback)"
        degraded_detail = "TTS worker venv missing (run scripts\\setup_tts_worker.bat); sapi fallback"
    else:
        healthy_detail = "coqui (XTTS-v2)"
        degraded_detail = "adapter dependency unavailable"
    if available:
        return HealthReport("TTS", HealthStatus.HEALTHY, healthy_detail)
    return HealthReport("TTS", HealthStatus.DEGRADED, degraded_detail, required=False)


def _warm_up(model: Any, stt: Any, min_free_vram_mb: Optional[float] = None, free_vram: Callable[[], Optional[float]] = gpu_free_mb) -> None:
    """Best-effort preload of local models so the first turn skips cold loads."""
    # A GPU fallback loads on demand; a CPU-only one is preloaded into RAM below.
    chain = list(getattr(model, "providers", ()))
    primary = chain[0] if chain else None
    if isinstance(primary, OllamaProvider):
        free = free_vram() if min_free_vram_mb is not None else None
        if free is not None and free < min_free_vram_mb:
            # The resident voice clone owns the GPU; loading a 7B model beside it
            # would evict one of them. Ollama still loads on demand if needed.
            logger.warning("skipping Ollama preload: %.0f MiB VRAM free < %.0f MiB", free, min_free_vram_mb)
        else:
            primary.warm_up()
    for fallback in chain[1:]:
        if isinstance(fallback, OllamaProvider) and fallback.is_cpu_only():
            if not fallback.warm_up():
                logger.warning("CPU-resident fallback preload failed for %s", fallback.model)
    for provider in getattr(stt, "providers", (stt,)):
        if isinstance(provider, WhisperSTT):
            try:
                provider._load_model()
            except Exception:  # noqa: BLE001 - surfaced again on the first real turn
                pass


def _ollama_reachable(base_url: str, timeout_seconds: float = 1.5) -> bool:
    """Best-effort synchronous probe of an Ollama ``/api/version`` endpoint.

    Returns True only for a sub-400 HTTP status. Connection, DNS, timeout, and
    malformed-URL errors all resolve to False so a configured-but-down Ollama
    reads degraded rather than healthy.
    """
    import urllib.error
    import urllib.request

    url = f"{base_url.rstrip('/')}/api/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout_seconds) as response:
            return response.status < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _real_health_components(
    config: RuntimeConfig,
    memory: MemoryService,
    model: ModelProvider,
    hermes: HermesChildAdapter,
    audio_input: MicCapture,
    audio_output: AudioOutputQueue,
) -> list[ManagedComponent]:
    def _model_report() -> HealthReport:
        chain = model if isinstance(model, (ProviderChain, RoutedModel)) else None
        count = len(chain.providers) if chain else 0
        if not count:
            return HealthReport("fast model", HealthStatus.DEGRADED, "no model providers configured", required=False)
        ollama_providers = [
            provider
            for provider in (chain.providers if chain else ())
            if isinstance(provider, OllamaProvider) and provider.base_url
        ]
        if ollama_providers and not any(
            _ollama_reachable(provider.base_url) for provider in ollama_providers
        ):
            if len(ollama_providers) == count:
                return HealthReport("fast model", HealthStatus.DEGRADED, "Ollama unreachable", required=False)
            # A cloud provider still answers: a missing local fallback is not "no language model".
            return HealthReport("fast model", HealthStatus.HEALTHY, f"{count} provider(s); local fallback unreachable")
        return HealthReport("fast model", HealthStatus.HEALTHY, f"{count} provider(s)")

    return [
        _StaticComponent("configuration", HealthReport("configuration", HealthStatus.HEALTHY, "configuration loaded"), required=True),
        _StaticComponent("storage path", _storage_report(config), required=True),
        _StaticComponent(
            "memory",
            HealthReport("memory", HealthStatus.HEALTHY, "SQLite store available"),
            required=False,
            stop=memory.close,
        ),
        _StaticComponent("audio input", _availability_report("audio input", _audio_available()), required=False),
        _StaticComponent(
            "audio output",
            _availability_report(
                "audio output",
                _audio_output_available(),
                detail="no PortAudio output device available",
            ),
            required=False,
        ),
        _StaticComponent("STT", _stt_report(config), required=False),
        _StaticComponent("TTS", _tts_report(config), required=False),
        _StaticComponent("fast model", _model_report(), required=False),
        _StaticComponent(
            "Hermes",
            _availability_report("Hermes", bool(config.hermes.command), detail="agent workflows unavailable"),
            required=False,
        ),
        _StaticComponent("network", HealthReport("network", HealthStatus.DEGRADED, "not probed", required=False), required=False),
    ]


def _fake_health_components(config: RuntimeConfig, memory: MemoryService) -> list[ManagedComponent]:
    return [
        _StaticComponent("configuration", HealthReport("configuration", HealthStatus.HEALTHY, "configuration loaded"), required=True),
        _StaticComponent("storage path", _storage_report(config), required=True),
        _StaticComponent("memory", HealthReport("memory", HealthStatus.HEALTHY, "SQLite store available"), required=False, stop=memory.close),
        _StaticComponent("audio input", HealthReport("audio input", HealthStatus.HEALTHY, "fake capture"), required=False),
        _StaticComponent("audio output", HealthReport("audio output", HealthStatus.HEALTHY, "fake playback"), required=False),
        _StaticComponent("STT", HealthReport("STT", HealthStatus.HEALTHY, "fake STT"), required=False),
        _StaticComponent("TTS", HealthReport("TTS", HealthStatus.HEALTHY, "fake TTS"), required=False),
        _StaticComponent("fast model", HealthReport("fast model", HealthStatus.HEALTHY, "fake model"), required=False),
        _StaticComponent("Hermes", HealthReport("Hermes", HealthStatus.HEALTHY, "fake agent"), required=False),
        _StaticComponent("network", HealthReport("network", HealthStatus.HEALTHY, "fake network"), required=False),
    ]


def _availability_report(name: str, available: bool, detail: str = "adapter dependency unavailable") -> HealthReport:
    if available:
        return HealthReport(name, HealthStatus.HEALTHY)
    return HealthReport(name, HealthStatus.DEGRADED, detail, required=False)


def _sounddevice():
    """Return the sounddevice module, or None when the package/PortAudio is missing.

    A sounddevice install without the PortAudio shared library raises OSError at
    import, so that must read as "unavailable" too rather than crash doctor.
    """
    try:
        import sounddevice as sd  # noqa: PLC0415

        return sd
    except (ImportError, OSError):
        return None


def _audio_available() -> bool:
    return _sounddevice() is not None


def _audio_output_available() -> bool:
    """Probe a real output device so doctor cannot report a static HEALTHY."""
    sd = _sounddevice()
    if sd is None:
        return False
    try:
        sd.query_devices(kind="output")
    except Exception:  # noqa: BLE001 - a probe that raises cannot confirm output either
        return False
    return True


class _SharedComponent:
    """Health of a component owned elsewhere; its lifecycle is not ours."""

    required = False

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.name = getattr(inner, "name", type(inner).__name__)

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def health(self) -> HealthReport:
        return await self._inner.health()


class _StaticComponent:
    """Adapt a static health report (plus optional stop hook) to ManagedComponent."""

    def __init__(
        self,
        name: str,
        report: HealthReport,
        *,
        required: bool,
        start: Optional[Callable[[], Any]] = None,
        stop: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.name = name
        self.required = required
        self._report = report
        self._start = start
        self._stop = stop

    async def start(self) -> None:
        if self._start is not None:
            result = self._start()
            import asyncio

            if asyncio.iscoroutine(result):
                await result

    async def stop(self) -> None:
        if self._stop is not None:
            result = self._stop()
            import asyncio

            if asyncio.iscoroutine(result):
                await result

    async def health(self) -> HealthReport:
        return self._report
