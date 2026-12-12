"""Typed application events for observers (logs today, the command-center UI later).

Every event is ``{"v": 1, "name": ..., "ts": <epoch s>, "mono_ms": <monotonic ms>, **payload}``.
Payload fields are declared in :data:`SCHEMAS` (field -> accepted types); a
publish with missing or mistyped fields is dropped and logged, never raised,
so observability can never break the voice pipeline. Subscribers are plain
callables invoked synchronously (keep them cheap; hand work to your own queue).
Publishing is thread-safe: audio callbacks may publish.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("jarvis.events")

VERSION = 1
_NUM = (int, float)
_OPT_NUM = (int, float, type(None))

SCHEMAS: dict[str, dict[str, tuple[type, ...]]] = {
    # activation (sentinel)
    "activation.started": {"source": (str,)},  # first clap / wake word / hotkey
    "activation.cancelled": {"reason": (str,)},  # candidate expired or rejected
    "activation.confirmed": {"source": (str,), "confidence": _OPT_NUM},
    # startup sequence
    "startup.progress": {"phase": (str,)},
    "startup.completed": {"welcome_source": (str,), "timings_ms": (dict,)},
    "startup.degraded": {"issues": (list,), "phase": (str,)},
    # voice model lifecycle
    "voice.state": {"state": (str,), "reason": (str,)},
    "voice.loading": {"reason": (str,)},
    "voice.ready": {"load_ms": _OPT_NUM},
    "voice.evicted": {"reason": (str,)},
    # speech playback
    "speech.started": {"trace_id": (str,), "source": (str,)},  # source: live | cache
    "speech.completed": {"trace_id": (str,), "cancelled": (bool,)},
    # turns / agents
    "agent.started": {"trace_id": (str,), "route": (str,)},
    "agent.progress": {"trace_id": (str,), "detail": (str,)},
    "agent.completed": {"trace_id": (str,), "route": (str,), "ok": (bool,), "elapsed_ms": _NUM},
    "command.executed": {"trace_id": (str,), "tool": (str,), "ok": (bool,), "elapsed_ms": _NUM},
    "turn.cost": {"trace_id": (str,), "route": (str,), "entries": (list,), "total_usd": _NUM},
    # what was said and answered, for the desktop; kept out of the JSONL log (apps/daemon.py)
    "conversation.turn": {"trace_id": (str,), "route": (str,), "said": (str,), "reply": (str,), "provider": (str,)},
    # agent tasks and what each agent can do; requests are user text, so kept out of the JSONL log too
    "tasks.snapshot": {"agents": (list,), "tasks": (list,)},
    # a risky tool waiting for the owner's yes (voice or the Command Center); the description names paths and
    # commands, so kept out of the JSONL log
    "approval.pending": {"approval_id": (str,), "tool": (str,), "description": (str,), "expires_at": _NUM},
    "approval.resolved": {"approval_id": (str,), "approved": (bool,), "via": (str,)},
    # a run_command's output while it runs, in batches; exit_code is set once done (null if killed). Output: kept
    # out of the JSONL log
    "command.output": {"run_id": (str,), "command": (str,), "cwd": (str,), "lines": (list,), "done": (bool,),
                       "exit_code": (int, type(None))},
    "model.route": {"trace_id": (str,), "mode": (str,), "tier": (str,), "order": (list,), "reason": (str,)},
    "routing.state": {"mode": (str,), "modes": (list,), "roles": (dict,), "last": (dict, type(None))},
    # Command Center records: spend, tool audit, remembered facts, processes, window titles and repositories
    # (user text and titles: kept out of the JSONL log)
    "records.snapshot": {"usage": (dict,), "audit": (dict,), "memory": (dict,), "processes": (dict,),
                         "windows": (dict,), "development": (dict,)},
    # tool gateway: one started and one completed/failed per call, joined by execution_id (also in the audit line).
    # Tool name and risk only, never arguments.
    "tool.started": {"execution_id": (str,), "tool": (str,), "risk_level": (int,), "origin": (str,)},
    "tool.completed": {"execution_id": (str,), "tool": (str,), "status": (str,), "ms": _NUM},
    "tool.failed": {"execution_id": (str,), "tool": (str,), "status": (str,), "ms": _NUM},
    # Jarvis holds the interactive mouse/keyboard between these two (window titles: kept out of the JSONL log)
    "computer.control_started": {"app": (str,), "action": (str,)},
    "computer.control_released": {"app": (str,), "action": (str,)},
    # what Jarvis saw and aimed at (inspection mode): a small screenshot, never written to the event log
    "vision.observation": {"observation_id": (str,), "window": (str,), "action": (str,), "mechanism": (str,), "outcome": (str,),
                           "size": (list,), "target": (list, type(None)), "elements": (list,), "image": (str,)},
    # automations: a run starting and how it ended; the snapshot lists every automation with its last/next run
    "automation.triggered": {"automation_id": (str,), "automation": (str,), "run_id": (str,)},
    "automation.completed": {"automation_id": (str,), "automation": (str,), "run_id": (str,), "detail": (str,)},
    "automation.failed": {"automation_id": (str,), "automation": (str,), "run_id": (str,), "detail": (str,)},
    "automations.snapshot": {"automations": (list,), "paused": (bool,)},
    # emergency stop: what was cancelled and what could not be interrupted
    "emergency.stop": {"reason": (str,), "source": (str,), "cancelled": (dict,), "uninterruptible": (list,)},
    "emergency.released": {"source": (str,)},
    # capability registry, monitors, halt state, remote devices and learned procedures for the Command Center
    "control.snapshot": {"halt": (dict,), "tools": (list,), "computer": (dict,), "remote": (dict,), "procedures": (list,)},
    # a remote request and what the gateway decided (device name and tool only)
    "remote.request": {"device": (str,), "tool": (str,), "decision": (str,)},
    "notice.posted": {"message": (str,)},
    # the supervisor's explicit state (STARTING, READY, DEGRADED, EXECUTING, PAUSED, EMERGENCY_STOP, RECOVERING,
    # SHUTTING_DOWN), the critical components at fault, every component's health, and what is executing now
    "runtime.state": {"state": (str,), "since": _NUM, "faults": (list,), "components": (dict,), "activity": (dict,)},
    # visual core (session-sequenced; kind-specific fields ride along unvalidated)
    "core.signal": {"session": (str,), "generation": (int,), "seq": (int,), "age_ms": _NUM, "kind": (str,)},
    "core.snapshot": {"session": (str,), "generation": (int,), "watermark": (int,), "age_ms": _NUM, "facts": (dict,), "fences": (dict,)},
    # host ("host" carries per-core load, memory, disk and network; optional, so not validated)
    "system.metrics": {"cpu_percent": _NUM, "ram_percent": _NUM, "gpu": (dict, type(None))},
}


class EventHub:
    """Thread-safe in-process publisher of versioned, schema-checked events.

    Invalid events are dropped and logged, and a failing subscriber never
    breaks the publisher.
    """

    def __init__(self) -> None:
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    @property
    def active(self) -> bool:
        return bool(self._subscribers)

    @property
    def listeners(self) -> int:
        return len(self._subscribers)

    def publish(self, name: str, **payload: Any) -> Optional[dict[str, Any]]:
        problem = validate(name, payload)
        if problem:
            logger.warning("dropped event %s: %s", name, problem)
            return None
        event = {"v": VERSION, "name": name, "ts": round(time.time(), 3), "mono_ms": round(time.monotonic() * 1000, 1), **payload}
        with self._lock:
            subscribers = list(self._subscribers)
        for callback in subscribers:
            try:
                callback(event)
            except Exception:  # noqa: BLE001 - an observer never breaks the publisher
                logger.debug("event subscriber failed", exc_info=True)
        return event


def validate(name: str, payload: dict[str, Any]) -> str:
    """Return a problem description when *payload* does not match the event schema, else an empty string."""
    schema = SCHEMAS.get(name)
    if schema is None:
        return "unknown event name"
    for field, types in schema.items():
        if field not in payload:
            return f"missing field {field!r}"
        value = payload[field]
        if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
            return f"field {field!r} has type {type(value).__name__}"
    return ""


class JsonlSink:
    """Append events to a JSON-lines file, rotated at *max_bytes* (one backup)."""

    def __init__(self, path: Path, max_bytes: int = 5_000_000) -> None:
        self.path = path
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def __call__(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                    self.path.replace(self.path.with_suffix(".1.jsonl"))
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                logger.debug("event sink unavailable", exc_info=True)


hub = EventHub()  # process-wide default
