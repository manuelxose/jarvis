"""The stages of onboarding and the panels of the Configuration Center, as data.

One list serves both: onboarding walks the stages whose ``applies`` is true, the Configuration
Center shows every stage as a panel. A stage explains itself (``say`` and the fact fields the owner
can ask about) and declares ``fields``; a field says where its value lands in the runtime
configuration (``config`` path, per-option ``apply`` patch or a ``to`` function). Nothing here
executes anything: the engine in onboarding.py validates and commits.

Context passed to callables: {"d": decisions, "hw": hardware profile, "facts": hardware facts,
"catalog": model catalogue, "rec": model recommendation, "keys": configured secret names}.
"""

from __future__ import annotations

import re
from typing import Any

from . import capabilities, models

Ctx = dict[str, Any]


def _d(ctx: Ctx, stage: str, field: str, default: Any = None) -> Any:
    return ctx["d"].get(stage, {}).get(field, default)


def _opt(value: Any, label: str, hint: str = "", **extra: Any) -> dict[str, Any]:
    return {"value": value, "label": label, "hint": hint, **extra}


def _developer(ctx: Ctx) -> bool:
    return "development" in _d(ctx, "owner", "uses", [])


def _remote(ctx: Ctx) -> bool:
    return _d(ctx, "intelligence", "strategy", "hybrid") != "local" and bool(ctx["hw"].get("online"))


# ---- dynamic options ------------------------------------------------------------------------------

def _local_llms(ctx: Ctx) -> list[dict[str, Any]]:
    reserved = 4.5 if _d(ctx, "voice", "tts_engine") == "qwen_clone" else 0.0
    options = []
    for entry in ctx["catalog"]["entries"]:
        if entry["kind"] != "llm" or entry["location"] != "local":
            continue
        fit = models.fits(entry, ctx["hw"], reserved)
        installed = entry["pull"] in {m["name"] for m in (ctx["facts"].get("ollama") or {}).get("models", [])}
        size = f"{entry['download_gb']:g} GB" if entry.get("download_gb") else "tamaño sin verificar"
        options.append(_opt(entry["id"], entry["name"], f"{'ya instalado' if installed else 'descarga de ' + size}; {fit['reason']}",
                            disabled=not fit["ok"], advanced_detail={"license": entry.get("license"), "context": entry.get("context_length"), "source": entry.get("source")}))
    return options


def _cloud_providers(ctx: Ctx) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for entry in ctx["catalog"]["entries"]:
        if entry["kind"] == "llm" and entry["location"] == "cloud" and entry.get("adapter", True) and entry.get("base_url"):
            seen.setdefault(entry["provider"], entry)
    options = [_opt("", "Ninguno por ahora", "Solo inteligencia de este equipo.")]
    for provider, entry in seen.items():
        ready = entry.get("api_key_env") in ctx["keys"]
        options.append(_opt(provider, provider.capitalize(), "clave configurada" if ready else "necesita que introduzca su clave de acceso", key=entry.get("api_key_env")))
    return options


def _stt_engines(ctx: Ctx) -> list[dict[str, Any]]:
    options = []
    for entry in ctx["catalog"]["entries"]:
        if entry["kind"] != "stt" or not entry.get("adapter", True):
            continue
        fit = models.fits(entry, ctx["hw"])
        if entry["location"] == "cloud":
            hint = "servicio externo: su voz sale de este equipo; puede tener coste"
        elif entry["provider"] == "sapi":
            hint = "incluido en Windows, sin descarga; " + ("hay reconocedor en español" if ctx["hw"].get("spanish_recognizer") else "no hay reconocedor en español instalado")
        else:
            cached = entry["pull"] in (ctx["facts"].get("local_models") or {}).get("whisper", [])
            hint = ("ya descargado; " if cached else f"descarga de {entry.get('download_gb') or '?'} GB; ") + fit["reason"]
        options.append(_opt(entry["id"], entry["name"], hint, disabled=not fit["ok"] or (entry["location"] == "cloud" and not _remote(ctx))))
    return options


def _stt_default(ctx: Ctx) -> str:
    """Largest local Whisper that runs on the graphics card; a small one on the processor; Windows' own otherwise."""
    usable = [o["value"] for o in _stt_engines(ctx) if not o["disabled"]]
    preferred = (["large-v3-turbo", "medium", "small"] if ctx["hw"].get("backend") == "cuda" else ["small", "base", "tiny"]
                 if ctx["hw"].get("tier") != "minimal" else ["tiny"])
    for size in preferred:
        match = next((v for v in usable if v.startswith("stt/faster-whisper") and v.endswith(size)), None)
        if match:
            return match
    return next((v for v in usable if "sapi" in v), usable[0] if usable else "")


def _tts_engines(ctx: Ctx) -> list[dict[str, Any]]:
    hw = ctx["hw"]
    clone_ok = hw.get("backend") == "cuda" and hw.get("vram_usable_gb", 0) >= 5.5
    profiles = (ctx["facts"].get("local_models") or {}).get("voice_profiles", [])
    return [
        _opt("sapi", "Voz de Windows", "Incluida, inmediata y sin conexión. Es la voz con la que le hablo ahora." if hw.get("spanish_voice") else "Incluida, pero este Windows no tiene voz en español instalada."),
        _opt("qwen_clone", "Voz clonada local", ("Ya hay un perfil de voz en este equipo. " if profiles else "Se crea a partir de una grabación autorizada. ") +
             "Natural y privada; ocupa unos 4 GB de memoria gráfica." if clone_ok else "Necesita una gráfica NVIDIA con al menos 6 GB libres: este equipo no la tiene.", disabled=not clone_ok),
        _opt("alibaba_qwen", "Voz en la nube (Alibaba Qwen)", "Natural y rápida, pero el texto de cada respuesta sale de este equipo y tiene coste por uso.", disabled=not _remote(ctx), key="DASHSCOPE_API_KEY"),
    ]


