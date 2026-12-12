"""Tool Gateway: the single controlled path from intents to system actions.

Every tool declares its name, description, input schema, risk class, and
reversibility. The gateway validates arguments, applies an allowlist, enforces
permission policy, and gates destructive/externally-visible actions behind
trace-bound, expiring confirmation.

Risk policy:

* LOW (``READ_ONLY``/``REVERSIBLE``): runs automatically.
* ``MEDIUM``: runs automatically when every path it touches is inside an
  owner-authorized scope (or the owner listed the tool as trusted); otherwise
  it needs confirmation. Agent-originated calls (Hermes, documents, web
  content) never benefit from the trusted list.
* ``HIGH_RISK``: explicit confirmation immediately before *every* execution;
  approvals are never cached and cannot be pre-authorized by configuration.

Mutating tools run on their own execution token, shielded from the turn:
barge-in cancels narration, not a half-written file. ``cancel_operations``
cancels execution explicitly. Every decision is written to the audit log with
secrets and content redacted.
"""

from __future__ import annotations

import asyncio
import enum
import fnmatch
import json
import logging
import os
import re
import threading
import time
import uuid
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Mapping, Optional

from jarvis.core.contracts import TurnContext
from jarvis.core.turn import CancellationToken
from jarvis.core.errors import (
    ToolDeclined,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPermissionDenied,
)


logger = logging.getLogger("jarvis.tools")


class Risk(str, enum.Enum):
    """Risk class of a tool call; it decides whether the call runs, runs in scope, or needs spoken confirmation."""
    READ_ONLY = "read_only"
    REVERSIBLE = "reversible"
    MEDIUM = "medium"
    CONFIRM_REQUIRED = "confirm_required"
    HIGH_RISK = "high_risk"


_LOW = (Risk.READ_ONLY, Risk.REVERSIBLE)
# Authorization level 1-4 shown in the registry: observation, reversible, significant, critical.
RISK_LEVEL = {Risk.READ_ONLY: 1, Risk.REVERSIBLE: 2, Risk.MEDIUM: 3, Risk.CONFIRM_REQUIRED: 3, Risk.HIGH_RISK: 4}
# Still dispatched during an emergency stop: they only stop things.
_STOP_TOOLS = frozenset({"cancel_operations", "stop", "emergency_stop", "emergency_resume", "sleep"})


class Halt:
    """Emergency stop shared by every gateway in the process: no new dispatch until released.

    With a file attached the stop outlives the process: it is written before anything is cancelled and read back
    before anything that can execute is built, so a restart, a crash or a reboot never lifts it.
    """

    def __init__(self) -> None:
        self.reason = ""
        self.since = 0.0
        self.meta: dict[str, Any] = {}  # what resume needs to restore (e.g. automations were already paused)
        self.path: Optional[Path] = None
        self._lock = threading.Lock()
        self._gateways: "weakref.WeakSet[ToolGateway]" = weakref.WeakSet()

    @property
    def engaged(self) -> bool:
        return bool(self.reason)

    def attach(self, path: Path) -> bool:
        """Bind the stop to *path* and load what a previous process left there; returns whether it is engaged."""
        with self._lock:
            if self.path == path:
                return self.engaged
            self.path, self.reason, self.since, self.meta = path, "", 0.0, {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                self.reason, self.since = str(data["reason"]) or "emergency stop", float(data["since"])
                self.meta = dict(data.get("meta") or {})
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # Fail closed: an unreadable record means a stop may have been active when it was damaged.
                logger.error("emergency stop state at %s is unreadable; staying stopped", path)
                self.reason, self.since = "estado de la parada ilegible tras un reinicio; se mantiene por seguridad", time.time()
                self._persist()
            return self.engaged

    def engage(self, reason: str, **meta: Any) -> int:
        """Stop dispatch and cancel what is running; returns how many operations were cancelled."""
        with self._lock:
            if not self.engaged:
                self.meta = dict(meta)
            self.reason, self.since = reason or "emergency stop", time.time()
            self._persist()
        return sum(gateway.cancel_operations() for gateway in list(self._gateways))

    def release(self) -> None:
        with self._lock:
            self.reason, self.since, self.meta = "", 0.0, {}
            if self.path is not None:
                try:
                    self.path.unlink(missing_ok=True)
                except OSError:  # the stale file re-engages the stop on the next start: safe, but say so
                    logger.error("could not remove %s; the stop will come back after a restart", self.path, exc_info=True)

    def _persist(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps({"reason": self.reason, "since": self.since, "meta": self.meta}), encoding="utf-8")
            os.replace(temporary, self.path)  # atomic: a crash mid-write leaves the old record or the new one
        except OSError:
            logger.error("could not persist the emergency stop to %s; it holds only until restart", self.path, exc_info=True)


HALT = Halt()
_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list, tuple),
    "object": (dict,),
}


