"""Onboarding State Machine and Conversational Configuration Engine.

One engine serves the guided first run, the Configuration Center and voice commands: a spoken
"siguiente", a click on Next and a later "Jarvis, cambia…" all end in ``answer``, which validates
against the stage's field definitions and commits to the Store. Language (typed or spoken) is only
ever *interpreted* into one of those calls; no text reaches a shell or an installer.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable, Optional

from . import capabilities, hardware, models, startup_seq
from .stages import BY_ID, LATER, STAGES, compose_persona
from .store import Store, data_dir, deep_merge, get_secret

ONBOARDING_VERSION = 1


class Invalid(ValueError):
    """A rejected answer: ``errors`` maps field id to a sentence the owner can read."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("; ".join(errors.values()))
        self.errors = errors


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", str(text).lower())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9ñ ]+", " ", "".join(c for c in text if unicodedata.category(c) != "Mn" or c == "̃"))).strip()


def _call(value: Any, ctx: dict[str, Any]) -> Any:
    return value(ctx) if callable(value) else value


class Onboarding:
    def __init__(self, store: Optional[Store] = None, *, hw: Optional[Callable[[], dict[str, Any]]] = None,
                 catalog: Optional[dict[str, Any]] = None, secrets: Callable[[str], Optional[str]] = get_secret) -> None:
        self.store = store or Store()
        self._hw = hw or hardware.cached
        self.catalog = catalog or models.load_catalog()
        self._secrets = secrets

    # ---- context ----------------------------------------------------------------------------------

    def ctx(self, document: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        document = document or self.store.load()
        scan = self._hw()
        keys = {e["api_key_env"] for e in self.catalog["entries"] if e.get("api_key_env")} | {"DASHSCOPE_API_KEY"}
        keys = {name for name in keys if os.environ.get(name) or self._secrets(name)}
        decisions = document["decisions"]
        strategy = decisions.get("intelligence", {}).get("strategy", "hybrid")
        ctx = {"d": decisions, "hw": scan["profile"], "facts": scan["facts"], "catalog": self.catalog, "keys": keys,
               "measured": document["models"].get("measured", {}), "doc": document}
        ctx["rec"] = models.recommend(self.catalog, scan["profile"], {
            "strategy": strategy, "budget": decisions.get("intelligence", {}).get("monthly_budget", 10), "keys": keys,
            "installed": {m["name"] for m in (scan["facts"].get("ollama") or {}).get("models", [])},
            "reserved_vram_gb": 4.5 if decisions.get("voice", {}).get("tts_engine") == "qwen_clone" else 0}, ctx["measured"], document["models"].get("pins"))
        return ctx

    # ---- description ------------------------------------------------------------------------------

    @staticmethod
    def _visible(field: dict[str, Any], values: dict[str, Any], ctx: dict[str, Any]) -> bool:
        def current(ref: str) -> Any:
            if "." in ref:
                stage, name = ref.split(".", 1)
                return ctx["d"].get(stage, {}).get(name)
            return values.get(ref)

        if isinstance(field.get("when"), str):
            return bool(values.get(field["when"]))
        if "when" in field and current(field["when"][0]) != field["when"][1]:
            return False
        if "when_not" in field and current(field["when_not"][0]) == field["when_not"][1]:
            return False
        if "when_prefix" in field and not str(current(field["when_prefix"][0]) or "").startswith(field["when_prefix"][1]):
            return False
        return True

    def _fields(self, stage: dict[str, Any], ctx: dict[str, Any], values: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        """Field definitions resolved for this computer, with the current value and whether each is shown."""
        saved = ctx["d"].get(stage["id"], {})
        resolved, current = [], {}
        for field in _call(stage.get("fields", []), ctx):
            options = _call(field.get("options"), ctx)
            default = _call(field.get("default"), ctx)
            if options is not None and field["type"] == "choice":
                usable = [o["value"] for o in options if not o.get("disabled")]
                if default not in usable:
                    default = usable[0] if usable else None
            value = (values or {}).get(field["id"], saved.get(field["id"], default))
            current[field["id"]] = value
            resolved.append({**{k: v for k, v in field.items() if not callable(v) and k not in ("to",)}, "options": options, "default": default,
                             "value": value, "why": _call(field.get("why"), ctx), "decided": field["id"] in saved})
        for field in resolved:
            field["visible"] = self._visible(field, current, ctx)
        return resolved

    def order(self, ctx: dict[str, Any], *, all_panels: bool = False) -> list[str]:
        return [s["id"] for s in STAGES if (all_panels or s.get("onboarding", True)) and _call(s.get("applies", True), ctx)]

    def view(self, stage_id: str, ctx: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        ctx = ctx or self.ctx()
        stage = BY_ID[stage_id]
        fields = self._fields(stage, ctx)
        facts = {key: _call(stage.get(key), ctx) for key in ("what", "decline", "cost", "internet", "data", "permissions", "performance", "recommend") if stage.get(key)}
        recommendation = facts.get("recommend") or next((f["why"] for f in fields if f.get("why") and f["visible"]), "")
        phrases = ["siguiente", "continuar", "de acuerdo", "atrás", "omitir", "repite", "sí", "no", "qué significa", "por qué lo recomiendas",
                   "cuesta dinero", "puedo cambiarlo después", "qué pasa si digo que no", "muéstrame un ejemplo", "irá más lento mi ordenador",
                   "qué diferencia hay", "necesita internet", "a qué datos accedes", "modo manual", "modo voz"]
        phrases += [o["label"] for f in fields if f["visible"] and f["type"] in ("choice", "multi") for o in (f["options"] or []) if not o.get("disabled")]
        view = {"id": stage_id, "title": stage["title"], "panel": stage["panel"], "say": _call(stage["say"], ctx), "facts": facts,
                "recommendation": recommendation, "fields": fields, "widgets": stage.get("widgets", []), "optional": bool(stage.get("optional")),
                "unsupported": stage.get("unsupported", []), "phrases": phrases}
        if stage.get("capability_group"):
            enabled = {f["id"]: bool(f["value"]) for f in fields if f.get("capability")}
            view["capabilities"] = [c for c in capabilities.describe(ctx["facts"], enabled) if c["group"] == stage["capability_group"]]
        return view

    def state(self) -> dict[str, Any]:
        document = self.store.load()
        ctx = self.ctx(document)
        ob = document["onboarding"]
        order = self.order(ctx)
        current = ob["stage"] if ob["stage"] in order else next((s for s in order if s not in ob["done"] and s not in ob["skipped"]), order[-1])
        return {
            "finished": ob["finished"], "mode": ob["mode"], "version": ONBOARDING_VERSION, "recovered": self.store.recovered,
            "current": self.view(current, ctx),
            "order": [{"id": s, "title": BY_ID[s]["title"], "status": "done" if s in ob["done"] else "skipped" if s in ob["skipped"] else "current" if s == current else "pending"} for s in order],
            "panels": [{"id": s, "panel": BY_ID[s]["panel"], "title": BY_ID[s]["title"]} for s in self.order(ctx, all_panels=True)],
            "progress": round(len([s for s in order if s in ob["done"] or s in ob["skipped"]]) / max(1, len(order)), 2),
            "preferences": {**{k: document["decisions"].get("language", {}).get(k) for k in ("speech_language", "region", "speech_volume", "speech_rate", "text_only", "reduced_motion", "large_text")},
                            "owner_name": document["decisions"].get("owner", {}).get("owner_name", "señor")},
        }

    # ---- validation and commit --------------------------------------------------------------------

    def validate(self, stage_id: str, values: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        """Clean values for the visible fields of a stage, or Invalid. Unknown fields are refused."""
        if stage_id not in BY_ID or not isinstance(values, dict):
            raise Invalid({"": "etapa o respuesta no válida"})
        fields = self._fields(BY_ID[stage_id], ctx, values)
        known = {f["id"] for f in fields}
        errors = {key: "campo desconocido" for key in values if key not in known}
        clean: dict[str, Any] = {}
        for field in fields:
            if not field["visible"]:
                continue
            value, kind, name = field["value"], field["type"], field["id"]
            options = {o["value"] for o in field["options"] or [] if not o.get("disabled")}
            if kind == "choice" and value not in options:
                errors[name] = f"«{field['label']}»: elija una de las opciones disponibles"
            elif kind == "multi" and not (isinstance(value, list) and set(value) <= options):
                errors[name] = f"«{field['label']}»: hay opciones no válidas"
            elif kind == "toggle" and not isinstance(value, bool):
                errors[name] = f"«{field['label']}»: responda sí o no"
            elif kind in ("number", "range") and (isinstance(value, bool) or not isinstance(value, (int, float)) or not field["min"] <= value <= field["max"]):
                errors[name] = f"«{field['label']}»: debe estar entre {field['min']} y {field['max']}"
            elif kind == "text" and not (isinstance(value, str) and len(value) <= field.get("max", 200) and re.fullmatch(field.get("pattern", r"[^\x00-\x1f]*"), value)):
                errors[name] = f"«{field['label']}»: el texto no es válido"
            elif kind == "folders" and not (isinstance(value, list) and len(value) <= 20 and all(isinstance(p, str) and Path(p).is_absolute() and Path(p).is_dir() for p in value)):
                errors[name] = f"«{field['label']}»: indique carpetas que existan"
            elif field.get("must") is True and value is not True:
                errors[name] = f"Necesito su confirmación expresa: {field['label']}"
            else:
                clean[name] = value
        if errors:
            raise Invalid(errors)
        return clean

    def answer(self, stage_id: str, values: Optional[dict[str, Any]] = None, *, advance: bool = True) -> dict[str, Any]:
        """Commit a stage (missing values take the recommendation) and move on. Persisted before returning."""
        clean = self.validate(stage_id, values or {}, self.ctx())

        def change(document: dict[str, Any]) -> None:
            document["decisions"][stage_id] = {**document["decisions"].get(stage_id, {}), **clean}
            ob = document["onboarding"]
            if stage_id == "first_contact":
                ob["mode"] = clean.get("mode", ob["mode"])
            if stage_id == "updates":
                document["models"]["policy"] = clean.get("policy", document["models"]["policy"])
            if stage_id in ob["skipped"]:
                ob["skipped"].remove(stage_id)
            if stage_id not in ob["done"]:
                ob["done"].append(stage_id)
            if advance and BY_ID[stage_id].get("onboarding", True):
                order = self.order(self.ctx(document))
                later = order[order.index(stage_id) + 1:] if stage_id in order else order
                ob["stage"] = next((s for s in later if s not in ob["done"] and s not in ob["skipped"]), stage_id)

        document = self.store.update(change)
        apply(document, self)
        return self.state()

    def skip(self, stage_id: str) -> dict[str, Any]:
        if not BY_ID[stage_id].get("optional"):
            raise Invalid({"": "Este paso es necesario; puede aceptar mi recomendación si no quiere decidir ahora."})

        def change(document: dict[str, Any]) -> None:
            ob = document["onboarding"]
            if stage_id not in ob["skipped"] and stage_id not in ob["done"]:
                ob["skipped"].append(stage_id)
            order = self.order(self.ctx(document))
            ob["stage"] = next((s for s in order[order.index(stage_id) + 1:] if s not in ob["done"] and s not in ob["skipped"]), stage_id)

        self.store.update(change)
        return self.state()

    def back(self) -> dict[str, Any]:
        current = self.state()["current"]["id"]

        def change(document: dict[str, Any]) -> None:
            order = self.order(self.ctx(document))
            index = order.index(current)
            document["onboarding"]["stage"] = order[max(0, index - 1)]

        self.store.update(change)
        return self.state()

    def goto(self, stage_id: str) -> dict[str, Any]:
        """Open any applicable stage (reconfiguration, or returning from the summary)."""
        if stage_id not in self.order(self.ctx(), all_panels=True):
            raise Invalid({"": "Ese paso no está disponible en este equipo."})
        if BY_ID[stage_id].get("onboarding", True):
            self.store.update(lambda d: d["onboarding"].update(stage=stage_id))
        return {**self.state(), "current": self.view(stage_id)}

    def set_mode(self, mode: str) -> dict[str, Any]:
        if mode not in ("voice", "manual"):
            raise Invalid({"": "modo desconocido"})
        self.store.update(lambda d: d["onboarding"].update(mode=mode))
        return self.state()

    def finish(self) -> dict[str, Any]:
        self.store.update(lambda d: d["onboarding"].update(finished=True, version=ONBOARDING_VERSION))
        return self.state()

    def forget(self, stage_id: str) -> dict[str, Any]:
        """Delete what the owner told Jarvis in one stage (e.g. their name and uses)."""
        def change(document: dict[str, Any]) -> None:
            document["decisions"].pop(stage_id, None)
            for bucket in ("done", "skipped"):
                if stage_id in document["onboarding"][bucket]:
                    document["onboarding"][bucket].remove(stage_id)

        apply(self.store.update(change), self)
        return self.state()

    # ---- questions and natural language -----------------------------------------------------------

    _TOPICS = (
        ("repeat", r"\b(repite|repetir|otra vez|no te he entendido|como dices)\b"),
        ("meaning", r"\b(que significa|que es eso|que es esto|no entiendo|explicame|que quiere decir|para que sirve)\b"),
        ("why", r"\b(por que|porque) (lo |me |la )?(recomiendas|aconsejas|sugieres|eliges)\b|\bpor que esa\b"),
        ("example", r"\b(ejemplo|muestrame|demuestra|demostracion|ensename)\b"),
        ("performance", r"\b(mas lento|ralentiza|lento|rendimiento|consume|memoria ocupa|recursos)\b"),
        ("cost", r"\b(cuesta|coste|costo|precio|dinero|gratis|pagar|cobra)\b"),
        ("later", r"\b(cambiarlo|cambiar|modificar)\b.*\b(despues|luego|mas tarde|mas adelante)\b|\bes definitivo\b"),
        ("decline", r"\b(si (digo|respondo) que no|si no (quiero|acepto|lo activo)|que pasa si (no|lo rechazo|rechazo)|si me niego)\b"),
        ("difference", r"\b(diferencia|diferencias|comparar|cual es mejor|que opcion)\b"),
        ("internet", r"\b(internet|conexion|sin red|offline)\b"),
        ("data", r"\b(datos|privacidad|accedes|informacion (usas|recoges)|sale de mi (equipo|ordenador))\b"),
        ("permissions", r"\b(permiso|permisos|administrador)\b"),
    )

    def ask(self, stage_id: str, text: str) -> dict[str, Any]:
        """Answer a question about the stage from its declared facts and this computer's data. Never invents."""
        view = self.view(stage_id)
        folded = fold(text)
        topic = next((name for name, pattern in self._TOPICS if re.search(pattern, folded)), None)
        facts = view["facts"]
        if topic == "repeat":
            answer = view["say"]
        elif topic == "meaning":
            answer = facts.get("what", view["say"])
        elif topic == "why":
            answer = view["recommendation"] or "En este paso no hay una recomendación: es una preferencia suya."
        elif topic == "example":
            examples = [e for c in view.get("capabilities", []) for e in c["examples"]][:4]
            answer = ("Por ejemplo: " + "; ".join(examples) + ".") if examples else "Puede probarlo ahora mismo con el botón de prueba de esta pantalla." if view["widgets"] else facts.get("what", "")
        elif topic == "later":
            answer = LATER
        elif topic == "difference":
            choice = next((f for f in view["fields"] if f["visible"] and f["type"] == "choice" and len(f["options"] or []) > 1), None)
            answer = " ".join(f"{o['label']}: {o['hint']}" for o in choice["options"] if o.get("hint")) if choice else "En este paso no hay opciones que comparar."
        elif topic in facts:
            answer = facts[topic]
        elif topic in ("performance", "permissions"):
            answer = "Este paso no cambia el rendimiento del equipo." if topic == "performance" else "Este paso no necesita ningún permiso especial."
        else:
            topic, answer = "unknown", ("No tengo un dato comprobado para responder a eso. Puedo explicarle qué significa este paso, por qué recomiendo una opción, "
                                        "si cuesta dinero, si necesita Internet, a qué datos accede o qué pasa si lo rechaza.")
        return {"topic": topic, "answer": answer}

    def interpret(self, stage_id: str, text: str) -> dict[str, Any]:
        """Turn an utterance into one engine action. Deterministic; the result is still validated by ``answer``."""
        folded = fold(text)
        view = self.view(stage_id)
        if not folded:
            return {"action": "none"}
        if re.search(r"\bmodo (manual|teclado)\b|\bprefiero (escribir|el teclado|el raton)\b", folded):
            return {"action": "mode", "mode": "manual"}
        if re.search(r"\bmodo (de )?voz\b|\bprefiero hablar\b", folded):
            return {"action": "mode", "mode": "voice"}
        if re.fullmatch(r"(jarvis )?(atras|vuelve|volver|anterior|paso anterior|vuelve atras)", folded):
            return {"action": "back"}
        if re.fullmatch(r"(jarvis )?(omitir|omite|omitelo|saltar|salta|saltalo|ahora no|mas tarde|dejalo para luego|omitir esto por ahora)", folded):
            return {"action": "skip"}
        values: dict[str, Any] = {}
        for field in view["fields"]:
            if not field["visible"] or field["type"] not in ("choice", "multi"):
                continue
            hits = [o["value"] for o in field["options"] or [] if not o.get("disabled") and fold(o["label"]) and re.search(rf"\b{re.escape(fold(o['label']))}\b", folded)]
            if hits:
                values[field["id"]] = hits if field["type"] == "multi" else hits[0]
        toggles = [f for f in view["fields"] if f["visible"] and f["type"] == "toggle"]
        if not values and len(toggles) == 1 and re.fullmatch(r"(si|no|activalo|desactivalo|claro|vale si|mejor no)", folded):
            values[toggles[0]["id"]] = folded in ("si", "activalo", "claro", "vale si")
        if values:
            return {"action": "answer", "values": values, "advance": False}
        if re.fullmatch(r"(jarvis )?(siguiente|continuar|continua|adelante|de acuerdo|vale|acepto|aceptar|si|correcto|perfecto|usa tu recomendacion|lo que recomiendes)", folded):
            return {"action": "answer", "values": {}, "advance": True}
        return {"action": "ask", **self.ask(stage_id, text)}

    def voice(self, stage_id: str, text: str) -> dict[str, Any]:
        """Execute an utterance on the same state machine the buttons use."""
        intent = self.interpret(stage_id, text)
        say = ""
        try:
            if intent["action"] == "mode":
                self.set_mode(intent["mode"])
                say = "De acuerdo, seguimos con teclado y ratón." if intent["mode"] == "manual" else "De acuerdo, le escucho."
            elif intent["action"] == "back":
                self.back()
            elif intent["action"] == "skip":
                self.skip(stage_id)
            elif intent["action"] == "answer":
                current = {f["id"]: f["value"] for f in self.view(stage_id)["fields"] if f["visible"] and f["decided"]}
                self.answer(stage_id, {**current, **intent["values"]}, advance=intent["advance"])
                say = "" if intent["advance"] else "Anotado. Diga «siguiente» cuando quiera continuar."
            elif intent["action"] == "ask":
                say = intent["answer"]
        except Invalid as error:
            say = str(error)
        return {"heard": text, "intent": {k: v for k, v in intent.items() if k != "answer"}, "say": say, "state": self.state()}


# ---- from decisions to the runtime configuration --------------------------------------------------

def _set(patch: dict[str, Any], path: str, value: Any) -> None:
    node = patch
    *parents, leaf = path.split(".")
    for part in parents:
        node = node.setdefault(part, {})
    node[leaf] = value


def compile_config(document: dict[str, Any], engine: Onboarding) -> dict[str, Any]:
    """The configuration patch that the committed decisions produce. Undecided fields leave the shipped default."""
    ctx = engine.ctx(document)
    patch: dict[str, Any] = {}
    enabled: dict[str, bool] = {}
    for stage in STAGES:
        saved = document["decisions"].get(stage["id"])
        if not saved or not _call(stage.get("applies", True), ctx):
            continue
        for field in engine._fields(stage, ctx):
            if field["id"] not in saved or not field["visible"]:
                continue
            value = saved[field["id"]]
            if field.get("capability"):
                enabled[field["capability"]] = bool(value)
            if field.get("config"):
                _set(patch, field["config"], value)
            option = next((o for o in field["options"] or [] if o["value"] == value), None) if field["type"] == "choice" else None
            if option and option.get("apply"):
                patch = deep_merge(patch, option["apply"])
            raw = next(f for f in _call(stage.get("fields", []), ctx) if f["id"] == field["id"])
            if raw.get("to"):
                patch = deep_merge(patch, raw["to"](value, ctx))
    blocked = capabilities.disabled_tools({c: enabled.get(c, capabilities.REGISTRY[c]["default"]) for c in capabilities.REGISTRY}) if any(
        s.startswith("cap_") for s in document["decisions"]) else []
    if blocked:
        _set(patch, "desktop.disabled_tools", blocked)
    if document.get("startup"):
        patch = deep_merge(patch, startup_seq.compile_sequence(document["startup"]))
    if document["decisions"].get("intelligence", {}).get("strategy") == "local":
        patch.setdefault("models", {})["providers"] = [p for p in patch.get("models", {}).get("providers", []) if p["kind"] == "ollama"]
    return patch


def base_config() -> dict[str, Any]:
    """The shipped defaults, plus the pre-existing hand-written overrides of a development install."""
    root = Path(os.environ.get("JARVIS_HOME") or Path(__file__).resolve().parents[3])
    document = json.loads((root / "config.win.json").read_text(encoding="utf-8"))
    local = root / "config.local.json"
    if local.is_file():  # existing installation: its personal settings stay in force underneath the new decisions
        from jarvis.config import _merge_config_documents  # noqa: PLC0415

        document = _merge_config_documents(document, json.loads(local.read_text(encoding="utf-8")))
    return document


def apply(document: dict[str, Any], engine: Onboarding) -> dict[str, Any]:
    """Regenerate config/config.json and persona.json from the Store. Returns what was written and whether it validated."""
    root = engine.store.root
    patch = compile_config(document, engine)
    from jarvis.config import _merge_config_documents  # noqa: PLC0415 (provider lists merge by name)

    config = _merge_config_documents(base_config(), patch)
    if "providers" in patch.get("models", {}):
        config["models"]["providers"] = patch["models"]["providers"]  # the owner's choice replaces the list, it does not append
    target = root / "config" / "config.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)
    persona = document["decisions"].get("personality")
    persona_file = root / "persona.json"
    if persona and (persona.get("preset", "classic") != "classic" or any(persona.get(k, 1) != 1 for k in ("humor", "verbosity", "initiative")) or persona.get("formality") == "tu"):
        from jarvis import identity  # noqa: PLC0415

        persona_file.write_text(json.dumps({"persona": compose_persona(persona, identity.DEFAULT_PERSONA)}, ensure_ascii=False), encoding="utf-8")
    elif persona_file.exists():
        persona_file.unlink()
    result = {"config": str(target), "valid": None, "error": ""}
    try:  # full validation needs the runtime's dependencies; the bootstrap interpreter defers it to the install step
        from jarvis.config import load_config  # noqa: PLC0415

        load_config(target, environ={**os.environ, **{name: "set" for name in re.findall(r"\$\{(\w+)\}", json.dumps(config))}})
        result["valid"] = True
    except ImportError:
        pass
    except ValueError as error:
        result.update(valid=False, error=str(error))
    return result


def portable(stage: str, field: str) -> bool:
    """Whether a decision travels to another computer. Hardware-bound choices are re-evaluated there."""
    if stage in ("models", "hardware", "hearing") and field in ("conversation_model", "reasoning_model", "stt_engine", "cameras"):
        return False
    definition = next((f for f in _static_fields(stage) if f["id"] == field), {})
    return definition.get("portable", True)


def _static_fields(stage: str) -> list[dict[str, Any]]:
    fields = BY_ID.get(stage, {}).get("fields", [])
    return fields if isinstance(fields, list) else []


def restore_profile(profile: dict[str, Any], engine: Onboarding) -> dict[str, Any]:
    """Import an exported profile: every decision is re-validated on *this* computer; what no longer fits is dropped and reported."""
    if not isinstance(profile, dict) or profile.get("jarvis_profile") != 1 or not isinstance(profile.get("decisions"), dict):
        raise Invalid({"": "El archivo no es un perfil de Jarvis."})
    kept, dropped = {}, []
    ctx = engine.ctx()
    for stage, values in profile["decisions"].items():
        if stage not in BY_ID or not isinstance(values, dict):
            dropped.append(f"{stage}: etapa desconocida")
            continue
        usable = {k: v for k, v in values.items() if portable(stage, k)}
        try:
            kept[stage] = engine.validate(stage, usable, ctx)
        except Invalid as error:
            good = {k: v for k, v in usable.items() if k not in error.errors}
            dropped.extend(f"{stage}.{k}: {message}" for k, message in error.errors.items())
            try:
                kept[stage] = engine.validate(stage, good, ctx)
            except Invalid:
                pass
    sequence = profile.get("startup")
    if sequence is not None:
        try:
            sequence = startup_seq.validate(sequence)
        except ValueError as error:
            dropped.append(f"secuencia de arranque: {error}")
            sequence = None

    def change(document: dict[str, Any]) -> None:
        document["decisions"].update(kept)
        if sequence is not None:
            document["startup"] = sequence
        # hardware-bound stages must be walked again on this computer
        for stage in ("hardware", "models", "hearing", "voice", "install"):
            if stage in document["onboarding"]["done"]:
                document["onboarding"]["done"].remove(stage)
        document["onboarding"]["finished"] = False

    apply(engine.store.update(change), engine)
    return {"restored": sorted(kept), "dropped": dropped}

