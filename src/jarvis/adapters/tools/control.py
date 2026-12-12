"""Control tools (JARVIS-C06/C07/C09/C11): the emergency stop, automations, notices, learned procedures, repositories.

They hold no logic of their own: each one is the typed, audited door from the gateway to an application
service (:class:`AutomationEngine`, :class:`ProcedureStore`, the task scheduler).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional

from jarvis.application.automations import AutomationEngine, AutomationError, describe_trigger
from jarvis.application.procedures import ProcedureError, ProcedureStore
from jarvis.core.contracts import TurnContext
from jarvis.core.errors import ToolDeclined, ToolPermissionDenied

from .desktop import DesktopTool, list_repositories
from .gateway import HALT, AuditLog, Halt, Risk, Tool, ToolResult
from .uia import release_modifiers

_STR = {"type": "string", "max_length": 400}


# -- emergency stop ------------------------------------------------------------------

class EmergencyControl:
    """One stop for everything Jarvis can be doing: tools, automations, agent tasks, held keys, speech.

    Reachable by voice, the Command Center, the tray, a global hotkey, the CLI and a paired remote device; all of
    them land here. It reports what it could *not* stop instead of claiming a clean halt.
    """

    def __init__(self, *, halt: Halt = HALT, tasks: Any = None, automations: Optional[AutomationEngine] = None,
                 publish: Optional[Callable[..., None]] = None, audit: Optional[AuditLog] = None,
                 interrupt: Optional[Callable[[], None]] = None) -> None:
        self.halt, self.tasks, self.automations = halt, tasks, automations
        self._publish, self._audit, self.interrupt = publish, audit or AuditLog(None), interrupt
        self._automations_were_paused = False
        self.last: dict[str, Any] = {}

    def restore(self) -> bool:
        """After a restart with the stop still on disk: hold every subsystem again, resume nothing. True when held."""
        if not self.halt.engaged:
            return False
        self._automations_were_paused = bool(self.halt.meta.get("automations_were_paused"))
        if self.automations is not None:
            self.automations.pause_all(True)
        if self.tasks is not None:
            self.tasks.hold = True  # recover() may queue interrupted tasks, but nothing starts while held
        self.last = {"reason": self.halt.reason, "source": "restart", "cancelled": {"operations": 0, "automations": 0, "tasks": 0},
                     "uninterruptible": []}
        self._audit.write(tool="emergency_stop", origin="restart", decision="auto", outcome="ok", reason=self.halt.reason)
        return True

    async def stop(self, source: str, reason: str = "") -> dict[str, Any]:
        already = self.halt.engaged
        if not already and self.automations is not None:
            self._automations_were_paused = self.automations.paused
        cancelled = {"operations": self.halt.engage(reason or f"parada de emergencia ({source})",
                                                    automations_were_paused=self._automations_were_paused),
                     "automations": 0, "tasks": 0}
        release_modifiers()
        if self.automations is not None:
            cancelled["automations"] = self.automations.cancel_all()
            self.automations.pause_all(True)
        if self.tasks is not None:
            cancelled["tasks"] = self.tasks.halt()
        if self.interrupt is not None:
            self.interrupt()
        await asyncio.sleep(0.1)  # cancellations land on the next loop turns; then count what is still alive
        alive = sum(gateway.running_operations for gateway in list(self.halt._gateways))
        uninterruptible = [f"{alive} operación(es) que aún no han terminado"] if alive else []
        self.last = {"reason": self.halt.reason, "source": source, "cancelled": cancelled, "uninterruptible": uninterruptible}
        self._audit.write(tool="emergency_stop", origin=source, decision="auto", outcome="ok", **self.last)
        if self._publish is not None:
            self._publish("emergency.stop", **self.last)
        return self.last

    def resume(self, source: str) -> bool:
        if not self.halt.engaged:
            return False
        self.halt.release()
        if self.automations is not None and not self._automations_were_paused:
            self.automations.pause_all(False)
        if self.tasks is not None:
            self.tasks.release()
        self._audit.write(tool="emergency_resume", origin=source, decision="auto", outcome="ok")
        if self._publish is not None:
            self._publish("emergency.released", source=source)
        return True

    def state(self) -> dict[str, Any]:
        return {"engaged": self.halt.engaged, "reason": self.halt.reason, "since": round(self.halt.since, 3)}


class EmergencyStopTool(DesktopTool):
    """«Para todo»: READ_ONLY on purpose, so it is never one of the operations it cancels."""

    category = "safety"

    def __init__(self, control: EmergencyControl) -> None:
        super().__init__("emergency_stop", "Emergency stop: cancel every running tool, automation and agent task and block new actions.",
                         Risk.READ_ONLY, timeout=10.0)
        self.control = control

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        report = await self.control.stop("voice")
        stopped = sum(report["cancelled"].values())
        say = f"Parada de emergencia activada. He detenido {stopped} cosa(s) y no haré nada más hasta que diga «reanuda el control»."
        if report["uninterruptible"]:
            say += " Atención: sigue en marcha " + "; ".join(report["uninterruptible"]) + "."
        return ToolResult(say, report, ok=not report["uninterruptible"])


class EmergencyResumeTool(DesktopTool):
    """Only the owner lifts the stop: MEDIUM without paths runs for the owner and is refused to agents."""

    category = "safety"

    def __init__(self, control: EmergencyControl) -> None:
        super().__init__("emergency_resume", "Lift the emergency stop so tools, automations and agents can run again.", Risk.MEDIUM)
        self.control = control

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return "levantar la parada de emergencia"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not self.control.resume("voice"):
            return ToolResult("No había ninguna parada de emergencia activa.")
        return ToolResult("Control reanudado, señor.")


# -- notices -------------------------------------------------------------------------

# PowerShell's own AppUserModelID: a toast without installing anything. The text travels in an environment variable.
_TOAST = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
    "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
    "$n=$t.GetElementsByTagName('text');$n.Item(0).AppendChild($t.CreateTextNode('Jarvis'))>$null;"
    "$n.Item(1).AppendChild($t.CreateTextNode($env:TOAST_TEXT))>$null;"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show([Windows.UI.Notifications.ToastNotification]::new($t))"
)


def toast(message: str) -> bool:
    """Show a Windows notification; False when it could not be shown."""
    if sys.platform != "win32":
        return False
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST], capture_output=True, timeout=15,
                              env={**os.environ, "TOAST_TEXT": message[:300]}, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


class NotifyTool(DesktopTool):
    """Tell the owner something: spoken when a session is awake, and always as a Windows notification."""

    category = "automation"

    def __init__(self, speak: Optional[Callable[[str], bool]] = None, publish: Optional[Callable[..., None]] = None) -> None:
        super().__init__("notify", "Notify the owner with a short message (spoken if awake, plus a Windows notification).", Risk.REVERSIBLE,
                         {"message": {"required": True, "type": "string", "max_length": 300}})
        self._speak, self._publish = speak, publish

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        message = arguments["message"]
        spoken = bool(self._speak and self._speak(message))
        shown = await asyncio.to_thread(toast, message)
        if self._publish is not None:
            self._publish("notice.posted", message=message)
        return ToolResult(message, {"spoken": spoken, "toast": shown}, ok=spoken or shown or self._publish is not None)


# -- automations ---------------------------------------------------------------------

class _AutomationTool(DesktopTool):
    category = "automation"

    def __init__(self, engine: AutomationEngine, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.engine = engine

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        try:
            return self._run(arguments)
        except AutomationError as error:
            return ToolResult(str(error), ok=False)

    def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        raise NotImplementedError


_CONDITION_HELP = ("condition (optional, all must hold when it fires): {between: ['HH:MM','HH:MM'], process_running: name, "
                   "process_not_running: name, metric: cpu|gpu|..., above|below: number}.")
_AUTOMATION_OPTIONS = ("description", "notify", "timeout_seconds", "retries", "condition")
_AUTOMATION_FIELDS = {"steps": {"type": "array"}, "description": _STR, "notify": {"type": "string", "enum": ["always", "on_failure", "never"]},
                      "timeout_seconds": {"type": "number", "min": 5, "max": 3600}, "retries": {"type": "integer", "min": 0, "max": 5},
                      "condition": {"type": "object"}}


class AutomationCreateTool(_AutomationTool):
    def __init__(self, engine: AutomationEngine) -> None:
        super().__init__(engine, "automation_create",
                         "Schedule tool calls to run unattended. trigger: {type: once, at: epoch} | {type: interval, seconds} | "
                         "{type: daily, time: 'HH:MM', days?: [0-6, Monday=0]} | {type: event, event: activation|process_started|"
                         "process_stopped|file_changed|metric|task_completed (agent?, status?)|automation_completed (automation: name, "
                         "status?: completed|failed), ...}. steps: [{tool, arguments}]. " + _CONDITION_HELP,
                         Risk.REVERSIBLE, {"name": {"required": True, "type": "string", "max_length": 80},
                                           "trigger": {"required": True, "type": "object"}, **_AUTOMATION_FIELDS})

    def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        automation = self.engine.create(arguments["name"], arguments["trigger"], list(arguments.get("steps") or []),
                                        **{key: arguments[key] for key in _AUTOMATION_OPTIONS if arguments.get(key) is not None})
        return ToolResult(f"Programado, señor: {describe_trigger(automation.trigger)}.", automation.public())


class AutomationUpdateTool(_AutomationTool):
    def __init__(self, engine: AutomationEngine) -> None:
        super().__init__(engine, "automation_update", "Edit an existing automation by name: only the fields given change "
                         "(new_name, trigger, steps, condition, notify, timeout_seconds, retries, description). " + _CONDITION_HELP,
                         Risk.REVERSIBLE, {"name": {"required": True, "type": "string", "max_length": 80},
                                           "new_name": {"type": "string", "max_length": 80}, "trigger": {"type": "object"}, **_AUTOMATION_FIELDS})

    def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        changes = {key: arguments[key] for key in ("trigger", "steps", *_AUTOMATION_OPTIONS) if arguments.get(key) is not None}
        automation = self.engine.update(arguments["name"], name=arguments.get("new_name"), **changes)
        return ToolResult(f"{automation.name} actualizada: {describe_trigger(automation.trigger)}.", automation.public())


class AutomationPreviewTool(_AutomationTool):
    """Dry run: says when it would run and whether each step would be allowed unattended; executes nothing."""

    def __init__(self, engine: AutomationEngine) -> None:
        super().__init__(engine, "automation_preview", "Preview an automation without running or saving it: pass the name of an existing "
                         "one, or a trigger and steps. Returns the next run times and whether each step would be allowed.", Risk.READ_ONLY,
                         {"name": {"type": "string", "max_length": 80}, "trigger": {"type": "object"}, "steps": {"type": "array"},
                          "condition": {"type": "object"}})

    def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        if arguments.get("trigger"):
            plan = self.engine.preview(arguments["trigger"], list(arguments.get("steps") or []), arguments.get("condition"))
        elif arguments.get("name"):
            automation = self.engine.find(arguments["name"])
            plan = self.engine.preview(automation.trigger, automation.steps, automation.condition)
        else:
            return ToolResult("¿Qué automatización quiere previsualizar?", ok=False)
        blocked = [row for row in plan["steps"] if row["problem"]]
        say = f"Se ejecutaría {plan['trigger_text']}, con {len(plan['steps'])} paso(s)."
        if blocked:
            say += f" No podría ejecutarse sola: {blocked[0]['problem']}"
        elif not plan["condition_met_now"]:
            say += f" Ahora mismo no se cumple su condición: {plan['condition_detail']}."
        return ToolResult(say, plan, ok=plan["runnable"])


class AutomationListTool(_AutomationTool):
    def __init__(self, engine: AutomationEngine) -> None:
        super().__init__(engine, "automation_list", "List the scheduled automations with their trigger, state and last result.", Risk.READ_ONLY)

    def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        items = self.engine.list()
        if not items:
            return ToolResult("No tiene ninguna automatización programada.", {"automations": []})
        spoken = "; ".join(f"{a.name}, {describe_trigger(a.trigger)}{'' if a.enabled else ' (en pausa)'}" for a in items[:5])
        paused = " Están todas en pausa." if self.engine.paused else ""
        return ToolResult(f"Tiene {len(items)} automatización(es): {spoken}.{paused}", self.engine.snapshot())


class AutomationControlTool(_AutomationTool):
    def __init__(self, engine: AutomationEngine) -> None:
        super().__init__(engine, "automation_control", "Pause, resume, run now or delete one automation by name; or pause/resume all of them.",
                         Risk.REVERSIBLE,
                         {"action": {"required": True, "type": "string", "enum": ["pause", "resume", "run", "delete", "pause_all", "resume_all"]},
                          "name": {"type": "string", "max_length": 80}})

    def _run(self, arguments: Mapping[str, Any]) -> ToolResult:
        action, name = arguments["action"], arguments.get("name") or ""
        if action in ("pause_all", "resume_all"):
            self.engine.pause_all(action == "pause_all")
            return ToolResult("Automatizaciones en pausa." if action == "pause_all" else "Automatizaciones reanudadas.")
        if not name:
            return ToolResult("¿Qué automatización, señor?", ok=False)
        if action == "run":
            return ToolResult(f"Ejecutando {self.engine.run_now(name).name}.")
        if action == "delete":
            return ToolResult(f"He eliminado {self.engine.delete(name).name}.")
        automation = self.engine.set_enabled(name, action == "resume")
        return ToolResult(f"{automation.name}: {'reanudada' if automation.enabled else 'en pausa'}.")


def build_automation_tools(engine: AutomationEngine) -> list[Tool]:
    return [AutomationCreateTool(engine), AutomationListTool(engine), AutomationControlTool(engine), AutomationUpdateTool(engine),
            AutomationPreviewTool(engine)]


# -- learned procedures --------------------------------------------------------------

Execute = Callable[[str, Mapping[str, Any], TurnContext], Awaitable[Any]]


class ProcedureTool(DesktopTool):
    """Learn a workflow by demonstration and replay it; every replayed step is authorized again by the gateway."""

    category = "memory"

    def __init__(self, store: ProcedureStore, execute: Execute) -> None:
        super().__init__("procedure", "Learn a named procedure from the next orders (learn ... finish), run it, list or delete procedures.",
                         Risk.REVERSIBLE,
                         {"action": {"required": True, "type": "string", "enum": ["learn", "finish", "cancel", "run", "list", "delete"]},
                          "name": {"type": "string", "max_length": 60}}, timeout=600.0)
        self.store, self._execute = store, execute

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        action, name = arguments["action"], arguments.get("name") or ""
        try:
            if action == "learn":
                self.store.start(name)
                return ToolResult(f"Aprendiendo {name}. Deme las órdenes y diga «fin del procedimiento» al terminar.")
            if action == "finish":
                procedure = self.store.finish()
                return ToolResult(f"Aprendido: {procedure['name']}, {len(procedure['steps'])} paso(s).", procedure)
            if action == "cancel":
                return ToolResult("Aprendizaje descartado." if self.store.cancel() else "No estaba aprendiendo nada.")
            if action == "list":
                procedures = self.store.list()
                names = ", ".join(p["name"] for p in procedures) or "ninguno"
                return ToolResult(f"Procedimientos aprendidos: {names}.", {"procedures": procedures})
            if action == "delete":
                return ToolResult(f"He olvidado {self.store.delete(name)['name']}.")
            procedure = self.store.get(name)
            if not procedure.get("enabled", True):
                return ToolResult(f"{procedure['name']} está desactivado.", ok=False)
            for index, step in enumerate(procedure["steps"], 1):
                if context.cancellation.cancelled:
                    return ToolResult(f"{procedure['name']} cancelado en el paso {index}.", ok=False)
                try:
                    result = await self._execute(step["tool"], step["arguments"], context)
                except (ToolDeclined, ToolPermissionDenied) as error:
                    return ToolResult(f"{procedure['name']} se ha detenido en el paso {index}: {error}", ok=False)
                if getattr(result, "ok", True) is False:
                    return ToolResult(f"{procedure['name']} ha fallado en el paso {index}: {result}", ok=False)
            self.store.update(procedure["name"], runs=int(procedure.get("runs", 0)) + 1)
            return ToolResult(f"{procedure['name']} completado, {len(procedure['steps'])} paso(s).", {"steps": len(procedure["steps"])})
        except ProcedureError as error:
            return ToolResult(str(error), ok=False)


# -- remote access -------------------------------------------------------------------

class RemoteAccessTool(DesktopTool):
    """The kill switch and the device list by voice. Pairing stays in the terminal: a key is never spoken."""

    category = "remote"

    def __init__(self, remote: Any) -> None:
        super().__init__("remote_access", "Remote access: status, enable, disable (kill switch) or revoke a paired device by name.", Risk.MEDIUM,
                         {"action": {"required": True, "type": "string", "enum": ["status", "enable", "disable", "revoke"]},
                          "name": {"type": "string", "max_length": 60}})
        self.remote = remote

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        # Looking and closing are safe; only opening the door is a significant action.
        return {"status": Risk.READ_ONLY, "enable": Risk.MEDIUM}.get(arguments.get("action", ""), Risk.REVERSIBLE)

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return "activar el acceso remoto"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        action = arguments["action"]
        if action == "revoke":
            try:
                return ToolResult(f"He revocado {self.remote.revoke(arguments.get('name') or '')}.")
            except LookupError as error:
                return ToolResult(str(error), ok=False)
        if action in ("enable", "disable"):
            self.remote.set_enabled(action == "enable")
            return ToolResult("Acceso remoto activado." if action == "enable" else "Acceso remoto desactivado; ningún dispositivo puede entrar.")
        state = self.remote.snapshot()
        live = [d["name"] for d in state["devices"] if not d["revoked"]]
        return ToolResult(f"El acceso remoto está {'activado' if state['enabled'] else 'desactivado'}, con {len(live)} dispositivo(s) emparejado(s).", state)


# -- what Jarvis is doing ------------------------------------------------------------

class StatusTool(DesktopTool):
    """«¿Qué estás haciendo?», «¿qué ha pasado?»: the supervisor's own account, never a guess."""

    category = "safety"

    def __init__(self, describe: Callable[[], str]) -> None:
        super().__init__("jarvis_status", "What Jarvis is doing right now and how the last action or agent task ended.", Risk.READ_ONLY)
        self._describe = describe

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        return ToolResult(self._describe())


