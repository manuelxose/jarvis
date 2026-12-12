"""Model Registry, Recommendation Engine, Benchmark Service and the update pipeline.

No model is hardcoded as "the best": ``catalog.json`` (versioned, see docs/model-catalogue.md)
lists candidates, ``recommend`` scores them for this computer and this owner, ``benchmark``
replaces estimates with measurements taken here, and ``Updates`` walks a newly discovered model
through verification gates before it may replace anything. Catalogue and registry data are
untrusted input: they are validated field by field and nothing in them is ever executed.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from .store import Store, data_dir, now

CATALOG = Path(__file__).with_name("catalog.json")
KINDS = ("llm", "stt", "tts")
WORKLOADS = ("intent", "conversation", "reasoning", "computer_control", "planning", "coding", "vision", "memory", "background")
# What each workload is for, in the owner's words, and what the choice optimises.
WORKLOAD_INFO = {
    "intent": ("Entender qué me pide", "respuesta inmediata y clasificación fiable"),
    "conversation": ("Conversación diaria", "naturalidad y poca espera"),
    "reasoning": ("Razonamientos complejos", "acierto por encima de la velocidad"),
    "computer_control": ("Controlar el ordenador", "instrucciones estructuradas fiables"),
    "planning": ("Planificar tareas autónomas", "descomponer bien el trabajo"),
    "coding": ("Desarrollo de software", "entender repositorios y escribir código"),
    "vision": ("Ver imágenes y pantalla", "comprensión visual precisa"),
    "memory": ("Procesar la memoria", "resumir con poco gasto"),
    "background": ("Tareas en segundo plano", "consumo mínimo"),
}
_SMALL_FIRST = {"intent", "memory", "background"}
_TRUSTED_HOSTS = ("ollama.com", "registry.ollama.ai", "huggingface.co", "github.com", "raw.githubusercontent.com")
_TEXT = re.compile(r"^[^\x00-\x08\x0b-\x1f\x7f]{0,400}$")


# ---- registry ---------------------------------------------------------------------------------

def validate_entry(entry: Any) -> list[str]:
    """Problems that make a catalogue entry unusable. An empty list means it is accepted."""
    if not isinstance(entry, dict):
        return ["no es un objeto"]
    problems = []
    for key in ("id", "name", "provider", "pull"):
        if not isinstance(entry.get(key), str) or not entry[key] or not _TEXT.match(entry[key]) or len(entry[key]) > 160:
            problems.append(f"{key} ausente o no válido")
    if entry.get("kind") not in KINDS:
        problems.append("kind desconocido")
    if entry.get("location") not in ("local", "cloud"):
        problems.append("location desconocido")
    for key in ("source", "base_url"):
        value = entry.get(key)
        if value is not None and not (isinstance(value, str) and value.startswith("https://") and _TEXT.match(value)):
            problems.append(f"{key} debe ser https")
    for key in ("download_gb", "min_ram_gb", "min_vram_gb", "parameters_b", "context_length"):
        value = entry.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or value > 1e7):
            problems.append(f"{key} no es un número válido")
    if not isinstance(entry.get("workloads", []), list) or any(w not in WORKLOADS for w in entry.get("workloads", [])):
        problems.append("workloads desconocidos")
    for key in ("limitations", "license", "name"):
        value = entry.get(key)
        if value is not None and not (isinstance(value, str) and _TEXT.match(value)):
            problems.append(f"{key} contiene texto no válido")
    pricing = entry.get("pricing")
    if pricing is not None and not (isinstance(pricing, dict) and all(v is None or isinstance(v, (int, float, str)) for v in pricing.values())):
        problems.append("pricing no válido")
    return problems


def load_catalog(path: Optional[Path] = None) -> dict[str, Any]:
    """The catalogue with invalid entries dropped (and listed under ``rejected``)."""
    try:
        document = json.loads((path or CATALOG).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return {"schema_version": 1, "catalog_version": None, "entries": [], "rejected": [], "error": str(error)}
    entries, rejected, seen = [], [], set()
    for entry in document.get("entries", []) if isinstance(document, dict) else []:
        problems = validate_entry(entry)
        if not problems and entry["id"] in seen:
            problems = ["id duplicado"]
        if problems:
            rejected.append({"id": str(entry.get("id") if isinstance(entry, dict) else entry)[:80], "problems": problems})
        else:
            seen.add(entry["id"])
            entries.append(entry)
    return {"schema_version": document.get("schema_version"), "catalog_version": document.get("catalog_version"),
            "entries": entries, "rejected": rejected}


# ---- compatibility and recommendation -----------------------------------------------------------

def memory_need_gb(entry: dict[str, Any]) -> Optional[float]:
    """Stated requirement, or an estimate from the file size (weights + context and runtime overhead)."""
    stated = entry.get("min_vram_gb") or entry.get("min_ram_gb")
    if stated:
        return float(stated)
    size = entry.get("download_gb")
    return round(size * 1.2 + 0.8, 1) if size else None


def fits(entry: dict[str, Any], prof: dict[str, Any], reserved_vram_gb: float = 0.0) -> dict[str, Any]:
    """Where this entry would run on the profiled computer and why (not)."""
    if entry.get("status") == "deprecated":
        return {"ok": False, "where": None, "reason": "retirado por su proveedor"}
    if not entry.get("adapter", True):
        return {"ok": False, "where": None, "reason": "Jarvis aún no tiene un adaptador para este motor"}
    if entry["location"] == "cloud":
        return {"ok": prof.get("online", False), "where": "cloud", "reason": "" if prof.get("online") else "sin conexión a Internet"}
    need = memory_need_gb(entry)
    size = entry.get("download_gb") or 0
    if size and size + 2 > prof.get("disk_free_gb", 0):
        return {"ok": False, "where": None, "reason": f"necesita {size:.1f} GB de disco y quedan {prof.get('disk_free_gb', 0):.0f}"}
    if need is None:
        return {"ok": True, "where": "cpu", "reason": "requisitos sin verificar; ligero"}
    vram = prof.get("vram_usable_gb", 0) - reserved_vram_gb
    if prof.get("backend") == "cuda" and need <= vram:
        return {"ok": True, "where": "gpu", "reason": f"cabe en la gráfica ({need:.1f} de {vram:.1f} GB disponibles)"}
    if need <= prof.get("ram_usable_gb", 0):
        return {"ok": True, "where": "cpu", "reason": f"no cabe en la gráfica; usaría {need:.1f} GB de memoria y el procesador"}
    return {"ok": False, "where": None, "reason": f"necesita {need:.1f} GB y este equipo puede dedicarle {max(vram, prof.get('ram_usable_gb', 0)):.1f}"}


def _score(entry: dict[str, Any], workload: str, fit: dict[str, Any], prefs: dict[str, Any], measured: Optional[dict[str, Any]]) -> tuple[float, list[str]]:
    """Transparent additive score. Every term is reported so the owner can ask "why"."""
    score, why = 0.0, []

    def add(points: float, reason: str) -> None:
        nonlocal score
        score += points
        why.append(f"{points:+.1f} {reason}")

    if workload in entry.get("workloads", []):
        add(3, "indicado para este uso")
    spanish = entry.get("spanish")
    if spanish in ("native", "good"):
        add(2, "buen español documentado")
    elif spanish == "fair":
        add(1, "español aceptable")
    if workload in ("computer_control", "planning") and entry.get("tool_calling"):
        add(2, "admite llamadas a herramientas")
    if entry.get("structured_output") == "native" and workload in ("computer_control", "planning", "intent", "memory"):
        add(1, "salida estructurada nativa")
    if workload == "vision" and "image" not in entry.get("multimodal", []):
        add(-100, "no entiende imágenes")
    size = entry.get("parameters_b") or 0
    if fit["where"] == "gpu":
        add(3, "se ejecuta en la gráfica")
    elif fit["where"] == "cpu":
        add(1 if size <= 4 else -1, "se ejecuta en el procesador" + ("" if size <= 4 else " (lento para su tamaño)"))
    if fit["where"] == "cloud":
        strong = workload in ("reasoning", "planning", "coding")
        add(7 if strong else 1, "capacidad de un servicio externo" if strong else "servicio externo (añade espera de red)")
        price = (entry.get("pricing") or {}).get("output_usd_per_million")
        if isinstance(price, (int, float)):
            add(-min(3.0, price / 5), f"coste de salida {price} USD por millón de tokens")
    elif size:
        if workload in _SMALL_FIRST:
            add(max(0.0, 2 - math.log2(max(size, 1))), "pequeño: responde antes y gasta menos")
        else:
            add(min(3.0, math.log2(max(size, 1))), f"{size:g} mil millones de parámetros")
    if measured:
        if measured.get("tokens_per_s"):
            add(min(3.0, measured["tokens_per_s"] / 20), f"medido aquí: {measured['tokens_per_s']:.0f} tokens por segundo")
        if measured.get("task_success") is not None:
            add(4 * measured["task_success"] - 2, f"medido aquí: {measured['task_success']:.0%} de aciertos")
        if measured.get("json_valid") is not None and workload in ("computer_control", "planning", "intent"):
            add(3 * measured["json_valid"] - 1.5, f"medido aquí: {measured['json_valid']:.0%} de JSON válido")
        if measured.get("tool_accuracy") is not None and workload in ("computer_control", "planning"):
            add(3 * measured["tool_accuracy"] - 1.5, f"medido aquí: {measured['tool_accuracy']:.0%} de herramientas correctas")
    if entry.get("commercial_use") is False:
        add(-1, "licencia no comercial")
    if entry.get("pull") in prefs.get("installed", ()):
        add(1.5, "ya está instalado: sin descarga")
    return score, why


def recommend(catalog: dict[str, Any], prof: dict[str, Any], prefs: Optional[dict[str, Any]] = None,
              measured: Optional[dict[str, Any]] = None, pins: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Per workload: the chosen entry, its score breakdown and the runners-up.

    prefs: strategy (local|hybrid|max|custom), remote_allowed, budget (USD per month, 0 = none),
    reserved_vram_gb (e.g. the cloned voice), keys (set of api_key_env names that are configured).
    """
    prefs = prefs or {}
    measured = measured or {}
    strategy = prefs.get("strategy", "hybrid")
    remote = bool(prefs.get("remote_allowed", strategy != "local")) and prof.get("online", False) and prefs.get("budget", 1) != 0
    result: dict[str, Any] = {"basic_commands": {"choice": None, "why": ["Las órdenes básicas se ejecutan con reglas deterministas: no necesitan ningún modelo."]}}
    for workload in WORKLOADS:
        ranked = []
        for entry in catalog["entries"]:
            if entry["kind"] != "llm":
                continue
            if entry["location"] == "cloud" and not remote:
                continue
            if entry["location"] == "cloud" and strategy == "hybrid" and workload in ("intent", "conversation", "memory", "background"):
                continue  # hybrid keeps fast and private work on this computer
            fit = fits(entry, prof, float(prefs.get("reserved_vram_gb", 0)))
            if not fit["ok"]:
                continue
            score, why = _score(entry, workload, fit, prefs, measured.get(entry["id"]))
            if entry["location"] == "cloud" and entry.get("api_key_env") not in prefs.get("keys", ()):
                why.append("necesita que configure su clave de acceso")
            if score > 0:
                ranked.append({"id": entry["id"], "name": entry["name"], "where": fit["where"], "score": round(score, 1),
                               "why": why, "fit": fit["reason"], "measured": entry["id"] in measured})
        ranked.sort(key=lambda r: (-r["score"], r["id"]))
        pinned = (pins or {}).get(workload)
        choice = next((r for r in ranked if r["id"] == pinned), None) if pinned else None
        result[workload] = {"label": WORKLOAD_INFO[workload][0], "objective": WORKLOAD_INFO[workload][1],
                            "choice": choice or (ranked[0] if ranked else None), "pinned": bool(choice),
                            "alternatives": [r for r in ranked if r is not (choice or (ranked[0] if ranked else None))][:4]}
    return result


