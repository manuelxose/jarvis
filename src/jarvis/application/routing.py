"""Explicit, inspectable request routing for the Jarvis turn pipeline.

The router is the single decision point that maps an incoming utterance to one
of three paths::

    fast_command  -> deterministic local tool (no model, no Hermes)
    fast_model    -> streaming conversational model
    hermes        -> multi-step agentic execution

The classifier is deliberately small and conservative: deterministic patterns
cover the low-latency command surface, and anything it is not confident about
routes upward rather than guessing.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from jarvis.adapters.tools.calculator import parse_arithmetic
from jarvis.application.automations import parse_automation
from jarvis.core.contracts import IntentClassifier, TurnContext

logger = logging.getLogger(__name__)


# URLs are matched against the raw text: normalize strips the `://` scheme.
_URL_COMMAND = re.compile(
    r"\b(?:abre|abrir|open|go to|navega a)\s+(https?://\S+|www\.\S+\.\S+)",
    re.IGNORECASE,
)


# File paths are matched against the raw text for the same reason: normalize
# folds punctuation and would turn "notas.txt" into "notas txt", losing the
# extension. The path is captured verbatim so the file tool can resolve a real
# filesystem path. Matched before open_application so "abre el archivo X"
# resolves to the file tool (first match wins).
_FILE_COMMAND = re.compile(
    r"\b(?:lee|leeme|leer|abre)\s+(?:el\s+)?(?:archivo|fichero)\s+(.+)",
    re.IGNORECASE,
)


_REMEMBER = re.compile(r"^(?:jarvis\s+)?recuerda\s+que\s+(.{3,300})$")
_DELEGATE = re.compile(r"^(?:jarvis\s+)?(?:encargale|encarga|pidele|pide|dile|mandale|manda)\s+a\s+(codex|claude(?:\s+code)?|hermes\s+agent|hermes|open\s?claw)\s+que\s+\S")

# Spoken names (normalized) -> mode.
SPOKEN_MODES = {
    "automatico": "automatic", "normal": "automatic",
    "offline": "offline", "sin conexion": "offline", "sin red": "offline", "sin internet": "offline", "desconectado": "offline",
    "local": "local_preferred", "local preferido": "local_preferred",
    "maxima inteligencia": "max_intelligence", "inteligente": "max_intelligence", "maximo": "max_intelligence",
    "minima latencia": "min_latency", "rapido": "min_latency", "maxima velocidad": "min_latency",
    "minimo coste": "min_cost", "bajo coste": "min_cost", "ahorro": "min_cost", "economico": "min_cost",
    "desarrollo": "development", "programacion": "development",
}
_ROUTING_MODE = re.compile(
    r"^(?:jarvis\s+)?(?:(?:pon(?:te)?|cambia|activa|usa|pasa)\s+(?:a\s+|al\s+|en\s+|el\s+)?)?modo\s+("
    + "|".join(sorted(SPOKEN_MODES, key=len, reverse=True)) + r")\s*$"
    r"|^(?:jarvis\s+)?(?:en\s+)?que\s+modo\s+(?:estas|tienes|usas|llevas)\b"
)


_BROWSE = re.compile(r"^\W*(?:jarvis\W+)?navega\s+(?:a|hasta)\s+((?:https?://)?[\w.-]+\.[a-z]{2,}\S*)\s*$", re.IGNORECASE)
# Spoken values that a tool needs in another form.
_SPOKEN_VALUES: dict[str, dict[str, Any]] = {
    "monitor": {"1": 1, "uno": 1, "primer": 1, "principal": 1, "2": 2, "dos": 2, "segundo": 2, "secundario": 2, "secundaria": 2,
                "3": 3, "tres": 3, "tercer": 3},
    "path": {"descargas": str(Path.home() / "Downloads"), "documentos": str(Path.home() / "Documents"),
             "escritorio": str(Path.home() / "Desktop"), "imagenes": str(Path.home() / "Pictures")},
}

# Ordered (pattern, tool, argument extractor, confidence[, defaults]). First match
# wins. The optional 5th element is a constant-arguments dict merged into the
# match before the captured group, so `action` can be injected deterministically.
_ENTORNO = r"(?:mi|el|nuestro)\s+entorno(?:\s+de\s+(?:desarrollo|trabajo))?"
_COMMAND_PATTERNS: tuple[tuple, ...] = (
    # Emergency stop and its release (before anything that also says "para", "cancela" or "reanuda")
    (re.compile(r"^\s*(?:jarvis\s+)?(?:parada\s+de\s+emergencia|para(?:lo)?\s+todo|deten(?:lo)?\s+todo|cancela(?:lo)?\s+todo|suelta\s+el\s+(?:control|raton|teclado)"
                r"|emergency\s+stop|stop\s+everything)(?:\s+(?:ya|ahora|inmediatamente))?\s*$"), "emergency_stop", "", 0.98),
    (re.compile(r"^\s*(?:reanuda\s+el\s+control|recupera\s+el\s+control|levanta\s+la\s+parada(?:\s+de\s+emergencia)?|fin\s+de\s+la\s+emergencia)\s*$"),
     "emergency_resume", "", 0.97),
    # What Jarvis is doing / what happened: answered from the supervisor's state, not by a model
    (re.compile(r"^\s*(?:jarvis\s+)?(?:que\s+estas\s+haciendo|en\s+que\s+(?:estas|andas)|que\s+haces(?:\s+ahora)?|que\s+ha\s+pasado|que\s+(?:paso|ocurrio)"
                r"|que\s+ha\s+ocurrido|como\s+va\s+(?:eso|la\s+tarea))\s*$"), "jarvis_status", "", 0.93),
    # Automations
    (re.compile(r"\b(?:que|cuales)\s+automatizaciones\s+(?:tengo|hay)\b|\blista\s+(?:las|mis)\s+automatizaciones\b|\bque\s+tienes\s+programado\b"), "automation_list", "", 0.94),
    (re.compile(r"\b(?:pausa|deten|para)\s+(?:todas\s+)?las\s+automatizaciones\b"), "automation_control", "", 0.95, {"action": "pause_all"}),
    (re.compile(r"\breanuda\s+(?:todas\s+)?las\s+automatizaciones\b"), "automation_control", "", 0.95, {"action": "resume_all"}),
    (re.compile(r"\b(?:elimina|borra|quita)\s+la\s+automatizacion\s+(?:de\s+|llamada\s+)?(.+)$"), "automation_control", "name", 0.94, {"action": "delete"}),
    (re.compile(r"\b(?:pausa|deten)\s+la\s+automatizacion\s+(?:de\s+|llamada\s+)?(.+)$"), "automation_control", "name", 0.94, {"action": "pause"}),
    (re.compile(r"\breanuda\s+la\s+automatizacion\s+(?:de\s+|llamada\s+)?(.+)$"), "automation_control", "name", 0.94, {"action": "resume"}),
    (re.compile(r"\b(?:ejecuta|lanza)\s+(?:ahora\s+)?la\s+automatizacion\s+(?:de\s+|llamada\s+)?(.+)$"), "automation_control", "name", 0.94, {"action": "run"}),
    # Learned procedures
    (re.compile(r"^\s*(?:aprende|graba|memoriza)\s+(?:un\s+|el\s+)?procedimiento\s+(?:llamado\s+|para\s+|de\s+)?(.+)$"), "procedure", "name", 0.95, {"action": "learn"}),
    (re.compile(r"^\s*(?:fin|final|termina|acaba)\s+(?:del?\s+|el\s+)?procedimiento\s*$|^\s*procedimiento\s+terminado\s*$"), "procedure", "", 0.96, {"action": "finish"}),
    (re.compile(r"^\s*(?:descarta|cancela)\s+el\s+procedimiento\s*$"), "procedure", "", 0.96, {"action": "cancel"}),
    (re.compile(r"^\s*(?:ejecuta|lanza|haz|repite)\s+el\s+procedimiento\s+(?:de\s+|llamado\s+)?(.+)$"), "procedure", "name", 0.95, {"action": "run"}),
    (re.compile(r"\bque\s+procedimientos\s+(?:conoces|sabes|tienes)\b|\blista\s+(?:los|mis)\s+procedimientos\b"), "procedure", "", 0.94, {"action": "list"}),
    (re.compile(r"^\s*(?:olvida|elimina|borra)\s+el\s+procedimiento\s+(?:de\s+|llamado\s+)?(.+)$"), "procedure", "name", 0.94, {"action": "delete"}),
    # Remote access: the kill switch is one sentence away
    (re.compile(r"\b(?:desactiva|apaga|corta|bloquea)\s+el\s+acceso\s+remoto\b"), "remote_access", "", 0.96, {"action": "disable"}),
    (re.compile(r"\bactiva\s+el\s+acceso\s+remoto\b"), "remote_access", "", 0.94, {"action": "enable"}),
    (re.compile(r"\bestado\s+del\s+acceso\s+remoto\b|\bque\s+dispositivos\s+(?:hay\s+|tengo\s+)?(?:emparejados|conectados)\b"), "remote_access", "", 0.94, {"action": "status"}),
    (re.compile(r"\brevoca\s+(?:el\s+dispositivo\s+|el\s+acceso\s+de\s+)?(.+)$"), "remote_access", "name", 0.93, {"action": "revoke"}),
    # System, windows and files (native APIs, no model)
    (re.compile(r"\b(?:que|cuantos)\s+monitores\s+(?:tengo|hay)\b|\blista\s+(?:los|mis)\s+monitores\b"), "monitors_list", "", 0.94),
    (re.compile(r"\b(?:mueve|manda|envia|pasa|lleva)\s+(?:la\s+ventana\s+de\s+|el\s+|la\s+)?(\w[\w\s]{0,30}?)\s+al?\s+(?:(?:monitor|pantalla)\s+(\d|uno|dos|tres|principal|secundari[oa])"
                r"|(primer|segundo|tercer)\s+monitor)\b"), "window_move", "target,monitor,monitor", 0.93),
    (re.compile(r"\bguarda\s+(?:la\s+|esta\s+)?(?:disposicion|distribucion)(?:\s+de\s+(?:las\s+)?ventanas)?(?:\s+(?:como|llamada)\s+(\w[\w\s]{0,30}))?$"), "window_layout", "name", 0.93, {"action": "save"}),
    (re.compile(r"\b(?:restaura|recupera|carga)\s+(?:la\s+|mi\s+)?(?:disposicion|distribucion)(?:\s+de\s+(?:las\s+)?ventanas)?(?:\s+(?:llamada\s+)?(\w[\w\s]{0,30}))?$"), "window_layout", "name", 0.93, {"action": "restore"}),
    (re.compile(r"\bque\s+(?:aplicaciones|programas)\s+(?:tengo\s+)?instalad[ao]s\b|\blista\s+(?:las\s+)?aplicaciones\s+instaladas\b"), "apps_installed", "", 0.93),
    (re.compile(r"\bque\s+servicios\s+(?:estan|hay)\s+(?:activos|en\s+marcha|corriendo|ejecutandose)\b|\blista\s+los\s+servicios\b"), "services_list", "", 0.93, {"status": "running"}),
    (re.compile(r"\bque\s+(?:programas|aplicaciones)\s+(?:arrancan|se\s+inician|inician)\s+con\s+windows\b|\bprogramas\s+de\s+inicio\b"), "startup_apps", "", 0.93),
    (re.compile(r"\berrores\s+(?:recientes\s+)?del\s+sistema\b|\bregistro\s+de\s+eventos\b|\bque\s+errores\s+(?:hay|ha\s+habido)\b"), "event_log", "", 0.92),
    (re.compile(r"\bespacio\s+(?:libre\s+)?en\s+(?:el\s+|los\s+)?discos?\b|\bcuanto\s+(?:espacio|disco)\s+(?:me\s+)?queda\b|\buso\s+del?\s+disco\b"), "disk_usage", "", 0.93),
    (re.compile(r"\b(?:que|cuales)\s+(?:programas|procesos)\s+(?:usan|estan\s+usando)\s+(?:la\s+red|internet)\b|\bconexiones\s+de\s+red\b"), "network_connections", "", 0.93),
    (re.compile(r"\bdispositivos\s+de\s+(?:audio|sonido)\b|\bque\s+(?:altavoces|microfonos)\s+(?:tengo|hay)\b"), "audio_devices", "", 0.93),
    (re.compile(r"\b(?:que|cuales)\s+(?:repositorios|repos|proyectos)\s+tienen\s+cambios\b|\bestado\s+de\s+(?:mis|los)\s+(?:repositorios|repos)\b"), "repos_status", "", 0.94),
    (re.compile(r"\b(?:deshaz|revierte)\s+(?:la\s+)?(?:organizacion|ordenacion)\s+de\s+(?:la\s+carpeta\s+(?:de\s+)?)?(descargas|documentos|escritorio|imagenes)\b"), "directory_organize", "path", 0.93, {"undo": True}),
    (re.compile(r"\b(?:ordena|organiza)\s+(?:la\s+carpeta\s+(?:de\s+)?|mis\s+|las\s+)?(descargas|documentos|escritorio|imagenes)\b"), "directory_organize", "path", 0.93),
    # Computer use and browser by structure (anything richer goes to the planner)
    (re.compile(r"^\s*(?:que\s+(?:botones|controles)\s+(?:hay|tiene)\s+(?:en\s+)?|inspecciona\s+(?:la\s+ventana\s+de\s+)?)(\w[\w\s]{0,40})$"), "ui_inspect", "target", 0.92),
    (re.compile(r"^\s*(?:pulsa|haz\s+clic\s+en|clica(?:\s+en)?|presiona)\s+(?:el\s+boton\s+)?(.+?)\s+en\s+(?:la\s+ventana\s+de\s+)?(\w[\w\s]{0,40})$"), "ui_click", "name,target", 0.92),
    (re.compile(r"^\s*(?:lee(?:me)?|que\s+pone\s+en)\s+la\s+ventana\s+de\s+(\w[\w\s]{0,40})$"), "ui_read", "target", 0.92),
    (re.compile(r"^\s*(?:lee(?:me)?|resume)\s+(?:la\s+)?pagina(?:\s+actual|\s+web)?\s*$|^\s*que\s+pone\s+en\s+la\s+pagina\s*$"), "browser_read", "", 0.93, {"what": "text"}),
    (re.compile(r"\bque\s+pestanas\s+(?:hay|tengo)\b|\blista\s+las\s+pestanas\b"), "browser_tabs", "", 0.93, {"action": "list"}),
    # Workspace / system control (before the generic "abre X")
    (re.compile(r"\b(?:arranca|inicia|prepara|levanta|enciende|pon en marcha|start)\s+" + _ENTORNO), "workspace", "", 0.95, {"action": "start"}),
    (re.compile(r"\b(?:apaga|cierra|para|deten|detén|shut down)\s+" + _ENTORNO), "workspace", "", 0.95, {"action": "stop"}),
    (re.compile(r"\babre\s+mis\s+proyectos\b"), "workspace", "", 0.93, {"action": "start", "profile": "projects"}),
    (re.compile(r"\breinicia(?:r)?\s+(?:a\s+|el\s+|la\s+)?(hermes|ollama|backend|frontend|docker)\b"), "service_restart", "name", 0.94),
    (
        re.compile(r"\b(?:que|quien)\s+(?:esta\s+)?(?:consume|consumiendo|usa|usando|ocupa|ocupando|gasta)\b.*\b(?:gpu|grafica|vram)\b|\bmemoria\s+de\s+(?:la\s+)?(?:gpu|grafica)\b"),
        "gpu_processes", "", 0.93,
    ),
    (re.compile(r"\b(?:que|quien)\s+(?:esta\s+)?(?:consume|consumiendo|usa|usando|gasta)\b.*\b(?:cpu|procesador)\b"), "process_list", "", 0.9, {"sort": "cpu"}),
    (re.compile(r"\b(?:uso|consumo)\s+de\s+(?:cpu|memoria|recursos)\b|\bcomo\s+va\s+el\s+(?:sistema|ordenador|equipo)\b"), "system_stats", "", 0.92),
    (re.compile(r"\bcancela\s+(?:la\s+)?(?:operacion|tarea|ejecucion|orden)\b"), "cancel_operations", "", 0.96),
    (re.compile(r"\b(?:haz|toma)\s+(?:una\s+)?captura(?:\s+de\s+pantalla)?\b"), "screenshot", "", 0.93),
    (re.compile(r"^\s*(?:a\s+dormir|duermete|descansa|modo\s+reposo|vete\s+a\s+dormir)\s*$"), "sleep", "", 0.96),
    # Startup music and the assistant itself
    (re.compile(r"\b(?:para|pare|parar|quita|quitar|apaga|apagar|deten|detener|corta|silencia|stop)\s+(?:la\s+|esa\s+|el\s+)?(?:musica|cancion)\b|\bstop\s+the\s+music\b"), "music", "", 0.95, {"action": "stop"}),
    (re.compile(r"\bbaja\s+(?:la\s+|un\s+poco\s+la\s+)?musica\b|\bmusica\s+mas\s+baja\b"), "music", "", 0.94, {"action": "lower"}),
    (re.compile(r"\bsube\s+(?:la\s+|un\s+poco\s+la\s+)?musica\b|\bmusica\s+mas\s+alta\b"), "music", "", 0.94, {"action": "raise"}),
    (re.compile(r"^\s*(?:reiniciate|reinicia(?:te)?\s+(?:el\s+)?asistente|reinicia\s+jarvis|restart\s+yourself)\s*$"), "assistant_restart", "", 0.95),
    (re.compile(r"^\s*(?:apagate(?:\s+del\s+todo)?|apaga\s+(?:el\s+)?asistente|apaga\s+jarvis|desconectate|shut\s+down)\s*$"), "assistant_shutdown", "", 0.95),
    # Local desktop commands (no LLM round trip)
    (re.compile(r"\b(?:que\s+ventanas\s+hay(?:\s+abiertas)?|lista\s+(?:las|mis)\s+ventanas|que\s+tengo\s+abierto)\b|\blist\s+(?:my\s+|the\s+)?windows\b"), "windows_list", "", 0.92),
    (re.compile(r"\b(?:actividad|uso|trafico|consumo)\s+de\s+(?:la\s+)?red\b|\bnetwork\s+(?:activity|usage|traffic)\b|\bcuanto\s+(?:estoy\s+)?(?:descargando|subiendo)\b|\bcomo\s+va\s+(?:la\s+red|internet|la\s+conexion)\b"), "network_stats", "", 0.93),
    (re.compile(r"\b(?:uso|consumo)\s+de\s+(?:la\s+)?(?:cpu|memoria|ram|gpu|grafica|procesador)\b|\b(?:cpu|ram|gpu|memory)\s+usage\b|\bcomo\s+va\s+la\s+grafica\b|\bcuanta\s+(?:ram|memoria)\b"), "system_stats", "", 0.92),
    (re.compile(r"\b(?:minimiza|minimize)\s+(?:la\s+ventana\s+de\s+|el\s+|la\s+)?(\w[\w\s]{0,30})$"), "window_manage", "target", 0.92, {"action": "minimize"}),
    (re.compile(r"\b(?:maximiza|maximize)\s+(?:la\s+ventana\s+de\s+|el\s+|la\s+)?(\w[\w\s]{0,30})$"), "window_manage", "target", 0.92, {"action": "maximize"}),
    (re.compile(r"\b(?:restaura|restore)\s+(?:la\s+ventana\s+de\s+|el\s+|la\s+)?(\w[\w\s]{0,30})$"), "window_manage", "target", 0.9, {"action": "restore"}),
    (re.compile(r"\b(?:enfoca|focus|cambia\s+a|switch\s+to|trae)\s+(?:la\s+ventana\s+de\s+|el\s+|la\s+)?(\w[\w\s]{0,30}?)(?:\s+al\s+frente)?$"), "window_focus", "target", 0.9),
    # Graceful close (WM_CLOSE; apps still ask to save). Vague objects go to the model.
    (re.compile(r"\b(?:cierra|close)\s+(?:la\s+ventana\s+de\s+|el\s+|la\s+)?(?!todo\b|esto\b|eso\b|la\s+sesion\b|sesion\b|mi\s+entorno\b)(\w[\w\s]{0,30})$"), "app_close", "target", 0.88),
    (re.compile(r"\b(?:abre|abrir|open)\s+(?:una\s+|la\s+|un\s+|a\s+)?(?:terminal|consola)\b"), "terminal_open", "", 0.93),
    (re.compile(r"\b(?:abre|abrir|open)\s+(?:el\s+|mi\s+)?(?:proyecto|repositorio|repo|project|repository)\s+(?!en\b|que\b|donde\b|anterior\b|ultimo\b)(\w[\w\s-]{0,40}?)(?:\s+en\s+(?:vs\s*code|vscode|code|visual\s+studio(?:\s+code)?))?$"), "project_open", "name", 0.9),
    (re.compile(r"\blista\s+(?:mis|los)\s+(?:repositorios|repos|proyectos)\b|\bque\s+(?:repositorios|repos|proyectos)\s+tengo\b|\blist\s+my\s+repos\b"), "project_list", "", 0.92),
    # clipboard read / copy (read-path only; file write stays Hermes-only, D012)
    (
        re.compile(
            r"\b(?:que\s+hay\s+en\s+el\s+portapapeles|lee(?:me)?\s+el\s+portapapeles|pega|paste)\b"
        ),
        "clipboard",
        "",
        0.95,
        {"action": "read"},
    ),
    (
        re.compile(r"\bcopia\s+(.+?)\s+(?:en|al)\s+(?:el\s+)?portapapeles\b"),
        "clipboard",
        "content",
        0.9,
        {"action": "copy"},
    ),
    # open application
    (
        re.compile(r"\b(?:abre|abrir|abreme|open|launch|start)\s+(?:la\s+)?(?:aplicacion\s+)?(.+)"),
        "open_application",
        "application",
        0.92,
    ),
    # Whisper often hears "abre X" as "a ver X", "abres X" or "averespotify".
    # Accepted only before a known app so "a ver si llueve" stays conversational.
    (
        re.compile(
            r"\b(?:abres|a\s?ver(?:es|e)?)\s*"
            r"(spotify|chrome|crome|notepad|bloc de notas|calculadora|explorador|explorer|powershell|cmd|navegador)\b"
        ),
        "open_application",
        "application",
        0.9,
    ),
    # read volume (before the set/up/down entries)
    (re.compile(r"\ba\s+que\s+volumen\s+esta\b|\bque\s+volumen\s+(?:tengo|hay)\b|\bcual\s+es\s+el\s+volumen\b|\bwhat\s+is\s+the\s+volume\b"), "volume_get", "", 0.93),
    # volume up
    (re.compile(r"\b(?:sube|subir|aumenta|más alto|mas alto)\s+(?:el\s+)?(?:volumen)\b"), "volume_up", "", 0.95),
    (re.compile(r"\bvolume\s+up\b|\b(?:sube|aumenta)\s+(?:un\s+poco\s+)?el\s+volumen"), "volume_up", "", 0.95),
    (re.compile(r"\bsube\s+el\s+volumen\b"), "volume_up", "", 0.97),
    # volume down
    (re.compile(r"\b(?:baja|bajar|disminuye)\s+(?:el\s+)?(?:volumen)\b"), "volume_down", "", 0.95),
    (re.compile(r"\bvolume\s+down\b|\b(?:baja|disminuye)\s+el\s+volumen"), "volume_down", "", 0.95),
    (re.compile(r"\bbaja\s+el\s+volumen\b"), "volume_down", "", 0.97),
    # set volume to a number
    (
        re.compile(r"\b(?:pon|poner|set)\s+(?:el\s+)?(?:volumen)\s+(?:al|a|en)?\s*(\d{1,3})\b"),
        "volume_set",
        "level",
        0.93,
    ),
    (re.compile(r"\bvolumen\s+(?:al|a)\s+(\d{1,3})\b"), "volume_set", "level", 0.95),
    # mute / unmute
    (re.compile(r"\b(?:silencia|silencio|mute|mutea)\b"), "mute", "", 0.95),
    (re.compile(r"\b(?:activar|quitar)\s+(?:el\s+)?(?:sonido|silencioso)|(?:unmute|restaurar\s+sonido)\b"), "unmute", "", 0.9),
    # media controls
    (re.compile(r"\b(?:pausa|pausar|pause)\b"), "media_play_pause", "", 0.9),
    (re.compile(r"\b(?:reanuda|reanudar|reproduce|play|continua)\b"), "media_play_pause", "", 0.85),
    (re.compile(r"\b(?:siguiente|next|siguiente\s+cancion)\b"), "media_next", "", 0.92),
    (re.compile(r"\b(?:anterior|previous|anterior\s+cancion)\b"), "media_previous", "", 0.92),
    # time / date
    (re.compile(r"\b(?:que\s+)?hora\s+es\b|\bwhat\s+time\s+is\s+it\b"), "time", "", 0.96),
    (re.compile(r"\b(?:que\s+)?(?:dia|fecha)\s+(?:es|de\s+hoy)\b|\bwhat(?:'s| is)?\s+the\s+date\b"), "date", "", 0.96),
    # system state
    (re.compile(r"\b(?:estado\s+del\s+sistema|system\s+status|system\s+info)\b"), "system_info", "", 0.93),
    # stop / cancel / repeat
    (re.compile(r"^\s*(?:para|detente|stop|cancel|cancela)\s*$"), "stop", "", 0.97),
    (re.compile(r"^\s*(?:repite|repite\s+eso|repeat)\s*$"), "repeat", "", 0.95),
)


@dataclass(frozen=True)
class FastCommandMatch:
    """A deterministic command extracted from an utterance."""

    name: str
    arguments: Mapping[str, str]
    confidence: float
    reason: str


@dataclass(frozen=True)
class RouteDecision:
    """An inspectable routing outcome."""

    route: str
    confidence: float
    reason: str
    command: FastCommandMatch | None = None

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "route": self.route,
            "confidence": self.confidence,
            "reason": self.reason,
        }
        if self.command is not None:
            result["command"] = {
                "name": self.command.name,
                "arguments": dict(self.command.arguments),
            }
        return result


def normalize(text: str) -> str:
    """Fold accents, punctuation and case for stable matching."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9\s]", " ", without_accents.lower()).strip()


