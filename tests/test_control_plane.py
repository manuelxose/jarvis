"""Control plane (JARVIS-C02..C11): emergency stop, registry, automations, procedures, remote access, spoken forms."""

from __future__ import annotations

import asyncio
import datetime
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.tools.control import EmergencyControl, EmergencyResumeTool, EmergencyStopTool, ProcedureTool  # noqa: E402
from jarvis.adapters.tools.gateway import Halt, Risk, Tool, ToolGateway, ToolResult  # noqa: E402
from jarvis.adapters.tools.uia import parse_chord  # noqa: E402
from jarvis.application.automations import AutomationEngine, AutomationError, AutomationStore, next_run, parse_automation  # noqa: E402
from jarvis.application.procedures import ProcedureStore  # noqa: E402
from jarvis.application.remote_access import RemoteAccess, signed_request  # noqa: E402
from jarvis.application.remote_contract import ContractError  # noqa: E402
from jarvis.application.routing import FastCommandClassifier  # noqa: E402
from jarvis.core.contracts import TurnContext  # noqa: E402
from jarvis.core.errors import ToolPermissionDenied  # noqa: E402


class _Echo(Tool):
    name, description, risk = "echo", "Echo.", Risk.REVERSIBLE
    input_schema = {"text": {"type": "string"}}

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def execute(self, arguments, context):
        self.calls.append(dict(arguments))
        return ToolResult(arguments.get("text", "ok"))


class _Slow(Tool):
    name, description, risk, input_schema = "slow", "Sleeps.", Risk.REVERSIBLE, {}

    async def execute(self, arguments, context):
        await asyncio.sleep(30)


class _Wipe(Tool):
    name, description, risk, input_schema = "wipe", "Destroys.", Risk.HIGH_RISK, {}

    async def execute(self, arguments, context):
        return ToolResult("gone")


def _gateway(*tools: Tool, halt: Halt | None = None, **kwargs) -> ToolGateway:
    return ToolGateway(list(tools), halt=halt or Halt(), **kwargs)


