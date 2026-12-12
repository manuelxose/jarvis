"""Startup Sequence Engine: what happens when the owner activates Jarvis.

A sequence is a list of steps (greeting, music, sound, apps, projects, monitor placement, window
layouts, routines, status). It is edited in the Startup Sequence Studio or described in words
(``parse``), validated here, and compiled onto mechanisms the runtime already has:

* greeting / music / sound  -> the ``welcome`` section (StartupSequence)
* apps / projects           -> a workspace profile ``jarvis_startup`` (dependencies, retries, required)
* placement / layout / routine / status -> one automation triggered by the ``activation`` event

Nothing is downloaded: music and sounds are files the owner points to.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any, Optional

from .store import data_dir

VERSION = 1
AUTOMATION_NAME = "Secuencia de arranque de Jarvis"
PROFILE = "jarvis_startup"
STEP_TYPES = ("greeting", "music", "sound", "app", "project", "place", "layout", "routine", "status", "interface")
_AUDIO = (".mp3", ".flac", ".wav", ".ogg", ".m4a")
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# Applications Jarvis knows how to launch and recognise as already running: (match, command, process, window title).
KNOWN_APPS = (
    ("visual studio code", ["code"], "Code.exe", "Visual Studio Code"), ("vs code", ["code"], "Code.exe", "Visual Studio Code"),
    ("vscode", ["code"], "Code.exe", "Visual Studio Code"), ("spotify", ["cmd", "/c", "start", "", "spotify:"], "Spotify.exe", "Spotify"),
    ("chrome", ["cmd", "/c", "start", "", "chrome"], "chrome.exe", "Chrome"), ("edge", ["cmd", "/c", "start", "", "msedge"], "msedge.exe", "Edge"),
    ("firefox", ["cmd", "/c", "start", "", "firefox"], "firefox.exe", "Firefox"), ("terminal", ["wt"], "WindowsTerminal.exe", "Terminal"),
    ("discord", ["cmd", "/c", "start", "", "discord:"], "Discord.exe", "Discord"), ("slack", ["cmd", "/c", "start", "", "slack:"], "slack.exe", "Slack"),
    ("teams", ["cmd", "/c", "start", "", "msteams:"], "ms-teams.exe", "Teams"), ("explorador", ["explorer"], "", "Explorador"),
)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", str(text).lower())
    return re.sub(r"\s+", " ", "".join(c for c in text if unicodedata.category(c) != "Mn")).strip()


def installed_apps() -> list[dict[str, str]]:
    """The Start menu's own catalogue (name + AppID): the owner picks from it, no executable paths needed."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Sort-Object Name | ConvertTo-Json -Compress"],
                             capture_output=True, timeout=30, creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL).stdout.decode("utf-8", "replace")
        rows = json.loads(out) if out.strip() else []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    rows = rows if isinstance(rows, list) else [rows]
    apps = [{"name": str(r.get("Name", ""))[:120], "app_id": str(r.get("AppID", ""))[:300]} for r in rows if isinstance(r, dict) and r.get("Name") and r.get("AppID")]
    return [a for a in apps if not re.search(r"uninstall|desinstalar|readme|\.url$|\.chm$|documentation", a["name"] + a["app_id"], re.IGNORECASE)]


def resolve_app(spoken: str, catalogue: list[dict[str, str]]) -> Optional[dict[str, Any]]:
    """The installed application a spoken name refers to, as an ``app`` step, or None."""
    wanted = _fold(spoken)
    for match, command, process, title in KNOWN_APPS:
        if match in wanted:
            return {"type": "app", "name": title, "command": command, "process": process, "window": title}
    hit = next((a for a in catalogue if _fold(a["name"]) == wanted), None) or next((a for a in catalogue if wanted and wanted in _fold(a["name"])), None)
    if hit:
        return {"type": "app", "name": hit["name"], "command": ["explorer.exe", "shell:AppsFolder\\" + hit["app_id"]], "process": "", "window": hit["name"]}
    return None


def default_sequence() -> dict[str, Any]:
    return {"version": VERSION, "enabled": True, "steps": [{"id": "greeting", "type": "greeting", "text": ""}]}