def explain(recommendation: dict[str, Any], workload: str) -> str:
    """A recommendation in plain Spanish, without model jargon."""
    row = recommendation.get(workload) or {}
    choice = row.get("choice")
    if not choice:
        return f"Para «{row.get('label', workload)}» no hay ninguna opción que este equipo pueda ejecutar con lo que ha autorizado."
    place = {"gpu": "en su tarjeta gráfica, sin salir de este equipo", "cpu": "en el procesador de este equipo, sin conexión",
             "cloud": "en un servicio externo, que recibe el texto de la petición"}[choice["where"]]
    proof = "Lo he medido en este equipo." if choice["measured"] else "Es una estimación: aún no lo he medido en este equipo."
    return f"Para «{row['label']}» recomiendo {choice['name']}, que funcionaría {place}. Busco {row['objective']}. {proof}"


# ---- benchmark (Ollama) -------------------------------------------------------------------------

_TASKS = (("¿Cuál es la capital de Francia? Responde con una palabra.", "par"), ("¿Cuánto es 12 por 12? Responde solo el número.", "144"),
          ("¿Qué día va después del lunes? Responde con una palabra.", "martes"), ("Escribe en minúsculas el plural de «ordenador».", "ordenadores"),
          ("¿Cuántos minutos tiene una hora y media? Responde solo el número.", "90"))
