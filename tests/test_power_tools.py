"""Phase D tools: authorization by action, honest verification, and the hidden-power-plan way back. No hardware is touched."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.tools import power  # noqa: E402
from jarvis.adapters.tools.gateway import Halt, Risk, ToolGateway  # noqa: E402
from jarvis.core.contracts import TurnContext  # noqa: E402
from jarvis.core.errors import ToolPermissionDenied  # noqa: E402

BALANCED = {"guid": "381b4222-f694-41f0-9685-ff5bb260df2e", "name": "Equilibrado"}
CUSTOM = {"guid": "8ae61178-2c55-43f2-afb2-f83725823657", "name": "Rendimiento propio"}


class PowerToolsTest(unittest.IsolatedAsyncioTestCase):
    async def test_disruptive_power_actions_are_never_unattended_and_shutdown_always_asks(self) -> None:
        done: list[tuple[str, int]] = []
        tool = power.PowerActionTool(act=lambda action, delay: done.append((action, delay)) or True)
        asked: list[str] = []

        async def confirm(name, arguments, context) -> bool:
            asked.append(arguments["action"])
            return arguments["action"] == "shutdown"

        owner = ToolGateway([tool, power.RadioTool()], halt=Halt(), confirmer=confirm)
        unattended = ToolGateway([tool, power.RadioTool()], halt=Halt())
        self.assertEqual([tool.risk_for({"action": a}) for a in ("lock", "sleep", "restart", "shutdown")],
                         [Risk.REVERSIBLE, Risk.MEDIUM, Risk.HIGH_RISK, Risk.HIGH_RISK])
        for action in ("sleep", "hibernate", "restart", "shutdown"):
            self.assertIn("confirmación", unattended.preflight("power_action", {"action": action}, origin="automation"))
            with self.assertRaises(ToolPermissionDenied):
                await unattended.execute("power_action", {"action": action}, TurnContext.fresh("t"), origin="remote")
        self.assertIn("confirmación", unattended.preflight("radio", {"action": "off", "kind": "wifi"}, origin="automation"))
        self.assertIsNone(unattended.preflight("radio", {"action": "status"}, origin="automation"))
        self.assertEqual(done, [])
        with mock.patch.object(power, "_IS_WINDOWS", True):
            await owner.execute("power_action", {"action": "lock"}, TurnContext.fresh("t"))
            result = await owner.execute("power_action", {"action": "shutdown"}, TurnContext.fresh("t"))
            await owner.execute("power_action", {"action": "shutdown"}, TurnContext.fresh("t"))  # asked again: never cached
        self.assertEqual(asked, ["shutdown", "shutdown"])
        self.assertEqual(done, [("lock", 30), ("shutdown", 30), ("shutdown", 30)])
        self.assertIn("cancela", str(result))

    async def test_a_plan_hidden_by_windows_after_a_switch_can_still_be_restored(self) -> None:
        state = {"active": CUSTOM["guid"]}

        def listed() -> list[dict]:  # Modern Standby: with Balanced active, the custom plan disappears from the list
            plans = [BALANCED] if state["active"] == BALANCED["guid"] else [BALANCED, CUSTOM]
            return [{**plan, "active": plan["guid"] == state["active"]} for plan in plans]

        def run(argv, timeout=15.0):
            state["active"] = argv[-1]
            return 0, ""

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(power, "power_plans", listed), \
                mock.patch.object(power, "_oem", run), mock.patch.object(power, "_IS_WINDOWS", True):
            tool = power.PowerPlanTool(Path(tmp) / "power-plans.json")
            context = TurnContext.fresh("t")
            self.assertTrue((await tool.execute({"action": "set", "name": "equilibrado"}, context)).ok)
            again = power.PowerPlanTool(Path(tmp) / "power-plans.json")  # "after a daemon restart"
            back = await again.execute({"action": "set", "name": "rendimiento"}, context)
            self.assertTrue(back.ok, str(back))
            self.assertEqual(back.verification, {"active": CUSTOM["name"]})
            self.assertFalse((await again.execute({"action": "set", "name": "no existe"}, context)).ok)

    async def test_a_change_the_hardware_did_not_take_is_reported_as_a_failure(self) -> None:
        with mock.patch.object(power, "_IS_WINDOWS", True):
            with mock.patch.object(power, "brightness", lambda level=None: [{"monitor": "panel", "kind": "internal", "level": 70}]):
                result = await power.BrightnessTool().execute({"action": "set", "level": 30}, TurnContext.fresh("t"))
            self.assertFalse(result.ok)
            self.assertEqual(result.verification, {"read_back": [70]})
            with mock.patch.object(power, "brightness", lambda level=None: []):
                unsupported = await power.BrightnessTool().execute({"action": "get"}, TurnContext.fresh("t"))
            self.assertFalse(unsupported.ok)
            self.assertFalse(unsupported.data["supported"])
            with mock.patch.object(power, "radios", lambda kind="", state="": ([{"kind": "WiFi", "name": "Wi-Fi", "state": "On"}], "DeniedByUser")):
                denied = await power.RadioTool().execute({"action": "off", "kind": "wifi"}, TurnContext.fresh("t"))
            self.assertFalse(denied.ok)
            self.assertIn("DeniedByUser", str(denied))


if __name__ == "__main__":
    unittest.main()