def validate(sequence: Any) -> dict[str, Any]:
    """A clean sequence, or ValueError with a sentence for the owner."""
    if not isinstance(sequence, dict) or not isinstance(sequence.get("steps"), list) or len(sequence["steps"]) > 24:
        raise ValueError("La secuencia no es válida o tiene demasiados pasos (máximo 24).")
    steps, ids = [], set()
    for index, step in enumerate(sequence["steps"]):
        if not isinstance(step, dict) or step.get("type") not in STEP_TYPES:
            raise ValueError(f"El paso {index + 1} es de un tipo que no conozco.")
        kind = step["type"]
        ident = re.sub(r"[^a-z0-9_]", "", str(step.get("id") or f"{kind}{index + 1}").lower())[:24] or f"s{index + 1}"
        if ident in ids:
            raise ValueError(f"Hay dos pasos con el mismo identificador ({ident}).")
        ids.add(ident)
        clean: dict[str, Any] = {"id": ident, "type": kind}
        if kind == "greeting":
            text = str(step.get("text", ""))[:300]
            if re.search(r"[{}]", text.replace("{greeting}", "").replace("{name}", "")):
                raise ValueError("El saludo solo admite las marcas {greeting} y {name}.")
            clean["text"] = text
        elif kind in ("music", "sound"):
            path = str(step.get("path", ""))
            if path and not (Path(path).is_file() and Path(path).suffix.lower() in _AUDIO):
                raise ValueError(f"No encuentro ese archivo de audio o su formato no es compatible: {path}")
            clean["path"] = path
            if kind == "music":
                volume = step.get("volume", 0.55)
                if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= 1:
                    raise ValueError("El volumen de la música debe estar entre 0 y 1.")
                clean["volume"] = float(volume)
                clean["keep_playing"] = bool(step.get("keep_playing", True))
        elif kind == "app":
            command = step.get("command")
            if not (isinstance(command, list) and command and all(isinstance(p, str) and len(p) < 400 for p in command) and len(command) <= 8):
                raise ValueError(f"El paso {index + 1} no indica qué aplicación abrir.")
            clean.update(name=str(step.get("name") or command[0])[:80], command=command, process=str(step.get("process", ""))[:80],
                         window=str(step.get("window") or step.get("name") or "")[:80])
        elif kind == "project":
            path = str(step.get("path", ""))
            if not Path(path).is_dir():
                raise ValueError(f"No encuentro la carpeta del proyecto: {path}")
            clean.update(path=path, name=Path(path).name)
        elif kind == "place":
            monitor = step.get("monitor")
            if isinstance(monitor, bool) or not isinstance(monitor, int) or not 1 <= monitor <= 8 or not str(step.get("window", "")).strip():
                raise ValueError(f"El paso {index + 1} necesita una ventana y un monitor entre 1 y 8.")
            clean.update(window=str(step["window"])[:80], monitor=monitor, maximize=bool(step.get("maximize", False)))
        elif kind in ("layout", "routine"):
            name = " ".join(str(step.get("name", "")).split())[:60]
            if not name:
                raise ValueError(f"El paso {index + 1} necesita un nombre.")
            clean["name"] = name
        elif kind == "interface":
            clean["mode"] = "command_center" if step.get("mode") != "overlay" else "overlay"
            if isinstance(step.get("monitor"), int) and 1 <= step["monitor"] <= 8:
                clean["monitor"] = step["monitor"]
        if kind in ("app", "project"):
            clean["required"] = bool(step.get("required", False))  # a required step that fails stops the ones after it
            clean["retries"] = min(max(int(step.get("retries", 0)), 0), 3)
        steps.append(clean)
    for step, raw in zip(steps, sequence["steps"]):
        after = [a for a in raw.get("after", []) if isinstance(a, str)] if isinstance(raw.get("after"), list) else []
        unknown = [a for a in after if a not in ids or a == step["id"]]
        if unknown:
            raise ValueError(f"El paso {step['id']} depende de un paso que no existe ({', '.join(unknown)}).")
        if after:
            step["after"] = after
    launchers = {s["id"] for s in steps if s["type"] in ("app", "project")}
    graph = {s["id"]: [a for a in s.get("after", []) if a in launchers] for s in steps if s["id"] in launchers}
    seen: set[str] = set()

    def visit(node: str, trail: tuple[str, ...]) -> None:
        if node in trail:
            raise ValueError("Las dependencias entre pasos forman un bucle.")
        if node not in seen:
            seen.add(node)
            for parent in graph[node]:
                visit(parent, trail + (node,))

    for node in graph:
        visit(node, ())
    return {"version": VERSION, "enabled": bool(sequence.get("enabled", True)), "steps": steps}


