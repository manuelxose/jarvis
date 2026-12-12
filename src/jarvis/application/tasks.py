"""The persistent task system: one store, one scheduler, for every agent Jarvis delegates to.

Tasks live in SQLite (WAL) so they survive restarts. The scheduler is the only one Jarvis owns:
it starts queued tasks whose dependencies are done, at most ``max_parallel`` at a time, and gives
every task that may write files its own Git worktree, so no agent touches the operator's checkout
and two agents never modify the same tree. Agents that send code to a cloud model wait for the
operator's approval before they start.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

logger = logging.getLogger("jarvis.tasks")

QUEUED, PREPARING, RUNNING, WAITING_APPROVAL = "queued", "preparing", "running", "waiting_approval"
PAUSED, COMPLETED, FAILED, CANCELLED, RECOVERING = "paused", "completed", "failed", "cancelled", "recovering"
TERMINAL = frozenset({COMPLETED, FAILED, CANCELLED})
TRANSITIONS: dict[str, frozenset[str]] = {
    WAITING_APPROVAL: frozenset({QUEUED, CANCELLED}),
    QUEUED: frozenset({PREPARING, CANCELLED, FAILED}),  # failed: a dependency failed
    PREPARING: frozenset({RUNNING, FAILED, CANCELLED, RECOVERING}),
    RUNNING: frozenset({COMPLETED, FAILED, CANCELLED, PAUSED, RECOVERING}),
    PAUSED: frozenset({QUEUED, CANCELLED}),
    RECOVERING: frozenset({QUEUED, FAILED}),
    COMPLETED: frozenset(), FAILED: frozenset(), CANCELLED: frozenset(),
}
READ_ONLY, WORKSPACE_WRITE = "read_only", "workspace_write"
TEXT_LIMIT = 4000


def workspace_root() -> Path:
    """Where «en el proyecto X» looks for X."""
    # shortcut: one root (JARVIS_WORKSPACE_ROOT or ~/Documents/workspace); a project registry when there are several.
    return Path(os.environ.get("JARVIS_WORKSPACE_ROOT") or Path.home() / "Documents" / "workspace")


class TaskError(Exception):
    """A task request or control the scheduler refuses; the message is safe to show and say."""


@dataclass
class Task:
    task_id: str
    request: str
    agent: str
    provider: str
    project: str
    scope: str
    state: str
    location: str = "local"
    depends_on: list[str] = field(default_factory=list)
    created_at: float = 0.0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    progress: str = ""
    cancel_requested: bool = False
    result: str = ""
    error: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    session_id: str = ""

    def public(self) -> dict[str, Any]:
        """What the HUD sees: everything but the agent's resumable session id."""
        data = asdict(self)
        data.pop("session_id")
        return data


@dataclass(frozen=True)
class Capability:
    """What one agent can really do on this machine, measured at startup."""
    name: str
    label: str
    available: bool
    reason: str
    billing: str  # subscription_cli | api | local | unavailable
    cloud: bool  # sends the request (and code it reads) to a cloud model
    writes: bool  # can modify files in its working directory
    can_pause: bool
    can_resume: bool


@dataclass
class Outcome:
    ok: bool
    text: str = ""
    error: str = ""
    session_id: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


class AgentAdapter(Protocol):
    name: str

    def probe(self) -> Capability: ...

    async def run(self, task: Task, cwd: Path, *, resume: bool, progress: Callable[[str], None]) -> Outcome: ...


_COLUMNS = ("task_id", "request", "agent", "provider", "project", "scope", "state", "location", "depends_on",
            "created_at", "started_at", "finished_at", "progress", "cancel_requested", "result", "error", "usage",
            "session_id")


