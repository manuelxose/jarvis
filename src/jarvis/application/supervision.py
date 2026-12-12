"""The runtime supervisor's three small pieces: the explicit state, loop restarts, and the daemon watchdog.

The sentinel (``apps/daemon.py``) is the one authority; this module holds the parts of it that are pure enough
to test without audio or a daemon:

- :func:`derive_state` turns facts read from the real subsystems into one of :data:`RUNTIME_STATES`. Nothing here
  is set by hand, so the interface can never show a state the backend is not in.
- :class:`LoopSupervisor` keeps the daemon's long-running loops alive with a bounded restart policy.
- :func:`watchdog` restarts a daemon process that died abnormally, a bounded number of times.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger("jarvis.supervision")

# OFFLINE is what a client reports when no daemon answers; the daemon itself is never in it.
RUNTIME_STATES = ("OFFLINE", "STARTING", "READY", "DEGRADED", "EXECUTING", "PAUSED", "EMERGENCY_STOP", "RECOVERING", "SHUTTING_DOWN")

EXIT_CLEAN, EXIT_DUPLICATE, EXIT_RESTART = 0, 3, 75  # 75: restart asked by the owner, not a crash


def derive_state(*, shutting_down: bool = False, halted: bool = False, starting: bool = False, recovering: bool = False,
                 executing: bool = False, paused: bool = False, degraded: bool = False) -> str:
    """One state from the facts, most safety-relevant first (a stop outranks everything except leaving)."""
    for flag, state in ((shutting_down, "SHUTTING_DOWN"), (halted, "EMERGENCY_STOP"), (starting, "STARTING"),
                        (recovering, "RECOVERING"), (executing, "EXECUTING"), (paused, "PAUSED"), (degraded, "DEGRADED")):
        if flag:
            return state
    return "READY"


class LoopSupervisor:
    """Run named long-lived coroutines; a crashed one restarts with backoff, at most *restarts* times per *window*."""

    def __init__(self, *, restarts: int = 3, window: float = 300.0, backoff: float = 1.0) -> None:
        self._restarts, self._window, self._backoff = restarts, window, backoff
        self.health: dict[str, dict[str, Any]] = {}

    def run(self, name: str, factory: Callable[[], Awaitable[Any]]) -> "asyncio.Task[None]":
        self.health[name] = {"status": "running", "restarts": 0, "detail": ""}
        return asyncio.ensure_future(self._keep(name, factory))

    async def _keep(self, name: str, factory: Callable[[], Awaitable[Any]]) -> None:
        crashes: deque[float] = deque()
        entry = self.health[name]
        while True:
            try:
                await factory()
                entry.update(status="stopped", detail="")
                return
            except asyncio.CancelledError:
                entry.update(status="stopped")
                raise
            except Exception as error:  # noqa: BLE001 - the whole point: a loop that dies is noticed and restarted
                logger.exception("supervised loop %s crashed", name)
                now = time.monotonic()
                crashes.append(now)
                while crashes and now - crashes[0] > self._window:
                    crashes.popleft()
                detail = f"{type(error).__name__}: {str(error)[:160]}"
                if len(crashes) > self._restarts:
                    entry.update(status="failed", detail=f"detenido tras {len(crashes)} fallos: {detail}")
                    return
                entry.update(status="restarting", restarts=entry["restarts"] + 1, detail=detail)
                await asyncio.sleep(self._backoff * 2 ** (len(crashes) - 1))
                entry.update(status="running")

    @property
    def restarting(self) -> list[str]:
        return [name for name, entry in self.health.items() if entry["status"] == "restarting"]

    @property
    def failed(self) -> list[str]:
        return [name for name, entry in self.health.items() if entry["status"] == "failed"]


def watchdog(run_child: Callable[[], int], *, restarts: int = 3, window: float = 600.0, sleep: Callable[[float], None] = time.sleep,
             clock: Callable[[], float] = time.monotonic, on_give_up: Optional[Callable[[int], None]] = None) -> int:
    """Run the daemon until it ends on purpose; restart it after a crash, at most *restarts* times per *window*.

    A clean quit and «another daemon already owns the port» end the watchdog; an owner-requested restart starts a
    fresh daemon at once and does not count as a crash.
    """
    crashes: deque[float] = deque()
    while True:
        code = run_child()
        if code in (EXIT_CLEAN, EXIT_DUPLICATE):
            return code
        if code == EXIT_RESTART:
            continue
        now = clock()
        crashes.append(now)
        while crashes and now - crashes[0] > window:
            crashes.popleft()
        if len(crashes) > restarts:
            logger.error("daemon crashed %d times in %.0f s (last exit %s); giving up", len(crashes), window, code)
            if on_give_up is not None:
                on_give_up(code)
            return code
        logger.warning("daemon exited with %s; restart %d of %d", code, len(crashes), restarts)
        sleep(min(2.0 * 2 ** (len(crashes) - 1), 30.0))
