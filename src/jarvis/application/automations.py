"""Persistent automations (JARVIS-C07): the one scheduler Jarvis owns.

An automation is a trigger plus an ordered list of gateway tool calls. It lives in SQLite, survives restarts,
and every run is claimed with a unique ``(automation, slot)`` row first, so a restart, a clock jump or a second
process can never run the same slot twice. Steps go through the :class:`ToolGateway` as ``origin="automation"``:
unattended, so anything that would need a spoken confirmation is refused when the automation is created.

Triggers: ``once`` (at), ``interval`` (seconds), ``daily`` (HH:MM, optional weekdays), ``event``
(``activation``, ``process_started``, ``process_stopped``, ``file_changed``, ``metric``).
No APScheduler and no Windows Task Scheduler: one asyncio loop inside the daemon is the whole engine.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import re
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger("jarvis.automations")

TRIGGERS = ("once", "interval", "daily", "event")
EVENTS = ("activation", "process_started", "process_stopped", "file_changed", "metric", "task_completed", "automation_completed")
NOTIFY = ("always", "on_failure", "never")
MISFIRE_GRACE = 3600.0  # a one-time task missed by more than this while Jarvis was off is reported, not run late
EVENT_POLL = 5.0
METRIC_COOLDOWN = 600.0


class AutomationError(Exception):
    """A spec that cannot be scheduled; the message is the sentence to say."""


@dataclass
class Automation:
    automation_id: str
    name: str
    trigger: dict[str, Any]
    steps: list[dict[str, Any]] = field(default_factory=list)
    description: str = ""
    enabled: bool = True
    timeout_seconds: float = 120.0
    retries: int = 0
    notify: str = "on_failure"
    created_at: float = 0.0
    last_run_at: Optional[float] = None
    last_status: str = ""
    last_detail: str = ""
    next_run_at: Optional[float] = None
    run_count: int = 0
    condition: dict[str, Any] = field(default_factory=dict)  # what must also hold when the trigger fires; {} = always

    def public(self) -> dict[str, Any]:
        return {**asdict(self), "tools": [step.get("tool") for step in self.steps], "trigger_text": describe_trigger(self.trigger)}


def describe_trigger(trigger: dict[str, Any]) -> str:
    kind = trigger.get("type")
    if kind == "once":
        return f"una vez, el {datetime.datetime.fromtimestamp(trigger['at']):%d/%m a las %H:%M}"
    if kind == "interval":
        seconds = int(trigger["seconds"])
        return f"cada {seconds // 3600} h" if seconds % 3600 == 0 else f"cada {seconds // 60} min" if seconds >= 60 else f"cada {seconds} s"
    if kind == "daily":
        days = trigger.get("days")
        names = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        return ("cada día" if not days else "cada " + ", ".join(names[d] for d in days)) + f" a las {trigger['time']}"
    event = trigger.get("event")
    if event == "metric":
        return f"cuando {trigger['metric']} supere {trigger['above']}"
    if event in ("process_started", "process_stopped"):
        return f"cuando {'arranque' if event == 'process_started' else 'se cierre'} {trigger.get('process')}"
    if event == "file_changed":
        return f"cuando cambie {trigger.get('path')}"
    if event == "task_completed":
        return "cuando termine una tarea" + (f" de {trigger['agent']}" if trigger.get("agent") else "")
    if event == "automation_completed":
        return f"cuando {'falle' if trigger.get('status') == 'failed' else 'termine'} la automatización {trigger.get('automation')}"
    return "al activarme"


def next_run(trigger: dict[str, Any], after: float, anchor: Optional[float] = None) -> Optional[float]:
    """Next due time strictly after *after* (epoch seconds), or None for event triggers and spent one-offs."""
    kind = trigger.get("type")
    if kind == "once":
        return float(trigger["at"])
    if kind == "interval":
        seconds = float(trigger["seconds"])
        base = anchor if anchor is not None else after
        return base + seconds if base + seconds > after else after + seconds
    if kind == "daily":
        hour, minute = (int(part) for part in str(trigger["time"]).split(":"))
        days = trigger.get("days") or list(range(7))
        moment = datetime.datetime.fromtimestamp(after).replace(hour=hour, minute=minute, second=0, microsecond=0)
        for offset in range(8):
            candidate = moment + datetime.timedelta(days=offset)
            if candidate.timestamp() > after and candidate.weekday() in days:
                return candidate.timestamp()
    return None


def validate_trigger(trigger: Any) -> dict[str, Any]:
    if not isinstance(trigger, dict) or trigger.get("type") not in TRIGGERS:
        raise AutomationError("No entiendo cuándo debe ejecutarse esa automatización.")
    kind = trigger["type"]
    try:
        if kind == "once":
            return {"type": kind, "at": float(trigger["at"])}
        if kind == "interval":
            seconds = float(trigger["seconds"])
            if seconds < 10:
                raise AutomationError("El intervalo mínimo es de diez segundos.")
            return {"type": kind, "seconds": seconds}
        if kind == "daily":
            hour, minute = (int(part) for part in str(trigger["time"]).split(":"))
            days = sorted({int(day) for day in trigger.get("days") or []})
            if not (0 <= hour < 24 and 0 <= minute < 60 and all(0 <= day < 7 for day in days)):
                raise ValueError
            return {"type": kind, "time": f"{hour:02d}:{minute:02d}", **({"days": days} if days else {})}
        event = trigger.get("event")
        if event not in EVENTS:
            raise ValueError
        clean: dict[str, Any] = {"type": kind, "event": event}
        if event in ("process_started", "process_stopped"):
            clean["process"] = str(trigger["process"]).lower().removesuffix(".exe")[:80]
        elif event == "file_changed":
            clean["path"] = str(trigger["path"])[:400]
        elif event == "metric":
            clean.update(metric=str(trigger["metric"])[:20], above=float(trigger["above"]))
        elif event == "task_completed":  # optional filters: which agent, how it ended
            if trigger.get("agent"):
                clean["agent"] = str(trigger["agent"])[:40]
            if trigger.get("status") in ("completed", "failed", "cancelled"):
                clean["status"] = trigger["status"]
        elif event == "automation_completed":  # a dependency: run after another automation ends
            clean["automation"] = _fold(str(trigger["automation"]))[:80]
            clean["status"] = "failed" if trigger.get("status") == "failed" else "completed"
        return clean
    except AutomationError:
        raise
    except (KeyError, TypeError, ValueError) as error:
        raise AutomationError("A esa automatización le falta un dato del disparador.") from error


def validate_condition(condition: Any) -> dict[str, Any]:
    """A guard checked when the trigger fires: a time window, a process running or not, a metric bound."""
    if not condition:
        return {}
    try:
        if set(condition) - {"between", "process_running", "process_not_running", "metric", "above", "below"}:
            raise ValueError
        clean: dict[str, Any] = {}
        if condition.get("between"):
            start, end = (f"{int(hour):02d}:{int(minute):02d}" for hour, minute in (str(part).split(":") for part in condition["between"]))
            clean["between"] = [start, end]
        for key in ("process_running", "process_not_running"):
            if condition.get(key):
                clean[key] = str(condition[key]).lower().removesuffix(".exe")[:80]
        if condition.get("metric"):
            clean["metric"] = str(condition["metric"])[:20]
            clean.update({bound: float(condition[bound]) for bound in ("above", "below") if condition.get(bound) is not None})
            if not {"above", "below"} & set(clean):
                raise ValueError
        return clean
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise AutomationError("No entiendo la condición de esa automatización.") from error


class AutomationStore:
    """SQLite (WAL): automations as JSON bodies, runs as rows with a unique slot per automation."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(
            "CREATE TABLE IF NOT EXISTS automations (automation_id TEXT PRIMARY KEY, body TEXT NOT NULL);"
            "CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, automation_id TEXT NOT NULL, slot TEXT NOT NULL,"
            " started_at REAL, finished_at REAL, status TEXT, detail TEXT, UNIQUE(automation_id, slot));"
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);")
        self._db.commit()

    def save(self, automation: Automation) -> None:
        self._db.execute("INSERT INTO automations VALUES (?, ?) ON CONFLICT(automation_id) DO UPDATE SET body = excluded.body",
                         (automation.automation_id, json.dumps(asdict(automation), ensure_ascii=False)))
        self._db.commit()

    def all(self) -> list[Automation]:
        rows = self._db.execute("SELECT body FROM automations").fetchall()
        return sorted((Automation(**json.loads(body)) for (body,) in rows), key=lambda a: a.created_at)

    def delete(self, automation_id: str) -> None:
        self._db.execute("DELETE FROM automations WHERE automation_id = ?", (automation_id,))
        self._db.execute("DELETE FROM runs WHERE automation_id = ?", (automation_id,))
        self._db.commit()

    def claim(self, automation_id: str, slot: str) -> Optional[str]:
        """Take the run for this slot, or None when it was already taken (idempotency across restarts)."""
        run_id = uuid.uuid4().hex[:12]
        cursor = self._db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, NULL, 'running', '')", (run_id, automation_id, slot, time.time()))
        self._db.commit()
        return run_id if cursor.rowcount else None

    def finish(self, run_id: str, status: str, detail: str) -> None:
        self._db.execute("UPDATE runs SET finished_at = ?, status = ?, detail = ? WHERE run_id = ?", (time.time(), status, detail[:500], run_id))
        self._db.commit()

    def interrupted(self) -> int:
        """Runs a crash left as 'running' become 'interrupted'; returns how many."""
        cursor = self._db.execute("UPDATE runs SET status = 'interrupted', finished_at = ? WHERE status = 'running'", (time.time(),))
        self._db.commit()
        return cursor.rowcount

    def history(self, automation_id: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT run_id, slot, started_at, finished_at, status, detail FROM runs WHERE automation_id = ?"
                                " ORDER BY started_at DESC LIMIT ?", (automation_id, limit)).fetchall()
        return [dict(zip(("run_id", "slot", "started_at", "finished_at", "status", "detail"), row)) for row in rows]

    def meta(self, key: str, default: str = "") -> str:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self._db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
        self._db.commit()

    def close(self) -> None:
        self._db.close()


