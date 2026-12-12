"""Exact arithmetic never reaches a model; conversations survive a restart; the UI hears each exchange."""

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.fakes import EchoTTS, RecordingAudioPlayer, ScriptedModel  # noqa: E402
from jarvis.adapters.memory.service import MemoryService  # noqa: E402
from jarvis.adapters.memory.store import MemoryStore  # noqa: E402
from jarvis.adapters.tools.calculator import CalculatorTool, parse_arithmetic  # noqa: E402
from jarvis.application.routing import FastCommandClassifier, Router  # noqa: E402
from jarvis.application.turn_manager import TurnManager  # noqa: E402
from jarvis.observability.event_hub import hub  # noqa: E402


def _say(text: str) -> str:
    match = FastCommandClassifier().match(text)
    assert match is not None and match.name == "calculate", text
    return asyncio.run(CalculatorTool().execute(match.arguments, None))


class CalculatorTests(unittest.TestCase):
    def test_percentages_and_operators(self):
        self.assertEqual(_say("¿Cuánto es el 15 por ciento de 240?"), "El resultado es 36.")
        self.assertEqual(_say("What is 15 percent of 240?"), "El resultado es 36.")
        self.assertEqual(_say("cuanto es el 15% de 240"), "El resultado es 36.")
        self.assertEqual(_say("cuánto son 7 por 8"), "El resultado es 56.")
        self.assertEqual(_say("calcula 2,5 más 3"), "El resultado es 5,5.")
        self.assertEqual(_say("1 entre 3"), "El resultado es 0,3333.")
        self.assertEqual(_say("raíz cuadrada de 16"), "El resultado es 4.")
        self.assertIn("cero", _say("cuanto es 10 entre 0"))

    def test_commands_and_chat_are_not_arithmetic(self):
        for text in ("pon el volumen al 50", "abre spotify", "dime 3 ideas para cenar", "a las 8 y media", "2 elevado a 1000000"):
            self.assertIsNone(parse_arithmetic(text), text)

    def test_no_code_runs(self):
        self.assertIsNone(parse_arithmetic("__import__('os').system('calc') + 1"))


async def _no_tools(name, arguments, context):
    raise AssertionError(f"no tool expected, got {name}")


class MemoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_exchanges_persist_and_come_back_relevant(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "m.db"
            heard = []
            off = hub.subscribe(lambda event: heard.append(event) if event["name"] == "conversation.turn" else None)
            try:
                memory = MemoryService(MemoryStore(db))
                manager = TurnManager(router=Router(), model=ScriptedModel(lambda _prompt: "Tomo nota del proyecto Krypt, señor."), tools=_no_tools,
                                      tts=EchoTTS(), audio=RecordingAudioPlayer(), memory=memory)
                await manager.handle("Estoy trabajando en el proyecto Krypt")
                await manager.handle("recuerda que mi editor favorito es Neovim")
                refused = await manager.handle("recuerda que mi contraseña es hunter2")
                self.assertIn("credencial", refused.response)
                memory.close()
            finally:
                off()
            self.assertEqual([e["said"] for e in heard], ["Estoy trabajando en el proyecto Krypt", "recuerda que mi editor favorito es Neovim"])
            self.assertFalse(any("hunter2" in said for said, _reply in manager._history))  # never sent to a model later
            self.assertEqual(heard[0]["provider"], "fast_model")
            reopened = MemoryService(MemoryStore(db))  # a restart
            self.assertTrue(any("Krypt" in item for item in await reopened.recall("¿en qué proyecto estaba?", None)))
            self.assertIn("mi editor favorito es Neovim", await reopened.recall("qué editor uso", None))
            self.assertEqual(await reopened.recall("que es esto", None), [])  # function words alone recall nothing
            reopened.close()


if __name__ == "__main__":
    unittest.main()