def compile_sequence(sequence: dict[str, Any]) -> dict[str, Any]:
    """The configuration patch (welcome + workspace) for a validated sequence."""
    if not sequence.get("enabled", True):
        return {"workspace": {"startup_profile": ""}}
    patch: dict[str, Any] = {}
    tasks = []
    for step in sequence["steps"]:
        kind = step["type"]
        if kind == "greeting" and step.get("text"):
            patch.setdefault("welcome", {})["welcome"] = step["text"]
        elif kind == "music" and step.get("path"):
            patch.setdefault("welcome", {}).update(music_path=step["path"], music_volume=step["volume"],
                                                   after_welcome="restore" if step.get("keep_playing", True) else "fade")
        elif kind == "sound" and step.get("path"):
            patch.setdefault("welcome", {})["activation_sound"] = step["path"]
        elif kind in ("app", "project"):
            command = step["command"] if kind == "app" else ["code", step["path"]]
            detect = {"process": step["process"]} if step.get("process") else {"window_title": step.get("window") or step["name"]}
            tasks.append({"name": step["id"], "command": command, "detect": detect, "timeout_seconds": 60, "retries": step.get("retries", 0),
                          "required": step.get("required", False), **({"depends_on": [a for a in step.get("after", [])]} if step.get("after") else {})})
    launchers = {t["name"] for t in tasks}
    for task in tasks:
        if "depends_on" in task:
            task["depends_on"] = [d for d in task["depends_on"] if d in launchers] or None
            if task["depends_on"] is None:
                del task["depends_on"]
    if tasks:
        patch["workspace"] = {"startup_profile": PROFILE, "profiles": {PROFILE: {"description": "Secuencia de arranque elegida por el propietario", "tasks": tasks}}}
    else:
        patch["workspace"] = {"startup_profile": ""}
    return patch


def automation_steps(sequence: dict[str, Any]) -> list[dict[str, Any]]:
    """Gateway tool calls that run right after activation (placement, layouts, routines, status)."""
    calls = []
    for step in sequence["steps"] if sequence.get("enabled", True) else []:
        if step["type"] == "place":
            calls.append({"tool": "window_move", "arguments": {"target": step["window"], "monitor": step["monitor"], "maximize": step["maximize"]}})
        elif step["type"] == "layout":
            calls.append({"tool": "window_layout", "arguments": {"action": "restore", "name": step["name"]}})
        elif step["type"] == "routine":
            calls.append({"tool": "automation_control", "arguments": {"action": "run", "name": step["name"]}})
        elif step["type"] == "status":
            calls.append({"tool": "system_stats", "arguments": {}})
    return calls


def sync_automation(sequence: dict[str, Any], db: Optional[Path] = None) -> dict[str, Any]:
    """Create, replace or remove the activation automation in the runtime's own store. Takes effect at the next daemon start."""
    from jarvis.application.automations import AutomationEngine, AutomationStore  # noqa: PLC0415 (stdlib only)

    store = AutomationStore(db or data_dir() / "automations.db")
    try:
        engine = AutomationEngine(store, execute=None)  # type: ignore[arg-type]
        existing = next((a for a in engine.list() if a.name == AUTOMATION_NAME), None)
        steps = automation_steps(sequence)
        if existing is not None:
            engine.delete(existing.automation_id)
        if steps:
            engine.create(AUTOMATION_NAME, {"type": "event", "event": "activation"}, steps, notify="on_failure",
                          description="Generada por el estudio de secuencias de arranque; edítela allí.")
        return {"steps": len(steps), "replaced": existing is not None}
    finally:
        store.close()


_MONITOR = {"principal": 1, "primario": 1, "primer": 1, "uno": 1, "1": 1, "secundario": 2, "segundo": 2, "dos": 2, "2": 2, "tercer": 3, "tercero": 3, "tres": 3, "3": 3}
_SPLIT = re.compile(r"\s*(?:,|;|\by\b(?=\s+(?:me\s+|que\s+)?(?:abr|pon|salud|muestr|ensen|restaur|ejecut|lanz|dime|coloc|reproduc)))\s*")