class TaskStore:
    """SQLite persistence; every write is one short transaction under a lock."""

    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS tasks (task_id TEXT PRIMARY KEY, request TEXT, agent TEXT, provider TEXT,"
                " project TEXT, scope TEXT, state TEXT, location TEXT, depends_on TEXT, created_at REAL,"
                " started_at REAL, finished_at REAL, progress TEXT, cancel_requested INTEGER, result TEXT,"
                " error TEXT, usage TEXT, session_id TEXT)")

    def save(self, task: Task) -> None:
        row = asdict(task)
        row["depends_on"], row["usage"] = json.dumps(task.depends_on), json.dumps(task.usage)
        row["cancel_requested"] = int(task.cancel_requested)
        with self._lock:
            self._db.execute(f"INSERT OR REPLACE INTO tasks ({','.join(_COLUMNS)}) VALUES ({','.join('?' * len(_COLUMNS))})",
                             [row[c] for c in _COLUMNS])

    def get(self, task_id: str) -> Optional[Task]:
        rows = self._select("WHERE task_id = ?", (task_id,))
        return rows[0] if rows else None

    def recent(self, limit: int = 20) -> list[Task]:
        return self._select("ORDER BY created_at DESC LIMIT ?", (limit,))

    def in_states(self, *states: str) -> list[Task]:
        return self._select(f"WHERE state IN ({','.join('?' * len(states))}) ORDER BY created_at", states)

    def _select(self, where: str, params: tuple) -> list[Task]:
        with self._lock:
            rows = self._db.execute(f"SELECT {','.join(_COLUMNS)} FROM tasks {where}", params).fetchall()
        tasks = []
        for row in rows:
            data = dict(zip(_COLUMNS, row))
            data["depends_on"], data["usage"] = json.loads(data["depends_on"] or "[]"), json.loads(data["usage"] or "{}")
            data["cancel_requested"] = bool(data["cancel_requested"])
            tasks.append(Task(**data))
        return tasks

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _git(args: list[str], cwd: Path) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0:
        raise TaskError(f"git {args[0]} falló: {done.stderr.strip()[:200]}")
    return done.stdout.strip()


def make_worktree(project: Path, root: Path, task_id: str) -> Path:
    """A fresh worktree and branch per writing task: the operator's checkout is never touched."""
    target = root / task_id
    root.mkdir(parents=True, exist_ok=True)
    _git(["worktree", "add", "-b", f"jarvis/task-{task_id}", str(target), "HEAD"], project)
    return target


