"""Test-only: play a speech WAV through the real StreamRenderer and publish what it measures.

Everything on the path is production code (StreamRenderer slicing, pcm_envelope,
pcm_bands, CoreSignals, serve_events) except the audio device: a stand-in whose
write blocks for the duration of the slice, like a real device, and makes no
sound. POST /speak plays SPEECH_WAV once; GET /log returns every output sample
with the wall-clock time it was published. Never deploy this fixture.
"""
import asyncio
import json
import os
import signal
import sys
import time
import types
from pathlib import Path

from jarvis.adapters.audio.output import StreamRenderer
from jarvis.observability.core_signals import CoreSignals
from jarvis.observability.event_hub import EventHub
from jarvis.observability.event_stream import serve_events


class SilentDevice:
    latency = 0.0

    def __init__(self, samplerate=None, channels=None, dtype=None, device=None):
        self.rate = samplerate
        self.active = False

    def start(self):
        self.active = True

    def write(self, samples):
        time.sleep(len(samples) / self.rate)

    def abort(self):
        self.active = False

    def close(self):
        self.active = False


async def main():
    if os.environ.get("SPEECH_DEVICE") != "real":  # SPEECH_DEVICE=real plays aloud on the default output device
        sys.modules["sounddevice"] = types.SimpleNamespace(OutputStream=SilentDevice, PortAudioError=OSError)
    wav = Path(os.environ["SPEECH_WAV"]).read_bytes()
    hub = EventHub()
    signals = CoreSignals(hub)
    render = StreamRenderer(signals=signals)
    log: list[dict] = []
    turns = 0

    def record(event: dict) -> None:
        if event.get("name") == "core.signal" and event.get("kind") in ("output", "playback-start", "playback-end"):
            log.append({"t": time.time(), "kind": event["kind"], "level": event.get("level"), "bands": event.get("bands"), "flux": event.get("flux")})

    hub.subscribe(record)

    async def speak() -> None:
        nonlocal turns
        turns += 1
        turn = f"speech-{turns}"
        signals.turn_start(turn)
        await render(turn, wav)
        signals.playback_end(turn, "ended")
        signals.turn_end(turn, True)

    tasks: set[asyncio.Task] = set()

    async def listener(reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            method, target, _ = head.split(b"\r\n", 1)[0].decode().split(" ", 2)
            if method == "POST" and target == "/speak":
                task = asyncio.get_running_loop().create_task(speak())
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                body = b'{"ok": true}'
            elif method == "GET" and target == "/log":
                body = json.dumps({"playing": bool(tasks), "samples": log}).encode()
            else:
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            await writer.drain()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError, ConnectionError):
            pass
        finally:
            writer.close()

    async def host_metrics() -> None:  # this computer's real numbers, sampled by the daemon's own code
        from jarvis.apps.daemon import HostMetrics  # noqa: PLC0415

        sampler = HostMetrics()
        while True:
            hub.publish("system.metrics", **await asyncio.to_thread(sampler.sample))
            await asyncio.sleep(2)

    metrics = asyncio.get_running_loop().create_task(host_metrics())  # noqa: F841 - kept referenced for the server's lifetime
    server = await serve_events(hub, os.environ["CORE_TEST_TOKEN"], static_dir=Path("ui/dist"), snapshot=signals.snapshot)
    probe = await asyncio.start_server(listener, "127.0.0.1", 0)
    print(f"READY {server.sockets[0].getsockname()[1]} {probe.sockets[0].getsockname()[1]}", flush=True)
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    server.close()
    probe.close()


if __name__ == "__main__":
    asyncio.run(main())
