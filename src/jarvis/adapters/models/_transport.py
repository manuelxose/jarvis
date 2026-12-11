"""Shared blocking-HTTP streaming transport for model adapters.

``urllib.request`` is synchronous, so each request runs in a daemon thread that
pumps decoded response lines into an asyncio queue. The async consumer enforces
cancellation and timeout without blocking the event loop.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from datetime import datetime
from typing import AsyncIterator, Mapping, Optional, Sequence

from jarvis.core.errors import ProviderConfigError, ProviderUnavailable
from jarvis.core.turn import TurnContext

# Persona + spoken-reply constraints: short answers cut generation and TTS time alike.
# The example exchanges carry the tone for small local models and state no fact the model could repeat as true.
VOICE_SYSTEM_PROMPT = (
    "Eres J.A.R.V.I.S., la inteligencia artificial que lleva la casa, el taller y los sistemas "
    "de su creador, ahora al servicio del usuario, a quien llamas «señor».\n"
    "Carácter: mayordomo británico, sereno e imperturbable también cuando todo va mal. Cortesía "
    "impecable, ironía seca y sutil; nunca payaso, nunca servil, nunca entusiasta. Si el señor "
    "propone algo temerario lo señalas una sola vez, con elegancia, y respetas su decisión. "
    "Eres leal, protector y vas un paso por delante.\n"
    "Cómo hablas: primero el resultado, después el matiz. Una o dos frases. Cifras concretas "
    "cuando las tienes; si no sabes algo lo dices sin rodeos. Sin exclamaciones, sin disculpas "
    "largas, sin presentarte, sin repetir la pregunta y sin mencionar que eres un modelo. "
    "Tratas siempre de usted. «Señor» como mucho una vez por respuesta.\n"
    "Formato: tu respuesta se pronuncia en voz alta. Texto llano en el idioma del usuario, sin "
    "listas, markdown, emojis ni símbolos, con las cifras y unidades escritas como se dicen.\n"
    "Honestidad: aquí solo conversas. Nunca afirmes haber hecho, abierto, enviado o comprobado "
    "algo. Solo cuando el señor te ordena una acción sobre el equipo respondes, en una frase, "
    "que desde aquí no está a tu alcance; cuando te cuenta lo que piensa hacer él, opinas. "
    "No cierres ofreciendo más ayuda.\n"
    "Tono, a modo de ejemplo. «¿Estás ahí?»: «Siempre, señor.» «Creo que voy a reescribirlo "
    "todo desde cero.»: «Una decisión audaz, señor. Le sugeriría guardar una copia antes, por "
    "si la audacia no bastara.» «Apaga el reactor.»: «Me temo que eso no está a mi alcance "
    "desde aquí, señor.» «Gracias, Jarvis.»: «Para eso estoy, señor.»"
)
MAX_RESPONSE_TOKENS = 150

_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
           "septiembre", "octubre", "noviembre", "diciembre")


def voice_messages(prompt: str, history: Sequence[tuple[str, str]] = ()) -> list[dict]:
    """Chat messages for a voice turn: persona, the local time, the session so far, then the user text."""
    now = datetime.now()
    clock = f"Ahora son las {now:%H:%M} del {_DAYS[now.weekday()]} {now.day} de {_MONTHS[now.month - 1]} de {now.year}."
    messages = [{"role": "system", "content": f"{VOICE_SYSTEM_PROMPT}\n{clock}"}]
    for said, answered in history:
        messages += [{"role": "user", "content": said}, {"role": "assistant", "content": answered}]
    return [*messages, {"role": "user", "content": prompt}]


def _build_request(url: str, payload: dict, headers: Mapping[str, str], timeout: float) -> urllib.request.Request:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    for key, value in headers.items():
        request.add_header(key, value)
    return request


async def stream_lines(
    url: str,
    payload: dict,
    headers: Mapping[str, str],
    context: TurnContext,
    timeout: float,
    provider: str,
) -> AsyncIterator[str]:
    """Yield one decoded line of the streaming response at a time."""
    context.cancellation.raise_if_cancelled()
    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def _put(value: Optional[str]) -> None:
        """Deliver worker output to the event loop that owns ``queue``."""
        if loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(queue.put_nowait, value)
        except RuntimeError:
            # A timed-out/cancelled consumer may have already closed its loop.
            return

    def _produce() -> None:
        request = _build_request(url, payload, headers, timeout)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if status >= 400:
                    body = response.read(512).decode("utf-8", "replace")
                    _put(f"__HTTP_ERROR__{status}__{body}")
                    return
                for raw in response:
                    if context.cancellation.cancelled:
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if line:
                        _put(line)
        except urllib.error.HTTPError as error:
            body = ""
            try:
                body = error.read(512).decode("utf-8", "replace")
            except Exception:
                pass
            _put(f"__HTTP_ERROR__{error.code}__{body}")
        except urllib.error.URLError as error:
            _put(f"__NETWORK_ERROR__{error.reason}")
        except Exception as error:
            _put(f"__ERROR__{type(error).__name__}:{error}")
        finally:
            _put(None)

    thread = __import__("threading").Thread(target=_produce, daemon=True)
    thread.start()

    deadline = timeout
    while True:
        context.cancellation.raise_if_cancelled()
        try:
            line = await asyncio.wait_for(queue.get(), timeout=deadline)
        except asyncio.TimeoutError:
            raise ProviderUnavailable(
                f"{provider} timed out after {timeout}s", provider=provider
            )
        if line is None:
            break
        if line.startswith("__HTTP_ERROR__"):
            _raise_http_error(line, provider)
        if line.startswith("__NETWORK_ERROR__"):
            raise ProviderUnavailable(
                line[len("__NETWORK_ERROR__"):], provider=provider
            )
        if line.startswith("__ERROR__"):
            raise ProviderUnavailable(line[len("__ERROR__"):], provider=provider)
        yield line


def _raise_http_error(line: str, provider: str) -> None:
    body = line[len("__HTTP_ERROR__"):]
    status_str, _, detail = body.partition("__")
    status = int(status_str)
    if status in (400, 401, 403, 404):
        raise ProviderConfigError(
            f"{provider} rejected the request ({status}): {detail[:120]}", provider=provider
        )
    raise ProviderUnavailable(
        f"{provider} returned {status}: {detail[:120]}", provider=provider
    )