def parse(text: str, catalogue: Optional[list[dict[str, str]]] = None) -> dict[str, Any]:
    """A sequence from a description in Spanish, plus what could not be understood. Always shown before it is enabled."""
    catalogue = installed_apps() if catalogue is None else catalogue
    folded = _fold(text)
    folded = re.sub(r"^.*?\b(?:quiero que|que)\b\s*", "", folded, count=1) if re.search(r"\b(cuando|al)\b.*\b(?:quiero que|que)\b", folded) else folded
    steps: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for clause in filter(None, (c.strip(" .") for c in _SPLIT.split(folded))):
        monitor = next((_MONITOR[word] for word in re.findall(r"(?:monitor|pantalla)\s+(\w+)|\b(principal|secundario|secundaria)\b", clause) for word in word if word in _MONITOR), None) \
            or next((n for w, n in (("secundari", 2), ("principal", 1)) if w in clause), None)
        if re.search(r"\bsalud", clause):
            steps.append({"type": "greeting", "text": ""})
        elif re.search(r"\b(?:pon|pongas|reproduc\w*)\b.*\bmusica\b|\bmusica\b", clause):
            steps.append({"type": "music", "path": "", "volume": 0.55})
            unresolved.append("Dígame qué archivo de música quiere que suene: no descargo música.")
        elif re.search(r"\b(?:muestr\w*|ensen\w*|abr\w*)\b.*\binterfaz\b", clause):
            steps.append({"type": "interface", "mode": "command_center", **({"monitor": monitor} if monitor else {})})
        elif re.search(r"\brestaur\w*\b.*\b(?:disposicion|distribucion)\b", clause):
            name = re.sub(r".*\b(?:disposicion|distribucion)\b(?:\s+(?:llamada|de))?\s*", "", clause).strip() or "predeterminada"
            steps.append({"type": "layout", "name": name})
        elif re.search(r"\b(?:ejecut\w*|lanz\w*)\b.*\b(?:rutina|automatizacion)\b", clause):
            steps.append({"type": "routine", "name": re.sub(r".*\b(?:rutina|automatizacion)\b(?:\s+(?:llamada|de))?\s*", "", clause).strip()})
        elif re.search(r"\bestado del sistema\b", clause):
            steps.append({"type": "status"})
        elif re.search(r"\b(?:abr\w*|lanz\w*|inici\w*)\b", clause):
            spoken = re.sub(r"^.*?\b(?:abr\w*|lanz\w*|inici\w*)\b\s*", "", clause)
            spoken = re.sub(r"\s+en\s+(?:mi\s+|el\s+|la\s+)?(?:monitor|pantalla)?\s*(?:principal|secundari[oa]|primari[oa]|\w+)?$", "", spoken).strip()
            app = resolve_app(spoken, catalogue)
            if app is None:
                unresolved.append(f"No encuentro instalada ninguna aplicación llamada «{spoken}».")
                continue
            steps.append(app)
            if monitor:
                steps.append({"type": "place", "window": app["window"], "monitor": monitor, "maximize": True})
        else:
            unresolved.append(f"No he entendido «{clause}».")
    for index, step in enumerate(steps):
        step["id"] = f"{step['type']}{index + 1}"
    return {"sequence": {"version": VERSION, "enabled": True, "steps": steps}, "unresolved": unresolved, "summary": describe({"steps": steps})}


def describe(sequence: dict[str, Any]) -> str:
    """The sequence in a sentence per step, for Jarvis to read back before enabling it."""
    lines = []
    for step in sequence.get("steps", []):
        kind = step["type"]
        lines.append({
            "greeting": "Le saludo" + (f" diciendo «{step['text']}»" if step.get("text") else ""),
            "music": "Pongo su música" + (f" ({Path(step['path']).name})" if step.get("path") else " (falta elegir el archivo)"),
            "sound": "Reproduzco su sonido de activación",
            "app": f"Abro {step.get('name', '')}",
            "project": f"Abro el proyecto {step.get('name', '')} en VS Code",
            "place": f"Coloco {step.get('window', '')} en el monitor {step.get('monitor', '')}",
            "layout": f"Restauro la disposición de ventanas «{step.get('name', '')}»",
            "routine": f"Ejecuto la rutina «{step.get('name', '')}»",
            "status": "Le muestro el estado del sistema",
            "interface": "Muestro mi interfaz" + (f" en el monitor {step['monitor']}" if step.get("monitor") else ""),
        }[kind])
    return ("Cuando me active: " + "; ".join(lines).lower() + ".") if lines else "Cuando me active no haré nada más que quedar a la escucha."
