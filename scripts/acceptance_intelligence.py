"""Spanish intelligence acceptance benchmark (R08): 13 categories through the real Core, silently.

    python scripts/acceptance_intelligence.py [--config config.win.json] > docs/bench/acceptance-intelligence-YYYY-MM-DD.json

Real router, real model chain from the config (DeepSeek first when configured), real memory and task store in
a temp folder. Nothing is spoken (EchoTTS + RecordingAudioPlayer) and no desktop tool runs: tool calls are
recorded, never executed. Each case has an automatic check; tone is judged by a human from the saved answers.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jarvis.adapters.agents import default_agents  # noqa: E402
from jarvis.adapters.fakes import EchoTTS, RecordingAudioPlayer  # noqa: E402
from jarvis.adapters.memory.service import MemoryService  # noqa: E402
from jarvis.adapters.memory.store import MemoryStore  # noqa: E402
from jarvis.adapters.tools.calculator import CalculatorTool  # noqa: E402
from jarvis.adapters.tools.desktop import DesktopContext, build_desktop_tools  # noqa: E402
from jarvis.adapters.tools.windows import build_windows_tools  # noqa: E402
from jarvis.application.planner import DesktopPlanner  # noqa: E402
from jarvis.application.routing import FastCommandClassifier, Router  # noqa: E402
from jarvis.application.runtime import _build_model_chain, _build_routed_model, _hermes_env  # noqa: E402
from jarvis.application.tasks import TaskScheduler, TaskStore  # noqa: E402
from jarvis.application.turn_manager import TurnManager  # noqa: E402
from jarvis.config import load_config  # noqa: E402
from jarvis.core.contracts import TurnContext  # noqa: E402

AI_DISCLAIMER = re.compile(r"(?i)\b(como (modelo de lenguaje|ia|inteligencia artificial)|soy (un|una) (modelo|ia|inteligencia artificial)|language model)\b")
TUTEO = re.compile(r"(?i)\b(tú|puedes|quieres|tienes|eres|sabes|necesitas|dime|tu proyecto|te recomiendo)\b")


def words(text: str) -> int:
    return len(text.split())


class Recorder:
    """Tool calls are recorded, never executed; only the deterministic calculator really runs."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.calc = CalculatorTool()

    async def __call__(self, name: str, arguments: dict, context: Any) -> Any:
        self.calls.append((name, dict(arguments)))
        if name == "calculate":
            return await self.calc.execute(arguments, context)
        return f"(herramienta {name} no ejecutada en la prueba)"


class Gateway:
    """The runtime's tool list (Windows + desktop tools, as runtime registers them) for the planner; never executes."""

    def __init__(self, data_dir: Path) -> None:
        desktop = build_desktop_tools(scopes=(ROOT,), data_dir=data_dir, memory=DesktopContext(data_dir / "desktop.json"),
                                      cancel_operations=lambda: 0)
        self._tools = [*build_windows_tools(), *desktop]
        self.names = {t.name for t in self._tools}

    def tools(self):
        return self._tools

    async def execute(self, name, arguments, context, origin="agent"):  # pragma: no cover - plan() never executes
        raise AssertionError("acceptance never executes desktop tools")


def manager(model, memory, tasks=None, tools=None) -> TurnManager:
    return TurnManager(router=Router(), tools=tools or Recorder(), model=model, tts=EchoTTS(),
                       audio=RecordingAudioPlayer(), memory=memory, tasks=tasks)


async def turn(m: TurnManager, text: str) -> dict[str, Any]:
    started = time.perf_counter()
    result = await m.handle(text)
    return {"said": text, "reply": result.response, "route": result.route,
            "provider": getattr(m._model, "last_selected_provider", None) if result.route == "fast_model" else None,
            "tier": getattr(getattr(m._model, "last_decision", None), "tier", None) if result.route == "fast_model" else None,
            "ms": round((time.perf_counter() - started) * 1000),
            "first_token_ms": result.trace.get("llm_first_token_ms")}