def _models_patch(_value: Any, ctx: Ctx) -> dict[str, Any]:
    """models.providers from the chosen local model and cloud provider."""
    by_id = {e["id"]: e for e in ctx["catalog"]["entries"]}
    providers = []
    cloud = _d(ctx, "intelligence", "provider", "") if _remote(ctx) and _d(ctx, "intelligence", "monthly_budget", 30) > 0 else ""
    if cloud:
        cloud_entries = [e for e in ctx["catalog"]["entries"] if e["kind"] == "llm" and e["provider"] == cloud and e.get("adapter", True)]
        chosen = {"conversation": next((e for e in cloud_entries if "conversation" in e["workloads"]), None),
                  "reasoning": by_id.get(_d(ctx, "models", "reasoning_model")) if by_id.get(_d(ctx, "models", "reasoning_model"), {}).get("provider") == cloud
                  else next((e for e in cloud_entries if "reasoning" in e["workloads"]), None)}
        for role, entry in chosen.items():
            if entry and not any(p["model"] == entry["pull"] for p in providers):
                price = entry.get("pricing") or {}
                providers.append({"name": f"{cloud}-{role}", "kind": "openai_compat", "base_url": entry["base_url"], "api_key": "${%s}" % entry["api_key_env"],
                                  "model": entry["pull"], "role": role,
                                  **{k: price[k] for k in ("input_usd_per_million", "output_usd_per_million") if isinstance(price.get(k), (int, float))}})
    local = by_id.get(_d(ctx, "models", "conversation_model"))
    if local:
        on_gpu = models.fits(local, ctx["hw"], 4.5 if _d(ctx, "voice", "tts_engine") == "qwen_clone" else 0.0)["where"] == "gpu"
        providers.append({"name": "ollama", "kind": "ollama", "base_url": "http://127.0.0.1:11434", "model": local["pull"],
                          **({} if on_gpu else {"extra_body": {"options": {"num_gpu": 0}}})})
    return {"models": {"providers": providers}} if providers else {}


def _stt_patch(value: str, ctx: Ctx) -> dict[str, Any]:
    entry = next((e for e in ctx["catalog"]["entries"] if e["id"] == value), None)
    if entry is None:
        return {}
    if entry["provider"] == "faster-whisper":
        return {"stt": {"provider": "whisper", "model": entry["pull"], "device": "cuda" if ctx["hw"].get("backend") == "cuda" else "cpu"}}
    return {"stt": {"provider": "alibaba_qwen" if entry["provider"] == "alibaba_qwen" else "sapi",
                    **({"api_key": "${DASHSCOPE_API_KEY}"} if entry["provider"] == "alibaba_qwen" else {})}}


def _capability_fields(group: str) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for capability in capabilities.REGISTRY.values():
        if capability["group"] != group:
            continue
        fields.append({"id": capability["id"], "type": "toggle", "label": capability["name"], "hint": capability["description"],
                       "default": capability["default"], "capability": capability["id"]})
        fields.extend({**field, "when": capability["id"]} for field in capability["config"])
    return fields


# ---- personality ----------------------------------------------------------------------------------

PERSONAS = {
    "classic": ("Mayordomo cinematográfico", "Sereno, cortés, con ironía seca. Es el carácter original de Jarvis.", None),
    "executive": ("Asistente ejecutivo", "Profesional, directo y orientado a resultados.",
                  "Carácter: asistente ejecutivo de alta dirección. Preciso, discreto y orientado al resultado; sin ironía ni adornos."),
    "technical": ("Copiloto técnico", "Exacto y conciso, con vocabulario técnico cuando ayuda.",
                  "Carácter: ingeniero de guardia. Exacto, conciso, usa el término técnico correcto y señala riesgos sin dramatizar."),
    "friendly": ("Asistente cercano", "Cálido y natural, sin perder la precisión.",
                 "Carácter: asistente personal cercano y amable. Natural, positivo sin exagerar, nunca infantil."),
    "minimal": ("Minimalista", "Solo lo imprescindible.", "Carácter: sobrio y minimalista. Respondes con lo imprescindible y nada más."),
    "custom": ("Personalizado", "Describa usted cómo quiere que sea.", ""),
}
_SAMPLE = {"classic": "«Siempre, señor. Los sistemas están en orden.»", "executive": "«Listo. Tiene tres asuntos pendientes; empiezo por el urgente.»",
           "technical": "«Servicio arriba. Latencia 40 ms, sin errores en el último minuto.»", "friendly": "«¡Claro! Ya lo tiene abierto. ¿Seguimos con lo de ayer?»",
           "minimal": "«Hecho.»", "custom": ""}


def compose_persona(decision: dict[str, Any], base: str) -> str:
    """The persona text for the chosen personality. Honesty, capabilities and format rules of *base* always stay."""
    preset = decision.get("preset", "classic")
    character = PERSONAS.get(preset, PERSONAS["classic"])[2]
    if preset == "custom":
        character = "Carácter: " + re.sub(r"[\x00-\x1f]", " ", str(decision.get("custom_text", "")))[:600]
    lines = base.split("\n")
    if character:
        lines = [character if line.startswith("Carácter:") else line for line in lines]
        lines = [line for line in lines if not line.startswith("Tono, a modo de ejemplo")]  # the examples carry the classic tone
    extra = []
    if decision.get("formality") == "tu":
        lines = [line.replace("Tratas siempre de usted. «Señor» como mucho una vez por respuesta.", "Tuteas al usuario y no usas tratamientos.") for line in lines]
    extra.append({0: "Humor: ninguno.", 1: "", 2: "Humor: te permites una nota de humor cuando viene al caso."}.get(decision.get("humor", 1), ""))
    extra.append({0: "Extensión: una frase siempre que sea posible.", 1: "", 2: "Extensión: puedes explicarte en tres o cuatro frases cuando aporte."}.get(decision.get("verbosity", 1), ""))
    extra.append({0: "Iniciativa: no propones nada que no te pidan.", 1: "", 2: "Iniciativa: sugieres el siguiente paso útil cuando lo ves claro."}.get(decision.get("initiative", 1), ""))
    return "\n".join(lines + [line for line in extra if line])


