"""The setup package on SIMULATED hardware profiles: no real device, download or installation is touched."""

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis.adapters.tools.gateway import Risk, Tool, ToolGateway, ToolPermissionDenied
from jarvis.config import load_config
from jarvis.core.contracts import TurnContext
from jarvis.core.turn import CancellationToken
from jarvis.setup import hardware, health, models, plan, service, startup_seq, store
from jarvis.setup.onboarding import Invalid, Onboarding, apply

CATALOG = models.load_catalog()


def scan(name: str) -> dict:
    facts = hardware.SIMULATED[name]  # simulated: not a measurement of any real computer
    return {"facts": facts, "profile": hardware.profile(facts)}


class SetupCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"JARVIS_DATA_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def engine(self, profile: str = "nvidia_8gb") -> Onboarding:
        found = scan(profile)
        return Onboarding(hw=lambda: found, catalog=CATALOG, secrets=lambda name: None)

    def complete(self, engine: Onboarding, answers: dict | None = None) -> dict:
        for _ in range(40):
            current = engine.state()["current"]["id"]
            engine.answer(current, (answers or {}).get(current))
            if current == "install":
                break
        return engine.store.load()


class HardwareAndModels(SetupCase):
    def test_simulated_profiles_get_the_tier_their_hardware_allows(self) -> None:
        tiers = {name: hardware.profile(facts) for name, facts in hardware.SIMULATED.items()}
        self.assertEqual(("gpu", "cuda"), (tiers["nvidia_8gb"]["tier"], tiers["nvidia_8gb"]["backend"]))
        self.assertEqual("gpu_large", tiers["workstation"]["tier"])
        self.assertEqual(("cpu", "cpu"), (tiers["cpu_only"]["tier"], tiers["cpu_only"]["backend"]))
        self.assertEqual("minimal", tiers["low_memory"]["tier"])
        self.assertNotEqual("cuda", tiers["amd_gpu"]["backend"])  # never assume acceleration that was not verified

    def test_catalogue_is_valid_and_rejects_malformed_entries(self) -> None:
        self.assertEqual([], CATALOG["rejected"])
        self.assertGreater(len(CATALOG["entries"]), 30)
        self.assertTrue(models.validate_entry({"id": "x"}))

    def test_local_strategy_and_offline_never_recommend_a_remote_model(self) -> None:
        by_id = {e["id"]: e for e in CATALOG["entries"]}
        for prof, prefs in ((scan("nvidia_8gb")["profile"], {"strategy": "local"}), (scan("offline")["profile"], {"strategy": "max"})):
            for workload in models.WORKLOADS:
                rec = models.recommend(CATALOG, prof, prefs)[workload]
                for row in [rec["choice"], *rec["alternatives"]]:
                    if row:
                        self.assertEqual("local", by_id[row["id"]]["location"])

    def test_a_model_that_does_not_fit_is_not_recommended(self) -> None:
        self.assertIsNone(models.recommend(CATALOG, scan("low_memory")["profile"], {"strategy": "local"})["conversation"]["choice"])

    def test_updates_cannot_bypass_the_owner_for_voice_provider_or_cost(self) -> None:
        updates = models.Updates(store.Store(), CATALOG, fetch=lambda *a, **k: {})
        pick = lambda **want: next(e for e in CATALOG["entries"] if all(e.get(k) == v for k, v in want.items()))  # noqa: E731
        local = pick(kind="llm", location="local")
        for entry in (pick(kind="tts"), pick(kind="llm", location="cloud")):
            self.assertFalse(updates.may_auto_activate({"entry": entry, "stage": "recommended"}, local, "auto_low_risk")[0])
        self.assertFalse(updates.may_auto_activate({"entry": local, "stage": "recommended"}, local, "notify")[0])
        self.assertFalse(updates.may_auto_activate({"entry": local, "stage": "discovered"}, local, "auto_low_risk")[0])


