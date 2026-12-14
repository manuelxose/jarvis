"""Voice audition, measured: ``python -m jarvis.setup.demo tts --engine sapi --text "..." --config <config.json>``.

Runs under the runtime interpreter. Synthesizes the sentence with exactly the engine asked for (no
silent fallback: if that engine fails, the failure is the result) and prints one JSON line with the
audio and the two times that matter to the ear: until the first sound, and until the last.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

ENGINES = ("sapi", "qwen_clone", "alibaba_qwen")


async def _chunks(tts: Any, text: str, mark: Any = None) -> list[str]:
    from jarvis.core.contracts import TurnContext  # noqa: PLC0415
    from jarvis.core.turn import CancellationToken  # noqa: PLC0415

    async def sentence() -> Any:
        yield text

    chunks = []
    async for chunk in tts.synthesize(sentence(), TurnContext("audition", "audition", time.monotonic() + 180, CancellationToken())):
        if mark is not None and not chunks:
            mark()
        chunks.append(base64.b64encode(chunk).decode("ascii"))
    assert chunks, "el motor no ha producido audio"
    return chunks


async def _load(tts: Any) -> None:
    start = getattr(tts, "start", None)
    if start is not None:  # the cloned voice loads a model: that wait is reported apart from the speaking time
        await start()
        await asyncio.wait_for(tts.wait_ready(), timeout=150)


async def _speak(tts: Any, text: str) -> dict[str, Any]:
    started, first = time.monotonic(), []
    await _load(tts)
    loaded = time.monotonic()
    try:
        chunks = await _chunks(tts, text, lambda: first.append(time.monotonic()))
    finally:
        stop = getattr(tts, "stop", None)
        if stop is not None:
            await stop()
    return {"chunks": chunks, "load_s": round(loaded - started, 2), "first_audio_s": round(first[0] - loaded, 2), "total_s": round(time.monotonic() - loaded, 2),
            "characters": len(text)}


async def _narrate(tts: Any) -> None:
    """The guide's own voice: load the engine once, then speak each stdin line. ``{"text"}`` in, ``{"chunks"}`` out; ends with stdin."""
    try:
        await _load(tts)
        print(json.dumps({"ready": True}), flush=True)
        while line := await asyncio.to_thread(sys.stdin.readline):
            print(json.dumps({"chunks": await _chunks(tts, str(json.loads(line)["text"])[:600])}), flush=True)
    finally:  # the voice worker is a grandchild: it must not outlive this process holding the GPU
        stop = getattr(tts, "stop", None)
        if stop is not None:
            await stop()


def audition(config_path: Path, engine: str, text: str, voice: str = "") -> dict[str, Any]:
    from jarvis.adapters.tts.resolve import resolve_tts  # noqa: PLC0415
    from jarvis.config import load_config  # noqa: PLC0415

    config = load_config(config_path)
    config = replace(config, tts=replace(config.tts, provider=engine, **({"voice": voice} if voice else {})))
    return {"engine": engine, **asyncio.run(_speak(resolve_tts(config), text))}


def narrate(config_path: Path, profile_dir: str) -> None:
    from jarvis.adapters.tts.resolve import resolve_tts  # noqa: PLC0415
    from jarvis.config import load_config  # noqa: PLC0415

    config = load_config(config_path)
    asyncio.run(_narrate(resolve_tts(replace(config, tts=replace(config.tts, provider="qwen_clone", profile_dir=profile_dir)))))


def enroll(profile: Path, seconds: float) -> dict[str, Any]:
    """Record the owner reading the fixed text, build the voice profile and its preview. Only called with their consent."""
    from jarvis import voice_profile  # noqa: PLC0415
    from jarvis.adapters.tts.qwen_clone import default_worker_python  # noqa: PLC0415

    recording = voice_profile.record(profile.parent / f"{profile.name}-recording.wav", seconds)
    try:
        meta = voice_profile.enroll(recording, profile, ref_text=voice_profile.READ_ALOUD)
    finally:
        recording.unlink(missing_ok=True)  # the profile keeps its own copy
    return {"profile": profile.name, "meta": meta, "prepared": voice_profile.prepare(profile, default_worker_python()) == 0}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jarvis.setup.demo")
    parser.add_argument("what", choices=("tts", "enroll", "narrate"))
    parser.add_argument("--config", default="")
    parser.add_argument("--engine", choices=ENGINES, default="sapi")
    parser.add_argument("--profile-dir", default="")
    parser.add_argument("--seconds", type=float, default=12.0)
    parser.add_argument("--consent", action="store_true", help="enroll: the owner authorized cloning their own voice")
    parser.add_argument("--text", default="Buenas tardes, señor. Todos los sistemas están a su disposición.")
    parser.add_argument("--voice", default="")
    parser.add_argument("--no-audio", action="store_true", help="print the timings only")
    args = parser.parse_args(argv)
    if args.what == "narrate":
        narrate(Path(args.config), args.profile_dir)
        return 0
    try:
        if args.what == "enroll":
            assert args.consent and args.profile_dir, "la clonación de voz necesita la autorización expresa del propietario"
            result = enroll(Path(args.profile_dir), min(max(args.seconds, 6.0), 30.0))
        else:
            result = audition(Path(args.config), args.engine, args.text[:300], args.voice)
    except Exception as error:  # noqa: BLE001 - the audition's failure is its result
        result = {"engine": args.engine, "error": f"{type(error).__name__}: {error}"[:300]}
    if args.no_audio:
        result.pop("chunks", None)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
