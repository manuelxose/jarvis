"""Unit and integration tests for the turn manager.

The turn manager owns one voice interaction end-to-end: it routes the
transcript, executes the chosen path (fast command, fast model, or Hermes),
propagates cooperative cancellation through every stage, and records trace
timing. These tests use the deterministic fakes from ``jarvis.adapters.fakes``
plus a few inline doubles to exercise cancellation and barge-in without audio
hardware or provider credentials.
"""

import asyncio
import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.fakes import (
    EchoTTS,
    RecordingAudioPlayer,
    ScriptedHermes,
    ScriptedMemory,
    ScriptedModel,
)
from jarvis.adapters.models._transport import voice_messages
from jarvis.adapters.tts.ack_cache import AckAudioCache, cache_key
from jarvis.application.routing import Router
from jarvis.application.turn_manager import SentenceChunker, TurnManager, TurnResult
from jarvis.core.contracts import AgentStatus, AgentToken, AgentToolRequest, TurnContext
from jarvis.core.errors import ToolExecutionError
from jarvis.core.state import RuntimeState
from jarvis.core.turn import TurnCancelled
from jarvis.observability.core_signals import CoreSignals
from jarvis.observability.event_hub import EventHub, hub


async def _noop_tools(name, arguments, context):
    context.cancellation.raise_if_cancelled()
    return "ok"


def _make_manager(*, model=None, tts=None, audio=None, hermes=None, tools=None,
                  memory=None, state_setter=None):
    return TurnManager(
        router=Router(),
        tools=tools or _noop_tools,
        model=model if model is not None else ScriptedModel(),
        tts=tts if tts is not None else EchoTTS(),
        audio=audio if audio is not None else RecordingAudioPlayer(),
        hermes=hermes,
        memory=memory,
        state_setter=state_setter,
    )


class _SlowModel:
    """Stream tokens slowly so a concurrent interrupt can barge in."""

    def __init__(self, delay: float = 0.05) -> None:
        self.delay = delay

    async def generate(self, prompt, context):
        for word in ("hola", "que", "tal", "amigo"):
            context.cancellation.raise_if_cancelled()
            yield word + " "
            await asyncio.sleep(self.delay)


class _SlowHermes:
    """Emit agent tokens slowly so a concurrent interrupt can barge in."""

    async def respond(self, text, context):
        for i in range(20):
            context.cancellation.raise_if_cancelled()
            yield AgentToken(f"token{i}")
            await asyncio.sleep(0.05)


class TurnResultTests(unittest.TestCase):
    def test_turn_result_is_frozen_and_observable(self):
        result = TurnResult(
            transcript="hola",
            response="respuesta",
            route="fast_model",
            elapsed_ms=12.5,
            trace={"trace_id": "abc"},
        )

        self.assertEqual("hola", result.transcript)
        self.assertEqual("respuesta", result.response)
        self.assertEqual("fast_model", result.route)
        self.assertEqual(12.5, result.elapsed_ms)
        self.assertEqual({"trace_id": "abc"}, result.trace)
        self.assertFalse(result.cancelled)

        with self.assertRaises(FrozenInstanceError):
            result.response = "otra"


class SentenceChunkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_chunks_at_sentence_boundary(self):
        # The first sentence exceeds the 40-char minimum so it flushes at the
        # sentence boundary; the trailing short phrase flushes at end of stream.
        first = "Este es un mensaje lo suficientemente largo como para superar el minimo."

        async def tokens():
            yield first
            yield " Adios."

        chunks = []
        async for chunk in SentenceChunker(tokens(), TurnContext.fresh("c")):
            chunks.append(chunk)

        self.assertEqual([first, "Adios."], chunks)

    async def test_chunker_flushes_remaining_text_without_boundary(self):
        async def tokens():
            yield "texto sin punto final"

        chunks = []
        async for chunk in SentenceChunker(tokens(), TurnContext.fresh("c")):
            chunks.append(chunk)

        self.assertEqual(["texto sin punto final"], chunks)

    async def test_chunker_raises_when_context_cancelled(self):
        context = TurnContext.fresh("c")
        context.cancellation.cancel()

        async def tokens():
            yield "texto"

        with self.assertRaises(TurnCancelled):
            async for _ in SentenceChunker(tokens(), context):
                pass


async def _chunks(*tokens, **kwargs):
    async def gen():
        for token in tokens:
            if isinstance(token, float):
                await asyncio.sleep(token)
            else:
                yield token

    return [c async for c in SentenceChunker(gen(), TurnContext.fresh("c"), **kwargs)]


class SpanishSegmentationTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_segment_is_released_at_the_first_sentence_end(self):
        chunks = await _chunks("Claro.", " Ahora mismo te busco el tiempo que hara manana en Madrid.", " Y algo mas.")
        self.assertEqual(chunks[0], "Claro.")

    async def test_first_segment_can_break_at_a_comma(self):
        chunks = await _chunks("Pues mira, segun lo que he encontrado hoy,", " el museo abre a las diez y cierra tarde")
        self.assertEqual(chunks[0], "Pues mira, segun lo que he encontrado hoy,")

    async def test_abbreviations_and_decimals_do_not_split(self):
        text = "El Sr. Garcia y la Dra. Lopez pagaron 3.5 euros, p. ej. en efectivo. Fin de la frase larga aqui."
        chunks = await _chunks(*[w + " " for w in text.split(" ")])
        joined = " | ".join(chunks)
        for fragment in ("Sr. Garcia", "Dra. Lopez", "3.5 euros", "p. ej. en"):
            self.assertIn(fragment, joined)
        self.assertTrue(all(not c.endswith(("Sr.", "Dra.", "ej.")) for c in chunks), chunks)

    async def test_long_text_without_punctuation_is_cut_at_a_word(self):
        words = ["palabra"] * 60
        chunks = await _chunks(*[w + " " for w in words])
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 220 and "palabr " not in c for c in chunks))
        self.assertEqual(" ".join(chunks).split(), words)

    async def test_stalled_stream_flushes_after_timeout(self):
        loop = asyncio.get_running_loop()
        start = loop.time()
        stamps = []

        async def gen():
            yield "Estoy consultando tu calendario "
            await asyncio.sleep(0.5)
            yield "de esta semana."

        async for chunk in SentenceChunker(gen(), TurnContext.fresh("c"), max_wait_seconds=0.1):
            stamps.append((chunk, loop.time() - start))
        self.assertEqual(stamps[0][0], "Estoy consultando tu calendario")
        self.assertLess(stamps[0][1], 0.4)
        self.assertEqual(stamps[1][0], "de esta semana.")


class TurnManagerFastCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_fast_command_invokes_tool_and_returns_result(self):
        calls = []

        async def tools(name, arguments, context):
            calls.append((name, arguments))
            return "hecho"

        manager = _make_manager(tools=tools)
        result = await manager.handle("sube el volumen")

        self.assertEqual("fast_command", result.route)
        self.assertEqual("hecho", result.response)
        self.assertEqual([("volume_up", {})], calls)
        self.assertFalse(result.cancelled)

    async def test_fast_command_publishes_tool_success_without_arguments(self):
        events = []
        unsubscribe = hub.subscribe(lambda event: events.append(event) if event["name"] == "command.executed" else None)
        try:
            result = await _make_manager().handle("sube el volumen")
        finally:
            unsubscribe()

        self.assertEqual(1, len(events))
        self.assertEqual(result.trace["trace_id"], events[0]["trace_id"])
        self.assertEqual("volume_up", events[0]["tool"])
        self.assertIs(events[0]["ok"], True)
        self.assertIsInstance(events[0]["elapsed_ms"], (int, float))
        self.assertGreaterEqual(events[0]["elapsed_ms"], 0)
        self.assertNotIn("arguments", events[0])

    async def test_fast_command_publishes_tool_error_before_speech(self):
        events = []
        unsubscribe = hub.subscribe(lambda event: events.append(event) if event["name"] == "command.executed" else None)

        async def tools(name, arguments, context):
            raise ToolExecutionError("la herramienta fallo")

        try:
            result = await _make_manager(tools=tools).handle("sube el volumen")
        finally:
            unsubscribe()

        self.assertEqual("la herramienta fallo", result.response)
        self.assertEqual(1, len(events))
        self.assertEqual(result.trace["trace_id"], events[0]["trace_id"])
        self.assertEqual("volume_up", events[0]["tool"])
        self.assertIs(events[0]["ok"], False)
        self.assertIsInstance(events[0]["elapsed_ms"], (int, float))
        self.assertNotIn("arguments", events[0])

    async def test_cached_acknowledgement_skips_tts_provider(self):
        import tempfile
        from pathlib import Path

        async def tools(name, arguments, context):
            return None  # falls through to the default ack text

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            ack_text = "He subido el volumen."
            (cache_dir / f"{cache_key(ack_text)}.wav").write_bytes(b"cached-audio")
            tts = EchoTTS()
            audio = RecordingAudioPlayer()
            manager = TurnManager(
                router=Router(),
                tools=tools,
                model=ScriptedModel(),
                tts=tts,
                audio=audio,
                ack_cache=AckAudioCache(cache_dir),
            )

            result = await manager.handle("sube el volumen")

            self.assertEqual(ack_text, result.response)
            self.assertEqual([], tts.chunks)
            self.assertTrue(audio.played)

    async def test_fast_command_none_result_uses_default_ack(self):
        async def tools(name, arguments, context):
            return None

        manager = _make_manager(tools=tools)
        result = await manager.handle("sube el volumen")

        self.assertEqual("He subido el volumen.", result.response)

    async def test_fast_command_tool_error_returns_message(self):
        async def tools(name, arguments, context):
            raise ToolExecutionError("la herramienta fallo")

        manager = _make_manager(tools=tools)
        result = await manager.handle("sube el volumen")

        self.assertEqual("la herramienta fallo", result.response)

    async def test_fast_command_records_trace_stages(self):
        manager = _make_manager()
        result = await manager.handle("sube el volumen")

        self.assertIn("trace_id", result.trace)
        self.assertIn("routing_ms", result.trace)
        self.assertIn("total_request_ms", result.trace)
        self.assertGreaterEqual(result.elapsed_ms, 0.0)


class TurnManagerFastModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_fast_model_streams_and_plays(self):
        model = ScriptedModel(default="Hola mundo.")
        tts = EchoTTS()
        audio = RecordingAudioPlayer()
        manager = _make_manager(model=model, tts=tts, audio=audio)

        result = await manager.handle("cual es la capital de francia")

        self.assertEqual("fast_model", result.route)
        self.assertEqual("Hola mundo.", result.response)
        self.assertTrue(tts.chunks)
        self.assertTrue(audio.played)
        self.assertIn("playback_start_ms", result.trace)

    async def test_generates_the_model_response_exactly_once(self):
        model = ScriptedModel(default="Hola mundo.")
        manager = _make_manager(model=model)

        result = await manager.handle("cual es la capital de francia")

        self.assertEqual(1, len(model.calls))
        self.assertEqual("Hola mundo.", result.response)

    async def test_model_speech_starts_before_the_model_finishes(self):
        spoken_at = []
        finished = asyncio.Event()

        class SlowStreamingModel:
            async def generate(self, prompt, context):
                yield "Hola señor. "
                await finished.wait()
                yield "Todo listo."

        class RecordingTTS:
            async def synthesize(self, text, context):
                async for chunk in text:
                    spoken_at.append((chunk, finished.is_set()))
                    yield chunk.encode()

        manager = _make_manager(model=SlowStreamingModel(), tts=RecordingTTS())
        task = asyncio.create_task(manager.handle("cual es la capital de francia"))
        await asyncio.sleep(0.05)

        self.assertEqual(spoken_at[0], ("Hola señor.", False))

        finished.set()
        result = await task

        self.assertEqual(result.response, "Hola señor. Todo listo.")


class TurnManagerHermesTests(unittest.IsolatedAsyncioTestCase):
    async def test_hermes_collects_tokens_and_handles_tools(self):
        tool_calls = []

        async def tools(name, arguments, context):
            tool_calls.append(name)
            return "ok"

        hermes = ScriptedHermes(
            [
                AgentStatus("started"),
                AgentToken("resultado"),
                AgentToolRequest("open_url", {"url": "https://example.com"}),
                AgentToken(" final."),
            ]
        )
        manager = _make_manager(hermes=hermes, tools=tools)

        result = await manager.handle("investiga algo")

        self.assertEqual("hermes", result.route)
        self.assertEqual("resultado final.", result.response)
        self.assertEqual(["open_url"], tool_calls)

    async def test_hermes_speech_starts_before_the_agent_finishes(self):
        spoken_at = []
        finished = asyncio.Event()

        class Agent:
            async def respond(self, text, context):
                yield AgentToken("Voy a revisarlo ahora.")
                yield AgentToken(" Primer paso")
                await asyncio.sleep(0.2)
                finished.set()
                yield AgentToken(" listo.")

        class RecordingTTS:
            async def synthesize(self, text, context):
                async for chunk in text:
                    spoken_at.append((chunk, finished.is_set()))
                    yield chunk.encode()

        manager = _make_manager(hermes=Agent(), tts=RecordingTTS())
        result = await manager.handle("investiga algo")
        self.assertEqual(spoken_at[0], ("Voy a revisarlo ahora.", False))
        self.assertEqual(result.response, "Voy a revisarlo ahora. Primer paso listo.")

    async def test_hermes_without_tokens_returns_fallback(self):
        hermes = ScriptedHermes([AgentStatus("started")])
        manager = _make_manager(hermes=hermes)

        result = await manager.handle("planifica una tarea")

        self.assertEqual("No he podido completar la tarea.", result.response)


class TurnManagerCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_interrupt_cancels_active_turn(self):
        manager = _make_manager(model=_SlowModel(delay=0.05))
        task = asyncio.create_task(manager.handle("hola jarvis"))
        await asyncio.sleep(0.01)

        self.assertTrue(manager.active)
        await manager.interrupt()

        result = await task
        self.assertTrue(result.cancelled)
        self.assertEqual("fast_model", result.route)
        self.assertFalse(manager.active)

    async def test_interrupt_when_idle_is_noop(self):
        manager = _make_manager()

        self.assertFalse(manager.active)
        await manager.interrupt()
        self.assertFalse(manager.active)

    async def test_hermes_cancellation_propagates(self):
        manager = _make_manager(hermes=_SlowHermes())
        task = asyncio.create_task(manager.handle("planifica una tarea"))
        await asyncio.sleep(0.01)

        await manager.interrupt()

        result = await task
        self.assertTrue(result.cancelled)
        self.assertEqual("hermes", result.route)
        self.assertFalse(manager.active)

    async def test_tool_cancellation_is_surfaced_as_cancelled(self):
        async def tools(name, arguments, context):
            raise TurnCancelled()

        manager = _make_manager(tools=tools)

        result = await manager.handle("sube el volumen")

        self.assertTrue(result.cancelled)
        self.assertEqual("fast_command", result.route)


class TurnManagerStateTests(unittest.IsolatedAsyncioTestCase):
    async def test_sets_thinking_state_before_execution(self):
        states = []
        manager = _make_manager(state_setter=states.append)

        await manager.handle("sube el volumen")

        self.assertEqual([RuntimeState.THINKING], states)


class TurnManagerMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_memory_recall_augments_prompt(self):
        model = ScriptedModel()
        memory = ScriptedMemory(["recuerdo importante"])
        manager = _make_manager(model=model, memory=memory)

        await manager.handle("cual es la capital de francia")

        self.assertIn("recuerdo importante", model.calls[0])

    async def test_memory_failure_falls_back_to_plain_prompt(self):
        class FailingMemory:
            async def recall(self, query, context):
                raise RuntimeError("boom")

        model = ScriptedModel()
        manager = _make_manager(model=model, memory=FailingMemory())

        await manager.handle("cual es la capital de francia")

        self.assertEqual("cual es la capital de francia", model.calls[0])


class ConversationHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_model_receives_the_session_so_far(self):
        seen = []

        class _Model:
            async def generate(self, prompt, context):
                seen.append(context.history)
                yield f"Respuesta {len(seen)}."

        manager = _make_manager(model=_Model())
        await manager.handle("explícame la relatividad")
        await manager.handle("y en una frase")
        self.assertEqual((), seen[0])
        self.assertEqual((("explícame la relatividad", "Respuesta 1."),), seen[1])

    def test_messages_put_the_session_between_the_persona_and_the_question(self):
        messages = voice_messages("y ahora", [("hola", "Señor.")])
        self.assertEqual(["system", "user", "assistant", "user"], [m["role"] for m in messages])
        self.assertEqual("y ahora", messages[-1]["content"])

if __name__ == "__main__":
    unittest.main()


class TurnManagerSignalsTests(unittest.IsolatedAsyncioTestCase):
    def _manager(self, **kwargs):
        local = EventHub()
        events = []
        local.subscribe(events.append)
        signals = CoreSignals(hub=local)
        manager = _make_manager(**kwargs)
        manager._signals = signals
        return manager, events

    async def test_turn_start_and_end_wrap_the_turn(self):
        manager, events = self._manager()
        result = await manager.handle("hola jarvis")
        kinds = [e["kind"] for e in events]
        self.assertEqual(["turn-start", "turn-end"], kinds)
        self.assertEqual(result.trace and events[0]["turn"], events[1]["turn"])
        self.assertTrue(events[1]["ok"])

    async def test_interrupt_emits_cancel_turn_then_failed_end(self):
        manager, events = self._manager(model=_SlowModel(delay=0.05))
        task = asyncio.create_task(manager.handle("hola jarvis"))
        await asyncio.sleep(0.01)
        await manager.interrupt()
        await task
        kinds = [e["kind"] for e in events]
        self.assertEqual(["turn-start", "cancel-turn", "turn-end"], kinds)
        self.assertFalse(events[-1]["ok"])

    async def test_no_signals_means_no_events(self):
        manager = _make_manager()
        self.assertIsNone(manager._signals)
        await manager.handle("hola")