class Engine(SetupCase):
    def test_full_run_produces_a_valid_configuration_and_enforces_declined_capabilities(self) -> None:
        engine = self.engine()
        document = self.complete(engine, {"owner": {"owner_name": "Ada"}})
        written = apply(document, engine)
        self.assertTrue(written["valid"], written["error"])
        config = load_config(Path(written["config"]))
        self.assertEqual("Ada", config.welcome["owner_name"])
        self.assertIn("delegate*", config.desktop["disabled_tools"])  # agents are off unless the owner turns them on
        self.assertTrue(all(p.kind == "ollama" for p in config.models.providers))  # no remote provider without a decision

    def test_progress_survives_a_restart_and_voice_drives_the_same_machine(self) -> None:
        engine = self.engine()
        engine.answer("first_contact")
        self.assertEqual("owner", engine.voice("language", "siguiente")["state"]["current"]["id"])
        engine.set_mode("voice")
        resumed = self.engine().state()  # a new process over the same store
        self.assertEqual(("owner", "voice"), (resumed["current"]["id"], resumed["mode"]))
        self.assertEqual("language", self.engine().voice("owner", "atrás")["state"]["current"]["id"])

    def test_answers_are_validated_and_questions_are_never_answered_with_inventions(self) -> None:
        engine = self.engine()
        with self.assertRaises(Invalid):
            engine.answer("language", {"no_such_field": 1})
        with self.assertRaises(Invalid):
            engine.answer("security", {"autonomy": "god_mode"})
        self.assertEqual("unknown", engine.ask("voice", "cuál es la capital de Francia")["topic"])
        self.assertEqual("cost", engine.ask("voice", "¿cuánto cuesta?")["topic"])

    def test_corrupt_settings_are_quarantined_not_overwritten(self) -> None:
        (self.root / "settings.json").write_text("{not json", encoding="utf-8")
        fresh = store.Store()
        self.assertEqual([], fresh.load()["onboarding"]["done"])
        self.assertTrue(list(self.root.glob("settings.corrupt-*.json")))
        self.assertIn("ilegible", fresh.recovered)

    def test_exported_profile_carries_no_credentials(self) -> None:
        engine = self.engine()
        self.complete(engine)
        exported = json.dumps(service.Service(lambda message: None).op_profile_export())
        self.assertNotIn("api_key", exported.lower().replace("api_key_env", ""))
        self.assertNotIn("sk-", exported)


class Plan(SetupCase):
    def test_plan_is_deterministic_and_installs_nothing_for_declined_features(self) -> None:
        engine = self.engine()
        document = self.complete(engine)
        facts = scan("nvidia_8gb")["facts"]
        first = plan.build_plan(document, facts, CATALOG)
        self.assertEqual(first, plan.build_plan(document, facts, CATALOG))
        ids = [s["id"] for s in first["steps"]]
        self.assertNotIn("wakeword", ids)  # off by default
        self.assertNotIn("voice_clone", ids)
        self.assertLess(ids.index("core"), ids.index("config"))
        document["decisions"]["activation"]["wake_word"] = True
        self.assertIn("wakeword", [s["id"] for s in plan.build_plan(document, facts, CATALOG)["steps"]])

    def test_a_failed_step_skips_what_depends_on_it_and_is_never_reported_as_success(self) -> None:
        engine = self.engine()
        self.complete(engine)
        events: list[tuple[str, dict]] = []
        runner = plan.Runner(engine.store, scan("nvidia_8gb")["facts"], CATALOG, lambda event, **data: events.append((event, data)))

        def step(item: dict, document: dict) -> None:
            if item["id"] == "whisper":
                raise RuntimeError("urlopen error: connection timed out")

        with mock.patch.object(runner, "_step", step), mock.patch.object(time, "sleep", lambda s: None):
            result = runner.run()
        self.assertFalse(result["ok"])
        self.assertEqual("failed", result["steps"]["whisper"]["state"])
        self.assertIn("Internet", result["steps"]["whisper"]["explain"])
        self.assertEqual("skipped", result["steps"]["stt_model"]["state"])
        self.assertEqual("installed", result["steps"]["core"]["state"])
        saved = engine.store.load()["install"]
        self.assertEqual("installed", saved["components"]["core"]["state"])  # checkpoint: a retry does not start over
        self.assertEqual("incomplete", saved["checkpoint"]["state"])
        self.assertEqual(plan.RETRIES, sum(1 for event, data in events if event == "install.retry" and data["step"] == "whisper"))

    def test_calibration_verdict_is_never_all_clear_with_a_failure_or_an_untested_item(self) -> None:
        ok, failed, pending = {"state": "ok"}, {"state": "failed"}, {"state": "pending_owner"}
        self.assertFalse(health.summarize([ok, failed])["ok"])
        self.assertFalse(health.summarize([ok, pending])["all_verified"])
        self.assertTrue(health.summarize([ok, ok])["all_verified"])


