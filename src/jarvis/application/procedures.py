"""Learned procedures (JARVIS-C09): a named, replayable sequence of gateway tool calls.

Learning is explicit and semantic. Between «aprende un procedimiento llamado X» and «fin del procedimiento»
the recorder keeps the tool calls the owner's own orders produced (tool + arguments, as the gateway ran them) —
never mouse coordinates, keystrokes or the screen. Replaying sends each step back through the gateway as
``origin="procedure"``, so every step is authorized again exactly like a request that did not come from the
owner's mouth: nothing trusted, critical steps confirmed each time.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Mapping, Optional

from jarvis.application.routing import normalize

# Orders about Jarvis itself are not part of a workflow.
_NOT_RECORDED = frozenset({"procedure", "stop", "repeat", "sleep", "cancel_operations", "emergency_stop", "emergency_resume",
                           "assistant_restart", "assistant_shutdown", "automation_create", "automation_control", "remote_access"})
MAX_STEPS = 40


class ProcedureError(Exception):
    """The message is the sentence to say."""


class ProcedureStore:
    """Procedures in one JSON file, plus the recording in progress (in memory: a restart discards it)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.recording: Optional[dict[str, Any]] = None

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, procedures: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(procedures, ensure_ascii=False, indent=1), encoding="utf-8")

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._load().values(), key=lambda p: p["name"])

    def get(self, name: str) -> dict[str, Any]:
        procedures, wanted = self._load(), normalize(name)
        hits = [p for key, p in procedures.items() if key == wanted] or [p for key, p in procedures.items() if wanted and wanted in key]
        if len(hits) != 1:
            raise ProcedureError(f"No conozco ningún procedimiento llamado {name}." if not hits else "Hay varios procedimientos con ese nombre.")
        return hits[0]

    # -- learning --------------------------------------------------------------------

    def start(self, name: str) -> None:
        name = " ".join(name.split())[:60]
        if not normalize(name):
            raise ProcedureError("¿Cómo quiere llamar al procedimiento, señor?")
        if self.recording is not None:
            raise ProcedureError(f"Ya estoy aprendiendo {self.recording['name']}. Diga «fin del procedimiento» primero.")
        self.recording = {"name": name, "steps": []}

    def observe(self, kind: str, record: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
        """Gateway observer: keep the owner's successful calls while a recording is open."""
        if (self.recording is None or kind != "tool.completed" or record.get("origin") != "owner"
                or record.get("tool") in _NOT_RECORDED or len(self.recording["steps"]) >= MAX_STEPS):
            return
        self.recording["steps"].append({"tool": record["tool"], "arguments": dict(arguments)})

    def finish(self) -> dict[str, Any]:
        if self.recording is None:
            raise ProcedureError("No estoy aprendiendo ningún procedimiento, señor.")
        recording, self.recording = self.recording, None
        if not recording["steps"]:
            raise ProcedureError(f"No he visto ningún paso; no guardo {recording['name']}.")
        procedure = {**recording, "created_at": round(time.time(), 3), "runs": 0, "enabled": True, "source": "demonstration"}
        procedures = self._load()
        procedures[normalize(recording["name"])] = procedure
        self._save(procedures)
        return procedure

    def cancel(self) -> bool:
        was, self.recording = self.recording is not None, None
        return was

    # -- management ------------------------------------------------------------------

    def update(self, name: str, **changes: Any) -> dict[str, Any]:
        procedure = self.get(name)
        procedures = self._load()
        procedures[normalize(procedure["name"])] = {**procedure, **changes}
        self._save(procedures)
        return procedures[normalize(procedure["name"])]

    def delete(self, name: str) -> dict[str, Any]:
        procedure = self.get(name)
        procedures = self._load()
        del procedures[normalize(procedure["name"])]
        self._save(procedures)
        return procedure