@dataclass(frozen=True)
class ToolResult:
    """Structured tool outcome; ``str()`` is the short spoken form."""

    say: str
    data: Any = None
    ok: bool = True
    # What the tool checked after acting (e.g. the text read back from a field); None = not verified.
    verification: Any = None

    def __str__(self) -> str:
        return self.say


class Tool:
    """Base class for executable system tools."""

    name: str = ""
    description: str = ""
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    risk: Risk = Risk.REVERSIBLE
    timeout_seconds: float = 30.0
    # Strict tools reject arguments their schema does not declare.
    strict: bool = False
    # Registry metadata: who executes it and which Command Center group it belongs to.
    provider: str = "native"
    category: str = "general"
    # True when the tool can take the interactive mouse/keyboard (the HUD shows it).
    foreground: bool = False

    def available(self) -> tuple[bool, str]:
        """(usable now, why not). Checked for the registry, never before each call."""
        return True, ""

    @property
    def reversible(self) -> bool:
        return self.risk in (Risk.READ_ONLY, Risk.REVERSIBLE)

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        """Risk of this specific call (e.g. a permanent delete is higher)."""
        return self.risk

    def scope_paths(self, arguments: Mapping[str, Any]) -> list[str]:
        """Filesystem paths this call would modify (checked against scopes)."""
        return []

    def describe(self, arguments: Mapping[str, Any]) -> str:
        """Plain-Spanish explanation spoken before a confirmation."""
        return f"ejecutar {self.name}"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        raise NotImplementedError


Confirmer = Callable[[str, Mapping[str, Any], TurnContext], Awaitable[bool]]

_SECRET_KEY = re.compile(r"pass|token|secret|api_?key|credential|auth|cookie", re.IGNORECASE)
_BULK_KEYS = {"content", "text", "data"}


