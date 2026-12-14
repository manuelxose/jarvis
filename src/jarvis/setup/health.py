"""Validation & Calibration Engine: real checks against the installed runtime.

Run with the runtime interpreter: ``python -m jarvis.setup.health --config <config.json>``. One JSON
line per check as it finishes, then a summary line. A check that needs the owner's ears, voice or
hands is reported as ``pending_owner`` (the interface runs it with them); it is never counted as OK.
Everything destructive runs on temporary files: the owner's memory, automations and emergency stop
are not touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable, Iterator

PHRASE = "comprobación de sistemas de Jarvis"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# What the owner must try personally, per decision; the interface owns these tests.
OWNER_TESTS = (
    ("speaker", "Altavoces: ¿me oye con claridad?", lambda c: True),
    ("microphone", "Micrófono: ¿le oigo bien?", lambda c: True),
    ("claps", "Palmadas de activación", lambda c: bool(c.claps.get("enabled"))),
    ("wake_word", "Palabra de activación «hey Jarvis»", lambda c: bool(c.daemon.get("wake_word"))),
    ("hotkey", "Atajo de teclado de activación", lambda c: bool(c.daemon.get("hotkey"))),
)


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in plain if ch.isalnum() or ch == " ")


def _context() -> Any:
    from jarvis.core.contracts import TurnContext  # noqa: PLC0415
    from jarvis.core.turn import CancellationToken  # noqa: PLC0415

    return TurnContext("health", "health", time.monotonic() + 120, CancellationToken())


def check_memory(config: Any) -> str:
    from jarvis.adapters.memory.store import MemoryStore  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        store = MemoryStore(str(Path(tmp) / "memory.db"))
        try:
            store.set_preference("calibration", "ok")
            reopened = MemoryStore(str(Path(tmp) / "memory.db"))
            try:
                assert reopened.get_preferences().get("calibration") == "ok", "lo guardado no se recupera tras reabrir"
            finally:
                reopened.close()
        finally:
            store.close()
    return "Guarda y recupera datos después de cerrar y volver a abrir."


def check_automation(config: Any) -> str:
    from jarvis.application.automations import AutomationEngine, AutomationStore  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        store = AutomationStore(Path(tmp) / "automations.db")
        try:
            engine = AutomationEngine(store, execute=None)  # type: ignore[arg-type]
            created = engine.create("calibración", {"type": "interval", "seconds": 3600}, [{"tool": "get_time", "arguments": {}}])
            assert any(a.automation_id == created.automation_id for a in AutomationEngine(store, execute=None).list()), "no persiste"  # type: ignore[arg-type]
            engine.delete(created.automation_id)
            assert not engine.list(), "no se borra"
        finally:
            store.close()
    return "Crea, conserva y elimina una rutina de prueba."


def check_emergency_stop(config: Any) -> str:
    from jarvis.adapters.tools.gateway import Halt, Risk, Tool, ToolGateway, ToolPermissionDenied  # noqa: PLC0415

    class Probe(Tool):
        name, description, risk = "calibration_probe", "prueba", Risk.READ_ONLY
        input_schema = {"type": "object", "properties": {}}

        async def execute(self, arguments: Any, context: Any) -> str:
            return "ran"

    with tempfile.TemporaryDirectory() as tmp:
        record = Path(tmp) / "halt.json"
        halt = Halt()
        halt.attach(record)
        gateway = ToolGateway([Probe()], halt=halt)

        async def attempt() -> bool:
            try:
                await gateway.execute("calibration_probe", {}, _context())
                return True
            except ToolPermissionDenied:
                return False

        assert asyncio.run(attempt()), "la herramienta de prueba no se ejecuta antes de la parada"
        halt.engage("calibración")
        assert not asyncio.run(attempt()), "la parada no bloquea la ejecución"
        assert Halt().attach(record), "la parada no sobrevive a un reinicio"
        halt.release()
        assert asyncio.run(attempt()), "no se reanuda tras liberar la parada"
    return "La parada bloquea toda acción, sobrevive a un reinicio y se libera solo cuando usted lo ordena."


def check_permissions(config: Any) -> str:
    """Every switched-off capability is refused by the real gateway, whatever asks for it."""
    from jarvis.adapters.tools.gateway import Risk, Tool, ToolPermissionDenied  # noqa: PLC0415
    from jarvis.application.runtime import _build_tools  # noqa: PLC0415

    patterns = list(config.desktop.get("disabled_tools", []))
    if not patterns:
        return "No hay funciones desactivadas; nada que bloquear."
    gateway = _build_tools(config, confirmer=None, offline=True)

    async def denied(name: str) -> bool:
        class Probe(Tool):
            description, risk = "prueba", Risk.READ_ONLY
            input_schema = {"type": "object", "properties": {}}

            async def execute(self, arguments: Any, context: Any) -> str:
                return "ran"

        probe = Probe()
        probe.name = name
        gateway.register(probe)
        try:
            await gateway.execute(name, {}, _context())
        except ToolPermissionDenied:
            return gateway.is_blocked(name)
        return False

    leaked = [p for p in patterns if not asyncio.run(denied(p.replace("*", "calibration")))]
    assert not leaked, f"funciones desactivadas que siguen respondiendo: {leaked}"
    return f"Las {len(patterns)} familias de herramientas desactivadas se rechazan fuera del modelo."


def check_model(config: Any) -> str:
    local = next((p for p in config.models.providers if p.kind == "ollama"), None)
    if local is None:
        raise Skip("No hay modelo local configurado.")
    body = json.dumps({"model": local.model, "prompt": "Responde solo con la palabra: operativo", "stream": False, "options": {"num_predict": 12}}).encode()
    started = time.monotonic()
    with urllib.request.urlopen(urllib.request.Request(local.base_url.rstrip("/") + "/api/generate", body, {"Content-Type": "application/json"}), timeout=120) as reply:
        text = json.loads(reply.read()).get("response", "").strip()
    assert text, "el modelo no ha devuelto texto"
    return f"{local.model} respondió «{text[:40]}» en {time.monotonic() - started:.1f} s."


def check_hearing(config: Any) -> str:
    """A Windows voice says a known phrase into a file and the configured recognizer must understand it."""
    from jarvis.application.runtime import _build_stt_chain  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "phrase.wav"
        script = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'es*' } | Select-Object -First 1; "
                  "if (-not $v) { exit 3 }; $s.SelectVoice($v.VoiceInfo.Name); "
                  "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono'); "
                  f"$s.SetOutputToWaveFile('{wav}', $f); $s.Speak('{PHRASE}'); $s.Dispose()")
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, timeout=60, creationflags=_NO_WINDOW)
        if done.returncode == 3:
            raise Skip("Windows no tiene una voz en español para generar la frase de prueba.")
        assert done.returncode == 0 and wav.is_file(), "no he podido generar la frase de prueba"
        with wave.open(str(wav), "rb") as audio:
            pcm = audio.readframes(audio.getnframes())

    async def listen() -> str:
        async def chunks() -> Any:
            yield pcm

        heard = ""
        async for transcript in _build_stt_chain(config).transcribe(chunks(), _context()):
            heard = transcript.text
        return heard

    started = time.monotonic()
    heard = asyncio.run(listen())
    wanted, got = set(_fold(PHRASE).split()), set(_fold(heard).split())
    assert len(wanted & got) >= len(wanted) - 1, f"entendí «{heard}» en lugar de «{PHRASE}»"
    return f"Entendí «{heard.strip()}» en {time.monotonic() - started:.1f} s (incluye la carga del modelo)."


def check_doctor(config_path: Path) -> Iterator[dict[str, Any]]:
    """The runtime's own health report, one row per component."""
    done = subprocess.run([sys.executable, "-m", "jarvis", "doctor", "--json", "--config", str(config_path)], capture_output=True, timeout=300,
                          creationflags=_NO_WINDOW, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        report = json.loads(done.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except (ValueError, IndexError):
        yield {"id": "runtime", "label": "Arranque del motor", "state": "failed", "detail": done.stderr.decode("utf-8", "replace")[-300:] or "sin salida"}
        return
    # "degraded" means the runtime starts and works with an optional part missing: reported as such, not as a failure.
    state = {"ready": "ok", "degraded": "degraded"}.get(report["state"], "failed")
    yield {"id": "runtime", "label": "Arranque del motor", "state": state, "detail": f"estado: {report['state']}"}
    for name, health in sorted(report.get("components", {}).items()):
        status = health.get("status")
        yield {"id": f"component:{name}", "label": f"Componente {name}", "state": "ok" if status == "healthy" else ("degraded" if status == "degraded" else "failed"),
               "detail": health.get("detail") or ""}


class Skip(Exception):
    pass


CHECKS: tuple[tuple[str, str, Callable[[Any], str]], ...] = (
    ("memory", "Memoria persistente", check_memory),
    ("automation", "Rutinas y automatizaciones", check_automation),
    ("emergency_stop", "Parada de emergencia", check_emergency_stop),
    ("permissions", "Funciones desactivadas", check_permissions),
    ("model", "Modelo de inteligencia local", check_model),
    ("hearing", "Reconocimiento de voz", check_hearing),
)


def run(config_path: Path, *, deep: bool = True, only: tuple[str, ...] = ()) -> Iterator[dict[str, Any]]:
    from jarvis.config import load_config  # noqa: PLC0415

    try:
        config = load_config(config_path)
        yield {"id": "config", "label": "Configuración", "state": "ok", "detail": str(config_path)}
    except (OSError, ValueError) as error:
        yield {"id": "config", "label": "Configuración", "state": "failed", "detail": str(error)[:300], "repair": "config"}
        return
    for ident, label, check in CHECKS:
        if only and ident not in only:
            continue
        started = time.monotonic()
        try:
            row = {"state": "ok", "detail": check(config)}
        except Skip as skipped:
            row = {"state": "skipped", "detail": str(skipped)}
        except AssertionError as failure:
            row = {"state": "failed", "detail": str(failure)}
        except Exception as error:  # noqa: BLE001 - a crashing check is a failed check, with its reason
            row = {"state": "failed", "detail": f"{type(error).__name__}: {error}"[:300]}
        if row["state"] == "failed" and ident == "model":
            row["repair"] = "ollama"
        yield {"id": ident, "label": label, "seconds": round(time.monotonic() - started, 2), **row}
    if deep and not only:
        yield from check_doctor(config_path)
    for ident, label, applies in OWNER_TESTS:
        if applies(config) and not only:
            yield {"id": ident, "label": label, "state": "pending_owner", "detail": "Necesita que lo pruebe usted."}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Never 'all systems operational' with a failure or an untested item on the list."""
    count = lambda state: sum(r["state"] == state for r in rows)  # noqa: E731
    failed, degraded, pending = count("failed"), count("degraded"), count("pending_owner")
    if failed:
        verdict = f"Hay {failed} sistema(s) con fallo. Los demás funcionan; puedo intentar repararlos."
    elif degraded or pending:
        verdict = f"Los sistemas automáticos funcionan. Quedan {pending} prueba(s) que debe hacer usted" + (f" y {degraded} componente(s) con funcionamiento reducido." if degraded else ".")
    else:
        verdict = "Todos los sistemas comprobados funcionan."
    return {"ok": not failed, "all_verified": not (failed or degraded or pending), "failed": failed, "degraded": degraded, "pending_owner": pending,
            "passed": count("ok"), "skipped": count("skipped"), "verdict": verdict}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jarvis.setup.health")
    parser.add_argument("--config", required=True)
    parser.add_argument("--quick", action="store_true", help="skip starting the whole runtime")
    parser.add_argument("--only", default="", help="comma-separated check ids")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    rows = []
    for row in run(Path(args.config), deep=not args.quick, only=tuple(x for x in args.only.split(",") if x)):
        rows.append(row)
        print(json.dumps({"check": row}, ensure_ascii=False), flush=True)
    print(json.dumps({"summary": summarize(rows)}, ensure_ascii=False), flush=True)
    return 0 if not any(r["state"] == "failed" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
