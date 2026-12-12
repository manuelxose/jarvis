"""Runtime supervision: the derived state, bounded loop restarts and the daemon watchdog."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.application.supervision import EXIT_RESTART, RUNTIME_STATES, LoopSupervisor, derive_state, watchdog  # noqa: E402


class DerivedStateTest(unittest.TestCase):
    def test_every_state_is_reachable_and_the_stop_outranks_work(self) -> None:
        flags = ("shutting_down", "halted", "starting", "recovering", "executing", "paused", "degraded")
        reached = {derive_state(**{flag: True}) for flag in flags} | {derive_state()}
        self.assertEqual(reached, set(RUNTIME_STATES) - {"OFFLINE"})  # OFFLINE belongs to clients with no daemon
        self.assertEqual(derive_state(halted=True, executing=True, degraded=True), "EMERGENCY_STOP")
        self.assertEqual(derive_state(executing=True, degraded=True), "EXECUTING")
        self.assertEqual(derive_state(shutting_down=True, halted=True), "SHUTTING_DOWN")


class LoopSupervisorTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_crashing_loop_is_restarted_then_given_up_on(self) -> None:
        supervisor = LoopSupervisor(restarts=2, backoff=0.001)
        runs = {"flaky": 0, "broken": 0}

        async def flaky() -> None:
            runs["flaky"] += 1
            if runs["flaky"] < 3:
                raise RuntimeError("boom")
            await asyncio.sleep(60)

        async def broken() -> None:
            runs["broken"] += 1
            raise RuntimeError("siempre")

        healthy, dead = supervisor.run("flaky", flaky), supervisor.run("broken", broken)
        await dead
        self.assertEqual(runs["broken"], 3)  # the first run and two restarts, never more
        self.assertEqual(supervisor.failed, ["broken"])
        self.assertIn("siempre", supervisor.health["broken"]["detail"])
        await asyncio.sleep(0.05)
        self.assertEqual((supervisor.health["flaky"]["status"], supervisor.health["flaky"]["restarts"]), ("running", 2))
        healthy.cancel()
        await asyncio.gather(healthy, return_exceptions=True)
        self.assertEqual(supervisor.health["flaky"]["status"], "stopped")


class WatchdogTest(unittest.TestCase):
    def _run(self, codes: list[int], **kwargs) -> tuple[int, int, list[int]]:
        remaining, gave_up = list(codes), []
        code = watchdog(lambda: remaining.pop(0), sleep=lambda _s: None, on_give_up=gave_up.append, **kwargs)
        return code, len(codes) - len(remaining), gave_up

    def test_a_crash_restarts_the_daemon_and_a_clean_quit_or_duplicate_ends_it(self) -> None:
        self.assertEqual(self._run([1, 0]), (0, 2, []))
        self.assertEqual(self._run([3, 0]), (3, 1, []))  # another daemon owns the port: do not fight it
        self.assertEqual(self._run([EXIT_RESTART, EXIT_RESTART, EXIT_RESTART, EXIT_RESTART, EXIT_RESTART, 0]), (0, 6, []))

    def test_a_crash_loop_is_bounded(self) -> None:
        self.assertEqual(self._run([1, 1, 1, 1, 1, 1, 0]), (1, 4, [1]))  # three restarts in the window, then stop
        ticks = iter(range(0, 100_000, 700))  # crashes further apart than the window never add up
        self.assertEqual(self._run([1] * 8 + [0], clock=lambda: next(ticks)), (0, 9, []))


if __name__ == "__main__":
    unittest.main()
