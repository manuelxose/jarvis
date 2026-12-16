"""The setup service: one process the desktop shell talks to over stdin/stdout, one JSON object per line.

Request  ``{"id": 7, "op": "stage.answer", "args": {...}}``
Reply    ``{"id": 7, "ok": true, "result": ...}`` or ``{"id": 7, "ok": false, "error": "...", "errors": {...}}``
Event    ``{"event": "install.step", ...}`` (progress of long operations; no id)

The interface (buttons or voice) can only name an operation from ``OPS``. Every argument is
validated here or by the engine; nothing received is ever placed on a command line except through
the fixed argument lists below. Long operations run on a worker thread and report through events.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Optional

from . import capabilities, hardware, models, plan, startup_seq, store
from .onboarding import Invalid, Onboarding, apply, portable, restore_profile
from .stages import BY_ID

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_PROFILE = re.compile(r"^[a-z0-9_-]{1,32}$")
_LISTEN = (
    "param($file, $culture, $seconds) Add-Type -AssemblyName System.Speech; [Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "$c = New-Object Globalization.CultureInfo($culture); $r = New-Object System.Speech.Recognition.SpeechRecognitionEngine($c); "
    "$choices = New-Object System.Speech.Recognition.Choices; "
    "foreach ($p in (Get-Content -Raw -Encoding UTF8 $file | ConvertFrom-Json)) { $choices.Add([string]$p) }; "
    "$b = New-Object System.Speech.Recognition.GrammarBuilder; $b.Culture = $c; $b.Append($choices); "
    "$r.LoadGrammar((New-Object System.Speech.Recognition.Grammar($b))); $r.SetInputToDefaultAudioDevice(); "
    "$res = $r.Recognize([TimeSpan]::FromSeconds([int]$seconds)); "
    "if ($res) { @{text=$res.Text; confidence=[double]$res.Confidence} | ConvertTo-Json -Compress } else { '{}' }"
)
# What can always be said, on any stage, besides the labels on screen.
PHRASES = ("siguiente", "continuar", "adelante", "de acuerdo", "vale", "acepto", "sí", "no", "atrás", "volver", "paso anterior", "omitir", "saltar", "ahora no",
           "más tarde", "repite", "otra vez", "qué significa eso", "para qué sirve", "por qué lo recomiendas", "muéstrame un ejemplo", "cuánto cuesta",
           "necesita internet", "a qué datos accedes", "puedo cambiarlo después", "qué pasa si digo que no", "cuál es la diferencia", "esto hará mi ordenador más lento",
           "usa tu recomendación", "modo manual", "prefiero escribir", "modo de voz")


class Service:
    def __init__(self, emit: Callable[[dict[str, Any]], None], root: Optional[Path] = None) -> None:
        self.emit_raw = emit
        self.store = store.Store(root)
        self.catalog = models.load_catalog()
        self.engine = Onboarding(self.store, hw=self._scan, catalog=self.catalog)
        self.updates = models.Updates(self.store, self.catalog)
        self._hw: Optional[dict[str, Any]] = None
        self._jobs: dict[str, threading.Thread] = {}
        self._runner: Optional[plan.Runner] = None
        self._children: dict[str, subprocess.Popen[bytes]] = {}
        self._say_lock = threading.Lock()
        self._say_latest: Any = None
        self._say_idle: Optional[threading.Timer] = None
        self._say_profile = ""

    # ---- plumbing ---------------------------------------------------------------------------------

    def emit(self, event: str, **data: Any) -> None:
        self.emit_raw({"event": event, **data})

    def _scan(self, refresh: bool = False) -> dict[str, Any]:
        if self._hw is None or refresh:
            self._hw = hardware.cached(refresh=refresh)
        return self._hw

    def _job(self, name: str, work: Callable[[], Any]) -> dict[str, Any]:
        """Run *work* in the background; its result arrives as the event ``<name>.done``."""
        if name in self._jobs and self._jobs[name].is_alive():
            return {"started": False, "running": True}

        def body() -> None:
            try:
                self.emit(name + ".done", ok=True, result=work())
            except Exception as error:  # noqa: BLE001 - the failure is the job's result, in the owner's words where known
                self.emit(name + ".done", ok=False, error=str(error)[-400:], explain=plan.explain(str(error)))

        self._jobs[name] = threading.Thread(target=body, name=name, daemon=True)
        self._jobs[name].start()
        return {"started": True}

    def _config(self) -> Path:
        target = store.data_dir() / "config" / "config.json"
        if not target.is_file():
            apply(self.store.load(), self.engine)
        return target

    def _python(self) -> str:
        python = hardware.runtime_python()
        if python is None:
            raise RuntimeError("El motor de Jarvis aún no está instalado. Complete la instalación primero.")
        return str(python)

    def _runtime(self, key: str, argv: list[str], *, timeout: float = 600, on_line: Optional[Callable[[dict[str, Any]], None]] = None) -> list[dict[str, Any]]:
        """Run a fixed runtime command that prints JSON lines; returns them."""
        self._hush()  # a benchmark, an audition or a check must not share the GPU with the narrator
        env = {**os.environ, "PYTHONPATH": str(plan.home() / "src"), "PYTHONIOENCODING": "utf-8"}
        child = self._children[key] = subprocess.Popen([self._python(), *argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                                       creationflags=_NO_WINDOW, env=env)
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        rows, text = [], []
        try:
            assert child.stdout is not None
            for raw in child.stdout:
                text.append(raw.decode("utf-8", "replace"))
                try:
                    row = json.loads(text[-1])
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                rows.append(row)
                if on_line:
                    on_line(row)
            child.wait()
        finally:
            timer.cancel()
            self._children.pop(key, None)
        if not rows:  # some runtime commands print one indented JSON document instead of JSON lines
            whole = "".join(text)
            try:
                rows = [json.loads(whole[whole.index("{"):])]
            except ValueError:
                pass
        if not rows:
            assert child.stderr is not None
            raise RuntimeError(child.stderr.read().decode("utf-8", "replace")[-300:] or "sin respuesta del motor")
        return rows

    # ---- operations -------------------------------------------------------------------------------

    def op_state(self) -> dict[str, Any]:
        state = self.engine.state()
        state["runtime_installed"] = hardware.runtime_python() is not None
        state["first_run"] = not state["finished"] if "finished" in state else not self.store.load()["onboarding"]["finished"]
        state["install_checkpoint"] = self.store.load()["install"].get("checkpoint")
        return state

    def op_stage_get(self, stage: str) -> dict[str, Any]:
        return self.engine.view(_stage(stage))

    def op_stage_answer(self, stage: str, values: Optional[dict[str, Any]] = None, advance: bool = True) -> dict[str, Any]:
        state = self.engine.answer(_stage(stage), values, advance=bool(advance))
        if self.store.load()["onboarding"]["finished"]:  # a change made from the Configuration Center takes effect at once
            state["applied"] = apply(self.store.load(), self.engine)
            if stage == "startup":
                state["automation"] = startup_seq.sync_automation(self.store.load()["startup"])
        return state

    def op_stage_skip(self, stage: str) -> dict[str, Any]:
        return self.engine.skip(_stage(stage))

    def op_stage_forget(self, stage: str) -> dict[str, Any]:
        return self.engine.forget(_stage(stage))

    def op_nav_back(self) -> dict[str, Any]:
        return self.engine.back()

    def op_nav_goto(self, stage: str) -> dict[str, Any]:
        return self.engine.goto(_stage(stage))

    def op_mode_set(self, mode: str) -> dict[str, Any]:
        return self.engine.set_mode(mode)

    def op_finish(self) -> dict[str, Any]:
        state = self.engine.finish()
        state["applied"] = apply(self.store.load(), self.engine)
        return state

    def op_ask(self, stage: str, text: str) -> dict[str, Any]:
        return self.engine.ask(_stage(stage), str(text)[:300])

    def op_voice(self, stage: str, text: str) -> dict[str, Any]:
        return self.engine.voice(_stage(stage), str(text)[:300])

    def op_speech_listen(self, stage: str, seconds: int = 6) -> dict[str, Any]:
        """One utterance from the default microphone, recognized on this computer by Windows against the stage's own vocabulary."""
        view = self.engine.view(_stage(stage))
        labels = [o["label"] for f in view["fields"] if f["visible"] for o in (f.get("options") or []) if o.get("label")]
        culture = self.store.load()["decisions"].get("language", {}).get("region", "es-ES")
        available = [r.get("culture") for r in self._scan()["facts"].get("sapi_recognizers", [])]
        if available and culture not in available:
            culture = available[0]
        with tempfile.TemporaryDirectory() as tmp:
            phrases = Path(tmp) / "phrases.json"
            phrases.write_text(json.dumps(sorted(set(PHRASES) | set(labels)), ensure_ascii=False), encoding="utf-8")
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"& {{ {_LISTEN} }} '{phrases}' '{culture}' {max(2, min(int(seconds), 15))}"],
                                  capture_output=True, timeout=40, creationflags=_NO_WINDOW)
        try:
            heard = json.loads(done.stdout.decode("utf-8", "replace").strip() or "{}")
        except ValueError:
            heard = {}
        if done.returncode != 0:
            return {"heard": "", "error": "No he podido usar el micrófono. Puede continuar con teclado y ratón."}
        if not heard.get("text") or heard.get("confidence", 0) < 0.55:
            return {"heard": "", "say": "No le he entendido. Puede repetirlo o usar el teclado."}
        return {"confidence": round(heard["confidence"], 2), **self.engine.voice(stage, heard["text"])}

    def op_hardware_get(self, refresh: bool = False, cameras: bool = False) -> dict[str, Any]:
        if refresh:
            return self._job("hardware", lambda: self._summarize(hardware.cached(refresh=True, cameras=bool(cameras))))
        return self._summarize(self._scan())

    def _summarize(self, scan: dict[str, Any]) -> dict[str, Any]:
        self._hw = scan
        return {**scan, "summary": hardware.summary(scan["profile"])}

    def op_models_catalog(self, kind: str = "") -> dict[str, Any]:
        entries = [e for e in self.catalog["entries"] if not kind or e["kind"] == kind]
        prof = self._scan()["profile"]
        for entry in entries:
            entry["fit"] = models.fits(entry, prof) if entry["kind"] == "llm" else None
        document = self.store.load()["models"]
        return {"version": self.catalog.get("version"), "entries": entries, "measured": document["measured"], "pins": document["pins"],
                "active": document["active"], "policy": document["policy"], "candidates": document["candidates"]}

    def op_models_recommend(self) -> dict[str, Any]:
        rec = self.engine.ctx()["rec"]
        return {"workloads": rec, "explain": {w: models.explain(rec, w) for w in models.WORKLOADS}}

    def op_models_benchmark(self, id: str) -> dict[str, Any]:  # noqa: A002 - the wire name
        entry = self._entry(id)
        if entry["provider"] != "ollama":
            raise ValueError("Solo puedo medir aquí los modelos locales. Medir un servicio externo cuesta dinero y necesita su aprobación expresa.")

        def work() -> dict[str, Any]:
            result = models.benchmark_ollama(entry["pull"], progress=lambda stage, fraction: self.emit("models.benchmark.progress", id=id, stage=stage, fraction=fraction))
            if result.get("complete"):
                self.store.update(lambda d: d["models"]["measured"].update({id: result}))
            return {"id": id, **result}

        return self._job("models.benchmark", work)

    def op_models_discover(self) -> dict[str, Any]:
        return self._job("models.discover", self.updates.discover)

    def op_models_evaluate(self, id: str) -> dict[str, Any]:  # noqa: A002
        scan = self._scan()
        installed = tuple(m["name"] for m in (scan["facts"].get("ollama") or {}).get("models", []))
        return self._job("models.evaluate", lambda: self.updates.evaluate(str(id), scan["profile"], installed=installed))

    def op_models_approve(self, id: str, workload: str) -> dict[str, Any]:  # noqa: A002
        result = self.updates.activate(str(id), str(workload), approved_by_owner=True)
        return {**result, "applied": apply(self.store.load(), self.engine)}

    def op_models_rollback(self, workload: str) -> dict[str, Any]:
        result = self.updates.rollback(str(workload))
        return {**result, "applied": apply(self.store.load(), self.engine)}

    def op_models_pin(self, workload: str, id: Optional[str] = None) -> dict[str, Any]:  # noqa: A002
        if id is not None:
            self._entry(id)
        return self.updates.pin(str(workload), id)

    def op_models_policy(self, policy: str) -> dict[str, Any]:
        if policy not in ("notify", "manual", "auto_low_risk", "experimental"):
            raise ValueError("política desconocida")
        return self.store.update(lambda d: d["models"].update(policy=policy))["models"]

    def _entry(self, entry_id: str) -> dict[str, Any]:
        entry = next((e for e in self.catalog["entries"] if e["id"] == entry_id), None)
        if entry is None:
            raise ValueError("Ese modelo no está en el catálogo.")
        return entry

    def op_voice_profiles(self) -> dict[str, Any]:
        root = store.data_dir() / "voice"
        rows = [{"name": p.name, "ready": (p / "preview.wav").is_file() or any(p.glob("*.pt")), "files": sorted(f.name for f in p.iterdir())[:8]}
                for p in sorted(root.iterdir()) if p.is_dir()] if root.is_dir() else []
        return {"profiles": rows, "worker": (store.data_dir() / "venv-tts" / "Scripts" / "python.exe").is_file()}

    def op_voice_preview(self, engine: str, text: str = "", voice: str = "") -> dict[str, Any]:
        from .demo import ENGINES  # noqa: PLC0415

        if engine not in ENGINES:
            raise ValueError("motor de voz desconocido")
        argv = ["-m", "jarvis.setup.demo", "tts", "--engine", engine, "--config", str(self._config())]
        if text:
            argv += ["--text", str(text)[:300]]
        if voice and _PROFILE.match(voice):
            argv += ["--voice", voice]
        return self._job("voice.preview", lambda: self._runtime("voice.preview", argv, timeout=240)[-1])

    # ---- the guide speaks with Jarvis's own voice when that is the voice in use -----------------------

    def _clone_profile(self) -> Optional[Path]:
        """Folder of the cloned voice Jarvis speaks with (the owner's choice here, else the configuration in use), if usable now."""
        chosen = self.store.load()["decisions"].get("voice")
        if chosen:
            engine, folder = chosen.get("tts_engine"), store.data_dir() / "voice" / str(chosen.get("voice_profile") or "default")
        else:
            try:
                tts = json.loads((store.data_dir() / "config" / "config.json").read_text(encoding="utf-8")).get("tts") or {}
            except (OSError, ValueError):
                return None
            engine, folder = tts.get("provider"), Path(tts.get("profile_dir") or store.data_dir() / "voice" / "default")
        usable = engine == "qwen_clone" and (folder / "reference.wav").is_file() and (store.data_dir() / "venv-tts" / "Scripts" / "python.exe").is_file()
        return folder if usable and hardware.runtime_python() is not None else None

    def _hush(self) -> None:
        """Stop the narrator and free the GPU. Closing its input lets it stop its own voice worker."""
        if self._say_idle is not None:
            self._say_idle.cancel()
        child = self._children.pop("voice.say", None)
        if child is not None and child.poll() is None:
            assert child.stdin is not None
            with suppress(OSError):
                child.stdin.close()
            late = threading.Timer(15, child.kill)  # only if it did not leave by itself
            late.daemon = True
            late.start()

    def _line(self, child: "subprocess.Popen[bytes]", timeout: float) -> dict[str, Any]:
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            assert child.stdout is not None
            while raw := child.stdout.readline():
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue  # a library's own print
                if isinstance(row, dict):
                    return row
            raise RuntimeError("la voz clonada no ha respondido")
        finally:
            timer.cancel()

    def _say(self, text: str, ident: Any, profile: Path) -> None:
        try:
            with self._say_lock:
                if ident != self._say_latest:
                    return  # the owner already moved on: nothing to say
                child = self._children.get("voice.say")
                if child is None or child.poll() is not None or self._say_profile != str(profile):
                    self._hush()
                    self.emit("voice.say.loading", id=ident)  # loading the model takes from seconds to two minutes: the screen says so
                    child = self._children["voice.say"] = subprocess.Popen(
                        [self._python(), "-m", "jarvis.setup.demo", "narrate", "--config", str(self._config()), "--profile-dir", str(profile)],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW, cwd=str(store.data_dir()),
                        env={**os.environ, "PYTHONPATH": str(plan.home() / "src"), "PYTHONIOENCODING": "utf-8"})
                    self._say_profile = str(profile)
                    self._line(child, 180)  # {"ready": true} once the model is loaded
                assert child.stdin is not None
                child.stdin.write((json.dumps({"text": text}) + "\n").encode("utf-8"))
                child.stdin.flush()
                chunks = self._line(child, 120)["chunks"]
                if self._say_idle is not None:
                    self._say_idle.cancel()
                # shortcut: the narrator holds the voice model in VRAM (~4.7 GB for the 1.7B) while it is loaded, so it leaves after 3 idle minutes; upgrade if it ever shares a small GPU with a busy daemon.
                self._say_idle = threading.Timer(180, self._hush)
                self._say_idle.daemon = True
                self._say_idle.start()
            self.emit("voice.say.done", ok=True, id=ident, chunks=chunks)
        except Exception as error:  # noqa: BLE001 - the screen falls back to the Windows voice and says why
            self._hush()
            self.emit("voice.say.done", ok=False, id=ident, error=str(error)[-200:] or type(error).__name__)

    def op_voice_say(self, text: str, id: Any = None) -> dict[str, Any]:  # noqa: A002 - the request's own field name
        """Speak *text* with the cloned voice in use. ``started: false`` means there is none: the caller uses the Windows voice."""
        profile = self._clone_profile()
        if profile is None or not str(text).strip():
            return {"started": False}
        self._say_latest = id
        threading.Thread(target=self._say, args=(str(text)[:600], id, profile), name="voice.say", daemon=True).start()
        return {"started": True}

    def op_voice_hush(self) -> dict[str, Any]:
        self._say_latest = None
        return {"ok": True}

    def op_voice_enroll(self, profile: str, consent: bool = False, seconds: float = 12.0) -> dict[str, Any]:
        if consent is not True:
            raise ValueError("Para clonar una voz necesito que confirme que es la suya o que tiene permiso de su dueño.")
        if not _PROFILE.match(str(profile)):
            raise ValueError("El nombre del perfil solo admite letras minúsculas, números y guiones.")
        argv = ["-m", "jarvis.setup.demo", "enroll", "--consent", "--profile-dir", str(store.data_dir() / "voice" / profile), "--seconds", str(float(seconds))]
        return self._job("voice.enroll", lambda: self._runtime("voice.enroll", argv, timeout=600)[-1])

    def op_voice_delete(self, profile: str, confirm: str = "") -> dict[str, Any]:
        if not _PROFILE.match(str(profile)) or confirm != "BORRAR":
            raise ValueError("Para borrar un perfil de voz escriba BORRAR.")
        import shutil  # noqa: PLC0415

        target = store.data_dir() / "voice" / profile
        existed = target.is_dir()
        shutil.rmtree(target, ignore_errors=True)
        return {"deleted": existed}

    def op_capabilities_list(self) -> dict[str, Any]:
        decisions = self.store.load()["decisions"]
        enabled = {c: decisions.get(f"cap_{capabilities.REGISTRY[c]['group']}", {}).get(c, capabilities.REGISTRY[c]["default"]) for c in capabilities.REGISTRY}
        return {"capabilities": capabilities.describe(self._scan()["facts"], enabled), "disabled_tools": capabilities.disabled_tools(enabled)}

    def op_capabilities_tools(self) -> dict[str, Any]:
        """The runtime's real tool registry (what exists and what is available right now)."""
        return self._job("capabilities.tools", lambda: self._runtime("tools", ["-m", "jarvis", "tools", "--json", "--config", str(self._config())], timeout=120)[-1])

    def op_demo_run(self) -> dict[str, Any]:
        """The real headless pipeline: a spoken order, routed, executed by a real file tool, answered."""
        return self._job("demo", lambda: self._runtime("demo", ["-m", "jarvis", "demo", "--json", "--config", str(self._config())], timeout=180)[-1])

    def op_agents_probe(self) -> dict[str, Any]:
        return {"agents": capabilities.probe_agents()}

    def op_apps_installed(self) -> dict[str, Any]:
        return {"apps": startup_seq.installed_apps()}

    def op_startup_get(self) -> dict[str, Any]:
        sequence = self.store.load().get("startup") or startup_seq.default_sequence()
        return {"sequence": sequence, "description": startup_seq.describe(sequence), "step_types": startup_seq.STEP_TYPES}

    def op_startup_parse(self, text: str) -> dict[str, Any]:
        parsed = startup_seq.parse(str(text)[:600], startup_seq.installed_apps())
        return {**parsed, "description": startup_seq.describe(parsed["sequence"]) if parsed.get("sequence") else ""}

    def op_startup_set(self, sequence: dict[str, Any]) -> dict[str, Any]:
        clean = startup_seq.validate(sequence)
        self.store.update(lambda d: d.update(startup=clean))
        result: dict[str, Any] = {"sequence": clean, "description": startup_seq.describe(clean)}
        if self.store.load()["onboarding"]["finished"]:
            result["applied"] = apply(self.store.load(), self.engine)
            result["automation"] = startup_seq.sync_automation(clean)
        return result

    def op_startup_test(self) -> dict[str, Any]:
        """Run the saved sequence once, for real, through the runtime's own startup command."""
        return self._job("startup.test", lambda: self._runtime("startup", ["-m", "jarvis", "startup", "--json", "--config", str(self._config())], timeout=300)[-1])

    def op_secret_set(self, name: str, value: str) -> dict[str, Any]:
        self._secret_name(name)
        if not isinstance(value, str) or not 8 <= len(value) <= 400 or any(ch.isspace() for ch in value):
            raise ValueError("Esa clave no tiene un formato válido.")
        store.set_secret(name, value)
        return {"stored": True, "where": "Administrador de credenciales de Windows"}

    def op_secret_has(self, name: str) -> dict[str, Any]:
        return {"present": bool(os.environ.get(self._secret_name(name)) or store.get_secret(name))}

    def op_secret_delete(self, name: str) -> dict[str, Any]:
        return {"deleted": store.delete_secret(self._secret_name(name))}

    def _secret_name(self, name: str) -> str:
        known = {e["api_key_env"] for e in self.catalog["entries"] if e.get("api_key_env")} | {"DASHSCOPE_API_KEY"}
        if name not in known:
            raise ValueError("No conozco ese servicio.")
        return name

    def op_plan_preview(self) -> dict[str, Any]:
        document = self.store.load()
        preview = plan.build_plan(document, self._scan()["facts"], self.catalog)
        order = self.engine.order(self.engine.ctx(document))
        preview["summary"]["undecided"] = [BY_ID[s]["title"] for s in order if s not in document["onboarding"]["done"] and s not in document["onboarding"]["skipped"] and s != "install"]
        return preview

    def op_plan_run(self) -> dict[str, Any]:
        def work() -> dict[str, Any]:
            self._runner = plan.Runner(self.store, self._scan()["facts"], self.catalog, self.emit)
            try:
                result = self._runner.run()
            finally:
                self._runner = None
            self._hw = hardware.cached(refresh=True)  # what is installed has changed
            return result

        return self._job("install", work)

    def op_plan_cancel(self) -> dict[str, Any]:
        runner = self._runner
        if runner is not None:
            runner.cancel()
        return {"cancelling": runner is not None}

    def op_health_run(self, quick: bool = False) -> dict[str, Any]:
        argv = ["-m", "jarvis.setup.health", "--config", str(self._config())] + (["--quick"] if quick else [])

        def work() -> dict[str, Any]:
            rows = self._runtime("health", argv, timeout=900, on_line=lambda row: self.emit("health.check", **row["check"]) if "check" in row else None)
            report = {"checks": [r["check"] for r in rows if "check" in r], **next((r["summary"] for r in rows if "summary" in r), {"ok": False, "verdict": "La comprobación no terminó."})}
            self.store.update(lambda d: d["install"].update(last_health={"at": store.now(), **{k: v for k, v in report.items() if k != "checks"}}))
            return report

        return self._job("health", work)

    def op_repair(self, action: str) -> dict[str, Any]:
        if action == "config":
            return apply(self.store.load(), self.engine)
        if action == "ollama":
            import shutil  # noqa: PLC0415

            exe = shutil.which("ollama")
            if exe is None:
                raise RuntimeError("Ollama no está instalado. Puedo instalarlo desde Instalación.")
            subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
            return {"started": True}
        if action == "reinstall":
            return self.op_plan_run()
        raise ValueError("reparación desconocida")

    def op_storage_list(self) -> dict[str, Any]:
        return {"components": plan.installed_components(), "data_dir": str(store.data_dir())}

    def op_profile_export(self) -> dict[str, Any]:
        return {"profile": self.store.export_profile(portable), "note": "No incluye claves de acceso ni grabaciones de voz."}

    def op_profile_import(self, profile: dict[str, Any]) -> dict[str, Any]:
        result = restore_profile(profile, self.engine)
        return {**result, "applied": apply(self.store.load(), self.engine)}

    def op_data_report(self) -> dict[str, Any]:
        return {"data": store.personal_data_report()}

    def op_data_delete(self, kinds: list[str], confirm: str = "") -> dict[str, Any]:
        return {"deleted": store.delete_personal_data([str(k) for k in kinds], str(confirm))}

    def op_reset_settings(self, confirm: str = "") -> dict[str, Any]:
        if confirm != "RESTABLECER":
            raise ValueError("Para restablecer la configuración escriba RESTABLECER. Sus datos personales no se borran.")
        return {"backup": str(self.store.reset_settings())}

    def op_core_status(self) -> dict[str, Any]:
        import socket  # noqa: PLC0415

        with socket.socket() as probe:
            probe.settimeout(0.5)
            running = probe.connect_ex(("127.0.0.1", 47811)) == 0
        return {"running": running, "config": str(store.data_dir() / "config" / "config.json")}

    def op_core_start(self) -> dict[str, Any]:
        if self.op_core_status()["running"]:
            return {"started": False, "running": True}
        python = Path(self._python())
        pythonw = python.with_name("pythonw.exe")
        subprocess.Popen([str(pythonw if pythonw.is_file() else python), "-m", "jarvis", "daemon", "--config", str(self._config())], cwd=str(plan.home()),
                         env={**os.environ, "PYTHONPATH": str(plan.home() / "src")}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=_NO_WINDOW)
        return {"started": True}

    def shutdown(self) -> None:
        if self._runner is not None:
            self._runner.cancel()
        self._hush()
        for child in list(self._children.values()):
            child.kill()