class FastCommandClassifier:
    """Deterministic, conservative fast-command matcher."""

    def match(self, text: str) -> FastCommandMatch | None:
        raw = (text or "").strip()
        delegated = _DELEGATE.match(normalize(raw))
        if delegated is not None:  # first: the request itself may mention files, URLs or numbers
            cue = re.search(r"\bque\s+", raw, flags=re.IGNORECASE)
            return FastCommandMatch(
                name="delegate",
                arguments={"agent": delegated.group(1).replace(" code", "").replace("hermes agent", "hermes_agent").replace(" ", ""),
                           "request": raw[cue.end():].strip() if cue else raw},
                confidence=0.95,
                reason="matched deterministic pattern for delegate",
            )
        mode = _ROUTING_MODE.match(normalize(raw))
        if mode is not None:
            spoken = (mode.group(1) or "").strip()
            return FastCommandMatch(
                name="routing_mode",
                arguments={"mode": SPOKEN_MODES.get(spoken, "")},
                confidence=0.95,
                reason="matched deterministic pattern for routing_mode",
            )
        url = _URL_COMMAND.search(raw)
        if url is not None:
            return FastCommandMatch(
                name="open_url",
                arguments={"url": url.group(1)},
                confidence=0.95,
                reason="matched deterministic pattern for open_url",
            )
        file_match = _FILE_COMMAND.search(raw)
        if file_match is not None:
            return FastCommandMatch(
                name="file",
                arguments={"action": "read", "path": file_match.group(1).strip()},
                confidence=0.92,
                reason="matched deterministic pattern for file",
            )
        # Arithmetic is read from the raw text (normalize drops "%") and only when the whole
        # utterance is a calculation, so a model never has to produce a number.
        if parse_arithmetic(raw) is not None:
            return FastCommandMatch(
                name="calculate",
                arguments={"expression": raw},
                confidence=0.97,
                reason="matched deterministic pattern for calculate",
            )
        remembered = _REMEMBER.match(normalize(raw))
        if remembered is not None:
            # The fact keeps the speaker's own spelling; only the cue is matched on folded text.
            fact = re.sub(r"^\W*(?:jarvis\W+)?recuerda\s+que\s+", "", raw, flags=re.IGNORECASE).strip()
            return FastCommandMatch(
                name="remember",
                arguments={"fact": fact or remembered.group(1)},
                confidence=0.95,
                reason="matched deterministic pattern for remember",
            )
        browse = _BROWSE.match(raw)
        if browse is not None:
            url = browse.group(1).rstrip(".,")
            return FastCommandMatch(name="browser_open", arguments={"url": url if "://" in url else f"https://{url}"},
                                    confidence=0.93, reason="matched deterministic pattern for browser_open")
        normalized = normalize(raw)
        if not normalized:
            return None
        # A schedule in front of an order Jarvis already knows («cada día a las 9 abre spotify») becomes an automation.
        scheduled = parse_automation(raw, lambda order: self._pattern(order, anchored=True))
        if scheduled is not None:
            return FastCommandMatch(name="automation_create", arguments=scheduled, confidence=0.93,
                                    reason="matched deterministic pattern for automation_create")
        return self._pattern(normalized)

    def _pattern(self, normalized: str, *, anchored: bool = False) -> FastCommandMatch | None:
        """First entry of ``_COMMAND_PATTERNS`` that matches; *anchored* demands the order starts the text."""
        for pattern, tool, argument_key, confidence, *rest in _COMMAND_PATTERNS:
            match = pattern.match(normalized) if anchored else pattern.search(normalized)
            if match is None:
                continue
            arguments: dict[str, Any] = dict(rest[0]) if rest else {}
            # "a,b" names one argument per capture group; a repeated name takes whichever group matched.
            for index, key in enumerate(argument_key.split(",") if argument_key else [], 1):
                value = (match.group(index) or "").strip() if index <= len(match.groups()) else ""
                if value or key not in arguments:
                    arguments[key] = _SPOKEN_VALUES.get(key, {}).get(value, value)
            return FastCommandMatch(
                name=tool,
                arguments={key: value for key, value in arguments.items() if value != ""} if "," in argument_key else arguments,
                confidence=confidence,
                reason=f"matched deterministic pattern for {tool}",
            )
        return None