_JSON_TASKS = ("Devuelve un JSON con las claves \"accion\" y \"objetivo\" para la orden: abre el bloc de notas.",
               "Devuelve un JSON con las claves \"accion\" y \"objetivo\" para la orden: sube el volumen al 40.",
               "Devuelve un JSON con las claves \"accion\" y \"objetivo\" para la orden: minimiza la ventana de Chrome.",
               "Devuelve un JSON con las claves \"accion\" y \"objetivo\" para la orden: crea una carpeta llamada informes.",
               "Devuelve un JSON con las claves \"accion\" y \"objetivo\" para la orden: cierra Spotify.")
_TOOLS = [{"type": "function", "function": {"name": name, "description": text, "parameters": {"type": "object", "properties": {"valor": {"type": "string"}}}}}
          for name, text in (("abrir_aplicacion", "Abre una aplicación"), ("ajustar_volumen", "Cambia el volumen del sistema"),
                             ("gestionar_ventana", "Minimiza, maximiza o cierra una ventana"), ("buscar_web", "Busca en Internet"))]
_TOOL_TASKS = (("Abre la calculadora.", "abrir_aplicacion"), ("Pon el volumen al 30 por ciento.", "ajustar_volumen"),
               ("Maximiza la ventana del navegador.", "gestionar_ventana"), ("Busca en Internet el tiempo en Madrid.", "buscar_web"),
               ("Baja un poco el volumen.", "ajustar_volumen"))
