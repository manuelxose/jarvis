"""Contract tests for the real audio playback renderer.

The ``sounddevice``/``numpy`` dependencies are absent on CI hosts, so these
tests fake them in ``sys.modules`` and drive the decode → device-write path
deterministically. No external audio dependency is imported at module load.
"""

import asyncio
import io
import math
import os
import struct
import sys
import tempfile
import time
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters.audio.output import (
    AudioOutputQueue,
    _silent_render,
    decode_wav,
    make_sounddevice_render,
)
from jarvis.application.runtime import (
    _audio_output_available,
    _availability_report,
    build_runtime,
)
from jarvis.config import (
    MemorySettings,
    RuntimeConfig,
    RuntimeSettings,
)
from jarvis.core.contracts import HealthStatus
from jarvis.core.errors import ProviderUnavailable
from jarvis.core.turn import TurnCancelled, TurnContext
from jarvis.observability.core_signals import CoreSignals
from jarvis.observability.event_hub import EventHub

RATE = 22050


class _FakePortAudioError(Exception):
    """Stand-in for ``sounddevice.PortAudioError``."""


class _PortAudioMissingFinder:
    """Make ``import sounddevice`` raise OSError, as it does without PortAudio."""

    def find_spec(self, name, path=None, target=None):
        if name == "sounddevice":
            raise OSError("PortAudio library not found")
        return None


def make_sine_wav(
    seconds: float = 1.0, rate: int = RATE, frequency: float = 440.0
) -> tuple[bytes, int]:
    """Return a 1-channel int16 WAV blob of a sine wave plus its frame count."""
    nframes = int(rate * seconds)
    frames = bytearray()
    for i in range(nframes):
        sample = int(32000 * math.sin(2 * math.pi * frequency * i / rate))
        frames += struct.pack("<h", sample)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(frames))
    return buffer.getvalue(), nframes


def make_fake_sounddevice(recorder: dict, write=None) -> types.SimpleNamespace:
    """A sounddevice stand-in whose ``OutputStream`` records opens and writes."""

    class OutputStream:
        def __init__(self, samplerate=None, channels=None, dtype=None, device=None):
            recorder["opens"] = recorder.get("opens", 0) + 1
            recorder["samplerate"] = samplerate
            recorder["device"] = device
            recorder["dtype_out"] = dtype
            self.active = False
            self.latency = 0.05

        def start(self):
            self.active = True

        def write(self, samples):
            if write is not None:
                write(samples)
            recorder["play_calls"] = recorder.get("play_calls", 0) + 1
            recorder["written"] = recorder.get("written", 0) + len(samples)

        def abort(self):
            recorder["aborts"] = recorder.get("aborts", 0) + 1
            self.active = False

        def close(self):
            recorder["closes"] = recorder.get("closes", 0) + 1

    return types.SimpleNamespace(OutputStream=OutputStream, PortAudioError=_FakePortAudioError)


def make_fake_numpy(recorder: dict) -> types.SimpleNamespace:
    """A numpy stand-in whose ``frombuffer`` records the decoded sample count."""

    class Samples:
        def __init__(self, frames: bytes) -> None:
            self.frames = frames

        def reshape(self, *shape) -> "Samples":
            recorder["reshape"] = shape
            return self

        def __len__(self) -> int:
            return len(self.frames) // 2

        def tobytes(self) -> bytes:
            return self.frames

        def __getitem__(self, index: slice) -> "Samples":
            return Samples(self.frames[index.start * 2:index.stop * 2])

    def frombuffer(frames, dtype=None):
        recorder["dtype"] = dtype
        recorder["frames_len"] = len(frames)
        recorder["sample_count"] = len(frames) // 2  # int16 = 2 bytes/sample
        return Samples(frames)

    return types.SimpleNamespace(int16="int16", frombuffer=frombuffer)


class DecodeWavTests(unittest.TestCase):
    def test_decode_wav_extracts_stream_metadata(self):
        blob, nframes = make_sine_wav()
        frames, rate, channels, sampwidth = decode_wav(blob)

        self.assertEqual(RATE, rate)
        self.assertEqual(1, channels)
        self.assertEqual(2, sampwidth)
        self.assertEqual(nframes * sampwidth * channels, len(frames))


class RendererGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_render_raises_provider_unavailable_when_sounddevice_missing(self):
        render = make_sounddevice_render()
        blob, _ = make_sine_wav()

        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            with self.assertRaises(ProviderUnavailable) as raised:
                await render("turn", blob)

        self.assertEqual("audio", raised.exception.provider)


class RendererFullPathTests(unittest.IsolatedAsyncioTestCase):
    async def test_plays_wav_through_queue_with_selected_device(self):
        recorder: dict = {}
        fake_sd = make_fake_sounddevice(recorder)
        fake_np = make_fake_numpy(recorder)
        blob, nframes = make_sine_wav()

        queue = AudioOutputQueue(render=make_sounddevice_render(device=7))
        context = TurnContext.fresh("s03")

        async def audio():
            yield blob

        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd, "numpy": fake_np}):
            await queue.play(audio(), context)

        state = queue.state()
        self.assertEqual(1, state["played"])
        self.assertEqual(0, state["render_errors"])
        self.assertEqual(0, state["render_timeouts"])
        self.assertEqual(1, recorder["opens"])
        self.assertEqual(RATE, recorder["samplerate"])
        self.assertEqual(7, recorder["device"])
        self.assertEqual(nframes, recorder["written"])
        self.assertEqual(nframes, recorder["sample_count"])
        self.assertEqual(nframes * 2, recorder["frames_len"])
        self.assertEqual((-1, 1), recorder["reshape"])


def _signals():
    hub = EventHub()
    events: list[dict] = []
    hub.subscribe(events.append)
    return CoreSignals(hub=hub), events


def _kinds(events):
    return [e["kind"] for e in events if e["name"] == "core.signal"]


class RendererTelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def _play(self, render, queue, blob, turn="t"):
        async def audio():
            yield blob

        await queue.play(audio(), TurnContext.fresh(turn))

    async def test_measured_levels_per_slice_then_ended_on_drain(self):
        recorder: dict = {}
        signals, events = _signals()
        render = make_sounddevice_render(signals=signals)
        queue = AudioOutputQueue(render=render, signals=signals)
        blob, _ = make_sine_wav(seconds=0.2)  # 0.04 s slices -> 5 writes

        with mock.patch.dict(
            sys.modules, {"sounddevice": make_fake_sounddevice(recorder), "numpy": make_fake_numpy(recorder)}
        ):
            await self._play(render, queue, blob)

        kinds = _kinds(events)
        self.assertEqual(["turn-start", "playback-start"], kinds[:2])
        self.assertEqual(5, kinds.count("output"))
        self.assertEqual(["playback-end", "turn-end"], kinds[-2:])
        start = next(e for e in events if e.get("kind") == "playback-start")
        self.assertEqual(50.0, start["latency_ms"])
        outputs = [e for e in events if e.get("kind") == "output"]
        self.assertTrue(all(0.5 < e["level"] <= 1.0 for e in outputs))
        end = next(e for e in events if e.get("kind") == "playback-end")
        self.assertEqual("ended", end["outcome"])
        seqs = [e["seq"] for e in events]
        self.assertEqual(sorted(seqs), seqs)

    async def test_abort_mid_chunk_cancels_once_and_emits_no_later_output(self):
        recorder: dict = {}
        signals, events = _signals()
        render = make_sounddevice_render(signals=signals)
        queue = AudioOutputQueue(render=render, signals=signals)
        blob, _ = make_sine_wav(seconds=0.4)
        turn = TurnContext.fresh("t")
        writes = []

        def write(samples):
            writes.append(1)
            if len(writes) == 2:
                queue.flush(turn.trace_id)  # barge-in from the device thread

        async def audio():
            yield blob

        with mock.patch.dict(
            sys.modules, {"sounddevice": make_fake_sounddevice(recorder, write), "numpy": make_fake_numpy(recorder)}
        ):
            await queue.play(audio(), turn)

        kinds = _kinds(events)
        self.assertEqual(1, kinds.count("playback-end"))
        end = next(e for e in events if e.get("kind") == "playback-end")
        self.assertEqual("cancelled", end["outcome"])
        self.assertEqual(1, recorder.get("aborts"))
        self.assertNotIn("output", kinds[kinds.index("playback-end"):])
        self.assertLess(len(writes), 10)

    async def test_portaudio_error_ends_playback_failed(self):
        recorder: dict = {}
        signals, events = _signals()
        render = make_sounddevice_render(signals=signals)
        blob, _ = make_sine_wav(seconds=0.2)
        calls = []

        def write(samples):
            calls.append(1)
            if len(calls) == 2:
                raise _FakePortAudioError("device unplugged")

        with mock.patch.dict(
            sys.modules, {"sounddevice": make_fake_sounddevice(recorder, write), "numpy": make_fake_numpy(recorder)}
        ):
            with self.assertRaises(ProviderUnavailable):
                await render("t", blob)

        ends = [e for e in events if e.get("kind") == "playback-end"]
        self.assertEqual(["failed"], [e["outcome"] for e in ends])
        self.assertEqual(1, _kinds(events).count("output"))

    async def test_silent_render_never_claims_playback(self):
        signals, events = _signals()
        queue = AudioOutputQueue(render=_silent_render, signals=signals)

        async def audio():
            yield b"x"

        await queue.play(audio(), TurnContext.fresh("t"))

        self.assertEqual([], events)


class WiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_runtime_wires_sounddevice_renderer(self):
        recorder: dict = {}
        fake_sd = make_fake_sounddevice(recorder)
        fake_np = make_fake_numpy(recorder)

        with tempfile.TemporaryDirectory() as tmp:
            config = RuntimeConfig(
                runtime=RuntimeSettings(),
                memory=MemorySettings(db_path=str(Path(tmp) / "memory.db")),
            )
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                runtime = build_runtime(config, use_fakes=False)
            runtime.components.memory.close()  # Windows cannot delete an open database
            self.assertIsNot(runtime.components.audio_output._render, _silent_render)

            blob, _ = make_sine_wav()
            context = TurnContext.fresh("s03")

            async def audio():
                yield blob

            # Only around playback: the build probes Whisper and torch, which break on a fake numpy.
            with mock.patch.dict(sys.modules, {"sounddevice": fake_sd, "numpy": fake_np}):
                await runtime.components.audio_output.play(audio(), context)

        state = runtime.components.audio_output.state()
        self.assertEqual(1, state["played"])
        self.assertEqual(0, state["render_errors"])
        self.assertEqual(1, recorder["opens"])


class PersistentStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_chunks_share_one_open_stream(self):
        recorder: dict = {}
        blob, nframes = make_sine_wav(0.2)
        queue = AudioOutputQueue(render=make_sounddevice_render())

        async def audio():
            for _ in range(3):
                yield blob

        with mock.patch.dict(sys.modules, {"sounddevice": make_fake_sounddevice(recorder), "numpy": make_fake_numpy({})}):
            await queue.play(audio(), TurnContext.fresh("s"))
        self.assertEqual(1, recorder["opens"])
        self.assertEqual(3 * nframes, recorder["written"])

    async def test_barge_in_cuts_the_chunk_on_the_device(self):
        recorder: dict = {}
        blob, nframes = make_sine_wav(2.0)
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def slow_write(_samples):
            loop.call_soon_threadsafe(started.set)
            time.sleep(0.01)

        queue = AudioOutputQueue(render=make_sounddevice_render())
        context = TurnContext.fresh("s")

        async def audio():
            yield blob
            yield blob

        async def cancel_when_playing():
            await started.wait()
            context.cancellation.cancel()

        with mock.patch.dict(sys.modules, {"sounddevice": make_fake_sounddevice(recorder, slow_write), "numpy": make_fake_numpy({})}):
            canceller = asyncio.create_task(cancel_when_playing())
            with self.assertRaises(TurnCancelled):
                await queue.play(audio(), context)
            await canceller
            await asyncio.sleep(0.1)  # let the executor thread observe the abort
        self.assertGreaterEqual(recorder["aborts"], 1)
        self.assertLess(recorder["written"], nframes // 2)
        self.assertEqual(0, queue.state()["pending"])

    async def test_aborted_turn_chunk_is_never_rendered(self):
        recorder: dict = {}
        render = make_sounddevice_render()
        render.abort("old")
        blob, _ = make_sine_wav(0.1)
        with mock.patch.dict(sys.modules, {"sounddevice": make_fake_sounddevice(recorder), "numpy": make_fake_numpy({})}):
            await render("old", blob)
            self.assertNotIn("written", recorder)
            await render("new", blob)
        self.assertGreater(recorder["written"], 0)


class PortAudioGuardTests(unittest.IsolatedAsyncioTestCase):
    """A sounddevice install without the PortAudio library raises OSError at import."""

    async def test_render_maps_portaudio_import_oserror_to_provider_unavailable(self):
        render = make_sounddevice_render()
        blob, _ = make_sine_wav()
        finder = _PortAudioMissingFinder()
        saved = sys.modules.pop("sounddevice", None)

        with mock.patch.dict(sys.modules):
            sys.meta_path.insert(0, finder)
            try:
                with self.assertRaises(ProviderUnavailable) as raised:
                    await render("turn", blob)
            finally:
                sys.meta_path.remove(finder)
                if saved is not None:
                    sys.modules["sounddevice"] = saved

        self.assertEqual("audio", raised.exception.provider)


class DeviceFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_play_portaudio_error_maps_to_provider_unavailable(self):
        render = make_sounddevice_render()

        def unplugged(_samples) -> None:
            raise _FakePortAudioError("device unplugged")

        fake_sd = make_fake_sounddevice({}, unplugged)
        fake_np = make_fake_numpy({})
        blob, _ = make_sine_wav()

        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd, "numpy": fake_np}):
            with self.assertRaises(ProviderUnavailable) as raised:
                await render("turn", blob)

        self.assertEqual("audio", raised.exception.provider)

    async def test_device_failure_is_contained_by_the_queue(self):
        def unplugged(_samples) -> None:
            raise _FakePortAudioError("device unplugged")

        fake_sd = make_fake_sounddevice({}, unplugged)
        fake_np = make_fake_numpy({})
        blob, _ = make_sine_wav()
        queue = AudioOutputQueue(render=make_sounddevice_render())
        context = TurnContext.fresh("s03")

        async def audio():
            yield blob
            yield blob

        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd, "numpy": fake_np}):
            await queue.play(audio(), context)

        state = queue.state()
        self.assertEqual(2, state["played"])
        self.assertEqual(2, state["render_errors"])
        self.assertEqual(0, state["pending"])


class AudioOutputProbeTests(unittest.TestCase):
    """The doctor probe must not report a static HEALTHY for audio output."""

    def test_probe_reports_unavailable_without_sounddevice(self):
        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            self.assertFalse(_audio_output_available())

    def test_probe_reports_unavailable_when_no_output_device(self):
        fake_sd = types.SimpleNamespace(
            PortAudioError=_FakePortAudioError,
            query_devices=mock.Mock(side_effect=_FakePortAudioError("no output device")),
        )
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            self.assertFalse(_audio_output_available())

    def test_probe_reports_available_with_output_device(self):
        fake_sd = types.SimpleNamespace(
            PortAudioError=_FakePortAudioError,
            query_devices=lambda **_: [{"name": "Speakers"}],
        )
        with mock.patch.dict(sys.modules, {"sounddevice": fake_sd}):
            self.assertTrue(_audio_output_available())

    def test_health_report_degrades_when_output_probe_fails(self):
        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            report = _availability_report(
                "audio output",
                _audio_output_available(),
                detail="no PortAudio output device available",
            )

        self.assertEqual(HealthStatus.DEGRADED, report.status)
        self.assertEqual("no PortAudio output device available", report.detail)


if __name__ == "__main__":
    unittest.main()