class Router:
    """Route an utterance to fast command, fast model, or Hermes."""

    AGENT_CUES = (
        "planifica", "planificar", "investiga", "investigar", "multipaso", "multistep",
        "autonomo", "tarea larga", "orquesta", "research", "plan ",
        "haz una tarea", "pasos", "ejecuta la tarea", "workflow",
        "revisa mis proyectos", "revisa el repositorio", "revisa mis", "analiza este repositorio",
        "analiza el repositorio", "repositorio", "prepara un informe", "informe",
        "termina la tarea", "arregla el error", "arregla este", "por que falla",
        "dime que quedo pendiente", "arreglalo", "este error", "ese error", "corrige el error",
    )

    def __init__(
        self,
        classifier: FastCommandClassifier | None = None,
        intent_classifier: IntentClassifier | None = None,
    ) -> None:
        self._classifier = classifier or FastCommandClassifier()
        self._intent_classifier = intent_classifier

    # Multi-action or referential desktop requests go to the desktop planner
    # (the TurnManager falls back to the model when no planner is wired).
    DESKTOP_MULTI = re.compile(
        r"\b(?:abre|abrir|cierra|arranca|inicia|reinicia|ejecuta|lanza|mueve|borra|crea|busca|minimiza|maximiza|pon|sube|baja)\b"
        r".*\sy\s+(?:luego\s+|despues\s+)?(?:abre|abrir|cierra|arranca|inicia|reinicia|ejecuta|lanza|mueve|borra|crea|busca|minimiza|maximiza|pon|sube|baja)\b"
    )
    DESKTOP_REFERENCE = re.compile(
        r"\b(?:abre|cierra|reinicia)\b.*\b(?:proyecto|carpeta)\b.*\b(?:estaba|trabajando|ultimo|ese|eso|anterior)\b"
        r"|\bcierra\s+todo\s+lo\s+(?:relacionado|de)\b"
    )

    # A lone "borra el archivo X" must reach the risk gateway: the chat model would
    # only claim it deleted the file (seen live) without any confirmation or tool call.
    DESKTOP_DESTRUCTIVE = re.compile(
        r"\b(?:borra|borrar|elimina|eliminar|suprime)\b.*\b(?:archivo|fichero|carpeta|directorio|proyecto)\b"
    )

    # «ejecuta git status en jarvis» alone reached the chat model, which can only say it cannot; the planner
    # owns run_command and its risk gate.
    DESKTOP_RUN = re.compile(
        r"\b(?:ejecuta|ejecutar|lanza|lanzar|corre|correr|run)\s+(?:el\s+comando\s+)?"
        r"(?:git|npm|pnpm|yarn|npx|node|python|py|pytest|pip|uv|dotnet|cargo|make|docker|ollama|tsc|ruff|mypy"
        r"|(?:los\s+|las\s+)?(?:tests|test|pruebas))\b"
    )

    async def route(self, text: str, context: TurnContext) -> RouteDecision:
        normalized_text = normalize(text)
        if (
            self.DESKTOP_MULTI.search(normalized_text)
            or self.DESKTOP_REFERENCE.search(normalized_text)
            or self.DESKTOP_DESTRUCTIVE.search(normalized_text)
            or self.DESKTOP_RUN.search(normalized_text)
        ):
            return RouteDecision(route="desktop", confidence=0.8, reason="multi-step or referential desktop request")
        command = self._classifier.match(text)
        if command is not None:
            return RouteDecision(
                route="fast_command",
                confidence=command.confidence,
                reason=command.reason,
                command=command,
            )

        if self._intent_classifier is not None:
            try:
                intent = await self._intent_classifier.classify(text, context)
            except Exception:
                logger.warning(
                    "intent classifier failed; falling back to fast_model", exc_info=True
                )
                intent = "fast_model"
            if intent in {"hermes", "agent"}:
                return RouteDecision(
                    route="hermes",
                    confidence=0.8,
                    reason="intent classifier signalled agentic multi-step request",
                )

        normalized = normalize(text)
        if any(cue in normalized for cue in self.AGENT_CUES):
            return RouteDecision(
                route="hermes",
                confidence=0.75,
                reason="agentic multi-step cue detected",
            )

        return RouteDecision(
            route="fast_model",
            confidence=0.7,
            reason="conversational request; no deterministic command matched",
        )
