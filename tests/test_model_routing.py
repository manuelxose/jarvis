"""Tiered model routing (R09): which tier answers a turn, routing modes, and switching them without a restart."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.fakes import EchoTTS, RecordingAudioPlayer, ScriptedModel
from jarvis.application.model_routing import MODES, RoutedModel, assess
from jarvis.application.routing import FastCommandClassifier, Router
from jarvis.application.turn_manager import TurnManager
from jarvis.config import ROUTING_MODES, load_config
from jarvis.core.errors import ProviderUnavailable
from jarvis.core.turn import TurnContext


def named(name: str, reply: str = "", fail: bool = False):
    model = ScriptedModel(default=reply or name)
    model.name = name
    if fail:
        async def down(prompt, context):
            raise ProviderUnavailable("down", provider=name)
            yield  # pragma: no cover
        model.generate = down
    return model


def routed(store=None, events=None, **fail):
    providers = [("conversation", named("flash", fail=fail.get("flash", False))),
                 ("reasoning", named("pro", fail=fail.get("pro", False))),
                 ("local", named("qwen", fail=fail.get("qwen", False)))]
    publish = (lambda name, **data: events.append((name, data))) if events is not None else None
    return RoutedModel(providers, store=store, publish=publish)


MEETINGS = (("Tengo tres reuniones seguidas de 45 minutos y la primera empieza a las 9:30.", "Entendido."),)


class AssessTests(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(assess("Hola Jarvis, ¿qué tal?")[0], "conversation")
        self.assertEqual(assess("¿Cuánto es lo que me dijiste?")[0], "conversation")  # a quantity word alone is not maths
        self.assertEqual(assess("¿A qué hora termino la última?", MEETINGS)[0], "reasoning")
        self.assertEqual(assess("Compara Postgres y SQLite para Krypt")[0], "reasoning")
        self.assertEqual(assess("Ana es mayor que Luis y Luis es mayor que Marta. ¿Quién es la menor?")[0], "reasoning")
        self.assertEqual(assess(MEETINGS[0][0])[0], "reasoning")  # the data turn too, or its answer can add assumptions
        self.assertEqual(assess("Tengo una duda sobre una cosa de una película")[0], "conversation")
        self.assertEqual(assess("palabra " * 60)[0], "reasoning")
        self.assertEqual(assess("revisa este error del test")[0], "conversation")
        self.assertEqual(assess("revisa este error del test", development=True)[0], "reasoning")

    def test_modes_match_the_config_allowlist(self):
        self.assertEqual(set(MODES), set(ROUTING_MODES))


class RoutedModelTests(unittest.IsolatedAsyncioTestCase):
    async def answer(self, model, text, history=()):
        context = TurnContext.fresh("t")
        context = type(context)(**{**context.__dict__, "history": history}) if history else context
        return "".join([t async for t in model.for_turn(text, context).generate(text, context)]).strip()

    async def test_automatic_sends_only_hard_turns_to_reasoning(self):
        events = []
        model = routed(events=events)
        self.assertEqual(await self.answer(model, "Hola"), "flash")
        self.assertEqual(await self.answer(model, "¿A qué hora termino la última?", MEETINGS), "pro")
        self.assertEqual(model.last_selected_provider, "pro")
        routes = [data for name, data in events if name == "model.route"]
        self.assertEqual([r["tier"] for r in routes], ["conversation", "reasoning"])
        self.assertEqual(routes[1]["order"], ["pro", "flash", "qwen"])
        self.assertNotIn("termino", json.dumps(routes))  # the decision is published, the words are not

    async def test_each_mode_orders_the_same_providers(self):
        model = routed()
        expected = {"offline": ("qwen", "qwen"), "max_intelligence": ("pro", "pro"), "min_latency": ("flash", "flash"),
                    "min_cost": ("qwen", "qwen"), "local_preferred": ("qwen", "qwen"), "automatic": ("flash", "pro")}
        for mode, (plain, hard) in expected.items():
            with self.subTest(mode=mode):
                model.set_mode(mode)
                self.assertEqual(await self.answer(model, "Hola"), plain)
                self.assertEqual(await self.answer(model, "¿A qué hora termino la última?", MEETINGS), hard)
        model.set_mode("offline")
        self.assertEqual(model.decide("Compara A y B").order, ("qwen",))  # offline never reaches the cloud

    async def test_a_failing_tier_falls_back_and_the_planner_uses_the_plain_order(self):
        model = routed(pro=True)
        self.assertEqual(await self.answer(model, "¿A qué hora termino la última?", MEETINGS), "flash")
        model.set_mode("min_cost")
        self.assertEqual("".join([t async for t in model.generate("plan", TurnContext.fresh("t"))]).strip(), "qwen")

    async def test_mode_persists_and_bad_modes_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            store, events = Path(folder) / "routing_mode.json", []
            model = routed(store=store, events=events)
            self.assertEqual(model.set_mode("max_intelligence"), "máxima inteligencia")
            self.assertEqual(routed(store=store).mode, "max_intelligence")
            self.assertEqual(events[-1][0], "routing.state")
            with self.assertRaises(ValueError):
                model.set_mode("turbo")
            store.write_text("{broken")
            self.assertEqual(routed(store=store).mode, "automatic")


class SpokenModeTests(unittest.IsolatedAsyncioTestCase):
    def test_phrases(self):
        classifier = FastCommandClassifier()
        for text, mode in (("modo máxima inteligencia", "max_intelligence"), ("Jarvis, ponte en modo offline", "offline"),
                           ("cambia a modo local", "local_preferred"), ("¿En qué modo estás?", "")):
            with self.subTest(text=text):
                match = classifier.match(text)
                self.assertEqual((match.name, match.arguments["mode"]), ("routing_mode", mode))
        self.assertEqual(classifier.match("modo reposo").name, "sleep")
        self.assertIsNone(classifier.match("me gusta el modo en que lo explicas"))

    async def test_turn_manager_switches_and_reports_without_a_model_call(self):
        model = routed()
        manager = TurnManager(router=Router(), tools=lambda *a: None, model=model, tts=EchoTTS(), audio=RecordingAudioPlayer())
        self.assertEqual((await manager.handle("modo sin conexión")).response, "Modo sin conexión activado, señor.")
        self.assertEqual(model.mode, "offline")
        self.assertEqual((await manager.handle("¿En qué modo estás?")).response, "Estoy en modo sin conexión, señor.")
        self.assertEqual((await manager.handle("Hola")).response.strip(), "qwen")


class ConfigTests(unittest.TestCase):
    def test_role_and_mode_are_validated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            for models, error in (({"mode": "turbo", "providers": []}, "models.mode"),
                                  ({"providers": [{"name": "x", "model": "m", "role": "boss"}]}, "role")):
                path.write_text(json.dumps({"runtime": {}, "models": models}))
                with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                    load_config(path, {})
            path.write_text(json.dumps({"runtime": {}, "models": {"mode": "offline", "providers": [{"name": "p", "model": "m", "role": "reasoning"}]}}))
            config = load_config(path, {})
            self.assertEqual((config.models.mode, config.models.providers[0].role), ("offline", "reasoning"))


if __name__ == "__main__":
    unittest.main()