class TaskScheduler:
    """The single scheduler for Jarvis-owned agent work."""

    def __init__(self, store: TaskStore, agents: dict[str, AgentAdapter], *, worktrees: Path,
                 publish: Callable[..., Any] = lambda *a, **k: None, max_parallel: int = 2,
                 heartbeat_seconds: float = 10.0) -> None:
        self.store = store
        self._agents = agents
        self._worktrees = worktrees
        self._publish = publish
        self._max_parallel = max_parallel
        self._heartbeat = heartbeat_seconds
        self._running: dict[str, asyncio.Task[None]] = {}
        self._stop_reason: dict[str, str] = {}  # task_id -> pause | cancel, read by the running coroutine
        self._wake: Optional[asyncio.Event] = None
        self._caps: dict[str, Capability] = {}
        self.hold = False  # emergency stop: nothing new starts until released
        self.on_finished: Optional[Callable[[Task], None]] = None  # a task reached completed / failed / cancelled

    # -- capabilities --------------------------------------------------
    def probe(self) -> list[Capability]:
        caps: dict[str, Capability] = {}
        for name, agent in self._agents.items():
            try:
                caps[name] = agent.probe()
            except Exception as error:  # noqa: BLE001 - one broken probe never hides the others
                caps[name] = Capability(name, name, False, f"probe failed: {type(error).__name__}", "unavailable",
                                        False, False, False, False)
        self._caps = caps  # swapped whole: a reader during a slow probe sees the previous list, never half of the new one
        return list(caps.values())

    def capability(self, agent: str) -> Capability:
        if agent not in self._caps:
            self.probe()
        cap = self._caps.get(agent)
        if cap is None:
            raise TaskError(f"No conozco ningún agente llamado {agent}.")
        return cap

    # -- operator API ----------------------------------------------------
    def submit(self, request: str, agent: str, project: Optional[Path], scope: str = READ_ONLY,
               depends_on: tuple[str, ...] = ()) -> Task:
        cap = self.capability(agent)
        if not cap.available:
            raise TaskError(f"{cap.label} no está disponible: {cap.reason}")
        if scope == WORKSPACE_WRITE and not cap.writes:
            scope = READ_ONLY
        if scope == WORKSPACE_WRITE and (project is None or not (project / ".git").exists()):
            raise TaskError("Para modificar archivos necesito un repositorio Git, señor.")
        for dep in depends_on:
            if self.store.get(dep) is None:
                raise TaskError(f"La tarea {dep} no existe.")
        task = Task(task_id=uuid.uuid4().hex[:12], request=request.strip()[:TEXT_LIMIT], agent=agent,
                    provider=cap.billing, project=str(project or ""), scope=scope,
                    state=WAITING_APPROVAL if cap.cloud or scope == WORKSPACE_WRITE else QUEUED,
                    depends_on=list(depends_on), created_at=time.time())
        self.store.save(task)
        self._changed()
        return task

    def approve(self, task_id: str) -> Task:
        return self._move(task_id, QUEUED, "Aprobada por el operador.", only_from=WAITING_APPROVAL)

    def resume(self, task_id: str) -> Task:
        return self._move(task_id, QUEUED, "Reanudada por el operador.", only_from=PAUSED)

    def pause(self, task_id: str) -> Task:
        task = self._existing(task_id)
        if task.state != RUNNING or task_id not in self._running:
            raise TaskError("Solo se puede pausar una tarea en curso.")
        if not self.capability(task.agent).can_pause:
            raise TaskError(f"{self.capability(task.agent).label} no admite pausa; puede cancelarla.")
        self._stop_reason[task_id] = PAUSED
        self._running[task_id].cancel()
        return task

    def cancel(self, task_id: str) -> Task:
        task = self._existing(task_id)
        if task.state in TERMINAL:
            raise TaskError("Esa tarea ya terminó.")
        task.cancel_requested = True
        if task_id in self._running:
            self._stop_reason[task_id] = CANCELLED
            self._running[task_id].cancel()
            return task
        return self._set(task, CANCELLED, "Cancelada por el operador.")

    def halt(self) -> int:
        """Emergency stop: start nothing new, pause what can pause, cancel the rest; returns how many were stopped."""
        self.hold = True
        stopped = 0
        for task_id in list(self._running):
            try:
                self.pause(task_id)
            except TaskError:
                try:
                    self.cancel(task_id)
                except TaskError:
                    continue
            stopped += 1
        return stopped

    def release(self) -> None:
        self.hold = False
        self._changed()

    def snapshot(self) -> dict[str, Any]:
        return {"agents": [asdict(c) for c in (self._caps.values() or self.probe())],
                "tasks": [t.public() for t in self.store.recent()]}

    # -- lifecycle -----------------------------------------------------
    def recover(self) -> None:
        """After a restart nothing is running: resume what can be resumed, fail the rest honestly."""
        for task in self.store.in_states(PREPARING, RUNNING, RECOVERING):
            if task.state != RECOVERING:
                self._set(task, RECOVERING, "Jarvis se reinició durante la tarea.")
            if task.session_id and self.capability(task.agent).can_resume:
                self._set(task, QUEUED, "Se reanudará la sesión del agente.")
            else:
                task.error = "Interrumpida por un reinicio de Jarvis; el agente no permite reanudarla."
                self._set(task, FAILED, task.error)

    async def run_forever(self) -> None:
        self._wake = asyncio.Event()
        await asyncio.to_thread(self.probe)  # status commands spawn processes: never on the voice loop
        self.recover()
        self._changed()
        beats = 0
        while True:
            try:
                self._start_eligible()
            except Exception:  # noqa: BLE001 - one bad row never stops the only scheduler
                logger.exception("task scheduling failed")
            try:
                await asyncio.wait_for(self._wake.wait(), self._heartbeat)
            except asyncio.TimeoutError:
                beats += 1
                if beats % 60 == 0:  # a sign-in or a started Gateway shows up within ten minutes
                    await asyncio.to_thread(self.probe)
                self._publish_snapshot()  # a reconnecting HUD catches up within one heartbeat
            self._wake.clear()

    async def shutdown(self) -> None:
        for job in list(self._running.values()):
            job.cancel()
        await asyncio.gather(*self._running.values(), return_exceptions=True)

    # -- internals -----------------------------------------------------
    def _start_eligible(self) -> None:
        if self.hold:
            return
        for task in self.store.in_states(QUEUED):
            if len(self._running) >= self._max_parallel:
                return
            deps = [self.store.get(d) for d in task.depends_on]
            if any(d is not None and d.state in (FAILED, CANCELLED) for d in deps):
                task.error = "Una tarea de la que depende no terminó bien."
                self._set(task, FAILED, task.error)
            elif all(d is None or d.state == COMPLETED for d in deps) and task.task_id not in self._running:
                self._running[task.task_id] = asyncio.ensure_future(self._execute(task))

    async def _execute(self, task: Task) -> None:
        resume = bool(task.session_id)
        try:
            self._set(task, PREPARING, "Preparando el espacio de trabajo.")
            cwd = await self._workspace(task)
            task.started_at = task.started_at or time.time()
            self._set(task, RUNNING, "El agente está trabajando.")
            outcome = await self._agents[task.agent].run(task, cwd, resume=resume, progress=lambda d: self._progress(task, d))
            task.session_id = outcome.session_id or task.session_id
            task.usage = outcome.usage or task.usage
            task.result = outcome.text[:TEXT_LIMIT]
            task.error = outcome.error[:TEXT_LIMIT]
            self._set(task, COMPLETED if outcome.ok else FAILED, "Terminada." if outcome.ok else "El agente informó de un error.")
        except asyncio.CancelledError:
            reason = self._stop_reason.get(task.task_id)
            if reason == PAUSED:
                self._set(task, PAUSED, "Pausada; se puede reanudar.")
            elif reason == CANCELLED:
                task.cancel_requested = True
                self._set(task, CANCELLED, "Cancelada por el operador.")
            else:  # Jarvis is shutting down: leave it for recover() on the next start
                self._set(task, RECOVERING, "Jarvis se detuvo durante la tarea.")
        except TaskError as error:
            task.error = str(error)
            self._set(task, FAILED, task.error)
        except Exception as error:  # noqa: BLE001 - a crashing agent fails its task, never the scheduler
            logger.exception("task %s crashed", task.task_id)
            task.error = f"{type(error).__name__}: {str(error)[:300]}"
            self._set(task, FAILED, task.error)
        finally:
            self._running.pop(task.task_id, None)
            self._stop_reason.pop(task.task_id, None)
            if self._wake is not None:
                self._wake.set()

    async def _workspace(self, task: Task) -> Path:
        if task.scope != WORKSPACE_WRITE:
            return Path(task.project) if task.project else self._worktrees.parent
        if task.location.startswith("worktree:"):
            return Path(task.location[len("worktree:"):])
        path = await asyncio.to_thread(make_worktree, Path(task.project), self._worktrees, task.task_id)
        task.location = f"worktree:{path}"
        return path

    def _progress(self, task: Task, detail: str) -> None:
        task.progress = detail[:300]
        self.store.save(task)
        self._changed()

    def _existing(self, task_id: str) -> Task:
        task = self.store.get(task_id)
        if task is None:
            raise TaskError("No encuentro esa tarea.")
        return task

    def _move(self, task_id: str, state: str, detail: str, *, only_from: str) -> Task:
        task = self._existing(task_id)
        if task.state != only_from:
            raise TaskError(f"La tarea está «{task.state}», no «{only_from}».")
        return self._set(task, state, detail)

    def _set(self, task: Task, state: str, detail: str) -> Task:
        if state != task.state and state not in TRANSITIONS[task.state]:
            raise TaskError(f"Transición no permitida: {task.state} → {state}.")
        finished = state in TERMINAL and task.state != state
        task.state, task.progress = state, detail
        if state in TERMINAL:
            task.finished_at = time.time()
        self.store.save(task)
        self._changed()
        if finished and self.on_finished is not None:
            try:
                self.on_finished(task)
            except Exception:  # noqa: BLE001 - whoever listens never breaks the scheduler
                logger.debug("task completion listener failed", exc_info=True)
        return task

    def _changed(self) -> None:
        self._publish_snapshot()
        if self._wake is not None:
            self._wake.set()

    def _publish_snapshot(self) -> None:
        try:
            self._publish("tasks.snapshot", **self.snapshot())
        except Exception:  # noqa: BLE001 - the HUD is an observer
            logger.debug("tasks.snapshot publish failed", exc_info=True)