_SPANISH = re.compile(r"\b(el|la|los|las|de|que|en|es|un|una|por|para|con|y|se|del)\b", re.IGNORECASE)


def _post(url: str, body: dict[str, Any], timeout: float) -> Any:
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(request, timeout=timeout)


def _generate(base: str, tag: str, prompt: str, timeout: float, **extra: Any) -> dict[str, Any]:
    """One streamed completion: text, time to first token and Ollama's own counters."""
    started = time.monotonic()
    first, text, final = None, [], {}
    with _post(base + "/api/generate", {"model": tag, "prompt": prompt, "stream": True, "options": {"num_predict": 96, "temperature": 0}, **extra}, timeout) as reply:
        for line in reply:
            chunk = json.loads(line)
            if chunk.get("response") and first is None:
                first = time.monotonic() - started
            text.append(chunk.get("response", ""))
            if chunk.get("done"):
                final = chunk
    return {"text": "".join(text), "ttft_s": first, "total_s": time.monotonic() - started, "load_s": final.get("load_duration", 0) / 1e9,
            "tokens": final.get("eval_count", 0), "eval_s": final.get("eval_duration", 0) / 1e9}


def benchmark_ollama(tag: str, base: str = "http://127.0.0.1:11434", *, budget_s: float = 240.0,
                     progress: Callable[[str], None] = lambda _m: None, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Measure an installed Ollama model on this computer. Bounded by *budget_s*; partial results are marked."""
    deadline = time.monotonic() + budget_s
    result: dict[str, Any] = {"tag": tag, "at": now(), "complete": False}

    def left() -> float:
        if cancelled():
            raise TimeoutError("cancelado")
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            raise TimeoutError("presupuesto de tiempo agotado")
        return min(remaining, 90)

    try:
        progress("descargando el modelo de la memoria para medir el arranque en frío")
        _post(base + "/api/generate", {"model": tag, "keep_alive": 0}, 20).read()
        time.sleep(1.0)
        cold = _generate(base, tag, "Di «listo».", left())
        result.update(cold_start_s=round(cold["load_s"], 2), cold_ttft_s=round(cold["ttft_s"] or cold["total_s"], 2))
        progress("midiendo la velocidad en caliente")
        warm = _generate(base, tag, "Explica en dos frases qué es la fotosíntesis.", left())
        result.update(warm_start_s=round(warm["load_s"], 2), ttft_s=round(warm["ttft_s"] or warm["total_s"], 2),
                      tokens_per_s=round(warm["tokens"] / warm["eval_s"], 1) if warm["eval_s"] else None,
                      spanish_ok=len(_SPANISH.findall(warm["text"])) >= 4)
        with urllib.request.urlopen(base + "/api/ps", timeout=5) as reply:
            loaded = next((m for m in json.loads(reply.read()).get("models", []) if m.get("name") == tag or m.get("model") == tag), None)
        if loaded:
            vram = loaded.get("size_vram", 0)
            result.update(vram_gb=round(vram / 1024 ** 3, 2), ram_gb=round((loaded.get("size", 0) - vram) / 1024 ** 3, 2),
                          placement="gpu" if vram and vram >= loaded.get("size", 0) * 0.95 else "mixto" if vram else "cpu")
        progress("comprobando aciertos en preguntas sencillas")
        hits = sum(expected in _generate(base, tag, question, left())["text"].lower() for question, expected in _TASKS)
        result["task_success"] = hits / len(_TASKS)
        progress("comprobando la salida estructurada")
        valid = 0
        for prompt in _JSON_TASKS:
            try:
                parsed = json.loads(_generate(base, tag, prompt, left(), format="json")["text"])
                valid += isinstance(parsed, dict) and "accion" in parsed and "objetivo" in parsed
            except ValueError:
                pass
        result["json_valid"] = valid / len(_JSON_TASKS)
        progress("comprobando las llamadas a herramientas")
        correct, supported = 0, True
        for question, expected in _TOOL_TASKS:
            try:
                with _post(base + "/api/chat", {"model": tag, "stream": False, "tools": _TOOLS, "options": {"temperature": 0, "num_predict": 96},
                                                 "messages": [{"role": "user", "content": question}]}, left()) as reply:
                    calls = json.loads(reply.read()).get("message", {}).get("tool_calls") or []
                correct += any(call.get("function", {}).get("name") == expected for call in calls)
            except urllib.error.HTTPError:
                supported = False  # the model's template has no tool support
                break
        result["tool_accuracy"] = correct / len(_TOOL_TASKS) if supported else None
        result["tools_supported"] = supported
        progress("midiendo dos peticiones a la vez")
        import concurrent.futures  # noqa: PLC0415
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            pair = list(pool.map(lambda _i: _generate(base, tag, "Enumera tres frutas.", left()), range(2)))
        speeds = [p["tokens"] / p["eval_s"] for p in pair if p["eval_s"]]
        result["concurrent_tokens_per_s"] = round(sum(speeds) / len(speeds), 1) if speeds else None
        result["usd_per_million_tokens"] = 0.0  # local: no fee; electricity is not measured
        result["complete"] = True
    except (OSError, ValueError, TimeoutError) as error:
        result["error"] = str(error)[:200]
    return result


# ---- discovery and updates ----------------------------------------------------------------------

STAGES = ("discovered", "metadata_verified", "license_verified", "compatible", "security_validated", "benchmarked",
          "compared", "recommended", "approved", "active")
POLICIES = ("notify", "manual", "auto_low_risk", "experimental")


def _fetch_json(url: str, timeout: float = 10.0, headers: Optional[dict[str, str]] = None) -> Any:
    host = url.split("/")[2] if url.startswith("https://") else ""
    if host not in _TRUSTED_HOSTS:
        raise ValueError(f"origen no autorizado: {host or url[:40]}")
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as reply:
        return json.loads(reply.read(4_000_000))


def ollama_manifest(tag: str, fetch: Callable[..., Any] = _fetch_json) -> dict[str, Any]:
    """Digest and size of an Ollama library tag, from the registry itself."""
    name, _, version = tag.partition(":")
    if not re.fullmatch(r"[a-z0-9._-]{1,60}", name) or not re.fullmatch(r"[A-Za-z0-9._-]{0,60}", version):
        raise ValueError("etiqueta de modelo no válida")
    manifest = fetch(f"https://registry.ollama.ai/v2/library/{name}/manifests/{version or 'latest'}",
                     headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    layers = manifest.get("layers", []) if isinstance(manifest, dict) else []
    return {"digest": str((manifest.get("config") or {}).get("digest", ""))[:80],
            "download_gb": round(sum(int(layer.get("size", 0)) for layer in layers) / 1024 ** 3, 2),
            "has_license_layer": any("license" in str(layer.get("mediaType", "")) for layer in layers)}


def compare(candidate: dict[str, Any], current: Optional[dict[str, Any]]) -> dict[str, Any]:
    """What a measured candidate is against the measured current model. Numbers come from measurements only."""
    if not candidate.get("complete"):
        return {"verdict": "sin medir", "better_here": False, "claims": []}
    if not current or not current.get("complete"):
        return {"verdict": "no hay medición del modelo actual con la que comparar", "better_here": False, "claims": []}
    claims = []

    def ratio(key: str) -> Optional[float]:
        a, b = candidate.get(key), current.get(key)
        return a / b if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b else None

    speed, wait = ratio("tokens_per_s"), ratio("ttft_s")
    memory = ((candidate.get("vram_gb") or 0) + (candidate.get("ram_gb") or 0)) / max(0.01, (current.get("vram_gb") or 0) + (current.get("ram_gb") or 0))
    quality = (candidate.get("task_success") or 0) - (current.get("task_success") or 0)
    structure = (candidate.get("json_valid") or 0) - (current.get("json_valid") or 0)
    if speed and speed >= 1.15:
        claims.append(f"más rápido: {speed - 1:.0%} más tokens por segundo")
    if wait and wait <= 0.85:
        claims.append(f"empieza a responder antes: {1 - wait:.0%} menos de espera")
    if memory <= 0.85:
        claims.append(f"usa {1 - memory:.0%} menos memoria")
    if quality > 0.05:
        claims.append(f"acierta más: {quality:+.0%} en las preguntas de prueba")
    regress = [text for bad, text in ((quality < -0.05, "acierta menos"), (structure < -0.05, "peor salida estructurada"),
                                      (bool(speed) and speed < 0.87, "más lento"), (memory > 1.15, "usa más memoria")) if bad]
    return {"claims": claims, "regressions": regress, "better_here": bool(claims) and not regress,
            "verdict": "mejor para esta instalación" if claims and not regress else "distinto, no mejor" if claims else "sin ventaja medible"}


class Updates:
    """Discovery -> verification -> evaluation -> approval -> activation, with pins and rollback."""

    def __init__(self, store: Optional[Store] = None, catalog: Optional[dict[str, Any]] = None, fetch: Callable[..., Any] = _fetch_json) -> None:
        self.store = store or Store()
        self.catalog = catalog or load_catalog()
        self.fetch = fetch

    def discover(self, feed_url: Optional[str] = None) -> dict[str, Any]:
        """Look for catalogue entries and Ollama digests newer than what this installation knows. Changes nothing active."""
        found, errors = [], []
        cache = data_dir() / "catalog-cache.json"
        known = {e["id"] for e in self.catalog["entries"]}
        if feed_url:
            try:
                remote = self.fetch(feed_url)
                for entry in remote.get("entries", []) if isinstance(remote, dict) else []:
                    if not validate_entry(entry) and entry["id"] not in known:
                        found.append({"id": entry["id"], "entry": entry, "reason": "nuevo en el catálogo"})
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(remote), encoding="utf-8")  # last trusted catalogue, for offline use
            except (OSError, ValueError) as error:
                errors.append(f"catálogo: {error}")
        digests = self.store.load()["models"].get("digests", {})
        for entry in self.catalog["entries"]:
            if entry["provider"] != "ollama":
                continue
            try:
                manifest = ollama_manifest(entry["pull"], self.fetch)
            except (OSError, ValueError) as error:
                errors.append(f"{entry['pull']}: {error}")
                continue
            previous = digests.get(entry["id"])
            if previous and previous != manifest["digest"]:
                found.append({"id": entry["id"], "entry": {**entry, "download_gb": manifest["download_gb"]}, "reason": "versión nueva publicada"})
            digests[entry["id"]] = manifest["digest"]

        def record(document: dict[str, Any]) -> None:
            document["models"]["digests"] = digests
            document["models"]["last_check"] = now()
            for item in found:
                document["models"]["candidates"].setdefault(item["id"], {"stage": "discovered", "entry": item["entry"], "reason": item["reason"], "found": now(), "log": []})

        self.store.update(record)
        return {"found": [{"id": f["id"], "reason": f["reason"]} for f in found], "errors": errors, "offline": bool(errors) and not found}

    def evaluate(self, candidate_id: str, prof: dict[str, Any], *, bench: Callable[[str], dict[str, Any]] = benchmark_ollama,
                 installed: tuple[str, ...] = ()) -> dict[str, Any]:
        """Walk one candidate through the gates as far as it gets. Stops at the first gate it fails."""
        document = self.store.load()
        candidate = document["models"]["candidates"].get(candidate_id)
        if candidate is None:
            raise KeyError(candidate_id)
        entry, log = candidate["entry"], []

        def gate(stage: str, ok: bool, note: str) -> bool:
            log.append({"stage": stage, "ok": ok, "note": note, "at": now()})
            if ok:
                candidate["stage"] = stage
            return ok

        measured = None
        passed = (
            gate("metadata_verified", not validate_entry(entry) and bool(entry.get("source")), "metadatos completos y origen https" if entry.get("source") else "sin página oficial de origen")
            and gate("license_verified", bool(entry.get("license")), f"licencia: {entry.get('license') or 'desconocida'}")
            and gate("compatible", fits(entry, prof)["ok"], fits(entry, prof)["reason"] or "compatible con este equipo")
            and gate("security_validated", (entry.get("source") or "///").split("/")[2] in _TRUSTED_HOSTS and entry["provider"] in ("ollama", "faster-whisper"),
                     "origen de confianza y formato sin código ejecutable (GGUF/CTranslate2)")
        )
        if passed and entry["provider"] == "ollama":
            if entry["pull"] not in installed:
                gate("benchmarked", False, "hay que descargarlo para medirlo: requiere su aprobación")
                passed = False
            else:
                measured = bench(entry["pull"])
                passed = gate("benchmarked", bool(measured.get("complete")), "medido en este equipo" if measured.get("complete") else measured.get("error", "medición incompleta"))
        elif passed:
            passed = gate("benchmarked", False, "aún no hay banco de pruebas automático para este tipo de motor")
        if passed and measured:
            document["models"]["measured"][candidate_id] = measured
            workload = next((w for w, active in document["models"]["active"].items() if active and w in entry.get("workloads", [])), None)
            current = document["models"]["measured"].get(document["models"]["active"].get(workload, "")) if workload else None
            verdict = compare(measured, current)
            candidate["comparison"] = {**verdict, "workload": workload}
            gate("compared", True, verdict["verdict"])
            gate("recommended", verdict["better_here"], "; ".join(verdict["claims"]) or "no mejora lo que ya usa")
        candidate["log"] = (candidate.get("log") or []) + log
        self.store.update(lambda d: d["models"].update(candidates={**d["models"]["candidates"], candidate_id: candidate}, measured=document["models"]["measured"]))
        return candidate

    def may_auto_activate(self, candidate: dict[str, Any], current_entry: Optional[dict[str, Any]], policy: str) -> tuple[bool, str]:
        """Deterministic policy gate. A voice, a provider, a price or a privacy change always needs the owner."""
        entry = candidate["entry"]
        if policy not in ("auto_low_risk", "experimental"):
            return False, "su política pide que usted apruebe cada cambio"
        if candidate.get("stage") != "recommended":
            return False, "no ha superado todas las comprobaciones"
        if entry["kind"] == "tts":
            return False, "cambiar la voz siempre requiere su aprobación"
        if entry["location"] == "cloud" or (current_entry and current_entry["location"] != entry["location"]):
            return False, "cambiaría dónde se procesan sus datos"
        if current_entry and current_entry["provider"] != entry["provider"]:
            return False, "cambiaría de proveedor"
        if entry.get("pricing"):
            return False, "podría introducir costes"
        if entry.get("status") == "unverified" and policy != "experimental":
            return False, "modelo sin verificar: solo en el canal experimental"
        return True, "actualización compatible y de bajo riesgo"

    def activate(self, candidate_id: str, workload: str, *, approved_by_owner: bool) -> dict[str, Any]:
        """Make a candidate the active model for a workload, keeping the previous one for rollback."""
        if workload not in WORKLOADS:
            raise ValueError("uso desconocido")

        def change(document: dict[str, Any]) -> None:
            models = document["models"]
            if models["pins"].get(workload):
                raise PermissionError("ese uso está fijado a un modelo concreto; quite la fijación primero")
            candidate = models["candidates"].get(candidate_id)
            if candidate is None:
                raise KeyError(candidate_id)
            current = next((e for e in self.catalog["entries"] if e["id"] == models["active"].get(workload)), None)
            allowed, reason = self.may_auto_activate(candidate, current, models["policy"])
            if not approved_by_owner and not allowed:
                raise PermissionError(reason)
            models["previous"][workload] = models["active"].get(workload)
            models["active"][workload] = candidate_id
            candidate["stage"] = "active"
            candidate.setdefault("log", []).append({"stage": "active", "ok": True, "note": "aprobado por el propietario" if approved_by_owner else reason, "at": now()})

        return self.store.update(change)["models"]

    def rollback(self, workload: str) -> dict[str, Any]:
        def change(document: dict[str, Any]) -> None:
            models = document["models"]
            if workload not in models["previous"]:
                raise KeyError("no hay un modelo anterior al que volver")
            models["active"][workload], models["previous"][workload] = models["previous"][workload], models["active"].get(workload)

        return self.store.update(change)["models"]

    def pin(self, workload: str, entry_id: Optional[str]) -> dict[str, Any]:
        def change(document: dict[str, Any]) -> None:
            if entry_id is None:
                document["models"]["pins"].pop(workload, None)
            elif any(e["id"] == entry_id for e in self.catalog["entries"]):
                document["models"]["pins"][workload] = entry_id
            else:
                raise KeyError(entry_id)

        return self.store.update(change)["models"]