class Boundaries(SetupCase):
    def test_service_refuses_what_is_not_on_its_list(self) -> None:
        svc = service.Service(lambda message: None)
        self.assertFalse(service.handle(svc, {"id": 1, "op": "os.system", "args": {"cmd": "calc"}})["ok"])
        self.assertFalse(service.handle(svc, {"id": 2, "op": "state", "args": {"extra": 1}})["ok"])
        self.assertFalse(service.handle(svc, {"id": 3, "op": "secret.has", "args": {"name": "PATH"}})["ok"])
        self.assertFalse(service.handle(svc, {"id": 4, "op": "voice.enroll", "args": {"profile": "mine"}})["ok"])  # no consent, no cloning
        self.assertFalse(service.handle(svc, {"id": 5, "op": "stage.get", "args": {"stage": "../etc"}})["ok"])
        self.assertTrue(service.handle(svc, {"id": 6, "op": "startup.get"})["ok"])

    def test_the_guide_speaks_with_the_cloned_voice_only_when_it_is_the_voice_in_use(self) -> None:
        import subprocess  # noqa: PLC0415
        import sys  # noqa: PLC0415

        events: list[dict] = []
        svc = service.Service(events.append)
        self.addCleanup(svc.shutdown)
        self.assertEqual({"started": False}, svc.op_voice_say("Hola"))  # nothing cloned here: the screen uses the Windows voice
        for folder in ("voice/mine", "venv-tts/Scripts", "config"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "voice/mine/reference.wav").write_bytes(b"RIFF")
        (self.root / "venv-tts/Scripts/python.exe").write_bytes(b"")
        (self.root / "config/config.json").write_text(json.dumps({"tts": {"provider": "qwen_clone", "profile_dir": str(self.root / "voice/mine")}}), encoding="utf-8")
        fake = "import json,sys\nprint(json.dumps({'ready': True}), flush=True)\nfor line in sys.stdin: print(json.dumps({'chunks': [json.loads(line)['text']]}), flush=True)"
        real, spawned = subprocess.Popen, []

        def popen(argv: list, **kwargs: object) -> object:  # stands in for the real narrator: no model is loaded in a test
            spawned.append(argv)
            return real([sys.executable, "-c", fake], **{k: v for k, v in kwargs.items() if k != "cwd"})

        def said(count: int) -> list[dict]:
            deadline = time.monotonic() + 20
            while len(done := [e for e in events if e["event"] == "voice.say.done"]) < count and time.monotonic() < deadline:
                time.sleep(0.02)
            return done

        with mock.patch.object(hardware, "runtime_python", return_value=Path(sys.executable)), mock.patch.object(service.subprocess, "Popen", popen):
            self.assertEqual({"started": True}, svc.op_voice_say("Bienvenido", id=1))
            self.assertEqual({"event": "voice.say.done", "ok": True, "id": 1, "chunks": ["Bienvenido"]}, said(1)[0])
            svc.op_voice_say("Otra frase", id=2)
            self.assertEqual(["Otra frase"], said(2)[1]["chunks"])
            self.assertEqual(1, len(spawned))  # the model is loaded once, not per sentence
            self.assertEqual(1, sum(e["event"] == "voice.say.loading" for e in events))  # and the screen is told while it loads
            self.assertEqual(str(self.root / "voice/mine"), spawned[0][-1])
            svc.store.update(lambda doc: doc["decisions"].__setitem__("voice", {"tts_engine": "sapi"}))  # the owner chose the Windows voice
            self.assertEqual({"started": False}, svc.op_voice_say("Hola", id=3))

    def test_gateway_refuses_disabled_tools_but_never_the_stop_tools(self) -> None:
        class Probe(Tool):
            description, risk, input_schema = "probe", Risk.READ_ONLY, {"type": "object", "properties": {}}

            def __init__(self, name: str) -> None:
                self.name = name

            async def execute(self, arguments, context):  # noqa: ANN001
                return "ran"

        gateway = ToolGateway([Probe("task_run"), Probe("get_time"), Probe("emergency_stop")], blocked=["task_*", "emergency_*"])
        context = TurnContext("t", "c", time.monotonic() + 5, CancellationToken())
        with self.assertRaises(ToolPermissionDenied):
            asyncio.run(gateway.execute("task_run", {}, context))
        self.assertEqual("ran", str(asyncio.run(gateway.execute("get_time", {}, context))))
        self.assertFalse(gateway.is_blocked("emergency_stop"))

    def test_startup_sequences_are_validated_and_never_invent_media(self) -> None:
        with self.assertRaises(ValueError):
            startup_seq.validate({"steps": [{"type": "greeting"}] * 30})
        with self.assertRaises(ValueError):
            startup_seq.validate({"steps": [{"id": "a", "type": "format_disk"}]})
        parsed = startup_seq.parse("cuando me active quiero que me saludes, abras spotify y pongas música", [{"name": "Spotify", "id": "Spotify.exe"}])
        self.assertEqual(["greeting", "app", "music"], [s["type"] for s in parsed["sequence"]["steps"]])
        self.assertEqual("", parsed["sequence"]["steps"][2]["path"])  # no file is assumed or downloaded
        self.assertTrue(parsed["unresolved"])


if __name__ == "__main__":
    unittest.main()