def redact(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Audit-safe argument summary: no secrets, no file contents."""
    safe: dict[str, Any] = {}
    for key, value in arguments.items():
        if _SECRET_KEY.search(str(key)):
            safe[key] = "<redacted>"
        elif key in _BULK_KEYS and isinstance(value, str):
            safe[key] = f"<{len(value)} chars>"
        elif isinstance(value, str):
            safe[key] = value if len(value) <= 200 else value[:200] + "..."
        elif isinstance(value, (list, tuple)):
            safe[key] = [redact({"v": v})["v"] for v in list(value)[:20]]
        else:
            safe[key] = value if isinstance(value, (int, float, bool)) or value is None else str(value)[:200]
    return safe


class AuditLog:
    """Append-only JSON-lines operation log (one line per tool decision)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path

    def write(self, **record: Any) -> None:
        record = {"ts": round(time.time(), 3), **record}
        logger.info("tool %s", record)
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except OSError:
            logger.warning("audit log unavailable at %s", self.path, exc_info=True)


def within(path: str | Path, scopes: Iterable[Path]) -> bool:
    """Return True when *path* resolves inside one of *scopes* (symlinks and ``..`` resolved)."""
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    for scope in scopes:
        try:
            resolved.relative_to(scope)
            return True
        except ValueError:
            continue
    return False


class ToolGateway:
    """Validate, authorize, and execute tools with a permission policy."""

    def __init__(
        self,
        tools: list[Tool],
        *,
        allowlist: Optional[frozenset[str]] = None,
        confirmer: Optional[Confirmer] = None,
        confirmation_timeout_seconds: float = 30.0,
        authorized_scopes: Iterable[str | Path] = (),
        trusted: Iterable[str] = (),
        audit: Optional[AuditLog] = None,
        halt: Optional[Halt] = None,
        blocked: Iterable[str] = (),
        confirm_reversible: bool = False,
    ) -> None:
        # Name patterns of capabilities the owner switched off, and the "assisted" autonomy profile
        # (every change is confirmed). Both are enforced here, outside any model.
        self._blocked = tuple(blocked)
        self._confirm_reversible = confirm_reversible
        self.halt = halt or HALT
        self.halt._gateways.add(self)
        # Called as observer(kind, record, arguments) for tool.started/completed/failed; arguments never leave the process.
        self.observers: list[Callable[[str, dict[str, Any], Mapping[str, Any]], None]] = []
        self._tools: dict[str, Tool] = {}
        self._allowlist = allowlist
        self._confirmer = confirmer
        self._confirmation_timeout_seconds = confirmation_timeout_seconds
        self._approved: dict[str, dict[str, float]] = {}
        self.scopes = tuple(Path(p).expanduser().resolve() for p in authorized_scopes)
        self._trusted = frozenset(trusted)
        self._audit = audit or AuditLog(None)
        self._operations: dict[asyncio.Task[Any], TurnContext] = {}
        for tool in tools:
            self.register(tool)

    def is_blocked(self, name: str) -> bool:
        return name not in _STOP_TOOLS and any(fnmatch.fnmatchcase(name, pattern) for pattern in self._blocked)

    def register(self, tool: Tool) -> None:
        """Add a tool; the orchestrator needs no change for new capabilities."""
        self._tools[tool.name] = tool

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)

    def tools(self) -> tuple[Tool, ...]:
        return tuple(self._tools.values())

    def describe(self, name: str, arguments: Mapping[str, Any]) -> str:
        tool = self._tools.get(name)
        return tool.describe(arguments) if tool is not None else f"ejecutar {name}"

    def definitions(self) -> list[dict[str, Any]]:
        """The capability registry: one typed entry per tool, for the HUD, the planner and external agents."""
        rows = []
        for tool in self._tools.values():
            usable, reason = (False, "desactivada por el propietario") if self.is_blocked(tool.name) else tool.available()
            rows.append({
                "id": tool.name, "name": tool.name, "description": tool.description,
                "provider": tool.provider, "category": tool.category,
                "inputSchema": dict(tool.input_schema), "risk": tool.risk.value, "riskLevel": RISK_LEVEL[tool.risk],
                "timeout": tool.timeout_seconds, "supportsCancellation": tool.risk is not Risk.READ_ONLY,
                "foreground": tool.foreground, "availability": usable, "healthStatus": "ok" if usable else reason,
            })
        return rows

    def preflight(self, name: str, arguments: Mapping[str, Any], *, origin: str) -> Optional[str]:
        """Why this call could not run unattended (the sentence to say), or None when it could."""
        tool = self._tools.get(name)
        if tool is None or (self._allowlist is not None and name not in self._allowlist):
            return f"No tengo ninguna herramienta llamada {name}."
        try:
            self._validate(tool, arguments)
        except ToolExecutionError as error:
            return f"Los datos de {name} no son válidos: {error}"
        risk = tool.risk_for(arguments)
        if risk in (Risk.HIGH_RISK, Risk.CONFIRM_REQUIRED) or (risk is Risk.MEDIUM and not self._medium_authorized(tool, arguments, origin)):
            return f"No puedo dejar programado «{tool.describe(arguments)}»: necesita su confirmación cada vez."
        return None

    def _emit(self, kind: str, record: dict[str, Any], arguments: Mapping[str, Any]) -> None:
        for observer in self.observers:
            try:
                observer(kind, record, arguments)
            except Exception:  # noqa: BLE001 - an observer never breaks a tool call
                logger.debug("tool observer failed", exc_info=True)

    @property
    def running_operations(self) -> int:
        return sum(1 for task in self._operations if not task.done())

    def cancel_operations(self) -> int:
        """Explicitly cancel running mutating operations (not just narration)."""
        count = 0
        for task, exec_context in list(self._operations.items()):
            if not task.done():
                exec_context.cancellation.cancel()
                task.cancel()
                count += 1
        return count

    async def execute(
        self,
        name: str,
        arguments: Mapping[str, Any],
        context: TurnContext,
        *,
        origin: str = "owner",
    ) -> Any:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolNotFoundError(f"tool not registered: {name}")
        if self._allowlist is not None and name not in self._allowlist:
            self._audit.write(tool=name, origin=origin, decision="denied", reason="not allowlisted", trace=context.trace_id)
            raise ToolPermissionDenied(f"tool {name} is not allowlisted")
        if self.is_blocked(name):
            self._audit.write(tool=name, origin=origin, decision="denied", reason="capability disabled", trace=context.trace_id)
            raise ToolPermissionDenied("Esa función está desactivada en la configuración, señor. Puede activarla en el Centro de configuración.")
        if self.halt.engaged and name not in _STOP_TOOLS:
            self._audit.write(tool=name, origin=origin, decision="denied", reason="emergency stop", trace=context.trace_id)
            raise ToolPermissionDenied("Parada de emergencia activa, señor. Diga «reanuda el control» para devolvérmelo.")
        self._validate(tool, arguments)
        risk = tool.risk_for(arguments)
        # execution id: the audit reference shared by the audit line and the tool.* events
        record = {"execution": uuid.uuid4().hex[:12], "tool": name, "risk": risk.value, "origin": origin,
                  "trace": context.trace_id, "args": redact(arguments)}
        event = {"execution_id": record["execution"], "tool": name, "provider": tool.provider, "category": tool.category,
                 "risk": risk.value, "risk_level": RISK_LEVEL[risk], "origin": origin, "trace_id": context.trace_id,
                 "foreground": tool.foreground}

        decision = "auto"
        if risk is Risk.HIGH_RISK or (risk is Risk.MEDIUM and not self._medium_authorized(tool, arguments, origin)) or (
                risk is Risk.REVERSIBLE and self._confirm_reversible and name not in _STOP_TOOLS and self._confirmer is not None):
            # Never cached: the owner confirms each high-risk action right before it runs.
            decision = await self._confirm(tool, arguments, context, record)
        elif risk is Risk.CONFIRM_REQUIRED:
            if not self._is_approved(name, context.trace_id):
                decision = await self._confirm(tool, arguments, context, record)
                self._approve(name, context.trace_id)

        started = time.monotonic()
        self._emit("tool.started", {**event, "decision": decision, "started_at": round(time.time(), 3)}, arguments)

        def failed(outcome: str, error: str = "") -> None:
            self._audit.write(**record, decision=decision, outcome=outcome, ms=_ms(started), **({"error": error} if error else {}))
            self._emit("tool.failed", {**event, "status": outcome, "error": error, "ms": _ms(started)}, arguments)

        try:
            result = await self._run(tool, arguments, context, risk)
        except asyncio.TimeoutError as error:
            failed("timeout")
            raise ToolExecutionError(f"tool {name} timed out") from error
        except asyncio.CancelledError:
            failed("cancelled")
            raise
        except (ToolNotFoundError, ToolPermissionDenied):
            raise
        except Exception as error:
            failed("error", str(error)[:300])
            raise ToolExecutionError(f"tool {name} failed: {error}") from error
        ok = getattr(result, "ok", True)
        self._audit.write(**record, decision=decision, outcome="ok" if ok else "failed", ms=_ms(started))
        self._emit("tool.completed" if ok else "tool.failed",
                   {**event, "status": "ok" if ok else "failed", "ms": _ms(started),
                    "verified": getattr(result, "verification", None) is not None}, arguments)
        return result

    def _medium_authorized(self, tool: Tool, arguments: Mapping[str, Any], origin: str) -> bool:
        if origin == "owner" and tool.name in self._trusted:
            return True
        paths = tool.scope_paths(arguments)
        if not paths:
            # Preserve direct-owner pathless operations; an agent cannot infer scope from no paths.
            return origin == "owner"
        return all(within(path, self.scopes) for path in paths)

    async def _confirm(self, tool: Tool, arguments: Mapping[str, Any], context: TurnContext, record: dict) -> str:
        if self._confirmer is None:
            self._audit.write(**record, decision="denied", reason="no confirmer")
            raise ToolPermissionDenied(
                f"tool {tool.name} requires confirmation but no confirmer is configured"
            )
        try:
            approved = await self._confirmer(tool.name, arguments, context)
        except ToolDeclined:
            self._audit.write(**record, decision="declined")
            raise
        if not approved:
            self._audit.write(**record, decision="declined")
            raise ToolDeclined("Entendido, no lo hago.")
        return "confirmed"

    async def _run(self, tool: Tool, arguments: Mapping[str, Any], context: TurnContext, risk: Risk) -> Any:
        if risk is Risk.READ_ONLY:
            return await asyncio.wait_for(tool.execute(arguments, context), timeout=tool.timeout_seconds)
        # Own cancellation token: stopping the narration must not abort a write.
        exec_context = TurnContext(
            context.trace_id, context.conversation_id, time.monotonic() + tool.timeout_seconds, CancellationToken()
        )
        task = asyncio.ensure_future(asyncio.wait_for(tool.execute(arguments, exec_context), timeout=tool.timeout_seconds))
        self._operations[task] = exec_context
        task.add_done_callback(lambda t: self._operations.pop(t, None))
        return await asyncio.shield(task)

    def _validate(self, tool: Tool, arguments: Mapping[str, Any]) -> None:
        if not isinstance(arguments, Mapping):
            raise ToolExecutionError(f"tool {tool.name} arguments must be an object")
        schema = tool.input_schema
        required = {
            key
            for key, spec in schema.items()
            if isinstance(spec, dict) and spec.get("required")
        }
        missing = required - set(arguments)
        if missing:
            raise ToolExecutionError(
                f"tool {tool.name} missing required arguments: {sorted(missing)}"
            )
        if tool.strict:
            unknown = set(arguments) - set(schema)
            if unknown:
                raise ToolExecutionError(f"tool {tool.name} got unknown arguments: {sorted(unknown)}")
        for key, value in arguments.items():
            spec = schema.get(key)
            if not isinstance(spec, dict) or value is None:
                continue
            expected = spec.get("type")
            if expected and (not isinstance(value, _TYPES[expected]) or (expected in ("integer", "number") and isinstance(value, bool))):
                raise ToolExecutionError(f"tool {tool.name}: {key} must be {expected}")
            if "enum" in spec and value not in spec["enum"]:
                raise ToolExecutionError(f"tool {tool.name}: {key} must be one of {list(spec['enum'])}")
            if isinstance(value, str) and len(value) > spec.get("max_length", 100_000):
                raise ToolExecutionError(f"tool {tool.name}: {key} is too long")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if value < spec.get("min", float("-inf")) or value > spec.get("max", float("inf")):
                    raise ToolExecutionError(f"tool {tool.name}: {key} out of range")

    def _is_approved(self, name: str, trace_id: str) -> bool:
        approvals = self._approved.get(trace_id, {})
        approved_at = approvals.get(name)
        if approved_at is None:
            return False
        if time.time() - approved_at > self._confirmation_timeout_seconds:
            approvals.pop(name, None)
            return False
        return True

    def _approve(self, name: str, trace_id: str) -> None:
        self._approved.setdefault(trace_id, {})[name] = time.time()


def _ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000, 1)