Execute = Callable[[str, dict[str, Any]], Awaitable[Any]]


class AutomationEngine:
    """Schedules and runs automations. ``execute`` runs one gateway tool; ``validate`` vets a step at creation."""

    def __init__(self, store: AutomationStore, execute: Execute, *,
                 validate: Optional[Callable[[str, dict[str, Any]], Optional[str]]] = None,
                 publish: Optional[Callable[..., None]] = None,
                 notify: Optional[Callable[[Automation, str, str], None]] = None,
                 metrics: Optional[Callable[[], dict[str, float]]] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.store, self._execute, self._validate = store, execute, validate
        self._publish, self._notify, self._metrics, self._clock = publish, notify, metrics, clock
        self._items: dict[str, Automation] = {a.automation_id: a for a in store.all()}
        self._running: dict[str, asyncio.Task[Any]] = {}
        self._processes: Optional[set[str]] = None
        self._files: dict[str, Any] = {}
        self._above: dict[str, float] = {}  # automation id -> when its metric last fired
        self.paused = store.meta("paused") == "1"
        self.recovered = store.interrupted()
        now = self._clock()
        for automation in self._items.values():  # a restart recomputes what is due; a missed slot collapses into one run
            if automation.enabled and automation.trigger["type"] != "once" and (automation.next_run_at or 0) < now - MISFIRE_GRACE:
                automation.next_run_at = next_run(automation.trigger, now)
                store.save(automation)

    # -- management ------------------------------------------------------------------

    def _validated(self, name: str, trigger: dict[str, Any], steps: list[dict[str, Any]], *, description: str = "",
                   notify: str = "on_failure", timeout_seconds: float = 120.0, retries: int = 0, condition: Any = None,
                   own_id: str = "") -> dict[str, Any]:
        """The fields of a new or edited automation, checked; raises AutomationError with the sentence to say."""
        trigger = validate_trigger(trigger)
        name = " ".join(str(name).split())[:80]
        if not name:
            raise AutomationError("La automatización necesita un nombre.")
        if any(_fold(a.name) == _fold(name) and a.automation_id != own_id for a in self._items.values()):
            raise AutomationError(f"Ya tengo una automatización llamada {name}.")
        if notify not in NOTIFY:
            notify = "on_failure"
        clean_steps = []
        for step in steps or []:
            tool, arguments = str(step.get("tool", "")), dict(step.get("arguments") or {})
            problem = self._validate(tool, arguments) if self._validate else None
            if problem:
                raise AutomationError(problem)
            clean_steps.append({"tool": tool, "arguments": arguments})
        if not clean_steps and notify == "never":
            raise AutomationError("Esa automatización no haría nada.")
        if trigger["type"] == "once" and trigger["at"] <= self._clock():
            raise AutomationError("Esa hora ya ha pasado, señor.")
        seen, current = {_fold(name)}, trigger  # a dependency chain must end somewhere
        while current.get("event") == "automation_completed":
            parent = next((a for a in self._items.values() if _fold(a.name) == current["automation"]), None)
            if current["automation"] in seen:
                raise AutomationError("Esa dependencia cerraría un bucle entre automatizaciones.")
            if parent is None:
                raise AutomationError(f"No existe ninguna automatización llamada {current['automation']}.")
            seen.add(current["automation"])
            current = parent.trigger
        return {"name": name, "trigger": trigger, "steps": clean_steps, "description": str(description)[:300], "notify": notify,
                "timeout_seconds": min(max(float(timeout_seconds), 5.0), 3600.0), "retries": min(max(int(retries), 0), 5),
                "condition": validate_condition(condition)}

    def create(self, name: str, trigger: dict[str, Any], steps: list[dict[str, Any]], **options: Any) -> Automation:
        fields = self._validated(name, trigger, steps, **options)
        now = self._clock()
        automation = Automation(uuid.uuid4().hex[:12], created_at=now, next_run_at=next_run(fields["trigger"], now), **fields)
        self._items[automation.automation_id] = automation
        self.store.save(automation)
        self._changed()
        return automation

    def update(self, reference: str, **changes: Any) -> Automation:
        """Edit an automation in place (same id, same history); only the given fields change, all of them re-validated."""
        automation = self.find(reference)
        if automation.automation_id in self._running:
            raise AutomationError(f"{automation.name} está ejecutándose; espere a que termine para editarla.")
        current = {key: getattr(automation, key) for key in ("name", "trigger", "steps", "description", "notify", "timeout_seconds",
                                                             "retries", "condition")}
        fields = self._validated(**{**current, **{k: v for k, v in changes.items() if v is not None}}, own_id=automation.automation_id)
        for key, value in fields.items():
            setattr(automation, key, value)
        if automation.enabled:
            automation.next_run_at = next_run(automation.trigger, self._clock())
        self.store.save(automation)
        self._changed()
        return automation

    def preview(self, trigger: dict[str, Any], steps: list[dict[str, Any]], condition: Any = None) -> dict[str, Any]:
        """What an automation would do and whether it could, without creating or running anything."""
        trigger, condition = validate_trigger(trigger), validate_condition(condition)
        runs: list[float] = []
        for _ in range(3):
            at = next_run(trigger, runs[-1] if runs else self._clock())
            if at is None or at in runs:
                break
            runs.append(at)
        rows = [{"tool": str(step.get("tool", "")), "arguments": dict(step.get("arguments") or {}),
                 "problem": self._validate(str(step.get("tool", "")), dict(step.get("arguments") or {})) if self._validate else None}
                for step in steps or []]
        unmet = self._unmet(condition)
        return {"trigger_text": describe_trigger(trigger), "next_runs": runs, "steps": rows, "condition": condition,
                "condition_met_now": not unmet, "condition_detail": unmet, "runnable": all(not row["problem"] for row in rows)}

    def _unmet(self, condition: dict[str, Any]) -> str:
        """Why the condition does not hold right now, or '' when it does (or there is none)."""
        if condition.get("between"):
            start, end = condition["between"]
            now = datetime.datetime.fromtimestamp(self._clock()).strftime("%H:%M")
            if not (start <= now < end if start <= end else now >= start or now < end):  # a window may cross midnight
                return f"son las {now}, fuera de {start}-{end}"
        if condition.get("process_running") or condition.get("process_not_running"):
            names = _process_names()
            if condition.get("process_running") and condition["process_running"] not in names:
                return f"{condition['process_running']} no está en marcha"
            if condition.get("process_not_running") in names:
                return f"{condition['process_not_running']} está en marcha"
        if condition.get("metric"):
            value = (self._metrics() if self._metrics is not None else {}).get(condition["metric"])
            if value is None:
                return f"no puedo medir {condition['metric']}"
            if ("above" in condition and not value > condition["above"]) or ("below" in condition and not value < condition["below"]):
                return f"{condition['metric']} está en {value:.0f}"
        return ""

    def find(self, reference: str) -> Automation:
        wanted = _fold(reference)
        hits = [a for a in self._items.values() if a.automation_id == reference or (wanted and wanted in _fold(a.name))]
        if len(hits) != 1:
            raise AutomationError("No encuentro esa automatización." if not hits else "Hay varias automatizaciones con ese nombre; sea más preciso.")
        return hits[0]

    def set_enabled(self, reference: str, enabled: bool) -> Automation:
        automation = self.find(reference)
        automation.enabled = enabled
        if enabled:
            automation.next_run_at = next_run(automation.trigger, self._clock())
        self.store.save(automation)
        self._changed()
        return automation

    def delete(self, reference: str) -> Automation:
        automation = self.find(reference)
        self.cancel(automation.automation_id)
        del self._items[automation.automation_id]
        self.store.delete(automation.automation_id)
        self._changed()
        return automation

    def pause_all(self, paused: bool) -> None:
        """Stop or resume dispatch. Pausing does not kill running automations; :meth:`cancel_all` does."""
        self.paused = paused
        self.store.set_meta("paused", "1" if paused else "0")
        self._changed()

    def cancel(self, automation_id: str) -> bool:
        task = self._running.get(automation_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    def cancel_all(self) -> int:
        return sum(1 for automation_id in list(self._running) if self.cancel(automation_id))

    def run_now(self, reference: str) -> Automation:
        automation = self.find(reference)
        self._fire(automation, f"manual:{self._clock():.3f}", manual=True)
        return automation

    def list(self) -> list[Automation]:
        return list(self._items.values())

    def snapshot(self) -> dict[str, Any]:
        return {"paused": self.paused,
                "automations": [{**a.public(), "running": a.automation_id in self._running,
                                 "history": self.store.history(a.automation_id, 5)} for a in self._items.values()]}

    # -- dispatch --------------------------------------------------------------------

    def emit(self, event: str, **details: Any) -> int:
        """An application event (``activation``, ``task_completed``...); returns how many automations it started.

        A trigger's extra keys are filters: each must equal the event's detail of that name."""
        started = 0
        for automation in list(self._items.values()):
            trigger = automation.trigger
            if not automation.enabled:
                continue
            if trigger.get("type") == "event" and trigger.get("event") == event and all(
                    details.get(key) == value for key, value in trigger.items() if key not in ("type", "event")):
                started += self._fire(automation, f"{event}:{self._clock():.0f}")
        return started

    def tick(self) -> None:
        """Start everything that is due. Called every second; cheap when nothing is."""
        now = self._clock()
        for automation in list(self._items.values()):
            due = automation.next_run_at
            if not automation.enabled or due is None or due > now or automation.trigger["type"] == "event":
                continue
            once = automation.trigger["type"] == "once"
            if once and now - due > MISFIRE_GRACE:
                automation.enabled, automation.last_status, automation.next_run_at = False, "missed", None
                automation.last_detail = "Jarvis no estaba en marcha a esa hora."
                self.store.save(automation)
                self._changed()
                continue
            self._fire(automation, f"t:{int(due)}")
            automation.next_run_at = None if once else next_run(automation.trigger, now, anchor=due)
            if once:
                automation.enabled = False
            self.store.save(automation)

    def poll_events(self) -> None:
        """Process, folder and metric triggers, checked every few seconds only when some automation uses them."""
        wanted = [a for a in self._items.values() if a.enabled and a.trigger.get("type") == "event"]
        kinds = {a.trigger["event"] for a in wanted}
        if kinds & {"process_started", "process_stopped"}:
            current = _process_names()
            if self._processes is not None:
                for automation in wanted:
                    name, event = automation.trigger.get("process"), automation.trigger["event"]
                    if (event == "process_started" and name in current - self._processes) or \
                       (event == "process_stopped" and name in self._processes - current):
                        self._fire(automation, f"{event}:{self._clock():.0f}")
            self._processes = current
        for automation in wanted:
            trigger = automation.trigger
            if trigger["event"] == "file_changed":
                signature = _folder_signature(trigger["path"])
                previous = self._files.get(automation.automation_id)
                self._files[automation.automation_id] = signature
                if previous is not None and signature != previous:
                    self._fire(automation, f"file:{self._clock():.0f}")
            elif trigger["event"] == "metric" and self._metrics is not None:
                value = self._metrics().get(trigger["metric"])
                last = self._above.get(automation.automation_id, 0.0)
                if value is not None and value > trigger["above"] and self._clock() - last >= METRIC_COOLDOWN:
                    self._above[automation.automation_id] = self._clock()
                    self._fire(automation, f"metric:{self._clock():.0f}", detail=f"{trigger['metric']} está en {value:.0f}, por encima de {trigger['above']:.0f}")

    def _fire(self, automation: Automation, slot: str, *, manual: bool = False, detail: str = "") -> int:
        if (self.paused and not manual) or automation.automation_id in self._running:
            return 0  # paused, or its previous run is still going (concurrency policy: skip)
        run_id = self.store.claim(automation.automation_id, slot)
        if run_id is None:
            return 0  # this slot already ran, here or before a restart
        task = asyncio.ensure_future(self._run(automation, run_id, detail))
        self._running[automation.automation_id] = task
        task.add_done_callback(lambda _: self._running.pop(automation.automation_id, None))
        return 1

    async def _run(self, automation: Automation, run_id: str, detail: str) -> None:
        unmet = await asyncio.to_thread(self._unmet, automation.condition)
        if unmet:  # recorded, not a failure: nothing ran and nobody is notified
            automation.last_run_at, automation.last_status, automation.last_detail = self._clock(), "skipped", f"condición no cumplida: {unmet}"[:300]
            self.store.finish(run_id, "skipped", automation.last_detail)
            self.store.save(automation)
            self._changed()
            return
        self._event("automation.triggered", automation, run_id)
        status = "failed"
        try:
            for attempt in range(automation.retries + 1):
                try:
                    detail = await asyncio.wait_for(self._steps(automation), automation.timeout_seconds) or detail
                    status = "completed"
                    break
                except asyncio.TimeoutError:
                    detail = "tiempo agotado"
                except Exception as error:  # noqa: BLE001 - a failing step ends this attempt, never the engine
                    detail = str(error)
                if attempt < automation.retries:
                    await asyncio.sleep(min(2 ** attempt, 30))
        except asyncio.CancelledError:
            status, detail = "cancelled", "cancelada"
            raise
        finally:
            automation.last_run_at, automation.last_status, automation.last_detail = self._clock(), status, detail[:300]
            automation.run_count += 1
            self.store.finish(run_id, status, detail)
            if automation.automation_id in self._items:
                self.store.save(automation)
            self._event("automation.completed" if status == "completed" else "automation.failed", automation, run_id, detail=detail[:300])
            self._changed()
            if self._notify is not None and (automation.notify == "always" or (automation.notify == "on_failure" and status == "failed")):
                try:
                    self._notify(automation, status, detail)
                except Exception:  # noqa: BLE001 - a notification never fails a run
                    logger.debug("automation notification failed", exc_info=True)
            if status in ("completed", "failed"):  # whatever depends on this one
                self.emit("automation_completed", automation=_fold(automation.name), status=status)

    async def _steps(self, automation: Automation) -> str:
        said = ""
        for step in automation.steps:
            result = await self._execute(step["tool"], dict(step.get("arguments") or {}))
            said = str(result) if result is not None else said
            if getattr(result, "ok", True) is False:
                raise RuntimeError(said or f"{step['tool']} ha fallado")
        return said

    async def run_forever(self) -> None:
        self._changed()
        last_poll = 0.0
        while True:
            try:
                self.tick()
                if time.monotonic() - last_poll >= EVENT_POLL and not self.paused:
                    last_poll = time.monotonic()
                    await asyncio.to_thread(self.poll_events)
            except Exception:  # noqa: BLE001 - one bad automation never stops the scheduler
                logger.exception("automation tick failed")
            await asyncio.sleep(1.0)

    async def shutdown(self) -> None:
        tasks = [task for task in self._running.values() if not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.store.close()

    def _event(self, kind: str, automation: Automation, run_id: str, **fields: Any) -> None:
        if self._publish is not None:
            self._publish(kind, automation_id=automation.automation_id, automation=automation.name, run_id=run_id, **fields)

    def _changed(self) -> None:
        if self._publish is not None:
            self._publish("automations.snapshot", **self.snapshot())


def _fold(text: str) -> str:
    from jarvis.application.routing import normalize  # noqa: PLC0415

    return normalize(text)


def _process_names() -> set[str]:
    import psutil  # noqa: PLC0415

    return {(p.info.get("name") or "").lower().removesuffix(".exe") for p in psutil.process_iter(["name"])}


def _folder_signature(path: str) -> Any:
    try:
        entries = [(entry.name, entry.stat().st_mtime_ns) for entry in Path(path).iterdir()]
    except OSError:
        return None
    return (len(entries), hash(tuple(sorted(entries))))


# -- spoken requests -------------------------------------------------------------------

_DAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "sabados": 5, "domingo": 6, "domingos": 6}
_WORDS = {"un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
          "once": 11, "doce": 12, "quince": 15, "veinte": 20, "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "noventa": 90}
_N = r"(\d{1,3}|media|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")"
_MINUTES = {"media": 30, "cuarto": 15, "cinco": 5, "diez": 10, "veinte": 20, "veinticinco": 25}
_CLOCK = (r"a\s+las?\s+" + _N + r"(?:\s+(?:y\s+)?(\d{2}|" + "|".join(_MINUTES) + r"))?(?:\s+de\s+la\s+(manana|tarde|noche))?")
_TIME = r"(?:\s+" + _CLOCK + r")"
_PART = {"manana": "09:00", "tarde": "17:00", "noche": "21:00"}
_DAILY = re.compile(r"^(?:todos\s+los\s+dias|cada\s+dia|a\s+diario|diariamente|(?:cada|todas\s+las)\s+(manana|tarde|noche)s?)" + _TIME + r"?\s+(.+)$")
_WEEKLY = re.compile(r"^(?:cada|todos\s+los|los)\s+(" + "|".join(_DAYS) + r")" + _TIME + r"?\s+(.+)$")
_EVERY = re.compile(r"^cada\s+(?:" + _N + r"\s+)?(segundos?|minutos?|horas?)\s+(.+)$")
_IN = re.compile(r"^(?:dentro\s+de|en)\s+" + _N + r"\s+(segundos?|minutos?|horas?)\s+(.+)$")
_AT = re.compile(r"^(hoy\s+|manana\s+)?" + _CLOCK + r"\s+(.+)$")
_ON_WAKE = re.compile(r"^(?:cuando|cada\s+vez\s+que|siempre\s+que)\s+(?:me\s+|te\s+)?(?:actives?|despiert[eo]s?|llame)\s+(.+)$|^al\s+activarte\s+(.+)$")
_REMIND_FIRST = re.compile(r"^(?:avisame|recuerdame|notificame)\s+(?=dentro\s+de\s|en\s+(?:\d|un|una|media|dos|tres|cinco|diez|quince|veinte|treinta)"
                           r"|a\s+las?\s|manana\s+a\s+las?\s|hoy\s+a\s+las?\s|cada\s|todos\s+los\s)")  # «recuérdame a las 6 que…»
_REMIND = re.compile(r"^(?:avisame|recuerdame|dime|notificame)\s+(?:de\s+que\s+|que\s+|de\s+)?(.+)$")
_METRIC_NAMES = {"temperatura de la gpu": "gpu_temp", "temperatura de la grafica": "gpu_temp", "temperatura": "gpu_temp", "gpu": "gpu",
                 "grafica": "gpu", "cpu": "cpu", "procesador": "cpu", "memoria": "ram", "ram": "ram", "disco": "disk"}
_METRIC = re.compile(r"^(?:avisame|notificame|dime)\s+(?:si|cuando)\s+(?:la\s+|el\s+)?(" + "|".join(sorted(_METRIC_NAMES, key=len, reverse=True))
                     + r")\s+(?:supere|supera|pase\s+de|pasa\s+de|llegue\s+a|llega\s+a|este\s+por\s+encima\s+de|sube\s+de|suba\s+de)(?:\s+los|\s+el)?\s+(\d{1,3})")
_PROCESS = re.compile(r"^(?:avisame|notificame|dime)\s+(?:si|cuando)\s+(?:se\s+)?(cierre|cierra|caiga|cae|pare|para|termine|termina|abra|abre|arranque|arranca)"
                      r"\s+(?:el\s+|la\s+)?(?:proceso\s+|programa\s+|servicio\s+)?([\w.-]{2,40})$")
_UNIT = {"segundo": 1, "minuto": 60, "hora": 3600}


def _number(text: Optional[str]) -> float:
    return 1.0 if text is None else 0.5 if text == "media" else float(text) if text.isdigit() else float(_WORDS[text])


def _clock_time(hour: Optional[str], minute: Optional[str], part: Optional[str], default: str = "09:00") -> str:
    if hour is None:
        return _PART.get(part or "", default)
    h = int(_number(hour))
    m = _MINUTES.get(minute or "", int(minute) if minute and minute.isdigit() else 0)
    if part in ("tarde", "noche") and h < 12:
        h += 12
    if hour == "media" or not (0 <= h < 24 and 0 <= m < 60):
        raise AutomationError("Esa hora no existe, señor.")
    return f"{h:02d}:{m:02d}"


def _notice(message: str) -> list[dict[str, Any]]:
    return [{"tool": "notify", "arguments": {"message": message}}]


def parse_automation(text: str, classify: Callable[[str], Any], now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """«cada viernes a las 18 ordena la carpeta descargas» -> an ``automation_create`` spec, or None.

    The order after the schedule must be a reminder («avísame de…») or one Jarvis already executes
    deterministically (*classify* returns its tool call); anything else is left for the planner, so a schedule
    never wraps an order nobody understood. An hour without «de la tarde» is read on the 24-hour clock for
    repeating schedules, and as its next occurrence for one-off ones.
    """
    said = re.sub(r"^jarvis\s+", "", _fold(text))
    now = time.time() if now is None else now
    name = text.strip()[:80]
    reminder = _REMIND_FIRST.match(said)
    if reminder:
        said = said[reminder.end():]
    trigger: Optional[dict[str, Any]] = None
    order = ""
    try:
        if match := _METRIC.match(said):
            return {"name": name, "trigger": {"type": "event", "event": "metric", "metric": _METRIC_NAMES[match.group(1)], "above": float(match.group(2))},
                    "steps": _notice(f"Señor, {match.group(1)} ha superado {match.group(2)}."), "notify": "on_failure"}
        if match := _PROCESS.match(said):
            started = match.group(1) in ("abra", "abre", "arranque", "arranca")
            return {"name": name, "trigger": {"type": "event", "event": "process_started" if started else "process_stopped", "process": match.group(2)},
                    "steps": _notice(f"Señor, {match.group(2)} {'ha arrancado' if started else 'se ha cerrado'}."), "notify": "on_failure"}
        if match := _DAILY.match(said):
            trigger, order = {"type": "daily", "time": _clock_time(match.group(2), match.group(3), match.group(4) or match.group(1))}, match.group(5)
        elif match := _WEEKLY.match(said):
            trigger = {"type": "daily", "time": _clock_time(match.group(2), match.group(3), match.group(4)), "days": [_DAYS[match.group(1)]]}
            order = match.group(5)
        elif match := _EVERY.match(said):
            trigger, order = {"type": "interval", "seconds": _number(match.group(1)) * _UNIT[match.group(2).rstrip("s")]}, match.group(3)
        elif match := _IN.match(said):
            trigger, order = {"type": "once", "at": now + _number(match.group(1)) * _UNIT[match.group(2).rstrip("s")]}, match.group(3)
        elif match := _ON_WAKE.match(said):
            trigger, order = {"type": "event", "event": "activation"}, match.group(1) or match.group(2)
        elif match := _AT.match(said):
            hour, minute = (int(part) for part in _clock_time(match.group(2), match.group(3), match.group(4)).split(":"))
            day = datetime.datetime.fromtimestamp(now).replace(minute=minute, second=0, microsecond=0)
            if match.group(1) and match.group(1).startswith("manana"):
                day += datetime.timedelta(days=1)
            hours = [hour] if match.group(4) or hour >= 12 else [hour, hour + 12]  # «a las 6» said at 15:00 is 18:00
            moments = [day.replace(hour=h) for h in hours] + [day.replace(hour=hour) + datetime.timedelta(days=1)]
            trigger, order = {"type": "once", "at": next(m.timestamp() for m in moments if m.timestamp() > now)}, match.group(5)
    except AutomationError:
        return None
    if trigger is None:
        return None
    order = re.sub(r"^(?:que\s+|quiero\s+que\s+)", "", order.strip())
    if reminder:
        message = re.sub(r"^(?:de\s+que\s+|que\s+|de\s+)", "", order)
        return {"name": name, "trigger": trigger, "steps": _notice(f"Señor, le recuerdo: {message}."), "notify": "on_failure"}
    if match := _REMIND.match(order):
        return {"name": name, "trigger": trigger, "steps": _notice(f"Señor, le recuerdo: {match.group(1)}."), "notify": "on_failure"}
    command = classify(order)
    if command is None or command.name in ("automation_create", "automation_control", "stop", "repeat", "sleep", "procedure"):
        return None
    return {"name": name, "trigger": trigger, "steps": [{"tool": command.name, "arguments": dict(command.arguments)}], "notify": "on_failure"}