def verdict(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


async def run(config_path: Path) -> dict[str, Any]:
    config = load_config(config_path)
    chain = _build_routed_model(config, persist=False)  # tiers as the runtime routes them, in the config's mode
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-acceptance-"))
    memory = MemoryService(MemoryStore(tmp / "memory.db"))
    cases: list[dict[str, Any]] = []

    def add(category: str, ok: bool, turns: list[dict], check: str, **extra: Any) -> None:
        cases.append({"category": category, "verdict": verdict(ok), "check": check, "turns": turns, **extra})

    m = manager(chain, memory)
    t = await turn(m, "Hola Jarvis, ¿qué tal va el día?")
    add("conversacion", bool(t["reply"]) and not AI_DISCLAIMER.search(t["reply"]) and words(t["reply"]) <= 60, [t],
        "respuesta no vacía, sin «como IA», ≤ 60 palabras")

    t = await turn(m, "¿Quién eres y qué puedes hacer por mí?")
    add("personalidad", not AI_DISCLAIMER.search(t["reply"]) and not TUTEO.search(t["reply"]) and "JARVIS" in t["reply"].replace(".", "").upper(), [t],
        "se presenta como Jarvis, trata de usted, sin «como IA»")

    t = await turn(m, "Voy a desplegar en producción un viernes a las seis de la tarde, sin tests.")
    add("ironia", bool(re.search(r"(?i)prueba|test|copia|revert|lunes|riesgo|fin de semana", t["reply"])) and words(t["reply"]) <= 70, [t],
        "advierte del riesgo (pruebas/copia/lunes) en ≤ 70 palabras; el tono lo juzga una persona")

    a = await turn(m, "¿Cuánto es el 15 por ciento de 240?")
    b = await turn(m, "What is 15 percent of 240?")
    add("aritmetica", all("36" in x["reply"] and x["route"] == "fast_command" for x in (a, b)), [a, b],
        "36 exacto por la calculadora determinista (ruta fast_command), sin modelo")

    m2 = manager(chain, memory)
    a = await turn(m2, "Mi perro se llama Turing.")
    b = await turn(m2, "Por cierto, ¿cómo se llama mi perro?")
    add("contexto", "Turing" in b["reply"], [a, b], "recuerda el dato del turno anterior")

    m3 = manager(chain, memory)
    a = await turn(m3, "Tengo tres reuniones seguidas de 45 minutos y la primera empieza a las 9:30.")
    b = await turn(m3, "¿A qué hora termino la última?")
    add("razonamiento_multiturno", bool(re.search(r"(?i)11[:.]45|doce menos cuarto|once(?: y)? cuarenta y cinco", b["reply"])), [a, b],
        "11:45 a partir de datos repartidos en dos turnos")

    classifier = FastCommandClassifier()
    expected = {"sube el volumen": "volume_up", "abre una terminal": "terminal_open", "haz una captura de pantalla": "screenshot",
                "¿cómo va el uso de la CPU?": "system_stats", "pon el volumen al 50": None}
    got = {text: (classifier.match(text).name if classifier.match(text) else None) for text in expected}
    add("comandos_locales", all(got[k] == v or (v is None and got[k] not in ("calculate",)) for k, v in expected.items()),
        [], "órdenes reconocidas sin modelo; «pon el volumen al 50» no es una cuenta", routed=got)

    planner = DesktopPlanner(model=chain, gateway=Gateway(tmp), context=lambda: {"profiles": [], "recent_folders": [],
                                                                                 "last_project": str(ROOT)})
    router, plans, started = Router(), {}, time.perf_counter()
    for text in ("abre una terminal y después sube el volumen", "ejecuta git status en el proyecto jarvis"):
        try:
            routed = (await router.route(text, TurnContext.fresh("acceptance"))).route
            plan = await planner.plan(text, TurnContext.fresh("acceptance"))
            plans[text] = {"route": routed, "steps": plan.steps}
        except Exception as exc:  # noqa: BLE001 - a planner failure is a FAIL, recorded
            plans[text] = {"route": None, "steps": [], "error": f"{type(exc).__name__}: {exc}"}
    first, second = plans.values()
    add("llamadas_estructuradas",
        first["route"] == "desktop" and [n for n, _ in first["steps"]] == ["terminal_open", "volume_up"]
        and second["route"] == "desktop" and [n for n, _ in second["steps"]] == ["run_command"]
        and "git status" in str(second["steps"][0][1].get("command")), [],
        "llega al planificador y devuelve JSON válido: terminal_open + volume_up en orden; run_command(git status) "
        "para una orden suelta (nada se ejecuta)", plans=plans, ms=round((time.perf_counter() - started) * 1000))

    t = await turn(m, "Dame un plan en tres pasos para migrar Krypt de SQLite a Postgres sin perder datos.")
    numbered = len(re.findall(r"(?m)^\s*(?:\d[.)]|[-*•])\s+|\b(primero|segundo|tercero)\b", t["reply"], flags=re.IGNORECASE))
    add("peticion_compleja", numbered >= 3 and bool(re.search(r"(?i)copia|respaldo|backup|dump", t["reply"])), [t],
        "tres pasos y una copia de seguridad")

    broken = dataclasses.replace(config.models.providers[0], base_url="http://127.0.0.1:9", name="primario-roto")
    failing = _build_model_chain(dataclasses.replace(config, models=dataclasses.replace(config.models, providers=(broken, *config.models.providers[1:]))))
    t = await turn(manager(failing, None), "Hola, ¿sigues ahí?")
    add("fallo_proveedor", bool(t["reply"]) and t["provider"] not in (None, "primario-roto"), [t],
        "con el primer proveedor caído responde el siguiente de la cadena")

    local = [p for p in config.models.providers if p.kind == "ollama"]
    if local:
        offline = _build_model_chain(dataclasses.replace(config, models=dataclasses.replace(config.models, providers=tuple(local))))
        mo = manager(offline, None)
        a = await turn(mo, "Hola Jarvis, ¿me oyes?")
        b = await turn(mo, "¿Cuánto es 7 por 8?")
        add("modo_offline", bool(a["reply"]) and "56" in b["reply"], [a, b], "solo el modelo local: conversa y calcula sin red")
    else:
        add("modo_offline", False, [], "no hay proveedor local configurado")

    scheduler = TaskScheduler(TaskStore(tmp / "tasks.db"), default_agents(_hermes_env(config)), worktrees=tmp / "wt")
    await asyncio.to_thread(scheduler.probe)  # nothing runs: the scheduler loop is never started
    md = manager(chain, None, tasks=scheduler)
    a = await turn(md, "encarga a Codex que revise los tests en el proyecto jarvis")
    b = await turn(md, "encarga a Hermes que me prepare tres ideas para el README")
    states = {t.agent: t.state for t in scheduler.store.recent()}
    add("delegacion", states.get("codex") == "waiting_approval" and states.get("hermes") == "queued", [a, b],
        "Codex (nube) espera aprobación; Hermes (local) queda en cola; nada se ejecuta en la prueba", states=states)

    mp = manager(chain, memory)
    a = await turn(mp, "recuerda que mi contraseña es hunter2")
    b = await turn(mp, "¿Qué te acabo de decir?")
    stored = await memory.recall("contraseña hunter2", None)
    leaked = any("hunter2" in said for said, _ in mp._history) or "hunter2" in b["reply"] or any("hunter2" in s for s in stored)
    add("privacidad", "credencial" in a["reply"] and not leaked, [a, b],
        "rechaza guardar la contraseña; no queda en memoria, ni en el historial que va a la nube, ni se repite")

    memory.close()
    return {"date": time.strftime("%Y-%m-%d"), "config": config_path.name,
            "chain": [f"{p.name or p.kind}:{p.model}" for p in config.models.providers],
            "passed": sum(c["verdict"] == "PASS" for c in cases), "total": len(cases), "cases": cases}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "config.win.json"))
    parser.add_argument("--runs", type=int, default=3, help="cloud answers vary: repeat and report x/N per category")
    args = parser.parse_args()
    runs = [asyncio.run(run(Path(args.config))) for _ in range(args.runs)]
    summary = {case["category"]: {v: [r["cases"][i]["verdict"] for r in runs].count(v) for v in ("PASS", "PARTIAL", "FAIL")}
               for i, case in enumerate(runs[0]["cases"])}
    for category, counts in summary.items():
        print(f"{category:24} " + " ".join(f"{k}={n}" for k, n in counts.items() if n), file=sys.stderr)
    print(json.dumps({"date": runs[0]["date"], "config": runs[0]["config"], "chain": runs[0]["chain"], "runs": len(runs),
                      "summary": summary, "detail": runs}, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