# ---- the stages -----------------------------------------------------------------------------------

LATER = "Sí. Puede cambiarlo cuando quiera en el Centro de configuración, o pidiéndomelo de viva voz."

STAGES: list[dict[str, Any]] = [
    {
        "id": "first_contact", "title": "Primer contacto", "panel": "Resumen del sistema",
        "say": "Bienvenido. Soy Jarvis, su asistente personal. Puedo ayudarle a controlar su ordenador, organizar su trabajo, realizar tareas y automatizar procesos. "
               "Antes de comenzar, necesito conocer sus preferencias y analizar las capacidades de este equipo. Yo le guiaré durante todo el proceso. "
               "Puede responderme hablando o con el teclado y el ratón, y cambiar de una forma a otra cuando quiera.",
        "what": "Es la presentación. Aquí solo elige cómo prefiere que hablemos durante la configuración.",
        "decline": "Nada: puede continuar con teclado y ratón. No necesito el micrófono para seguir.",
        "cost": "No cuesta nada.", "internet": "No necesita Internet.", "data": "No accedo a ningún dato en este paso.",
        "fields": [{"id": "mode", "type": "choice", "label": "¿Cómo prefiere que le guíe?", "default": "manual",
                    "options": [_opt("voice", "Hablando", "Le explico cada paso en voz alta y puede responderme con frases cortas."),
                                _opt("manual", "Con teclado y ratón", "Le explico cada paso por escrito y en voz alta; usted pulsa las opciones.")],
                    "why": "Empiezo en modo manual porque todavía no he comprobado su micrófono."}],
    },
    {
        "id": "language", "title": "Idioma y sonido", "panel": "Idioma e interacción",
        "say": "Primero, el idioma y el sonido. Dígame en qué idioma quiere que le hable y comprobemos juntos que me oye bien y que yo le oigo a usted.",
        "what": "Configura el idioma en que hablo y escucho, y comprueba de verdad su micrófono y sus altavoces: verá moverse un indicador cuando hable.",
        "decline": "Seguiré en español con los dispositivos de sonido predeterminados de Windows. Sin micrófono, todo sigue funcionando con el teclado.",
        "cost": "No cuesta nada.", "internet": "No necesita Internet.", "permissions": "Windows le pedirá permiso para usar el micrófono durante la prueba.",
        "data": "El sonido de la prueba no se guarda ni sale de este equipo.", "widgets": ["speaker_test", "mic_test"],
        "fields": [
            {"id": "speech_language", "type": "choice", "label": "Idioma en que hablo y escucho", "default": "es",
             "options": [_opt("es", "Español"), _opt("en", "English", "Mis explicaciones de configuración están escritas en español.")],
             "to": lambda v, ctx: {"stt": {"language": v}, "tts": {"language": v}}},
            {"id": "region", "type": "choice", "label": "Formato de fechas y números", "default": lambda ctx: (ctx["facts"].get("os") or {}).get("locale") or "es-ES",
             "options": [_opt(v, v) for v in ("es-ES", "es-MX", "es-AR", "es-CO", "es-US", "en-US", "en-GB")]},
            {"id": "speech_volume", "type": "range", "label": "Volumen de mi voz", "min": 10, "max": 100, "default": 80},
            {"id": "speech_rate", "type": "range", "label": "Velocidad de mi voz durante la configuración", "min": 70, "max": 130, "default": 100},
            {"id": "text_only", "type": "toggle", "label": "No hablar: mostrarlo todo por escrito", "default": lambda ctx: not ctx["hw"].get("speakers")},
            {"id": "reduced_motion", "type": "toggle", "label": "Reducir animaciones", "default": False},
            {"id": "large_text", "type": "toggle", "label": "Texto más grande", "default": False},
        ],
    },
    {
        "id": "owner", "title": "Conocerle", "panel": "Sobre usted",
        "say": "Ahora me gustaría conocerle un poco. ¿Para qué usa normalmente este ordenador, y cómo quiere que le llame?",
        "what": "Sirve para adaptar mis recomendaciones: por ejemplo, solo le hablaré de herramientas de programación si programa.",
        "decline": "Le llamaré «señor» y le ofreceré todas las funciones sin filtrar.",
        "cost": "No cuesta nada.", "internet": "No necesita Internet.",
        "data": "Solo guardo lo que usted marque aquí, en este equipo. No deduzco nada más sobre usted. Puede verlo, cambiarlo o borrarlo en este mismo panel.",
        "optional": True,
        "fields": [
            {"id": "owner_name", "type": "text", "label": "¿Cómo quiere que le llame?", "max": 40, "default": "señor", "config": "welcome.owner_name",
             "pattern": r"^[^\x00-\x1f{}<>]{1,40}$"},
            {"id": "uses", "type": "multi", "label": "¿Para qué usa este ordenador?", "default": [],
             "options": [_opt("personal", "Uso personal"), _opt("work", "Trabajo"), _opt("development", "Programar"), _opt("gaming", "Jugar"),
                         _opt("research", "Investigar y estudiar"), _opt("productivity", "Organizarme"), _opt("multimedia", "Música y vídeo"),
                         _opt("communication", "Comunicarme"), _opt("creative", "Crear contenido"), _opt("repetitive", "Tareas repetitivas"),
                         _opt("home", "Automatizar casa y dispositivos")]},
        ],
    },
    {
        "id": "hardware", "title": "Análisis del equipo", "panel": "Hardware y diagnóstico",
        "say": lambda ctx: "Voy a analizar este ordenador para saber qué puede ejecutar. " + __import__("jarvis.setup.hardware", fromlist=["summary"]).summary(ctx["hw"]),
        "what": "Compruebo el procesador, la memoria, la tarjeta gráfica, el disco, las pantallas y el sonido, y hago pruebas cortas para saber qué funciona de verdad, no solo lo que dice la etiqueta.",
        "decline": "Sin este análisis usaría la configuración más prudente, que puede ser más lenta de lo necesario.",
        "cost": "No cuesta nada.", "internet": "No necesita Internet.", "performance": "El análisis tarda unos segundos y no deja nada en marcha.",
        "data": "Solo características técnicas del equipo. Las cámaras no se consultan salvo que usted lo permita.",
        "widgets": ["hardware_report"],
        "fields": [{"id": "cameras", "type": "toggle", "label": "Incluir las cámaras en el análisis", "default": False,
                    "hint": "No las uso para nada todavía; solo aparecerían en el informe."}],
    },
    {
        "id": "intelligence", "title": "Inteligencia y privacidad", "panel": "Proveedores de IA y presupuesto",
        "say": lambda ctx: "Puedo pensar de tres maneras. En local, todo se procesa en este ordenador y nada sale de él. En la nube, un servicio externo más potente recibe su petición, y puede costar dinero. "
                           "O de forma híbrida: lo rápido y lo privado aquí, y solo lo difícil fuera, con el límite de gasto que usted ponga. " + _intelligence_advice(ctx),
        "what": "Decide dónde se procesa lo que me pide. «Local» es su ordenador; «nube» es el ordenador de una empresa, al que se envía el texto de su petición por Internet.",
        "decline": "Usaré solo este equipo: nada sale de él y no hay ningún coste.",
        "cost": lambda ctx: "La inteligencia local no cuesta nada. Un servicio externo cobra por uso; nunca gastaré más del límite mensual que usted fije, y sin clave no puedo usarlo.",
        "internet": "La inteligencia local funciona sin Internet. Los servicios externos necesitan conexión.",
        "data": "En local, nada sale del equipo. Con un servicio externo sale el texto de la petición y el contexto necesario para responderla; nunca sus archivos ni su voz, salvo que lo autorice más adelante.",
        "performance": "La inteligencia local usa su tarjeta gráfica o su procesador mientras respondo; la externa apenas consume recursos.",
        "recommend": lambda ctx: _intelligence_advice(ctx), "widgets": ["api_key"],
        "fields": [
            {"id": "strategy", "type": "choice", "label": "Estrategia", "default": lambda ctx: "hybrid" if ctx["hw"].get("online") and ctx["hw"].get("tier") != "gpu_large" else "local",
             "why": lambda ctx: _intelligence_advice(ctx),
             "options": lambda ctx: [
                 _opt("local", "Local y privada", "Todo en este equipo. Funciona sin Internet. " + ("Su equipo lo permite con soltura." if ctx["hw"].get("tier", "").startswith("gpu") else "En este equipo las respuestas serán más lentas o más sencillas."),
                      apply={"models": {"mode": "offline"}}),
                 _opt("hybrid", "Híbrida y equilibrada", "Lo rápido y privado aquí; lo complejo, en el servicio que usted apruebe.", apply={"models": {"mode": "automatic"}}, disabled=not ctx["hw"].get("online")),
                 _opt("max", "Máxima inteligencia", "Siempre el mejor modelo disponible. Más coste y más datos fuera del equipo.", apply={"models": {"mode": "max_intelligence"}}, disabled=not ctx["hw"].get("online")),
             ]},
            {"id": "provider", "type": "choice", "label": "Servicio externo", "default": "", "options": _cloud_providers, "when_not": ("strategy", "local"),
             "hint": "La clave se guarda cifrada en el almacén de credenciales de Windows, nunca en un archivo."},
            {"id": "monthly_budget", "type": "number", "label": "Límite de gasto al mes (USD)", "min": 0, "max": 500, "default": 10, "when_not": ("strategy", "local"),
             "hint": "0 = no gastar nunca. Al alcanzar el límite diario equivalente paso a la inteligencia local.",
             "to": lambda v, ctx: {"models": {"max_daily_usd": round(max(float(v), 0.0) / 30, 2) or 0.01}}},
        ],
    },
    {
        "id": "models", "title": "Modelos", "panel": "Inteligencia y modelos",
        "say": lambda ctx: "He comparado los sistemas de inteligencia que este equipo puede ejecutar. " + models.explain(ctx["rec"], "conversation") + " No necesita conocer sus nombres: si acepta, uso mi recomendación.",
        "what": "Un modelo es el programa que entiende y redacta. Hay muchos y cambian a menudo; yo elijo el adecuado para cada tipo de tarea y para este equipo, y puedo medirlos aquí para no fiarme de promesas.",
        "decline": "Usaré mi recomendación.", "cost": "Los modelos locales son gratuitos; algunos ocupan varios gigas de disco.",
        "internet": "Descargar un modelo necesita Internet una vez; después funciona sin conexión.",
        "performance": "Un modelo local ocupa memoria mientras respondo. Elijo uno que quepa junto con mi voz.",
        "data": "Ninguno: los modelos locales no envían nada.", "recommend": lambda ctx: models.explain(ctx["rec"], "conversation"),
        "widgets": ["model_table"],
        "fields": [
            {"id": "conversation_model", "type": "choice", "label": "Modelo local", "options": _local_llms, "advanced": True,
             "default": lambda ctx: next((r["choice"]["id"] for r in [models.recommend(ctx["catalog"], ctx["hw"], {"strategy": "local", "reserved_vram_gb": 4.5 if _d(ctx, "voice", "tts_engine") == "qwen_clone" else 0},
                                                                                         ctx["measured"]).get("conversation", {})] if r.get("choice")), ""),
             "why": lambda ctx: models.explain(ctx["rec"], "conversation"), "to": _models_patch},
            {"id": "reasoning_model", "type": "choice", "label": "Modelo para razonamientos complejos", "advanced": True, "when_not": ("intelligence.strategy", "local"),
             "default": lambda ctx: ((ctx["rec"].get("reasoning") or {}).get("choice") or {}).get("id", ""),
             "options": lambda ctx: [_opt(r["id"], r["name"], r["fit"] or "; ".join(r["why"][:2])) for r in
                                     ([(ctx["rec"].get("reasoning") or {}).get("choice")] + (ctx["rec"].get("reasoning") or {}).get("alternatives", [])) if r] or [_opt("", "El mismo modelo local")]},
        ],
    },
    {
        "id": "hearing", "title": "Oído", "panel": "Reconocimiento de voz",
        "say": "Hablemos de cómo le escucho. Convierto su voz en texto en este mismo ordenador. Puedo estar atento solo cuando dice mi nombre, cuando pulsa una tecla, o de forma continua durante una conversación.",
        "what": "El reconocimiento de voz convierte lo que dice en texto. «Palabra de activación» significa que solo atiendo cuando oigo «Jarvis». «Pulsar para hablar» significa que solo escucho mientras usted lo indica. «Continuo» significa que durante una sesión no hace falta repetir mi nombre.",
        "decline": "Podrá escribirme en lugar de hablarme.", "cost": "El reconocimiento local es gratuito. El externo cobra por minuto de audio.",
        "internet": "El reconocimiento local funciona sin Internet.", "permissions": "Acceso al micrófono.",
        "data": "Con reconocimiento local su voz no sale del equipo ni se guarda. Con un servicio externo, el audio de cada frase se envía a ese servicio.",
        "performance": "El modelo de escucha ocupa entre 0,1 y 1,6 GB según su tamaño; los grandes van mejor con tarjeta gráfica.",
        "applies": lambda ctx: bool(ctx["hw"].get("microphones")), "widgets": ["listen_test"],
        "fields": [
            {"id": "stt_engine", "type": "choice", "label": "Motor de escucha", "options": _stt_engines, "default": _stt_default, "advanced": True, "to": _stt_patch,
             "why": lambda ctx: "Elijo el mayor modelo que este equipo mueve con soltura: entiende mejor el español y los nombres propios."},
            {"id": "listening", "type": "choice", "label": "¿Cuándo le escucho?", "default": "wake_word", "config": "activation.mode",
             "options": [_opt("wake_word", "Cuando diga «Jarvis»", "Lo recomendado: el micrófono está abierto durante la sesión, pero solo atiendo si me nombra."),
                         _opt("push_to_talk", "Cuando pulse una tecla", "Máxima privacidad: no escucho nada hasta que usted lo indique."),
                         _opt("manual", "Solo desde la interfaz", "Usted activa el micrófono a mano."),
                         _opt("continuous", "Conversación continua", "No hace falta nombrarme. Cualquier frase que oiga se interpreta como dirigida a mí.")]},
            {"id": "continuous_consent", "type": "toggle", "label": "Entiendo que en modo continuo todo lo que se diga cerca del micrófono se transcribe mientras la sesión esté activa",
             "default": False, "when": ("listening", "continuous"), "must": True},
            {"id": "cloud_audio_consent", "type": "toggle", "label": "Autorizo que el audio de mis frases se envíe al servicio externo de reconocimiento",
             "default": False, "when_prefix": ("stt_engine", "stt/alibaba"), "must": True},
        ],
    },
    {
        "id": "voice", "title": "Voz", "panel": "Estudio de voz",
        "say": "Ahora, mi voz. Ahora mismo le hablo con una voz sencilla que ya viene con Windows, para no hacerle esperar. Puede escuchar las voces disponibles, compararlas con la misma frase y elegir la que prefiera. También puedo hablar con una voz clonada a partir de una grabación que usted autorice.",
        "what": "La síntesis de voz convierte mi texto en sonido. Una voz clonada imita el timbre de una grabación de unos diez segundos; solo debe usarse con la voz de alguien que lo haya autorizado.",
        "decline": "Seguiré con la voz de Windows, que siempre queda como respaldo.", "cost": "Las voces locales son gratuitas. La voz en la nube cobra por texto pronunciado.",
        "internet": "Las voces locales funcionan sin Internet.", "data": "Las grabaciones de voz y los perfiles se guardan solo en este equipo y puede borrarlos aquí.",
        "performance": "La voz de Windows no consume casi nada. La voz clonada ocupa unos 4 GB de memoria gráfica mientras está cargada y tarda unos segundos en estar lista la primera vez.",
        "widgets": ["voice_audition", "voice_profiles"],
        "fields": [
            {"id": "tts_engine", "type": "choice", "label": "Voz para las conversaciones", "options": _tts_engines, "config": "tts.provider",
             "default": lambda ctx: "qwen_clone" if "default" in (ctx["facts"].get("local_models") or {}).get("voice_profiles", []) and not _tts_engines(ctx)[1]["disabled"] else "sapi",
             "why": lambda ctx: "Conservo la voz clonada que ya tiene configurada." if "default" in (ctx["facts"].get("local_models") or {}).get("voice_profiles", []) else "Empiezo con la voz de Windows porque funciona ya; puede crear una voz clonada cuando quiera."},
            {"id": "voice_profile", "type": "choice", "label": "Perfil de voz clonada", "when": ("tts_engine", "qwen_clone"), "default": "default",
             "options": lambda ctx: [_opt(name, name) for name in (ctx["facts"].get("local_models") or {}).get("voice_profiles", [])] or [_opt("default", "default (se creará)")],
             "to": lambda v, ctx: {"tts": {"profile_dir": str(__import__("jarvis.setup.store", fromlist=["data_dir"]).data_dir() / "voice" / v)}} if v != "default" else {}},
            {"id": "clone_authorized", "type": "toggle", "label": "Confirmo que la voz clonada es la mía o tengo autorización de su dueño", "default": False,
             "when": ("tts_engine", "qwen_clone"), "must": True},
            {"id": "voice_preload", "type": "choice", "label": "¿Cuándo cargo la voz clonada?", "when": ("tts_engine", "qwen_clone"), "default": "adaptive", "config": "voice.preload",
             "options": [_opt("adaptive", "Al activarme", "Lo recomendado: se carga con la primera palmada y se libera a los diez minutos."),
                         _opt("always", "Siempre cargada", "Respuesta inmediata, pero ocupa 4 GB de memoria gráfica todo el tiempo."),
                         _opt("on_demand", "Solo cuando haga falta", "Ahorra memoria; la primera frase de cada sesión usa la voz de Windows.")]},
            {"id": "cloud_voice_consent", "type": "toggle", "label": "Autorizo que el texto de mis respuestas se envíe al servicio externo de voz", "default": False,
             "when": ("tts_engine", "alibaba_qwen"), "must": True},
        ],
        "unsupported": ["Tono", "Expresividad", "Pausas", "Tono emocional", "Pronunciación personalizada"],
    },
    {
        "id": "personality", "title": "Personalidad", "panel": "Personalidad",
        "say": "Puedo adaptar mi forma de hablarle. Elija un estilo y pruébelo con una pregunta. Cambie lo que cambie, nunca le diré que he hecho algo que no he hecho, ni me saltaré una medida de seguridad.",
        "what": "La personalidad cambia el tono y la extensión de mis respuestas, no lo que sé ni lo que puedo hacer.",
        "decline": "Conservaré mi carácter original.", "cost": "No cuesta nada.", "internet": "No necesita Internet.", "data": "Solo se guarda el estilo elegido.",
        "optional": True, "widgets": ["persona_test"],
        "fields": [
            {"id": "preset", "type": "choice", "label": "Estilo", "default": "classic",
             "options": [_opt(key, name, hint + (" Ejemplo: " + _SAMPLE[key] if _SAMPLE[key] else "")) for key, (name, hint, _text) in PERSONAS.items()]},
            {"id": "custom_text", "type": "text", "label": "Describa el carácter que desea", "max": 600, "default": "", "when": ("preset", "custom"), "pattern": r"^[^\x00-\x08]{0,600}$"},
            {"id": "formality", "type": "choice", "label": "Tratamiento", "default": "usted", "options": [_opt("usted", "De usted"), _opt("tu", "De tú")]},
            {"id": "humor", "type": "range", "label": "Humor", "min": 0, "max": 2, "default": 1},
            {"id": "verbosity", "type": "range", "label": "Extensión de las respuestas", "min": 0, "max": 2, "default": 1},
            {"id": "initiative", "type": "range", "label": "Iniciativa y sugerencias", "min": 0, "max": 2, "default": 1},
        ],
    },
    {
        "id": "activation", "title": "Activación y presencia", "panel": "Activación y escucha",
        "say": "Veamos cómo me despierta. Mientras no me necesita queda un vigilante muy ligero que solo espera su señal: dos palmadas, un atajo de teclado o mi nombre. Al recibirla arranco por completo.",
        "what": "El vigilante es un programa pequeño, sin ventana, que solo reconoce la señal de activación. El asistente completo (voz, inteligencia) solo se carga cuando usted lo activa.",
        "decline": "Podrá activarme desde el icono junto al reloj y desde la interfaz.", "cost": "No cuesta nada.", "internet": "No necesita Internet.",
        "permissions": "Para las palmadas o la palabra de activación, el vigilante mantiene el micrófono abierto, pero no graba ni transcribe: solo mide golpes de sonido.",
        "data": "El vigilante no guarda audio.", "performance": "El vigilante usa unos 100 MB de memoria y casi nada de procesador. Mantener la voz siempre cargada añade 4 GB de memoria gráfica.",
        "widgets": ["clap_test"],
        "fields": [
            {"id": "claps", "type": "toggle", "label": "Activarme con palmadas", "default": lambda ctx: bool(ctx["hw"].get("microphones")), "config": "claps.enabled"},
            {"id": "claps_required", "type": "choice", "label": "Número de palmadas", "default": 2, "config": "claps.claps_required", "when": ("claps", True),
             "options": [_opt(2, "Dos palmadas", "Lo habitual."), _opt(3, "Tres palmadas", "Menos activaciones accidentales.")]},
            {"id": "wake_word", "type": "toggle", "label": "Activarme al oír «hey Jarvis»", "default": False, "config": "daemon.wake_word",
             "hint": "Requiere un pequeño modelo de escucha adicional (unos 10 MB)."},
            {"id": "hotkey", "type": "text", "label": "Atajo de teclado", "default": "ctrl+alt+j", "config": "daemon.hotkey", "max": 30,
             "pattern": r"^(?:(?:ctrl|alt|shift|win)\+){1,3}(?:[a-z0-9]|f(?:[1-9]|1[0-2]))$"},
            {"id": "autostart", "type": "toggle", "label": "Dejar el vigilante en marcha al iniciar sesión en Windows", "default": True,
             "hint": "Sin esto tendrá que abrir Jarvis a mano cada vez."},
            {"id": "idle_minutes", "type": "number", "label": "Volver a reposo tras estos minutos sin hablar", "min": 1, "max": 240, "default": 15,
             "to": lambda v, ctx: {"daemon": {"session_idle_seconds": int(v) * 60}}},
        ],
    },
    *[
        {
            "id": f"cap_{group}", "title": title, "panel": title, "capability_group": group, "optional": True,
            "say": intro + " Le explico cada función con ejemplos y usted decide cuáles activo. Lo que no active queda apagado de verdad: no instalo nada para ello ni lo uso.",
            "what": intro, "decline": "Esas funciones quedarán desactivadas y no podré usarlas aunque me lo pida, hasta que las active.",
            "cost": "Depende de cada función; se indica en su ficha.", "internet": "Depende de cada función; se indica en su ficha.",
            "data": "Cada función indica a qué accede en su ficha.", "widgets": ["capability_cards"] + (["agents_probe"] if group == "agents" else []),
            "applies": (lambda ctx: _developer(ctx)) if group == "development" else (lambda ctx: True),
            "fields": _capability_fields(group),
        }
        for group, (title, intro) in capabilities.GROUPS.items()
    ],
    {
        "id": "memory", "title": "Memoria y contexto", "panel": "Memoria y privacidad",
        "say": "Hablemos de lo que recuerdo. Durante una conversación recuerdo lo que acabamos de decir. A largo plazo solo guardo lo que usted me pide recordar y sus preferencias, en este equipo. No observo su pantalla ni grabo el ambiente.",
        "what": "Hay memoria de la conversación actual, que se pierde al terminar; preferencias y recuerdos a largo plazo, que guardo en un archivo local; rutinas aprendidas; y el contexto del proyecto o la aplicación que esté usando, que solo consulto cuando hace falta.",
        "decline": "Recordaré solo la conversación en curso.", "cost": "No cuesta nada.", "internet": "No necesita Internet.",
        "data": "La memoria se guarda en una base de datos local. Hoy no está cifrada aparte del cifrado de su disco. Puede verla, corregirla, exportarla y borrarla diciendo «Jarvis, ¿qué recuerdas?» o desde este panel.",
        "optional": True, "widgets": ["memory_tools"],
        "fields": [
            {"id": "recall", "type": "range", "label": "Recuerdos que tengo presentes en cada respuesta", "min": 1, "max": 12, "default": 6, "config": "memory.max_recall"},
        ],
        "unsupported": ["Cifrado propio de la memoria", "Sesiones privadas temporales", "Caducidad automática de recuerdos"],
    },
    {
        "id": "startup", "title": "Secuencia de arranque", "panel": "Secuencias de arranque",
        "say": "Puede decidir qué ocurre cuando me activa: un saludo, música, abrir sus aplicaciones y colocarlas en sus pantallas. Descríbamelo con sus palabras o móntelo en la línea de tiempo. Se lo enseñaré antes de activarlo y podrá probarlo.",
        "what": "Son cuatro momentos distintos: cuando arranca Windows, cuando queda en marcha mi vigilante, cuando usted me activa y las rutinas que siguen a la activación. Aquí decide el tercero y el cuarto.",
        "decline": "Al activarme solo le saludaré.", "cost": "No cuesta nada.", "internet": "No necesita Internet, salvo que elija música de una dirección web.",
        "data": "La lista de aplicaciones instaladas se lee de Windows para que pueda elegirlas sin escribir rutas. Solo uso archivos de música que usted indique; nunca descargo música.",
        "optional": True, "widgets": ["startup_studio"], "fields": [],
    },
    {
        "id": "visual", "title": "Aspecto", "panel": "Interfaz visual",
        "say": "Puede ajustar mi interfaz: transparencia, intensidad de las animaciones, tamaño y en qué pantalla aparezco. Si este equipo va justo, reduzco los efectos automáticamente.",
        "what": "Cambia solo el aspecto. La interfaz es transparente y flotante por diseño; puede hacerla más discreta o más espectacular.",
        "decline": "Usaré el aspecto por defecto.", "cost": "No cuesta nada.", "internet": "No necesita Internet.", "data": "Ninguno.",
        "performance": "Las animaciones usan la tarjeta gráfica. El modo de rendimiento las reduce al mínimo.",
        "optional": True, "widgets": ["appearance"], "fields": [],
    },
    {
        "id": "security", "title": "Permisos y autonomía", "panel": "Seguridad y permisos",
        "say": "Esto es importante. Dejarme controlar el ordenador significa que puedo pulsar, escribir y abrir cosas por usted. Usted decide cuánta libertad tengo. En cualquier caso, lo irreversible, lo que cuesta dinero y lo que sale de su equipo siempre se lo pregunto antes, "
               "y tiene una parada de emergencia que me detiene al instante aunque yo no responda.",
        "what": "La autonomía es cuánto hago sin preguntarle. Las reglas las aplica un programa fijo, no la inteligencia artificial: aunque el modelo se equivoque, no puede saltárselas.",
        "decline": "Usaré el nivel equilibrado.", "cost": "No cuesta nada.", "internet": "No necesita Internet.",
        "data": "Cada acción que ejecuto queda anotada en un registro local que puede consultar.",
        "permissions": "Nunca desactivo protecciones de Windows ni pido permisos de administrador por mi cuenta. Mi voz no sirve como prueba de identidad: las acciones de riesgo alto exigen su confirmación expresa cada vez.",
        "widgets": ["emergency_demo"],
        "fields": [
            {"id": "autonomy", "type": "choice", "label": "Nivel de autonomía", "default": "balanced", "config": "desktop.autonomy",
             "why": "El nivel equilibrado evita preguntas para lo cotidiano y reversible, y pregunta en todo lo que tiene consecuencias.",
             "options": [_opt("assisted", "Asistido", "Preparo cada acción y espero su «sí» antes de ejecutar cualquier cosa que cambie algo."),
                         _opt("balanced", "Equilibrado", "Hago solo lo rutinario y reversible; pregunto antes de lo que tiene consecuencias."),
                         _opt("advanced", "Avanzado", "Además, ejecuto sin preguntar las operaciones concretas que usted marque abajo, dentro de sus carpetas autorizadas.")]},
            {"id": "trusted", "type": "multi", "label": "Operaciones que puedo ejecutar sin preguntar (nivel avanzado)", "default": [], "when": ("autonomy", "advanced"),
             "config": "desktop.trusted_operations",
             "options": [_opt("run_command", "Órdenes de desarrollo (git, npm, pytest)"), _opt("file_write", "Crear y modificar archivos"), _opt("file_move", "Mover y renombrar archivos"),
                         _opt("archive", "Comprimir y descomprimir"), _opt("directory_organize", "Ordenar carpetas"), _opt("service_restart", "Reiniciar servicios de desarrollo")]},
            {"id": "emergency_hotkey", "type": "text", "label": "Atajo de la parada de emergencia", "default": "ctrl+alt+f12", "config": "daemon.emergency_hotkey", "max": 30,
             "pattern": r"^(?:(?:ctrl|alt|shift|win)\+){1,3}(?:[a-z0-9]|f(?:[1-9]|1[0-2]))$"},
        ],
    },
    {
        "id": "install", "title": "Instalación", "panel": "Almacenamiento y componentes",
        "say": lambda ctx: "Ya tengo todo lo que necesito. Antes de instalar nada, le enseño exactamente qué voy a hacer: qué se activa, qué se descarga, cuánto ocupa y si algo cuesta dinero. Puede volver a cualquier paso y cambiarlo. Cuando me lo confirme, instalo solo lo elegido y compruebo que todo funciona de verdad.",
        "what": "Es el resumen de sus decisiones convertido en un plan de instalación. Solo se instala lo que ha elegido y lo que eso necesita para funcionar.",
        "decline": "No se instala nada; sus decisiones quedan guardadas y puede instalar más tarde.",
        "cost": "La instalación es gratuita. Los costes posibles de servicios externos aparecen en el resumen.",
        "internet": "Las descargas necesitan Internet. Lo que ya está en el equipo no se vuelve a descargar.",
        "data": "Las descargas vienen de las fuentes oficiales de cada componente y se comprueban antes de usarse.",
        "performance": "Durante la instalación el disco y la red estarán ocupados. Puede cancelarla y continuarla después.",
        "widgets": ["plan_summary", "install_progress", "calibration"], "fields": [],
    },
    # ---- Configuration Center only -------------------------------------------------------------
    {
        "id": "updates", "title": "Actualizaciones", "panel": "Actualizaciones", "onboarding": False,
        "say": "Aparecen modelos nuevos continuamente. Los busco en fuentes oficiales, compruebo su licencia y si este equipo puede con ellos, los mido aquí y solo le propongo un cambio si de verdad mejora su instalación. Usted decide cuánto hago por mi cuenta.",
        "what": "Un modelo más nuevo no siempre es mejor para usted: puede ser más lento en su equipo o más caro. Por eso lo mido antes de recomendarlo, y siempre conservo el anterior para poder volver.",
        "decline": "Seguiré con los modelos actuales.", "cost": "Buscar y medir no cuesta nada. Nunca introduzco un coste nuevo sin su aprobación.",
        "internet": "La búsqueda necesita Internet; sin conexión uso el último catálogo verificado.", "data": "Solo consulto catálogos públicos; no envío nada sobre usted.",
        "widgets": ["updates"],
        "fields": [
            {"id": "policy", "type": "choice", "label": "¿Qué hago cuando encuentro algo mejor?", "default": "notify",
             "options": [_opt("notify", "Solo avisarle"), _opt("manual", "Prepararlo y esperar su aprobación"),
                         _opt("auto_low_risk", "Aplicar solo lo compatible y de bajo riesgo", "Nunca cambia su voz, su proveedor, sus costes ni su privacidad."),
                         _opt("experimental", "Canal experimental", "Incluye modelos aún sin verificar. Solo para quien quiera probar novedades.")]},
            {"id": "schedule_days", "type": "number", "label": "Buscar novedades cada (días; 0 = nunca)", "min": 0, "max": 90, "default": 7},
        ],
    },
    {"id": "backup", "title": "Copia y restauración", "panel": "Copia de seguridad y restauración", "onboarding": False,
     "say": "Puede guardar toda su configuración en un archivo y restaurarla aquí o en otro ordenador. Las claves de acceso nunca se incluyen. Al restaurar en otro equipo vuelvo a analizarlo: no instalo a ciegas los mismos modelos.",
     "what": "Un perfil contiene sus preferencias, su personalidad, sus secuencias de arranque y sus políticas; no contiene claves, ni su memoria, ni sus grabaciones de voz.",
     "decline": "No se crea ninguna copia.", "cost": "No cuesta nada.", "internet": "No necesita Internet.", "data": "El archivo se guarda donde usted indique.",
     "widgets": ["backup"], "fields": []},
    {"id": "repair", "title": "Diagnóstico y reparación", "panel": "Solución de problemas y reparación", "onboarding": False,
     "say": "Aquí compruebo todos mis sistemas con pruebas reales y reparo lo que falle. También puede restablecer la configuración sin tocar sus datos personales, o borrar sus datos, que es una decisión distinta.",
     "what": "Restablecer la configuración devuelve los ajustes al principio y conserva su memoria, su voz y su historial. Borrar datos personales elimina esos datos y no se puede deshacer.",
     "decline": "No se cambia nada.", "cost": "No cuesta nada.", "internet": "Reparar un componente dañado puede necesitar Internet.", "data": "Ninguno.",
     "widgets": ["health", "reset"], "fields": []},
]


def _intelligence_advice(ctx: Ctx) -> str:
    hw = ctx["hw"]
    if not hw.get("online"):
        return "Ahora mismo no hay conexión, así que le recomiendo la opción local."
    if hw.get("tier") == "gpu_large":
        return "Este equipo es potente: le recomiendo la opción local; apenas notará la diferencia."
    if hw.get("tier") in ("gpu", "cpu"):
        return "Para este equipo le recomiendo la opción híbrida: respondo rápido y en privado a lo cotidiano, y solo lo complejo sale fuera, con el límite que usted fije."
    return "Este equipo es modesto: con la opción híbrida obtendrá respuestas mucho mejores; con la local, todo queda aquí pero seré más lento y más simple."


BY_ID = {stage["id"]: stage for stage in STAGES}