def _stage(stage: str) -> str:
    if stage not in BY_ID:
        raise ValueError("paso desconocido")
    return stage


OPS = {name[3:].replace("_", ".", 1): name for name in dir(Service) if name.startswith("op_")}


def handle(service: Service, request: Any) -> dict[str, Any]:
    """One request -> one reply. Unknown operations and unknown arguments are refused, never guessed."""
    ident = request.get("id") if isinstance(request, dict) else None
    try:
        if not isinstance(request, dict) or request.get("op") not in OPS:
            raise ValueError("operación no permitida")
        args = request.get("args") or {}
        if not isinstance(args, dict):
            raise ValueError("argumentos no válidos")
        return {"id": ident, "ok": True, "result": getattr(service, OPS[request["op"]])(**args)}
    except Invalid as error:
        return {"id": ident, "ok": False, "error": str(error), "errors": error.errors}
    except TypeError as error:
        return {"id": ident, "ok": False, "error": f"argumentos no válidos: {error}"[:200]}
    except (ValueError, RuntimeError, OSError, KeyError, AssertionError) as error:
        return {"id": ident, "ok": False, "error": str(error)[:400] or type(error).__name__}


def main() -> int:
    lock = threading.Lock()
    out = sys.stdout
    out.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

    def emit(message: dict[str, Any]) -> None:
        with lock:
            out.write(json.dumps(message, ensure_ascii=False, default=str) + "\n")
            out.flush()

    service = Service(emit)
    emit({"event": "ready", "ops": sorted(OPS), "data_dir": str(store.data_dir())})
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                request = json.loads(line)
            except ValueError:
                emit({"id": None, "ok": False, "error": "mensaje ilegible"})
                continue
            emit(handle(service, request))
    finally:
        service.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
