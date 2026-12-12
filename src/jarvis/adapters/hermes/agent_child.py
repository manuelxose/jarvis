"""A small, safe supervised agent child for Hermes.

Streams one Ollama chat turn over stdio JSON-lines: it POSTs the inbound user
text to a local Ollama ``/api/chat`` endpoint and re-emits each token as a
``partial_response`` event so the supervisor can observe progress in real time.
It performs no destructive actions.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

try:  # the shared identity (stdlib only); a child launched outside the package keeps a short stand-in
    from jarvis.identity import AGENT_PERSONA as SYSTEM_PROMPT
except ImportError:  # pragma: no cover - depends on how the supervisor launches the child
    SYSTEM_PROMPT = "Eres J.A.R.V.I.S.: sereno, preciso, de ironía seca; tratas de usted al señor y respondes en español."


def emit(request_id: str, turn_id: str, event_type: str, payload: dict | None = None) -> None:
    """Write one protocol message as a JSON line on stdout."""
    message = {
        "request_id": request_id,
        "turn_id": turn_id,
        "event_type": event_type,
        "payload": payload or {},
        "timestamp": time.time(),
    }
    print(json.dumps(message, separators=(",", ":")), flush=True)


def _stream_ollama(base_url: str, model: str, text: str, keep_alive: str, options: dict | None = None):
    """Yield content tokens from a streaming Ollama ``/api/chat`` turn."""
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "stream": True,
        "keep_alive": keep_alive,
        "options": {"temperature": 0.7, **(options or {})},
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        for line in response:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            token = (obj.get("message") or {}).get("content")
            if token:
                yield token
            if obj.get("done"):
                break


def _env_options() -> dict | None:
    """Optional Ollama ``options`` from JARVIS_OLLAMA_OPTIONS; malformed values are ignored."""
    raw = os.environ.get("JARVIS_OLLAMA_OPTIONS")
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def handle(request_id: str, turn_id: str, text: str) -> None:
    """Answer one request: stream an Ollama reply as ``partial_response`` events, then ``completed``."""
    if text.strip() == "__CRASH__":
        sys.exit(1)
    base_url = os.environ.get("JARVIS_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    model = os.environ.get("JARVIS_OLLAMA_MODEL", "mistral:7b-instruct")
    # "0" matches FALLBACK_KEEP_ALIVE (D043) in jarvis.adapters.models.ollama:
    # unload immediately so a fallback Hermes child never holds VRAM the
    # resident voice-clone TTS model needs. Hardcoded rather than imported so
    # this stdlib-only child stays free of that dependency.
    keep_alive = os.environ.get("JARVIS_OLLAMA_KEEP_ALIVE") or "0"
    options = _env_options()
    emit(request_id, turn_id, "started", {})
    try:
        for token in _stream_ollama(base_url, model, text, keep_alive, options):
            emit(request_id, turn_id, "partial_response", {"text": token})
        emit(request_id, turn_id, "completed", {"detail": "done"})
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        emit(request_id, turn_id, "failed", {"detail": str(exc)})


def main() -> int:
    """Read JSON-line requests from stdin until EOF and answer each one."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict):
            continue
        request_id = message.get("request_id")
        turn_id = message.get("turn_id")
        event_type = message.get("event_type")
        payload = message.get("payload")
        if not all(isinstance(value, str) and value for value in (request_id, turn_id, event_type)):
            continue
        if not isinstance(payload, dict):
            continue
        if event_type == "request":
            handle(request_id, turn_id, str(payload.get("text", "")))
        elif event_type == "cancel":
            emit(request_id, turn_id, "cancelled", {})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