# -- memory ---------------------------------------------------------------------------

MEMORY_CATEGORIES = ("user_fact", "project", "procedure", "environment", "visual_observation", "general")


class MemoryTool(DesktopTool):
    """What Jarvis remembers, in the owner's hands: look, add a note, correct, delete, export.

    A record carries where it came from (source), how sure it is (confidence) and when it was written and last
    used. Secrets are refused by the store itself. A «visual_observation» is a sentence about what was seen, never
    pixels, and it expires with the conversation records. Deleting a record removes it from the search index too.
    Opened per call, so it works with or without a voice session.
    """

    category = "memory"

    def __init__(self, db_path: Path | str, export_dir: Path) -> None:
        super().__init__("memory", "Jarvis's memory: list or search records, add a note, correct one, delete one (by id), "
                         "or export everything to a JSON file.", Risk.MEDIUM,
                         {"action": {"required": True, "type": "string", "enum": ["list", "add", "edit", "delete", "export"]},
                          "query": {"type": "string", "max_length": 200}, "id": {"type": "integer", "min": 1, "max": 10**12},
                          "content": {"type": "string", "max_length": 2000}, "category": {"type": "string", "enum": list(MEMORY_CATEGORIES)},
                          "tier": {"type": "string", "enum": ["conversation", "long_term", "preference", "operational"]}})
        self.db_path, self.export_dir = db_path, export_dir

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        # Looking is free; a note or an export can be undone; changing or destroying a memory is the owner's call.
        return {"list": Risk.READ_ONLY, "add": Risk.REVERSIBLE, "export": Risk.REVERSIBLE}.get(arguments.get("action", ""), Risk.MEDIUM)

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"{'borrar' if arguments.get('action') == 'delete' else 'corregir'} el recuerdo {arguments.get('id')}"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        return await asyncio.to_thread(self._run, dict(arguments))

    def _run(self, arguments: dict[str, Any]) -> ToolResult:
        import json  # noqa: PLC0415
        import time  # noqa: PLC0415
        from dataclasses import asdict  # noqa: PLC0415

        from jarvis.adapters.memory.store import MemoryStore  # noqa: PLC0415
        from jarvis.core.errors import MemoryError as Refused  # noqa: PLC0415

        action, record_id = arguments["action"], arguments.get("id")
        store = MemoryStore(self.db_path)
        try:
            if action == "list":
                rows = store.recall(arguments["query"], limit=30) if arguments.get("query") else store.list(arguments.get("tier"), limit=50)
                if arguments.get("category"):
                    rows = [row for row in rows if row.category == arguments["category"]]
                spoken = "; ".join(row.content[:80] for row in rows[:3])
                return ToolResult(f"{len(rows)} recuerdo(s)." + (f" {spoken}." if spoken else ""),
                                  {"records": [asdict(row) for row in rows], "counts": store.counts()})
            if action == "export":
                self.export_dir.mkdir(parents=True, exist_ok=True)
                target = self.export_dir / f"memoria-{time.strftime('%Y%m%d-%H%M%S')}.json"
                rows = [asdict(row) for row in store.list(limit=100_000)]
                target.write_text(json.dumps({"exported_at": time.time(), "records": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
                return ToolResult(f"He exportado {len(rows)} recuerdo(s) a {target}.", {"path": str(target), "records": len(rows)})
            if action == "add":
                if not (arguments.get("content") or "").strip():
                    return ToolResult("¿Qué quiere que recuerde?", ok=False)
                visual = arguments.get("category") == "visual_observation"
                new_id = store.add(arguments["content"].strip(), tier="conversation" if visual else "long_term",
                                   category=arguments.get("category") or "general", source="vision" if visual else "user",
                                   confidence=0.6 if visual else 1.0)  # what was read off a screen is less sure than what the owner said
                return ToolResult("Anotado.", {"id": new_id})
            if record_id is None or store.get(record_id) is None:
                return ToolResult("No encuentro ese recuerdo.", ok=False)
            if action == "delete":
                store.delete(record_id)
                return ToolResult("Recuerdo borrado, también del índice de búsqueda.", {"id": record_id})
            if not (arguments.get("content") or "").strip():
                return ToolResult("¿Cuál es el texto corregido?", ok=False)
            store.correct(record_id, arguments["content"].strip())
            return ToolResult("Recuerdo corregido.", {"id": record_id})
        except Refused:
            return ToolResult("Eso parece una credencial; no la guardo en la memoria.", ok=False)
        finally:
            store.close()


# -- agent tasks ---------------------------------------------------------------------

class AgentTaskTool(DesktopTool):
    """Agent tasks through the gateway, so an automation or a paired device can ask for work and follow it.

    Always the read-only scope and never an approval: a cloud agent's task still waits for the owner's «sí» at
    the machine, whoever asked for it.
    """

    category = "agents"

    def __init__(self, tasks: Any) -> None:
        super().__init__("agent_task", "Agent tasks: submit a read-only request to an agent (codex, claude, hermes, hermes_agent, openclaw), "
                         "list recent tasks, read one task's status and result, or cancel it.", Risk.REVERSIBLE,
                         {"action": {"required": True, "type": "string", "enum": ["submit", "status", "list", "cancel"]},
                          "request": {"type": "string", "max_length": 4000}, "agent": {"type": "string", "max_length": 40},
                          "task_id": {"type": "string", "max_length": 20}})
        self.tasks = tasks

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.READ_ONLY if arguments.get("action") in ("status", "list") else Risk.REVERSIBLE

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        from jarvis.application.tasks import WAITING_APPROVAL, TaskError  # noqa: PLC0415

        action, task_id = arguments["action"], arguments.get("task_id") or ""
        try:
            if action == "submit":
                if not arguments.get("request") or not arguments.get("agent"):
                    return ToolResult("Necesito la petición y el agente.", ok=False)
                task = self.tasks.submit(arguments["request"], arguments["agent"], None)
                waiting = task.state == WAITING_APPROVAL
                return ToolResult(f"Tarea {task.task_id} creada para {task.agent}. "
                                  + ("Espera la aprobación del operador en el equipo." if waiting else "En cola."), task.public())
            if action == "list":
                rows = [task.public() for task in self.tasks.store.recent(10)]
                return ToolResult(f"{len(rows)} tarea(s) recientes." if rows else "No hay tareas.", {"tasks": rows})
            task = self.tasks.cancel(task_id) if action == "cancel" else self.tasks.store.get(task_id)
            if task is None:
                return ToolResult("Esa tarea no existe.", ok=False)
            detail = task.error or task.result or task.progress
            return ToolResult(f"Tarea {task.task_id}: {'cancelación pedida' if action == 'cancel' else task.state}."
                              + (f" {detail[:300]}" if detail else ""), task.public())
        except TaskError as error:
            return ToolResult(str(error), ok=False)


# -- repositories --------------------------------------------------------------------

class ReposStatusTool(DesktopTool):
    """«¿Qué repositorios tienen cambios?»: one `git status` per repository in the authorized scopes."""

    category = "development"

    def __init__(self, scopes: tuple[Path, ...]) -> None:
        super().__init__("repos_status", "Which repositories have uncommitted or unpushed changes.", Risk.READ_ONLY, timeout=60.0)
        self.scopes = scopes

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        from jarvis.observability.records import git_status  # noqa: PLC0415

        def scan() -> list[dict[str, Any]]:
            # An authorized folder can itself be the repository; list_repositories only looks inside it.
            found = dict.fromkeys([p for p in self.scopes if (p / ".git").exists()] + [Path(p) for p in list_repositories(list(self.scopes))])
            return [{"name": path.name, "path": str(path), **git_status(str(path))} for path in list(found)[:40]]

        rows = await asyncio.to_thread(scan)
        dirty = [r for r in rows if r.get("changed") or r.get("untracked") or r.get("conflicts") or r.get("ahead")]
        if not rows:
            return ToolResult("No encuentro repositorios en sus carpetas autorizadas.", {"repositories": []}, ok=False)
        if not dirty:
            return ToolResult(f"Los {len(rows)} repositorios están limpios.", {"repositories": rows})
        spoken = "; ".join(f"{r['name']}: {(r.get('changed') or 0) + (r.get('untracked') or 0)} archivo(s)"
                           + (f", {r['ahead']} commit(s) sin subir" if r.get("ahead") else "") for r in dirty[:6])
        return ToolResult(f"{len(dirty)} de {len(rows)} repositorios tienen cambios. {spoken}.", {"repositories": rows})