class GatewayControlTest(unittest.IsolatedAsyncioTestCase):
    async def test_emergency_stop_cancels_running_work_and_blocks_dispatch_until_resumed(self) -> None:
        halt = Halt()
        echo = _Echo()
        gateway = _gateway(echo, _Slow(), halt=halt)
        events: list[dict] = []
        control = EmergencyControl(halt=halt, publish=lambda kind, **fields: events.append({"name": kind, **fields}))
        gateway.register(EmergencyStopTool(control))
        gateway.register(EmergencyResumeTool(control))
        running = asyncio.ensure_future(gateway.execute("slow", {}, TurnContext.fresh("t")))
        await asyncio.sleep(0.05)
        started = time.monotonic()
        result = await gateway.execute("emergency_stop", {}, TurnContext.fresh("t"))
        self.assertLess(time.monotonic() - started, 0.25)  # C11: cancellation acknowledged in under 250 ms
        self.assertEqual(result.data["cancelled"]["operations"], 1)
        self.assertEqual(result.data["uninterruptible"], [])
        with self.assertRaises(asyncio.CancelledError):
            await running
        with self.assertRaises(ToolPermissionDenied):
            await gateway.execute("echo", {"text": "hola"}, TurnContext.fresh("t"))
        self.assertEqual(echo.calls, [])
        await gateway.execute("emergency_resume", {}, TurnContext.fresh("t"))
        self.assertEqual(str(await gateway.execute("echo", {"text": "hola"}, TurnContext.fresh("t"))), "hola")
        self.assertEqual([event["name"] for event in events], ["emergency.stop", "emergency.released"])

    async def test_an_agent_cannot_lift_the_emergency_stop(self) -> None:
        halt = Halt()
        control = EmergencyControl(halt=halt)
        gateway = _gateway(EmergencyResumeTool(control), halt=halt)
        halt.engage("test")
        with self.assertRaises(ToolPermissionDenied):  # MEDIUM without paths from an agent needs a confirmer; there is none
            await gateway.execute("emergency_resume", {}, TurnContext.fresh("t"), origin="agent")
        self.assertTrue(halt.engaged)

    async def test_emergency_stop_survives_a_restart_and_only_an_explicit_resume_lifts_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "emergency-stop.json"
            first = Halt()
            self.assertFalse(first.attach(path))
            await EmergencyControl(halt=first).stop("hotkey")
            self.assertTrue(path.exists())

            class _Tasks:  # the scheduler's stop surface
                hold = False
                def release(self) -> None: self.hold = False

            second, tasks, echo = Halt(), _Tasks(), _Echo()  # "the next process"
            self.assertTrue(second.attach(path))
            control = EmergencyControl(halt=second, tasks=tasks)
            gateway = _gateway(echo, halt=second)
            self.assertTrue(control.restore())
            self.assertTrue(tasks.hold)  # nothing interrupted is resumed on its own
            with self.assertRaises(ToolPermissionDenied):
                await gateway.execute("echo", {}, TurnContext.fresh("t"), origin="remote")
            self.assertTrue(control.resume("cli"))
            self.assertFalse(path.exists() or tasks.hold)
            self.assertFalse(Halt().attach(path))  # and the release survives a restart too

    def test_a_corrupted_stop_record_fails_closed_and_concurrent_stops_leave_a_readable_one(self) -> None:
        import threading  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "emergency-stop.json"
            path.write_text('{"reason": "parada', encoding="utf-8")  # truncated by a crash
            halt = Halt()
            self.assertTrue(halt.attach(path))
            self.assertIn("ilegible", halt.reason)
            halt.release()
            workers = [threading.Thread(target=halt.engage, args=(f"hilo {n}",)) for n in range(8)]
            workers += [threading.Thread(target=halt.release) for _ in range(4)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()
            halt.engage("final")  # whatever the interleaving, the last word is on disk and intact
            again = Halt()
            self.assertTrue(again.attach(path))
            self.assertEqual(again.reason, "final")

    async def test_registry_and_tool_events_share_an_execution_id(self) -> None:
        gateway = _gateway(_Echo(), _Wipe())
        seen: list[tuple[str, dict]] = []
        gateway.observers.append(lambda kind, record, arguments: seen.append((kind, record)))
        await gateway.execute("echo", {"text": "x"}, TurnContext.fresh("t"))
        self.assertEqual([kind for kind, _ in seen], ["tool.started", "tool.completed"])
        self.assertEqual(seen[0][1]["execution_id"], seen[1][1]["execution_id"])
        self.assertNotIn("text", seen[0][1])  # arguments never travel in the event
        rows = {row["id"]: row for row in gateway.definitions()}
        self.assertEqual((rows["echo"]["riskLevel"], rows["wipe"]["riskLevel"]), (2, 4))
        self.assertTrue(rows["echo"]["availability"])

    def test_preflight_refuses_what_could_not_run_unattended(self) -> None:
        gateway = _gateway(_Echo(), _Wipe())
        self.assertIsNone(gateway.preflight("echo", {"text": "x"}, origin="automation"))
        self.assertIn("confirmación", gateway.preflight("wipe", {}, origin="automation"))
        self.assertIn("ninguna herramienta", gateway.preflight("nope", {}, origin="automation"))
        self.assertIn("no son válidos", gateway.preflight("echo", {"text": 3}, origin="automation"))

    def test_keyboard_chords(self) -> None:
        self.assertEqual(parse_chord("ctrl+s"), [0x11, ord("S")])
        with self.assertRaises(ValueError):
            parse_chord("ctrl+nosuchkey")


async def _settle(engine: AutomationEngine) -> None:
    await asyncio.gather(*list(engine._running.values()), return_exceptions=True)


class AutomationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "automations.db"
        self.now = 1_800_000_000.0
        self.calls: list[tuple[str, dict]] = []

    def engine(self, **kwargs) -> AutomationEngine:
        async def execute(tool: str, arguments: dict) -> ToolResult:
            self.calls.append((tool, arguments))
            if tool == "fail":
                return ToolResult("no pude", ok=False)
            return ToolResult("hecho")

        engine = AutomationEngine(AutomationStore(self.path), execute, clock=lambda: self.now, **kwargs)
        self.addCleanup(engine.store.close)
        return engine

    def test_a_slot_is_claimed_once_even_by_a_second_process(self) -> None:
        first, second = AutomationStore(self.path), AutomationStore(self.path)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.assertIsNotNone(first.claim("a1", "t:100"))
        self.assertIsNone(second.claim("a1", "t:100"))
        self.assertIsNotNone(second.claim("a1", "t:200"))

    def test_next_run(self) -> None:
        base = datetime.datetime(2026, 12, 11, 10, 0).timestamp()  # a Friday
        daily = next_run({"type": "daily", "time": "09:00"}, base)
        self.assertEqual(datetime.datetime.fromtimestamp(daily), datetime.datetime(2026, 12, 12, 9, 0))
        monday = next_run({"type": "daily", "time": "18:30", "days": [0]}, base)
        self.assertEqual(datetime.datetime.fromtimestamp(monday), datetime.datetime(2026, 12, 14, 18, 30))
        self.assertEqual(next_run({"type": "interval", "seconds": 60}, base, anchor=base - 600), base + 60)  # missed slots collapse

    async def test_due_automation_runs_once_and_survives_a_restart(self) -> None:
        events: list[str] = []
        engine = self.engine(publish=lambda kind, **fields: events.append(kind))
        engine.create("pulso", {"type": "interval", "seconds": 60}, [{"tool": "echo", "arguments": {"text": "x"}}])
        engine.tick()
        self.assertEqual(self.calls, [])  # not due yet
        self.now += 61
        engine.tick()
        engine.tick()  # the same slot again: nothing new
        await _settle(engine)
        self.assertEqual(self.calls, [("echo", {"text": "x"})])
        self.assertIn("automation.completed", events)
        engine.store.close()
        restarted = self.engine()  # same database: the automation and its history are still there
        automation = restarted.list()[0]
        self.assertEqual((automation.name, automation.last_status, automation.run_count), ("pulso", "completed", 1))
        restarted.tick()
        await _settle(restarted)
        self.assertEqual(len(self.calls), 1)  # the slot that already ran does not run again after the restart
        self.now += 60
        restarted.tick()
        await _settle(restarted)
        self.assertEqual(len(self.calls), 2)

    async def test_conditions_dependencies_task_events_preview_and_edit(self) -> None:
        engine = self.engine(validate=lambda tool, arguments: "run_command necesita confirmación" if tool == "run_command" else None)
        step = lambda text: [{"tool": "echo", "arguments": {"text": text}}]  # noqa: E731
        # a condition that does not hold skips the run: recorded, nothing executed, nobody notified
        engine.create("nocturna", {"type": "interval", "seconds": 60}, step("noche"), condition={"between": ["00:00", "00:01"]})
        self.now = datetime.datetime(2027, 1, 15, 12, 0).timestamp()
        engine.find("nocturna").next_run_at = self.now - 1
        engine.tick()
        await asyncio.sleep(0.05)
        await _settle(engine)
        self.assertEqual((self.calls, engine.find("nocturna").last_status), ([], "skipped"))
        with self.assertRaises(AutomationError):
            engine.create("mala", {"type": "interval", "seconds": 60}, step("x"), condition={"luna": "llena"})
        # a dependency: «después» runs when «primera» completes, and only then
        engine.create("primera", {"type": "interval", "seconds": 3600}, step("1"))
        engine.create("después", {"type": "event", "event": "automation_completed", "automation": "Primera"}, step("2"))
        with self.assertRaises(AutomationError):  # a loop is refused at edit time
            engine.update("primera", trigger={"type": "event", "event": "automation_completed", "automation": "después"})
        with self.assertRaises(AutomationError):
            engine.create("huérfana", {"type": "event", "event": "automation_completed", "automation": "no existe"}, step("x"))
        engine.run_now("primera")
        for _ in range(3):
            await asyncio.sleep(0.02)
            await _settle(engine)
        self.assertEqual([arguments["text"] for _, arguments in self.calls], ["1", "2"])
        # an agent task ending is an event; the trigger's keys filter it
        engine.create("tras codex", {"type": "event", "event": "task_completed", "agent": "codex", "status": "completed"}, step("3"))
        self.assertEqual(engine.emit("task_completed", agent="claude", status="completed"), 0)
        self.assertEqual(engine.emit("task_completed", agent="codex", status="failed"), 0)
        self.assertEqual(engine.emit("task_completed", agent="codex", status="completed"), 1)
        await _settle(engine)
        # preview: when, and whether each step could run unattended; nothing is created or executed
        before = len(self.calls)
        plan = engine.preview({"type": "daily", "time": "09:00"}, [{"tool": "run_command", "arguments": {"command": "dir"}}, *step("ok")])
        self.assertEqual((len(plan["next_runs"]), plan["runnable"], plan["steps"][0]["problem"] is not None, plan["steps"][1]["problem"]),
                         (3, False, True, None))
        self.assertEqual((len(self.calls), len(engine.list())), (before, 4))
        # edit in place: same id and history, re-validated
        edited = engine.update("nocturna", name="diurna", condition={}, retries=2)
        self.assertEqual((edited.name, edited.condition, edited.retries, edited.automation_id), ("diurna", {}, 2, engine.find("diurna").automation_id))
        with self.assertRaises(AutomationError):
            engine.update("diurna", steps=[{"tool": "run_command", "arguments": {}}])

    async def test_failure_is_recorded_and_notified_and_pause_stops_dispatch(self) -> None:
        notices: list[tuple[str, str]] = []
        engine = self.engine(notify=lambda automation, status, detail: notices.append((status, detail)))
        engine.create("rota", {"type": "interval", "seconds": 60}, [{"tool": "fail", "arguments": {}}])
        self.now += 61
        engine.tick()
        await _settle(engine)
        self.assertEqual(notices, [("failed", "no pude")])
        engine.pause_all(True)
        self.now += 60
        engine.tick()
        await _settle(engine)
        self.assertEqual(len(self.calls), 1)

    def test_creation_refuses_bad_specs(self) -> None:
        engine = self.engine(validate=lambda tool, arguments: "No puedo dejar programado eso." if tool == "wipe" else None)
        with self.assertRaises(AutomationError):
            engine.create("peligro", {"type": "interval", "seconds": 60}, [{"tool": "wipe", "arguments": {}}])
        with self.assertRaises(AutomationError):
            engine.create("rápida", {"type": "interval", "seconds": 1}, [{"tool": "echo", "arguments": {}}])
        with self.assertRaises(AutomationError):
            engine.create("pasada", {"type": "once", "at": self.now - 5}, [{"tool": "echo", "arguments": {}}])
        self.assertEqual(engine.list(), [])

    def test_spoken_schedules(self) -> None:
        classify = lambda order: FastCommandClassifier()._pattern(order, anchored=True)  # noqa: E731
        now = datetime.datetime(2026, 12, 11, 15, 0).timestamp()
        daily = parse_automation("Cada día a las 9 abre Spotify", classify, now)
        self.assertEqual(daily["trigger"], {"type": "daily", "time": "09:00"})
        self.assertEqual(daily["steps"], [{"tool": "open_application", "arguments": {"application": "spotify"}}])
        weekly = parse_automation("cada viernes a las 6 y media de la tarde ordena descargas", classify, now)
        self.assertEqual(weekly["trigger"], {"type": "daily", "time": "18:30", "days": [4]})
        once = parse_automation("recuérdame a las seis que llame a Juan", classify, now)  # said at 15:00: today at 18:00
        self.assertEqual(datetime.datetime.fromtimestamp(once["trigger"]["at"]), datetime.datetime(2026, 12, 11, 18, 0))
        self.assertEqual(once["steps"][0]["tool"], "notify")
        soon = parse_automation("dentro de media hora avísame de sacar la pizza", classify, now)
        self.assertEqual(soon["trigger"]["at"], now + 1800)
        alert = parse_automation("avísame si la temperatura de la GPU supera los 80", classify, now)
        self.assertEqual(alert["trigger"], {"type": "event", "event": "metric", "metric": "gpu_temp", "above": 80.0})
        # A schedule never wraps an order nobody understood, and ordinary sentences are not schedules.
        self.assertIsNone(parse_automation("cada día me cuesta más abrir el correo", classify, now))
        self.assertIsNone(parse_automation("a las 5 tengo reunión", classify, now))
        self.assertIsNone(parse_automation("abre spotify", classify, now))


class ProcedureTest(unittest.IsolatedAsyncioTestCase):
    async def test_learn_by_demonstration_then_replay_through_the_gateway(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            echo = _Echo()
            gateway = _gateway(echo)
            store = ProcedureStore(Path(folder) / "procedures.json")
            gateway.observers.append(store.observe)
            origins: list[str] = []

            async def replay(tool, arguments, context):
                origins.append("procedure")
                return await gateway.execute(tool, arguments, context, origin="procedure")

            gateway.register(ProcedureTool(store, replay))
            context = TurnContext.fresh("t")
            await gateway.execute("echo", {"text": "antes"}, context)  # before learning: not recorded
            await gateway.execute("procedure", {"action": "learn", "name": "Informe diario"}, context)
            await gateway.execute("echo", {"text": "uno"}, context)
            await gateway.execute("echo", {"text": "de un agente"}, context, origin="agent")  # only the owner's orders teach
            await gateway.execute("echo", {"text": "dos"}, context)
            learned = await gateway.execute("procedure", {"action": "finish"}, context)
            self.assertEqual([step["arguments"]["text"] for step in learned.data["steps"]], ["uno", "dos"])
            echo.calls.clear()
            result = await gateway.execute("procedure", {"action": "run", "name": "informe"}, context)
            self.assertTrue(result.ok)
            self.assertEqual([call["text"] for call in echo.calls], ["uno", "dos"])
            self.assertEqual(origins, ["procedure", "procedure"])
            self.assertEqual(ProcedureStore(Path(folder) / "procedures.json").get("informe diario")["runs"], 1)  # persisted
            missing = await gateway.execute("procedure", {"action": "run", "name": "nada"}, context)
            self.assertFalse(missing.ok)


class RemoteAccessTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.now = 1_800_000_000.0
        self.calls: list[str] = []
        self.events: list[dict] = []

        async def execute(tool: str, arguments: dict) -> ToolResult:
            self.calls.append(tool)
            return ToolResult("ok", {"tool": tool})

        self.remote = RemoteAccess(Path(self.dir.name) / "devices.json", execute=execute, clock=lambda: self.now,
                                   publish=lambda kind, **fields: self.events.append(fields))
        self.device = self.remote.pair("Teléfono", ["read"])
        self.now += 1  # requests are signed after the process started

    def request(self, tool: str, **kwargs) -> dict:
        return signed_request(self.device["device_id"], self.device["key"], tool, now=self.now, **kwargs)

    async def test_off_by_default_then_scoped_signed_and_single_use(self) -> None:
        self.assertEqual((await self.remote.handle(self.request("system_stats")))["error"], "disabled")
        self.remote.set_enabled(True)
        request = self.request("system_stats")
        self.assertEqual(await self.remote.handle(request), {"ok": True, "say": "ok", "data": {"tool": "system_stats"}})
        self.assertEqual((await self.remote.handle(request))["error"], "replay")
        self.assertEqual((await self.remote.handle(self.request("file_read", arguments={"path": "x"})))["error"], "forbidden")  # not in its scope
        self.assertEqual((await self.remote.handle(self.request("run_command")))["error"], "forbidden")  # in no scope at all
        self.assertTrue((await self.remote.handle(self.request("emergency_stop")))["ok"])  # any paired device may stop Jarvis
        forged = self.request("system_stats")
        forged["body"]["tool"] = "emergency_stop"
        self.assertEqual((await self.remote.handle(forged))["error"], "bad_signature")
        old = signed_request(self.device["device_id"], self.device["key"], "system_stats", now=self.now - 600)
        self.assertEqual((await self.remote.handle(old))["error"], "stale")
        self.assertEqual(self.calls, ["system_stats", "emergency_stop"])
        self.assertEqual([event["decision"] for event in self.events][:3], ["disabled", "executed", "replay"])
        self.assertNotIn("key", str(self.remote.snapshot()))

    async def test_revocation_expiry_kill_switch_and_rate_limit(self) -> None:
        self.remote.set_enabled(True)
        for _ in range(30):
            self.assertTrue((await self.remote.handle(self.request("time")))["ok"])
        self.assertEqual((await self.remote.handle(self.request("time")))["error"], "rate_limited")
        self.now += 61
        self.assertTrue((await self.remote.handle(self.request("time")))["ok"])
        self.remote.set_enabled(False)
        self.assertEqual((await self.remote.handle(self.request("time")))["error"], "disabled")
        self.remote.set_enabled(True)
        self.remote.revoke("teléfono")
        self.assertEqual((await self.remote.handle(self.request("time")))["error"], "unknown_device")
        other = self.remote.pair("Tableta", ["read"], days=1)
        self.now += 2 * 86400
        expired = signed_request(other["device_id"], other["key"], "time", now=self.now)
        with self.assertRaises(ContractError):
            self.remote.authorize(expired)
        with self.assertRaises(ValueError):
            self.remote.pair("Raro", ["root"])


class SpokenControlTest(unittest.TestCase):
    def test_new_orders_route_to_their_tools(self) -> None:
        classifier = FastCommandClassifier()
        expected = {
            "para todo": ("emergency_stop", {}),
            "Jarvis, parada de emergencia": ("emergency_stop", {}),
            "reanuda el control": ("emergency_resume", {}),
            "pausa las automatizaciones": ("automation_control", {"action": "pause_all"}),
            "mueve chrome al segundo monitor": ("window_move", {"target": "chrome", "monitor": 2}),
            "manda spotify al monitor 1": ("window_move", {"target": "spotify", "monitor": 1}),
            "guarda la disposición como trabajo": ("window_layout", {"action": "save", "name": "trabajo"}),
            "fin del procedimiento": ("procedure", {"action": "finish"}),
            "desactiva el acceso remoto": ("remote_access", {"action": "disable"}),
            "navega a example.com": ("browser_open", {"url": "https://example.com"}),
            "pulsa aplicar en jarvis ui fixture": ("ui_click", {"name": "aplicar", "target": "jarvis ui fixture"}),
            "qué repositorios tienen cambios": ("repos_status", {}),
            "qué estás haciendo": ("jarvis_status", {}),
            "jarvis qué ha pasado": ("jarvis_status", {}),
            # orders that existed before still mean the same
            "pausa": ("media_play_pause", {}),
            "para": ("stop", {}),
            "para la música": ("music", {"action": "stop"}),
            "abre spotify": ("open_application", {"application": "spotify"}),
        }
        for said, (tool, arguments) in expected.items():
            match = classifier.match(said)
            self.assertIsNotNone(match, said)
            self.assertEqual((match.name, dict(match.arguments)), (tool, arguments), said)


class MemoryToolTest(unittest.IsolatedAsyncioTestCase):
    async def test_inspect_add_correct_export_and_delete_with_the_index(self):
        import json
        import tempfile

        from jarvis.adapters.memory.store import MemoryStore
        from jarvis.adapters.tools.control import MemoryTool
        from jarvis.adapters.tools.gateway import Risk

        with tempfile.TemporaryDirectory() as folder:
            tool = MemoryTool(Path(folder) / "m.db", Path(folder) / "exports")

            async def call(**arguments):
                return await tool.execute(arguments, TurnContext.fresh("t"))

            fact = (await call(action="add", content="El proyecto Atlas se despliega los martes", category="project")).data["id"]
            seen = (await call(action="add", content="En Atlas el botón Exportar está en el menú Archivo", category="visual_observation")).data["id"]
            self.assertFalse((await call(action="add", content="mi api_key: sk-abcdefghijklmnopqrstuvwxyz012345")).ok)  # never a secret
            found = (await call(action="list", query="Atlas")).data["records"]
            self.assertEqual({row["id"] for row in found}, {fact, seen})
            by_id = {row["id"]: row for row in found}
            self.assertEqual((by_id[seen]["source"], by_id[seen]["tier"], by_id[seen]["confidence"]), ("vision", "conversation", 0.6))
            self.assertEqual((by_id[fact]["source"], by_id[fact]["tier"]), ("user", "long_term"))
            self.assertGreater(by_id[fact]["created_at"], 0)
            await call(action="edit", id=fact, content="El proyecto Atlas se despliega los jueves")
            exported = (await call(action="export")).data
            self.assertEqual(len(json.loads(Path(exported["path"]).read_text(encoding="utf-8"))["records"]), 2)
            await call(action="delete", id=fact)
            self.assertFalse((await call(action="delete", id=fact)).ok)
            store = MemoryStore(Path(folder) / "m.db")
            try:
                self.assertEqual([row.id for row in store.recall("jueves despliega")], [])  # gone from the search index too
            finally:
                store.close()
            self.assertEqual((tool.risk_for({"action": "list"}), tool.risk_for({"action": "delete"})), (Risk.READ_ONLY, Risk.MEDIUM))


_FAKE_HERMES = """
import json, os, sys
if "--version" in sys.argv:
    print("Hermes Agent v9.9.9 (test)"); sys.exit(0)
request = sys.stdin.read()
assert sys.argv[1:6] == ["chat", "--query-file", "-", "--format", "stream-json"] and "--yolo" not in sys.argv, sys.argv
assert sys.argv[sys.argv.index("--toolsets") + 1] == "web,todo", sys.argv  # no file tool, terminal, browser or computer use
assert os.environ.get("HERMES_WRITE_SAFE_ROOT") == os.getcwd(), "runs in, and may only write to, its own task folder"
for event in ({"type": "system", "subtype": "init", "model": "m", "session_id": ""},
              {"type": "tool_use", "name": "read_file", "input": {"path": "x"}},
              {"type": "tool_result", "name": "read_file", "output": "secret-looking output", "is_error": False},
              {"type": "text", "text": "Hecho: "}, {"type": "text", "text": request.upper()},
              {"type": "result", "session_id": "local-abc", "exit_code": 0, "text": "Hecho: " + request.upper(),
               "tokens": {"input": 120, "output": 30, "total": 150}, "duration_ms": 900}):
    print(json.dumps(event), flush=True)
sys.exit(3 if "peligro" in request else 0)
"""


class HermesAgentTests(unittest.IsolatedAsyncioTestCase):
    def test_absent_hermes_agent_is_reported_unavailable_and_never_unattended(self):
        from jarvis.adapters.agents import HermesNousAgent, default_agents

        capability = HermesNousAgent(base=[]).probe()
        self.assertFalse(capability.available)
        self.assertIn("instalado", capability.reason)
        self.assertTrue(capability.cloud)  # once installed, every task waits for the owner's approval
        self.assertFalse(capability.writes)
        self.assertIn("hermes_agent", default_agents())
        self.assertIn("hermes", default_agents())  # Jarvis's own local agent is still there

    def test_hermes_gets_no_file_or_process_tool_and_files_reach_it_only_from_inside_the_task_scope(self):
        import os
        import subprocess
        import tempfile

        from jarvis.adapters.agents import HermesNousAgent, mediated_context

        enabled = set(HermesNousAgent.TOOLSETS.split(","))
        self.assertFalse(enabled & {"file", "terminal", "code_execution", "browser", "computer_use", "delegation", "cron"})
        self.assertNotIn("--yolo", HermesNousAgent(base=["hermes"]).command())
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project, outside = root / "proyecto", root / "fuera"
            project.mkdir(), outside.mkdir()
            (project / "notas.txt").write_text("dentro", encoding="utf-8")
            (project / "claves.pem").write_text("CLAVE=1", encoding="utf-8")
            (outside / "secreto.txt").write_text("CANARIO", encoding="utf-8")
            # a junction needs no privilege on Windows; a symlink may, so it is tried and skipped when refused
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(project / "enlace"), str(outside)], capture_output=True, check=True)
            else:
                os.symlink(outside, project / "enlace", target_is_directory=True)
            names = ["notas.txt", os.path.join("..", "fuera", "secreto.txt"), str(outside / "secreto.txt"),
                     os.path.join("enlace", "secreto.txt"), "claves.pem"]
            try:
                os.symlink(outside / "secreto.txt", project / "atajo.txt")
                names.append("atajo.txt")
            except OSError:
                pass
            attached, refused = mediated_context("Resume " + " y ".join(names), project)
            self.assertIn("dentro", attached)
            self.assertNotIn("CANARIO", attached)
            self.assertNotIn("CLAVE", attached)
            self.assertEqual(sorted(refused), sorted(names[1:]))
            self.assertEqual(mediated_context("Resume notas.txt", None), ("", []))  # no project: nothing is readable

    async def test_a_turn_follows_the_real_stream_json_protocol(self):
        import sys
        import tempfile

        from jarvis.adapters.agents import HermesNousAgent
        from jarvis.application.tasks import Task

        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "hermes.py"
            script.write_text(_FAKE_HERMES, encoding="utf-8")
            agent = HermesNousAgent(["--provider", "deepseek", "-m", "deepseek-flash"], base=[sys.executable, str(script)],
                                    work_root=Path(folder) / "work")
            capability = agent.probe()
            self.assertTrue(capability.available)
            self.assertIn("deepseek-flash", capability.reason)
            seen: list[str] = []
            task = Task(task_id="t1", request="hola", agent="hermes_agent", provider="api", project="", scope="read_only", state="running")
            outcome = await agent.run(task, Path(folder), resume=False, progress=seen.append)
            self.assertTrue(outcome.ok, outcome.error)
            self.assertEqual(outcome.text, "Hecho: HOLA")
            self.assertEqual(outcome.session_id, "local-abc")
            self.assertEqual((outcome.usage["tokens"]["total"], outcome.usage["model"]), (150, "m"))  # what Hermes reports; no invented cost
            # it ran in its own folder, and the only file there is the artifact Jarvis wrote
            self.assertEqual([p.name for p in (Path(folder) / "work" / "t1").iterdir()], ["resultado.md"])
            self.assertIn("Hermes usa read_file", seen)  # the HUD sees which tool, never its output
            self.assertFalse(any("secret-looking" in line for line in seen))
            task.request = "peligro"
            refused = await agent.run(task, Path(folder), resume=False, progress=seen.append)
            self.assertFalse(refused.ok)
            self.assertIn("aprobación", refused.error)


if __name__ == "__main__":
    unittest.main()
