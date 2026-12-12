"""Sentinel daemon: activation -> startup -> session -> sleep, control socket, hotkey, VRAM guard."""

import asyncio
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.apps import daemon
from jarvis.config import load_config
from jarvis.core.contracts import HealthReport, HealthStatus

EVENTS = []


class FakeMixer:
    music_playing = False

    def play_sfx(self, samples):
        EVENTS.append(("chime", time.perf_counter()))

    def prime(self):
        EVENTS.append(("prime", time.perf_counter()))

    def load(self, path):
        raise FileNotFoundError(path)

    def ramp(self, *a):
        pass

    def fade_out(self, *a):
        pass

    def stop(self):
        EVENTS.append(("mixer_stop", 0))


class FakeRuntime:
    def __init__(self, config):
        EVENTS.append(("build", time.perf_counter()))
        self.stopped = asyncio.Event()
        self.spoken = []
        self.components = SimpleNamespace(
            turn_manager=SimpleNamespace(speak_text=self._speak, _tts=None),
            audio_output=SimpleNamespace(state=lambda: {"current_turn": None}),
            workspace=None,
        )
        self.supervisor = SimpleNamespace(health_snapshot=lambda: [HealthReport(n, HealthStatus.HEALTHY) for n in ("configuration", "storage path", "audio input", "audio output", "STT", "TTS", "fast model")])
        self.voice_loop = SimpleNamespace(request_stop=self.stopped.set, request_stop_after_turn=self.stopped.set)

    async def _speak(self, text):
        self.spoken.append(text)
        EVENTS.append(("welcome", time.perf_counter()))

    async def start(self):
        pass

    async def run_until_stopped(self):
        EVENTS.append(("listening", time.perf_counter()))
        await self.stopped.wait()

    async def stop(self):
        EVENTS.append(("runtime_stop", 0))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DaemonTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        EVENTS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "config.json").write_text(json.dumps({"runtime": {}, "memory": {"db_path": str(root / "j.db")}, "daemon": {"hotkey": ""}}))
        self.config = load_config(root / "config.json")
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(root)})
        self.env.start()
        self.mic_callbacks = []

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def sentinel(self):
        def open_mic(callback):
            self.mic_callbacks.append(callback)
            return SimpleNamespace(stop=lambda: None, close=lambda: None)

        sentinel = daemon.Sentinel(self.config, runtime_factory=FakeRuntime, mixer_factory=FakeMixer, open_mic=open_mic)
        # Keep the real voice lifecycle, but never scan host processes/VRAM in
        # these fake-runtime tests: session cleanup awaits voice acquisition.
        sentinel.voice = daemon.VoiceModelManager(lambda: None, free_vram=lambda: None, running_processes=set)
        return sentinel

    async def wait_until(self, predicate):
        async def poll():
            while not predicate():
                await asyncio.sleep(0.01)

        await asyncio.wait_for(poll(), 2)

    async def test_activation_runs_startup_then_voice_session_then_sleep(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        try:
            await self.wait_until(lambda: sentinel.state == "sentinel")
            sentinel.request_activation("hotkey")
            await self.wait_until(lambda: sentinel.state == "active")
            names = [e[0] for e in EVENTS]
            # The runtime is built while idle, so the chime never waits for it.
            self.assertLess(names.index("build"), names.index("chime"))
            self.assertLess(names.index("welcome"), names.index("listening"))
            report = json.loads((Path(self.tmp.name) / "jarvis" / "startup-report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["phase"], "ready")
            self.assertIn("first_sound", report["timings_ms_since_gesture"])
            sentinel.sleep()  # "Jarvis, a dormir"
            await self.wait_until(lambda: sentinel.state == "sentinel")
            self.assertIn("runtime_stop", [e[0] for e in EVENTS])
            self.assertEqual(len(self.mic_callbacks), 2)  # mic reopened for the next gesture
            await self.wait_until(lambda: [e[0] for e in EVENTS].count("build") == 2)
        finally:
            sentinel.shutdown()
            await asyncio.wait_for(task, 2)

    async def test_sleep_waits_for_pending_voice_acquire_before_reopening_mic(self):
        sentinel = self.sentinel()
        entered, release = asyncio.Event(), asyncio.Event()
        acquire = sentinel.voice.acquire

        async def delayed_acquire(owner):
            entered.set()
            await release.wait()
            await acquire(owner)

        with mock.patch.object(sentinel.voice, "acquire", side_effect=delayed_acquire):
            task = asyncio.create_task(sentinel.run())
            try:
                await self.wait_until(lambda: sentinel.state == "sentinel")
                sentinel.request_activation("hotkey")
                await self.wait_until(lambda: sentinel.state == "active")
                await asyncio.wait_for(entered.wait(), 2)
                sentinel.sleep()
                await self.wait_until(lambda: "runtime_stop" in [e[0] for e in EVENTS])
                # Runtime stop alone is not the end of _session's cleanup.
                self.assertEqual(sentinel.state, "active")
                self.assertEqual(len(self.mic_callbacks), 1)
                self.assertTrue(sentinel.detector._suspended)
                release.set()
                await self.wait_until(lambda: sentinel.state == "sentinel")
                self.assertEqual(len(self.mic_callbacks), 2)
                self.assertFalse(sentinel.voice.holders)
                self.assertIsNone(sentinel.runtime)
            finally:
                release.set()
                sentinel.shutdown()
                await asyncio.wait_for(task, 2)

    async def test_mic_is_suspended_during_session_so_own_audio_cannot_retrigger(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await asyncio.sleep(0.05)
        sentinel.request_activation("control")
        await asyncio.sleep(0.2)
        self.assertTrue(sentinel.detector._suspended)
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_control_socket_and_single_instance(self):
        sentinel = self.sentinel()
        port = free_port()
        server = await daemon.serve(sentinel, port)
        runner = asyncio.create_task(sentinel.run())
        try:
            with self.assertRaises(OSError):
                await daemon.serve(sentinel, port)  # a second daemon cannot bind
            status = await asyncio.to_thread(daemon.send_command, "status", port)
            self.assertEqual(status["state"], "sentinel")
            self.assertIn("listened_seconds", status["listener"])
            bad = await asyncio.to_thread(daemon.send_command, "rm -rf", port)
            self.assertFalse(bad["ok"])
            await asyncio.to_thread(daemon.send_command, "quit", port)
            await asyncio.wait_for(runner, 2)
        finally:
            server.close()
            await server.wait_closed()


class UiEventStreamTests(unittest.IsolatedAsyncioTestCase):
    """run_daemon wires the SSE event stream and exposes endpoint + token via the `ui` command."""

    def setUp(self):
        EVENTS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def sentinel(self):
        opener = lambda callback: SimpleNamespace(stop=lambda: None, close=lambda: None)  # noqa: E731
        return daemon.Sentinel(self.daemon_config(), runtime_factory=FakeRuntime, mixer_factory=FakeMixer, open_mic=opener)

    def daemon_config(self, **daemon_settings):
        root = Path(self.tmp.name)
        path = root / "ui.json"
        path.write_text(json.dumps({"runtime": {}, "memory": {"db_path": str(root / "j.db")}, "daemon": {"hotkey": "", **daemon_settings}}))
        return load_config(path)

    async def start_daemon(self, **daemon_settings):
        config = self.daemon_config(control_port=free_port(), **daemon_settings)
        port = config.daemon["control_port"]
        with mock.patch.object(daemon, "Sentinel", return_value=self.sentinel()):
            runner = asyncio.create_task(daemon.run_daemon(config))
            for _ in range(200):
                await asyncio.sleep(0.01)
                try:
                    return runner, port, await asyncio.to_thread(daemon.send_command, "ui", port)
                except OSError:
                    continue
        self.fail("daemon control socket never came up")

    def test_the_welcome_and_the_status_answer_say_what_the_supervisor_knows(self):
        from jarvis.adapters.tools.gateway import HALT

        sentinel = self.sentinel()
        self.assertEqual(sentinel._welcome_notes(), [])  # nothing unusual: the recorded welcome may play
        self.assertIn("no estoy ejecutando nada", sentinel.describe_activity())
        HALT.engage("prueba")
        try:
            self.assertIn("parada de emergencia sigue activa", sentinel._welcome_notes()[0])
            self.assertIn("parada de emergencia", sentinel.describe_activity())
            self.assertEqual(sentinel.runtime_snapshot()["state"], "EMERGENCY_STOP")
        finally:
            HALT.release()

    async def test_ui_command_returns_endpoint_and_stream_delivers_hub_events(self):
        from jarvis.observability.event_hub import hub

        events_port = free_port()
        runner, port, ui = await self.start_daemon(ui_events_port=events_port)
        try:
            self.assertTrue(ui["ok"])
            self.assertEqual(ui["url"], f"http://127.0.0.1:{events_port}/events")
            self.assertGreaterEqual(len(ui["token"]), 32)
            self.assertEqual(ui["app_url"], f"http://127.0.0.1:{events_port}/#token={ui['token']}")
            self.assertNotIn(ui["token"], json.dumps(await asyncio.to_thread(daemon.send_command, "status", port), default=str))
            reader, writer = await asyncio.open_connection("127.0.0.1", events_port)
            writer.write(f"GET /events?token={ui['token']} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            self.assertIn(b"200 OK", head)
            self.assertIn(b"text/event-stream", head)
            frame = None
            snapshots = 0
            for _ in range(40):  # the client may connect a beat before the hub subscription lands
                hub.publish("voice.state", state="listening", reason="test")
                try:
                    chunk = await asyncio.wait_for(reader.readuntil(b"\n\n"), 0.1)
                except asyncio.TimeoutError:
                    continue
                if chunk.startswith(b"data: "):
                    frame = json.loads(chunk[6:])
                    if frame["name"] == "core.snapshot":  # the process-owned CoreSignals snapshot opens every stream
                        snapshots += 1
                        continue
                    break
            self.assertGreaterEqual(snapshots, 1)
            self.assertIsNotNone(frame)
            self.assertEqual((frame["v"], frame["name"], frame["state"]), (1, "voice.state", "listening"))
            writer.close()
        finally:
            await asyncio.to_thread(daemon.send_command, "quit", port)
            await asyncio.wait_for(runner, 3)
        again = await asyncio.start_server(lambda r, w: None, "127.0.0.1", events_port)  # port released
        again.close()
        await again.wait_closed()

    async def test_ui_control_dispatches_real_sentinel_only_with_authorized_action(self):
        events_port = free_port()
        runner, port, ui = await self.start_daemon(ui_events_port=events_port)

        async def action(name, *, token=None, origin=None):
            reader, writer = await asyncio.open_connection("127.0.0.1", events_port)
            body = json.dumps({"action": name}).encode()
            writer.write((f"POST /control HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                          f"Origin: {origin or f'http://127.0.0.1:{events_port}'}\r\n"
                          f"X-Jarvis-Token: {token or ui['token']}\r\nContent-Type: application/json\r\n"
                          f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 3)
            writer.close()
            await writer.wait_closed()
            return int(response.split(b" ", 2)[1]), response

        try:
            self.assertEqual((await action("activate", token="invalid"))[0], 401)
            self.assertEqual((await action("activate", origin="null"))[0], 403)
            self.assertEqual((await action("restart"))[0], 400)
            self.assertEqual((await asyncio.to_thread(daemon.send_command, "status", port))["state"], "sentinel")
            self.assertEqual((await action("sleep"))[0], 503)  # no session to stop
            self.assertEqual((await action("activate"))[0], 202)
            for _ in range(200):
                if (await asyncio.to_thread(daemon.send_command, "status", port))["state"] == "active":
                    break
                await asyncio.sleep(0.01)
            self.assertEqual((await asyncio.to_thread(daemon.send_command, "status", port))["state"], "active")
            self.assertEqual([e[0] for e in EVENTS].count("chime"), 1)
            self.assertEqual((await action("sleep"))[0], 202)
            for _ in range(200):
                if (await asyncio.to_thread(daemon.send_command, "status", port))["state"] == "sentinel":
                    break
                await asyncio.sleep(0.01)
            self.assertEqual((await asyncio.to_thread(daemon.send_command, "status", port))["state"], "sentinel")
        finally:
            await asyncio.to_thread(daemon.send_command, "quit", port)
            await asyncio.wait_for(runner, 3)

    async def test_ui_command_reports_disabled_when_port_is_zero(self):
        runner, port, ui = await self.start_daemon(ui_events_port=0)
        try:
            self.assertEqual(ui, {"ok": False, "error": "ui events disabled"})
        finally:
            await asyncio.to_thread(daemon.send_command, "quit", port)
            await asyncio.wait_for(runner, 3)

    async def test_busy_ui_port_degrades_to_no_stream(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            with self.assertLogs("jarvis.daemon", "WARNING"):
                runner, port, ui = await self.start_daemon(ui_events_port=busy.getsockname()[1])
            try:
                self.assertFalse(ui["ok"])
                self.assertEqual((await asyncio.to_thread(daemon.send_command, "status", port))["state"], "sentinel")
            finally:
                await asyncio.to_thread(daemon.send_command, "quit", port)
                await asyncio.wait_for(runner, 3)

    async def test_daemon_serves_configured_ui_dist_on_the_events_port(self):
        dist = Path(self.tmp.name) / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<h1>shell</h1>")
        events_port = free_port()
        runner, port, ui = await self.start_daemon(ui_events_port=events_port, ui_dist_dir=str(dist))
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", events_port)
            writer.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            await writer.drain()
            body = await asyncio.wait_for(reader.read(), 2)
            self.assertIn(b"200 OK", body)
            self.assertTrue(body.endswith(b"<h1>shell</h1>"))
            self.assertNotIn(ui["token"].encode(), body)
            writer.close()
        finally:
            await asyncio.to_thread(daemon.send_command, "quit", port)
            await asyncio.wait_for(runner, 3)

    def test_config_accepts_ui_events_port_and_rejects_unknown_keys(self):
        self.assertEqual(self.daemon_config(ui_events_port=51000).daemon["ui_events_port"], 51000)
        self.assertEqual(self.daemon_config(ui_dist_dir="/x/dist").daemon["ui_dist_dir"], "/x/dist")
        with self.assertRaises(ValueError):
            self.daemon_config(ui_dist_dir=5)
        with self.assertRaises(ValueError):
            self.daemon_config(ui_events_prot=1)


class FakeClone:
    def __init__(self):
        self.starts = self.stops = 0

    async def start(self):
        self.starts += 1

    async def stop(self):
        self.stops += 1

    async def wait_ready(self):
        return {"profile": "owner", "load_ms": 1}


class VoiceRuntime(FakeRuntime):
    def __init__(self, config, voice_clone=None):
        super().__init__(config)
        self.voice_clone = voice_clone
        EVENTS.append(("voice_clone", voice_clone))
        self.voice_loop.last_activity = time.monotonic()


class SentinelCase(unittest.IsolatedAsyncioTestCase):
    claps = {}

    def setUp(self):
        EVENTS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "config.json").write_text(json.dumps({
            "runtime": {}, "memory": {"db_path": str(root / "j.db")},
            "daemon": {"hotkey": "", "session_idle_seconds": 0.2, "events_log": False},
            "voice": {"cooldown_seconds": 60, "max_gpu_mb": 0},
            "claps": self.claps,
        }))
        self.config = load_config(root / "config.json")
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(root)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def sentinel(self, runtime=VoiceRuntime):
        from jarvis.application.voice_manager import VoiceModelManager, VoicePolicy

        sentinel = daemon.Sentinel(self.config, runtime_factory=runtime, mixer_factory=FakeMixer,
                                   open_mic=lambda cb: SimpleNamespace(stop=lambda: None, close=lambda: None))
        sentinel.voice = VoiceModelManager(FakeClone, VoicePolicy(max_gpu_mb=0, speculative_min_interval_seconds=0),
                                           free_vram=lambda: None, running_processes=set)
        return sentinel

    async def wait_for(self, predicate, timeout=2.0):
        for _ in range(int(timeout / 0.01)):
            if predicate():
                return
            await asyncio.sleep(0.01)
        self.fail("condition not reached")


class ActivationStateTests(SentinelCase):
    async def test_first_clap_speculates_and_expiry_undoes_it(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        sentinel.detector.on_candidate(SimpleNamespace(time=1.0))  # from the audio thread
        await self.wait_for(lambda: sentinel.voice.state.value == "speculative")
        self.assertEqual(sentinel.state, "candidate")
        self.assertNotIn("chime", [e[0] for e in EVENTS])  # no music/chime on one clap
        sentinel.detector.on_candidate_expired("timeout")
        await self.wait_for(lambda: sentinel.voice.state.value == "cold")
        self.assertEqual((sentinel.state, sentinel.voice.tts.stops), ("sentinel", 1))
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_expiry_queued_behind_the_load_does_not_evict_a_real_activation(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        sentinel.detector.on_candidate(SimpleNamespace(time=1.0))
        await self.wait_for(lambda: sentinel.voice.state.value == "speculative")
        sentinel.detector.on_candidate_expired("timeout")
        sentinel.state = "starting"  # the real claps landed before the queued cancel ran
        await asyncio.sleep(0.05)
        self.assertEqual((sentinel.voice.state.value, sentinel.voice.tts.stops), ("speculative", 0))
        sentinel.state = "sentinel"
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_confirmed_session_shares_one_model_and_auto_sleeps(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        sentinel.detector.on_candidate(SimpleNamespace(time=1.0))
        sentinel.request_activation("claps")  # second clap
        await self.wait_for(lambda: sentinel.state == "active")
        await self.wait_for(lambda: sentinel.voice.state.value == "warm")  # acquire runs in its own task
        clone = sentinel.voice.tts
        self.assertEqual((clone.starts, sentinel.voice.state.value), (1, "warm"))
        self.assertTrue(all(e[1] is clone for e in EVENTS if e[0] == "voice_clone"))
        sentinel.runtime.voice_loop.last_activity -= 10  # nobody talked: idle watchdog ends it
        await self.wait_for(lambda: sentinel.state == "sentinel", timeout=3)
        self.assertEqual((sentinel.voice.state.value, clone.stops), ("cooldown", 0))  # kept warm for reuse
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        self.assertEqual(clone.starts, 1)  # reused, not reloaded
        sentinel.shutdown()
        await asyncio.wait_for(task, 3)

    async def test_duplicate_activations_during_startup_are_ignored(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        for source in ("claps", "wake_word", "hotkey"):
            sentinel.request_activation(source)
        await self.wait_for(lambda: sentinel.state == "active")
        self.assertEqual([e[0] for e in EVENTS].count("chime"), 1)
        sentinel.sleep()
        await self.wait_for(lambda: sentinel.state == "sentinel")
        await asyncio.sleep(0.1)
        self.assertEqual(sentinel.state, "sentinel")  # queued duplicates were dropped
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)


class InterruptAndDeviceTests(ActivationStateTests):
    async def test_sleep_during_startup_interrupts_the_welcome(self):
        sentinel = self.sentinel()

        async def slow_speak(self_runtime, text):
            await asyncio.sleep(5)

        with mock.patch.object(VoiceRuntime, "_speak", slow_speak):
            task = asyncio.create_task(sentinel.run())
            await self.wait_for(lambda: sentinel.state == "sentinel")
            sentinel.request_activation("hotkey")
            await self.wait_for(lambda: sentinel.state == "starting")
            await asyncio.sleep(0.1)
            sentinel.sleep()
            await self.wait_for(lambda: sentinel.state == "sentinel", timeout=3)
        self.assertFalse(task.done())  # the daemon keeps running
        self.assertEqual(sentinel.voice.holders, frozenset())  # voice released
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_missing_output_device_does_not_stop_activation(self):
        sentinel = self.sentinel()

        def no_device():
            raise OSError("no output device")

        sentinel._mixer_factory = no_device
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        self.assertEqual(sentinel._output_status, "unavailable")
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_output_is_primed_once_before_activation_and_again_after_sleep(self):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel._output_status == "ready")
        names = [e[0] for e in EVENTS]
        self.assertEqual((names.count("prime"), names.count("chime")), (1, 0))  # warm while idle, silent
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        names = [e[0] for e in EVENTS]
        self.assertEqual(names.count("prime"), 1)  # activation never re-opens the stream
        self.assertLess(names.index("prime"), names.index("chime"))
        sentinel.sleep()
        await self.wait_for(lambda: sentinel.state == "sentinel")  # mixer.stop closed the stream
        await self.wait_for(lambda: sentinel._output_status == "ready")
        self.assertEqual([e[0] for e in EVENTS].count("prime"), 2)  # re-primed for the next gesture
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        self.assertEqual([e[0] for e in EVENTS].count("chime"), 2)
        self.assertEqual(sentinel.status()["output_prime"], "ready")
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)
        self.assertEqual([e[0] for e in EVENTS][-1:], ["mixer_stop"])  # idle stream closed on shutdown

    async def test_prime_failure_is_visible_and_does_not_block_activation(self):
        sentinel = self.sentinel()

        class BrokenPrime(FakeMixer):
            def prime(self):
                raise OSError("device busy")

        sentinel._mixer_factory = BrokenPrime
        with self.assertLogs("jarvis.daemon", "WARNING") as logs:
            task = asyncio.create_task(sentinel.run())
            await self.wait_for(lambda: sentinel._output_status == "unavailable")
            sentinel.request_activation("hotkey")
            await self.wait_for(lambda: sentinel.state == "active")
        self.assertTrue(any("device busy" in line for line in logs.output))
        self.assertIn("mixer_stop", [e[0] for e in EVENTS])  # partial stream discarded
        self.assertIn("chime", [e[0] for e in EVENTS])  # activation continues
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_activation_during_prime_waits_for_the_single_open_then_chimes(self):
        import threading

        release = threading.Event()

        class SlowPrime(FakeMixer):
            def prime(self):
                EVENTS.append(("prime_start", 0))
                release.wait(2)
                EVENTS.append(("prime", 0))

        sentinel = self.sentinel()
        sentinel._mixer_factory = SlowPrime
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        self.assertEqual(sentinel._output_status, "warming")
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "starting")
        await asyncio.sleep(0.1)
        self.assertNotIn("chime", [e[0] for e in EVENTS])  # not hot until priming has completed
        release.set()
        await self.wait_for(lambda: sentinel.state == "active")
        names = [e[0] for e in EVENTS]
        self.assertEqual(names.count("prime_start"), 1)
        self.assertLess(names.index("prime"), names.index("chime"))
        sentinel.shutdown()
        await asyncio.wait_for(task, 2)

    async def test_shutdown_while_priming_waits_then_closes_the_stream(self):
        import threading

        release = threading.Event()

        class SlowPrime(FakeMixer):
            def prime(self):
                release.wait(2)
                EVENTS.append(("prime", 0))

        sentinel = self.sentinel()
        sentinel._mixer_factory = SlowPrime
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        sentinel.shutdown()
        await asyncio.sleep(0.1)
        self.assertFalse(task.done())  # cannot abort an in-flight PortAudio open
        release.set()
        await asyncio.wait_for(task, 2)
        self.assertEqual([e[0] for e in EVENTS][-2:], ["prime", "mixer_stop"])

    async def test_chime_does_not_wait_for_a_slow_service_build(self):
        class SlowRuntime(VoiceRuntime):
            def __init__(self, config, voice_clone=None):
                time.sleep(0.4)
                super().__init__(config, voice_clone)

        sentinel = self.sentinel()
        sentinel._runtime_factory = SlowRuntime
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel._output_status == "ready")
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active", timeout=3)
        names = [e[0] for e in EVENTS]
        self.assertLess(names.index("chime"), names.index("build"))
        self.assertLess(names.index("build"), names.index("welcome"))  # health-gated welcome after services
        sentinel.shutdown()
        await asyncio.wait_for(task, 3)


def synthetic_claps(times, total, amplitude=0.5, rate=16000):
    """Quiet noise floor with clap-like decaying bursts at *times* (seconds)."""
    import numpy as np

    rng = np.random.default_rng(11)
    signal = (rng.standard_normal(int(rate * total)) * 0.001).astype(np.float32)
    t = np.arange(int(rate * 0.15)) / rate
    for at in times:
        burst = np.diff(rng.standard_normal(t.size) * np.exp(-t / 0.012), prepend=0.0)
        burst = (amplitude * burst / np.abs(burst).max()).astype(np.float32)
        start = int(at * rate)
        signal[start:start + burst.size] += burst[: signal.size - start]
    return signal


class StartRuntime(VoiceRuntime):
    live = 0
    peak = 0

    async def start(self):
        EVENTS.append(("start", time.perf_counter()))

    async def run_until_stopped(self):
        type(self).live += 1
        type(self).peak = max(type(self).peak, type(self).live)
        try:
            await super().run_until_stopped()
        finally:
            type(self).live -= 1


class DegradedRuntime(StartRuntime):
    def __init__(self, config, voice_clone=None):
        super().__init__(config, voice_clone)
        self.supervisor = SimpleNamespace(health_snapshot=lambda: [
            HealthReport("configuration", HealthStatus.HEALTHY),
            HealthReport("STT", HealthStatus.DEGRADED, "model missing"),
        ])


class SessionLifecycleTests(SentinelCase):
    def setUp(self):
        super().setUp()
        StartRuntime.live = StartRuntime.peak = 0

    async def test_control_activation_runs_the_full_loop_one_session_at_a_time(self):
        self.config.daemon["session_idle_seconds"] = 60  # control round trips on Windows must not race idle sleep
        sentinel = self.sentinel(StartRuntime)
        port = free_port()
        server = await daemon.serve(sentinel, port)
        runner = asyncio.create_task(sentinel.run())
        try:
            await self.wait_for(lambda: sentinel.state == "sentinel")
            self.assertEqual((await asyncio.to_thread(daemon.send_command, "activate", port))["ok"], True)
            await self.wait_for(lambda: sentinel.state == "active")
            names = [e[0] for e in EVENTS]
            # chime first, then service init, then the welcome, then the voice loop
            self.assertEqual([n for n in names if n in ("chime", "start", "welcome", "listening")], ["chime", "start", "welcome", "listening"])
            status = await asyncio.to_thread(daemon.send_command, "status", port)
            self.assertEqual((status["state"], status["last_report"]["phase"]), ("active", "ready"))
            self.assertEqual(status["last_report"]["issues"], [])
            self.assertNotIn("limitaciones", sentinel.runtime.spoken[0])
            for _ in range(3):  # repeated activations while awake never start a second session
                await asyncio.to_thread(daemon.send_command, "activate", port)
            await asyncio.sleep(0.1)
            self.assertEqual(([e[0] for e in EVENTS].count("chime"), StartRuntime.peak), (1, 1))
            await asyncio.to_thread(daemon.send_command, "sleep", port)
            await self.wait_for(lambda: sentinel.state == "sentinel")
            await asyncio.sleep(0.1)
            self.assertEqual(sentinel.state, "sentinel")  # the queued presses were dropped, not replayed
            self.assertEqual([e[0] for e in EVENTS].count("runtime_stop"), 1)
            await asyncio.to_thread(daemon.send_command, "activate", port)
            await self.wait_for(lambda: sentinel.state == "active")
            self.assertEqual(([e[0] for e in EVENTS].count("chime"), [e[0] for e in EVENTS].count("start"), StartRuntime.peak), (2, 2, 1))
            await asyncio.to_thread(daemon.send_command, "quit", port)
            await asyncio.wait_for(runner, 3)
            self.assertEqual([e[0] for e in EVENTS].count("runtime_stop"), 2)  # every session runtime was stopped
            self.assertEqual([e[0] for e in EVENTS][-1], "mixer_stop")
            self.assertEqual(StartRuntime.live, 0)
        finally:
            sentinel.shutdown()
            server.close()
            await server.wait_closed()
            if not runner.done():
                await asyncio.wait_for(runner, 3)
        # owned cleanup: the port is free again for the next daemon
        again = await daemon.serve(sentinel, port)
        again.close()
        await again.wait_closed()

    async def test_second_daemon_is_rejected_and_the_first_keeps_serving(self):
        first, second = self.sentinel(StartRuntime), self.sentinel(StartRuntime)
        port = free_port()
        server = await daemon.serve(first, port)
        try:
            with self.assertRaises(OSError):
                await daemon.serve(second, port)
            with mock.patch.object(daemon, "Sentinel", return_value=second):
                self.assertEqual(await daemon.run_daemon(SimpleNamespace(daemon={"control_port": port})), 3)
            self.assertEqual((await asyncio.to_thread(daemon.send_command, "status", port))["state"], "idle")
        finally:
            server.close()
            await server.wait_closed()

    async def test_degraded_health_is_spoken_and_reported_not_claimed_operational(self):
        from jarvis.observability.event_hub import hub

        events = []
        unsubscribe = hub.subscribe(events.append)
        sentinel = self.sentinel(DegradedRuntime)
        task = asyncio.create_task(sentinel.run())
        try:
            await self.wait_for(lambda: sentinel.state == "sentinel")
            with self.assertLogs("jarvis.daemon", "WARNING") as logs:
                sentinel.request_activation("hotkey")
                await self.wait_for(lambda: sentinel.state == "active")
            self.assertTrue(any("startup degraded" in line for line in logs.output))
            report = sentinel.last_report
            self.assertEqual(report["phase"], "degraded")
            self.assertTrue(report["issues"])
            self.assertIn("limitaciones", sentinel.runtime.spoken[0])
            self.assertIn("startup.degraded", [e["name"] for e in events])
        finally:
            unsubscribe()
            sentinel.shutdown()
            await asyncio.wait_for(task, 3)

    async def test_voice_loop_failure_returns_to_sentinel_and_the_next_activation_works(self):
        crashes = []

        class Crash(StartRuntime):
            async def run_until_stopped(self):
                if not crashes:
                    crashes.append(1)
                    raise RuntimeError("voice loop crashed")
                await super().run_until_stopped()

        sentinel = self.sentinel(Crash)
        task = asyncio.create_task(sentinel.run())
        try:
            await self.wait_for(lambda: sentinel.state == "sentinel")
            with self.assertLogs("jarvis.daemon", "ERROR"):
                sentinel.request_activation("hotkey")
                await self.wait_for(lambda: [e[0] for e in EVENTS].count("runtime_stop") == 1)
                await self.wait_for(lambda: sentinel.state == "sentinel")
            sentinel.request_activation("hotkey")
            await self.wait_for(lambda: sentinel.state == "active")
            self.assertFalse(task.done())
        finally:
            sentinel.shutdown()
            await asyncio.wait_for(task, 3)

    async def test_quit_with_a_pending_first_clap_cancels_the_speculation(self):
        sentinel = self.sentinel(StartRuntime)
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        sentinel.detector.on_candidate(SimpleNamespace(time=1.0))
        await self.wait_for(lambda: sentinel.state == "candidate")
        sentinel.shutdown()
        await asyncio.wait_for(task, 3)
        self.assertNotIn("chime", [e[0] for e in EVENTS])  # a lone clap never reaches the startup sequence
        self.assertEqual(sentinel.voice.holders, frozenset())
        self.assertEqual([e[0] for e in EVENTS][-1], "mixer_stop")

    async def test_stop_while_startup_is_waiting_on_the_welcome_releases_everything(self):
        async def hung(self_runtime, text):
            await asyncio.sleep(30)

        sentinel = self.sentinel(StartRuntime)
        with mock.patch.object(VoiceRuntime, "_speak", hung):
            task = asyncio.create_task(sentinel.run())
            await self.wait_for(lambda: sentinel.state == "sentinel")
            sentinel.request_activation("control")
            await self.wait_for(lambda: sentinel.state == "starting")
            await self.wait_for(lambda: "start" in [e[0] for e in EVENTS])
            sentinel.shutdown()  # daemon quits mid-welcome
            await asyncio.wait_for(task, 3)
        self.assertIn("runtime_stop", [e[0] for e in EVENTS])
        self.assertEqual([e[0] for e in EVENTS][-1], "mixer_stop")
        self.assertEqual(sentinel.voice.holders, frozenset())


CpuTimes = namedtuple("CpuTimes", "user idle")


requires_psutil = unittest.skipUnless(importlib.util.find_spec("psutil"), "psutil not installed")


class HostMetricsTests(unittest.IsolatedAsyncioTestCase):
    @requires_psutil
    def test_load_and_rates_survive_a_change_of_thread(self):
        times = iter([[CpuTimes(100.0, 100.0)], [CpuTimes(103.0, 101.0)]])
        net = iter([SimpleNamespace(bytes_recv=1000, bytes_sent=0), SimpleNamespace(bytes_recv=5000, bytes_sent=0)])
        sampler = daemon.HostMetrics()
        with mock.patch("psutil.cpu_times", lambda percpu: next(times)), mock.patch("psutil.net_io_counters", lambda: next(net)),                 mock.patch("psutil.disk_io_counters", return_value=None), mock.patch("psutil.sensors_battery", return_value=None),                 mock.patch("jarvis.adapters.tools.desktop.gpu_status", return_value={"util_percent": 5.0}) as gpu,                 mock.patch.object(daemon.time, "monotonic", side_effect=[50.0, 52.0]):
            results = []
            for _ in range(2):
                thread = threading.Thread(target=lambda: results.append(sampler.sample()))
                thread.start()
                thread.join()
        self.assertNotIn("net_down_bps", results[0]["host"])
        self.assertEqual((results[1]["cpu_percent"], results[1]["host"]["cores"]), (75.0, [75.0]))
        self.assertEqual(results[1]["host"]["net_down_bps"], 2000)
        self.assertNotIn("disk_read_bps", results[1]["host"])
        self.assertEqual(gpu.call_count, 1)  # a process launch: read every 10 s, not on every sample
        self.assertNotIn("battery_percent", results[1]["host"])  # no battery: nothing is made up
        self.assertGreater(results[1]["host"]["processes"], 0)

    def test_volumes_skip_the_ones_that_do_not_answer(self):
        def usage(mount):
            if mount == "D:\\":
                raise PermissionError("locked")
            return SimpleNamespace(free=30, total=100)

        parts = [SimpleNamespace(mountpoint="C:\\", fstype="NTFS", opts="rw,fixed"), SimpleNamespace(mountpoint="D:\\", fstype="NTFS", opts="rw,fixed"),
                 SimpleNamespace(mountpoint="E:\\", fstype="", opts="cdrom")]
        fake = SimpleNamespace(disk_partitions=lambda all: parts, disk_usage=usage)
        self.assertEqual(daemon._volumes(fake), [{"mount": "C:\\", "free": 30, "total": 100}])

    @requires_psutil
    def test_on_battery_the_gpu_is_left_asleep(self):
        with mock.patch("psutil.sensors_battery", return_value=SimpleNamespace(power_plugged=False)),                 mock.patch("jarvis.adapters.tools.desktop.gpu_status") as gpu:
            self.assertIsNone(daemon.HostMetrics().sample()["gpu"])
        gpu.assert_not_called()

    def test_metrics_stay_out_of_the_event_log(self):
        written = []
        daemon._skip_high_rate(written.append)({"name": "system.metrics"})
        self.assertEqual(written, [])


class CoreSignalWiringTests(SentinelCase):
    def setUp(self):
        super().setUp()
        from jarvis.observability.event_hub import hub

        self.events = []
        self.addCleanup(hub.subscribe(lambda e: self.events.append(e) if e["name"].startswith("core.") else None))

    def kinds(self):
        return [e["kind"] for e in self.events if e["name"] == "core.signal"]

    def startups(self):
        return [e["phase"] for e in self.events if e["name"] == "core.signal" and e["kind"] == "startup"]

    async def run_session(self, runtime=StartRuntime, workspace=None):
        sentinel = self.sentinel(runtime)
        if workspace is not None:
            sentinel._workspace_starter = lambda: workspace
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        return sentinel, task

    async def finish(self, sentinel, task):
        sentinel.shutdown()
        await asyncio.wait_for(task, 3)

    async def test_two_claps_emit_candidate_then_ordered_startup_then_cleanup(self):
        sentinel, task = await self.run_session()
        sentinel.detector.on_candidate(SimpleNamespace(time=1.0))
        sentinel.request_activation("claps")
        await self.wait_for(lambda: sentinel.state == "active")
        sentinel.sleep()
        await self.wait_for(lambda: sentinel.state == "sentinel")
        signals = [e for e in self.events if e["name"] == "core.signal"]
        kinds = [e["kind"] for e in signals]
        self.assertEqual(kinds[0], "candidate")
        self.assertTrue(signals[0]["active"])
        phases = [e["phase"] for e in signals if e["kind"] == "startup"]
        self.assertEqual(phases, ["acknowledged", "initializing", "announcing", "ready"])
        self.assertLess(kinds.index("candidate"), kinds.index("startup"))
        self.assertEqual([e["seq"] for e in signals], sorted({e["seq"] for e in signals}))
        snapshots = [e for e in self.events if e["name"] == "core.snapshot"]
        self.assertEqual(len({e["generation"] for e in snapshots[:1]}), 1)
        last = snapshots[-1]
        self.assertTrue(last["fences"]["stopped"] and last["fences"]["cleaned_up"])
        await self.finish(sentinel, task)

    async def test_single_clap_expiry_clears_candidate_without_startup(self):
        sentinel, task = await self.run_session()
        sentinel.detector.on_candidate(SimpleNamespace(time=1.0))
        sentinel.detector.on_candidate_expired("timeout")
        await self.wait_for(lambda: self.kinds().count("candidate") == 2)
        flags = [e["active"] for e in self.events if e["name"] == "core.signal" and e["kind"] == "candidate"]
        self.assertEqual(flags, [True, False])
        self.assertNotIn("startup", self.kinds())
        await self.finish(sentinel, task)

    async def test_sleep_during_startup_emits_cancelled_then_cleanup_snapshot(self):
        async def slow_speak(self_runtime, text):
            await asyncio.sleep(5)

        with mock.patch.object(VoiceRuntime, "_speak", slow_speak):
            sentinel, task = await self.run_session()
            sentinel.request_activation("hotkey")
            await self.wait_for(lambda: "announcing" in self.startups())
            sentinel.sleep()
            await self.wait_for(lambda: sentinel.state == "sentinel", timeout=3)
        phases = [e["phase"] for e in self.events if e["name"] == "core.signal" and e["kind"] == "startup"]
        self.assertEqual(phases[-1], "cancelled")
        self.assertNotIn("ready", phases)
        last = [e for e in self.events if e["name"] == "core.snapshot"][-1]
        self.assertTrue(last["fences"]["cleaned_up"])
        self.assertEqual(last["facts"]["startup"], "cancelled")
        await self.finish(sentinel, task)

    async def test_unhealthy_service_marks_partial_and_degraded(self):
        sentinel, task = await self.run_session(DegradedRuntime)
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        startups = [e for e in self.events if e["name"] == "core.signal" and e["kind"] == "startup"]
        self.assertTrue(next(e for e in startups if e["phase"] == "announcing")["partial"])
        self.assertEqual(startups[-1]["phase"], "degraded")
        await self.finish(sentinel, task)

    async def test_muted_output_never_claims_playback(self):
        sentinel, task = await self.run_session()
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        self.assertNotIn("playback-start", self.kinds())
        self.assertEqual(self.startups()[-1], "ready")
        await self.finish(sentinel, task)

    async def test_workspace_results_become_one_apps_snapshot(self):
        async def starter():
            return {"code": {"status": "launched"}, "api": {"status": "timeout"}, "odd": "garbage"}

        sentinel, task = await self.run_session(workspace=starter)
        sentinel.request_activation("hotkey")
        await self.wait_for(lambda: sentinel.state == "active")
        await self.wait_for(lambda: any(e["facts"]["apps"] for e in self.events if e["name"] == "core.snapshot"))
        sentinel.sleep()
        await self.wait_for(lambda: sentinel.state == "sentinel")
        apps = [e["facts"]["apps"] for e in self.events if e["name"] == "core.snapshot" and e["facts"]["apps"]]
        self.assertEqual({a["id"]: a["status"] for a in apps[0]}, {"code": "ready", "api": "failed"})
        await self.finish(sentinel, task)

    def test_malformed_workspace_report_is_ignored(self):
        sentinel = self.sentinel()
        for bad in (None, [], "x", {"a": "b"}):
            sentinel._publish_apps(bad)
        self.assertEqual(self.events, [])


class ClapHandoff:
    async def feed(self, sentinel, times):
        signal = synthetic_claps([6.0 + t for t in times], 9.5)  # 6 s of quiet outlasts the post-resume cooldown
        for start in range(0, signal.size, daemon._BLOCK):
            sentinel._on_audio(signal[start:start + daemon._BLOCK])
            if start % 3200 == 0:
                await asyncio.sleep(0)

    async def run_with(self, times):
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        await self.wait_for(lambda: sentinel.state == "sentinel")
        await self.feed(sentinel, times)
        if len(times) >= sentinel.detector.tuning.claps_required:
            await self.wait_for(lambda: sentinel.state == "active")
        else:
            await asyncio.sleep(0.2)
        return sentinel, task

    async def finish(self, sentinel, task):
        sentinel.shutdown()
        await asyncio.wait_for(task, 3)


class TwoClapDefaultTests(ClapHandoff, SentinelCase):
    def test_default_tuning_is_two_claps_and_unchanged_by_the_daemon(self):
        from jarvis.adapters.audio.claps import ClapTuning

        self.assertEqual(ClapTuning().claps_required, 2)
        self.assertEqual(daemon.clap_tuning(self.config), ClapTuning())  # no calibration file, nothing pinned

    async def run_capturing(self, times):
        from jarvis.observability.event_hub import hub

        events = []
        unsubscribe = hub.subscribe(events.append)
        try:
            sentinel, task = await self.run_with(times)
        except BaseException:
            unsubscribe()
            raise
        return sentinel, task, events, unsubscribe

    @staticmethod
    def activation(events):
        return [e for e in events if e["name"].startswith("activation.")]

    async def test_two_claps_activate_by_default(self):
        sentinel, task, events, unsubscribe = await self.run_capturing([0.0, 0.45])
        try:
            self.assertEqual(sentinel.detector.tuning.claps_required, 2)
            self.assertEqual(sentinel.state, "active")
            self.assertGreaterEqual(sentinel._last_gesture["confidence"], 0.55)
            confirmed = [e for e in events if e["name"] == "activation.confirmed"]
            self.assertEqual([e["source"] for e in confirmed], ["claps"])
        finally:
            unsubscribe()
            await self.finish(sentinel, task)

    async def test_one_clap_speculates_then_expires_without_startup(self):
        sentinel, task, events, unsubscribe = await self.run_capturing([0.0])
        try:
            await self.wait_for(lambda: sentinel.state == "sentinel" and sentinel.voice.state.value == "cold")
            seen = self.activation(events)
            self.assertEqual([e["name"] for e in seen], ["activation.started", "activation.cancelled"])
            self.assertEqual(seen[0]["source"], "first_clap")
            self.assertEqual(sentinel.voice.tts.stops, 1)  # speculation was loaded, then undone
            names = [e[0] for e in EVENTS]
            self.assertNotIn("chime", names)
            self.assertNotIn("listening", names)
        finally:
            unsubscribe()
            await self.finish(sentinel, task)

    async def test_third_clap_does_not_restart_activation(self):
        sentinel, task, events, unsubscribe = await self.run_capturing([0.0, 0.45, 0.9])
        try:
            self.assertEqual(sentinel.state, "active")
            self.assertEqual([e["name"] for e in self.activation(events)], ["activation.started", "activation.confirmed"])
            self.assertEqual([e[0] for e in EVENTS].count("listening"), 1)
            self.assertEqual([e[0] for e in EVENTS].count("chime"), 1)
        finally:
            unsubscribe()
            await self.finish(sentinel, task)


class VoiceLifecycleTests(ClapHandoff, SentinelCase):
    def sentinel(self, runtime=VoiceRuntime):
        from jarvis.application.voice_manager import VoiceModelManager, VoicePolicy

        sentinel = super().sentinel(runtime)
        sentinel.voice = VoiceModelManager(
            FakeClone, VoicePolicy(max_gpu_mb=0, speculative_min_interval_seconds=0, cooldown_seconds=0.5),
            free_vram=lambda: None, running_processes=set)
        return sentinel

    async def test_first_clap_loads_next_session_reuses_cooldown_evicts(self):
        from jarvis.observability.event_hub import hub

        events = []
        unsubscribe = hub.subscribe(lambda e: events.append(e["name"]))
        sentinel, task = await self.run_with([0.0, 0.45])
        try:
            voice = sentinel.voice
            await self.wait_for(lambda: voice.state.value == "warm")
            clone = voice.tts
            self.assertEqual((voice.loads, clone.starts, clone.stops), (1, 1, 0))  # speculative load reused
            self.assertIn("voice.loading", events)

            sentinel.runtime.voice_loop.last_activity -= 10  # idle watchdog ends session one
            await self.wait_for(lambda: sentinel.state == "sentinel" and voice.state.value == "cooldown", timeout=3)
            self.assertEqual(clone.stops, 0)  # kept warm after the session

            sentinel.request_activation("control")  # inside the cooldown window
            await self.wait_for(lambda: sentinel.state == "active")
            await self.wait_for(lambda: voice.state.value == "warm")
            self.assertEqual((voice.loads, clone.starts, clone.stops), (1, 1, 0))  # warm model reused
            self.assertTrue(all(e[1] is clone for e in EVENTS if e[0] == "voice_clone"))

            sentinel.runtime.voice_loop.last_activity -= 10
            await self.wait_for(lambda: sentinel.state == "sentinel" and voice.state.value == "cooldown", timeout=3)
            await self.wait_for(lambda: voice.state.value == "cold", timeout=3)
            self.assertEqual((clone.stops, voice.loads), (1, 1))
            self.assertIn("voice.evicted", events)
        finally:
            unsubscribe()
            await self.finish(sentinel, task)


def wav_bytes(frames=b"\0\0" * 80):
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(frames)
    return buffer.getvalue()


class PlayRuntime(StartRuntime):
    def __init__(self, config, voice_clone=None):
        super().__init__(config, voice_clone)
        self.played = []

        async def play(stream, context):
            self.played.append(stream)

        self.components.audio_output.play = play


class ReenrollTests(SentinelCase):
    def setUp(self):
        from dataclasses import replace

        super().setUp()
        StartRuntime.live = StartRuntime.peak = 0
        self.profile = Path(self.tmp.name) / "profile"
        self.profile.mkdir()
        (self.profile / "profile.json").write_text(json.dumps({"name": "owner"}))
        self.write_reference(b"\0\0" * 100)
        self.config = replace(self.config, tts=replace(self.config.tts, provider="qwen_clone", profile_dir=str(self.profile)))

    def write_reference(self, frames):
        (self.profile / "reference.wav").write_bytes(wav_bytes(frames))

    def sentinel(self, runtime=PlayRuntime):
        from jarvis.application.voice_manager import VoiceModelManager, VoicePolicy

        sentinel = super().sentinel(runtime)
        sentinel.voice = VoiceModelManager(
            FakeClone, VoicePolicy(max_gpu_mb=0, speculative_min_interval_seconds=0, cooldown_seconds=30),
            free_vram=lambda: None, running_processes=set)
        return sentinel

    @staticmethod
    def record_welcomes(sentinel):
        from jarvis.application.startup import welcome_texts

        for text in welcome_texts(daemon.startup_options(sentinel.config)):
            sentinel.welcome_cache.put(text, wav_bytes())

    async def session(self, sentinel):
        sentinel.request_activation("control")
        await self.wait_for(lambda: sentinel.state == "active")
        await self.wait_for(lambda: sentinel.voice.state.value == "warm")
        report = dict(sentinel.last_report)
        sentinel.runtime.voice_loop.last_activity -= 10  # idle watchdog ends the session
        await self.wait_for(lambda: sentinel.state == "sentinel" and sentinel.voice.state.value == "cooldown", timeout=3)
        return report

    async def test_reenrolled_profile_drops_welcomes_and_reloads_the_warm_clone(self):
        from jarvis.observability.event_hub import hub

        events = []
        unsubscribe = hub.subscribe(events.append)
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        try:
            await self.wait_for(lambda: sentinel.state == "sentinel")
            self.record_welcomes(sentinel)
            old_hash = sentinel.status()["voice_cache"]
            self.assertEqual((await self.session(sentinel))["welcome_source"], "cache")
            clone = sentinel.voice.tts
            self.assertEqual((sentinel.voice.loads, clone.stops), (1, 0))

            self.write_reference(b"\0\0" * 400)  # re-enroll while the daemon runs
            report = await self.session(sentinel)
            self.assertNotEqual(report["welcome_source"], "cache")
            self.assertEqual(list(sentinel.welcome_cache.dir.glob("*.wav")), [])
            self.assertNotEqual(sentinel.status()["voice_cache"], old_hash)
            self.assertEqual((clone.stops, sentinel.voice.loads), (1, 2))  # old profile's clone dropped, new one loaded
            evicted = [e for e in events if e["name"] == "voice.evicted" and "voice profile changed" in e.get("reason", "")]
            self.assertEqual(len(evicted), 1)
        finally:
            unsubscribe()
            sentinel.shutdown()
            await asyncio.wait_for(task, 3)

    async def test_unchanged_profile_reuses_the_warm_clone_and_the_cached_welcome(self):
        from jarvis.observability.event_hub import hub

        events = []
        unsubscribe = hub.subscribe(events.append)
        sentinel = self.sentinel()
        task = asyncio.create_task(sentinel.run())
        try:
            await self.wait_for(lambda: sentinel.state == "sentinel")
            self.record_welcomes(sentinel)
            self.assertEqual((await self.session(sentinel))["welcome_source"], "cache")
            self.assertEqual((await self.session(sentinel))["welcome_source"], "cache")
            self.assertEqual((sentinel.voice.loads, sentinel.voice.tts.stops), (1, 0))
            self.assertFalse([e for e in events if "voice profile changed" in str(e.get("reason", ""))])
        finally:
            unsubscribe()
            sentinel.shutdown()
            await asyncio.wait_for(task, 3)

    async def test_busy_clone_keeps_the_stale_flag_until_it_can_be_evicted(self):
        sentinel = self.sentinel()
        self.assertTrue(await sentinel.voice.speculate("test"))
        sentinel.voice.tts.busy = True
        self.write_reference(b"\0\0" * 400)
        await sentinel._refresh_voice_identity()
        self.assertEqual((sentinel._voice_stale, sentinel.voice.state.value), (True, "speculative"))
        sentinel.voice.tts.busy = False
        await sentinel._refresh_voice_identity()
        self.assertEqual((sentinel._voice_stale, sentinel.voice.state.value), (False, "cold"))

    async def test_unreadable_identity_is_logged_and_never_blocks_activation(self):
        sentinel = self.sentinel()
        before = sentinel.welcome_cache
        with mock.patch("jarvis.adapters.tts.voice_cache.voice_identity", side_effect=OSError("disk gone")):
            with self.assertLogs("jarvis.daemon", "WARNING"):
                await sentinel._refresh_voice_identity()
        self.assertIs(sentinel.welcome_cache, before)
        self.assertFalse(sentinel._voice_stale)

    async def test_welcomes_are_not_recorded_while_the_clone_may_hold_the_old_voice(self):
        from jarvis.application.startup import welcome_texts

        class Recorder:
            async def synthesize(self, texts, context):
                async for _ in texts:
                    yield wav_bytes()

        sentinel = self.sentinel()
        runtime, options = PlayRuntime(sentinel.config), daemon.startup_options(sentinel.config)
        cache = sentinel.welcome_cache
        with mock.patch.object(daemon, "_clone", return_value=Recorder()), mock.patch.object(daemon, "_wait_voice", return_value=True):
            sentinel._voice_stale = True
            await sentinel._record_welcomes(runtime, options, cache)
            self.assertEqual(cache.stats()["entries"], 0)
            sentinel._voice_stale = False
            await sentinel._record_welcomes(runtime, options, SimpleNamespace(get=lambda text: None))  # a cache the sentinel has since replaced
            self.assertEqual(cache.stats()["entries"], 0)
            await sentinel._record_welcomes(runtime, options, cache)
            self.assertEqual(cache.stats()["entries"], len(set(welcome_texts(options))))


class ThreeClapHandoffTests(ClapHandoff, SentinelCase):
    claps = {"claps_required": 3}

    def test_three_claps_are_a_config_choice_that_leaves_other_defaults_alone(self):
        from dataclasses import replace

        from jarvis.adapters.audio.claps import ClapTuning

        self.assertEqual(daemon.clap_tuning(self.config), replace(ClapTuning(), claps_required=3))

    async def test_two_claps_do_not_activate_but_three_do(self):
        sentinel, task = await self.run_with([0.0, 0.45])
        self.assertNotEqual(sentinel.state, "active")
        self.assertNotIn("chime", [e[0] for e in EVENTS])
        await self.finish(sentinel, task)
        EVENTS.clear()
        sentinel, task = await self.run_with([0.0, 0.45, 0.9])
        self.assertEqual(sentinel.state, "active")
        self.assertEqual(sentinel.detector.tuning.claps_required, 3)
        await self.finish(sentinel, task)

    def test_unsupported_claps_required_is_rejected_at_config_load(self):
        root = Path(self.tmp.name)
        (root / "bad.json").write_text(json.dumps({"runtime": {}, "claps": {"claps_required": 4}}))
        with self.assertRaises(ValueError):
            load_config(root / "bad.json")


class HotkeyTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(daemon.parse_hotkey("ctrl+alt+j"), (0x4003, ord("J")))
        self.assertEqual(daemon.parse_hotkey("win+shift+F9"), (0x400C, 0x78))
        for bad in ("", "hyper+j", "ctrl+enter"):
            with self.assertRaises(ValueError):
                daemon.parse_hotkey(bad)


class VramGuardTests(unittest.TestCase):
    def test_ollama_preload_skipped_when_clone_owns_the_gpu(self):
        from jarvis.adapters.models.ollama import OllamaProvider
        from jarvis.application import runtime as rt

        provider = OllamaProvider(base_url="http://127.0.0.1:1", model="m")
        with mock.patch.object(OllamaProvider, "warm_up") as warm:
            rt._warm_up(SimpleNamespace(providers=[provider]), None, 5000, free_vram=lambda: 1500)
            warm.assert_not_called()
            rt._warm_up(SimpleNamespace(providers=[provider]), None, 5000, free_vram=lambda: 7000)
            warm.assert_called_once()
            rt._warm_up(SimpleNamespace(providers=[provider]), None, None, free_vram=lambda: 10)
            self.assertEqual(warm.call_count, 2)  # no clone configured: no guard

    def test_cpu_only_fallback_is_preloaded_even_when_vram_is_low(self):
        from jarvis.adapters.models.ollama import OllamaProvider
        from jarvis.application import runtime as rt

        primary = OllamaProvider(base_url="http://127.0.0.1:1", model="big")
        cpu = OllamaProvider(base_url="http://127.0.0.1:1", model="small", extra_body={"options": {"num_gpu": 0}})
        gpu = OllamaProvider(base_url="http://127.0.0.1:1", model="mid", extra_body={"options": {"num_gpu": 20}})
        cloud = SimpleNamespace(name="cloud")
        warmed = []
        with mock.patch.object(OllamaProvider, "warm_up", autospec=True, side_effect=lambda self, *a, **k: warmed.append(self.model) or True):
            rt._warm_up(SimpleNamespace(providers=[cloud, cpu, gpu]), None, 5000, free_vram=lambda: 100)
        self.assertEqual(["small"], warmed)
        warmed.clear()
        with mock.patch.object(OllamaProvider, "warm_up", autospec=True, side_effect=lambda self, *a, **k: warmed.append(self.model) or True):
            rt._warm_up(SimpleNamespace(providers=[primary, cpu]), None, 5000, free_vram=lambda: 100)
        self.assertEqual(["small"], warmed)  # primary skipped by the VRAM gate, CPU fallback is not gated

    def test_failed_cpu_fallback_preload_only_logs_a_warning(self):
        from jarvis.adapters.models.ollama import OllamaProvider
        from jarvis.application import runtime as rt

        cpu = OllamaProvider(base_url="http://127.0.0.1:1", model="small", extra_body={"options": {"num_gpu": 0}})
        with mock.patch.object(OllamaProvider, "warm_up", return_value=False):
            with self.assertLogs("jarvis.runtime", level="WARNING") as logs:
                rt._warm_up(SimpleNamespace(providers=[SimpleNamespace(name="cloud"), cpu]), None)
        self.assertTrue(any("CPU-resident fallback preload failed" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
