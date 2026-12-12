"""Specialist agents the task scheduler can delegate to, through their official CLIs only.

- Codex: ``codex exec --json`` with the operator's own ChatGPT sign-in, sandboxed (read-only or
  workspace-write inside the task's worktree).
- Claude Code: ``claude -p --output-format stream-json`` with the operator's own sign-in (plan mode
  for reading, acceptEdits for writing; shell commands stay denied). No tokens are read or reused.
- Hermes: Jarvis's local agent child (Ollama). Not the Nous Research Hermes Agent, which is not installed.
- OpenClaw: one turn through the operator's local OpenClaw Gateway, never delivered to a channel.

The request text always reaches the agent on stdin or as one argv item of a non-shell process: npm
shims are resolved to ``node <script>`` so no prompt is ever parsed by cmd.exe.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from jarvis.application.tasks import WORKSPACE_WRITE, Capability, Outcome, Task

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_LINE = 1 << 20


def _npm_script(command: str, relative: str) -> Optional[list[str]]:
    """``[node, <package script>]`` for an npm-installed CLI, or None when it is not installed."""
    shim, node = shutil.which(command), shutil.which("node")
    if not shim or not node:
        return None
    script = Path(shim).parent / "node_modules" / relative
    return [node, str(script)] if script.is_file() else None


def _status(argv: list[str], timeout: float = 20.0) -> tuple[int, str]:
    """Exit code and stdout of a status command; the output is parsed here and never logged."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                              encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return done.returncode, done.stdout


async def run_jsonl(argv: list[str], cwd: Path, stdin: str, on_line: Callable[[str], None], *,
                    env: Optional[dict[str, str]] = None, timeout: float = 1800.0) -> tuple[int, str]:
    """Run one agent process, feed *stdin*, hand every stdout line to *on_line*.

    Cancellation kills the whole process tree (the npm CLIs start native children). Returns the exit
    code and the tail of stderr for the error report.
    """
    process = await asyncio.create_subprocess_exec(
        *argv, cwd=str(cwd), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, creationflags=NO_WINDOW, limit=MAX_LINE,
        env={**os.environ, **(env or {})})
    assert process.stdin and process.stdout and process.stderr
    process.stdin.write(stdin.encode("utf-8"))
    await process.stdin.drain()
    process.stdin.close()
    stderr_task = asyncio.ensure_future(process.stderr.read())

    async def pump() -> None:
        async for raw in process.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                on_line(line)

    try:
        await asyncio.wait_for(pump(), timeout)
        code = await process.wait()
    except BaseException:
        _kill_tree(process.pid)
        await process.wait()
        stderr_task.cancel()
        raise
    err = (await stderr_task).decode("utf-8", "replace").strip()
    return code, err[-600:]


def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    else:  # pragma: no cover - Jarvis is Windows-first
        with __import__("contextlib").suppress(ProcessLookupError):
            os.kill(pid, 9)


def _json(line: str) -> Optional[dict[str, Any]]:
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class CodexAgent:
    name = "codex"

    def __init__(self, base: Optional[list[str]] = None) -> None:
        self._base = base if base is not None else _npm_script("codex", "@openai/codex/bin/codex.js")

    def probe(self) -> Capability:
        if not self._base:
            return Capability(self.name, "Codex", False, "Codex CLI no instalado", "unavailable", True, True, True, True)
        code, _ = _status([*self._base, "login", "status"])
        if code != 0:
            return Capability(self.name, "Codex", False, "Codex CLI sin sesión iniciada (ejecute «codex login»)",
                              "unavailable", True, True, True, True)
        return Capability(self.name, "Codex", True, "CLI oficial con la sesión de ChatGPT del operador",
                          "subscription_cli", True, True, True, True)

    def command(self, task: Task, cwd: Path, resume: bool) -> list[str]:
        sandbox = "workspace-write" if task.scope == WORKSPACE_WRITE else "read-only"
        argv = [*(self._base or []), "exec", "--json", "-s", sandbox, "-C", str(cwd)]
        return argv + (["resume", task.session_id, "-"] if resume and task.session_id else ["-"])

    async def run(self, task: Task, cwd: Path, *, resume: bool, progress: Callable[[str], None]) -> Outcome:
        outcome, messages, failures = Outcome(ok=False), [], []

        def on_line(line: str) -> None:
            event = _json(line)
            if event is None:
                return
            kind, item = event.get("type"), event.get("item") or {}
            if kind == "thread.started":
                outcome.session_id = str(event.get("thread_id") or "")
            elif kind == "item.completed" and item.get("type") == "agent_message":
                messages.append(str(item.get("text") or ""))
                progress(messages[-1][:200])
            elif kind == "item.completed" and item.get("type") == "command_execution":
                progress(f"Ejecutó: {str(item.get('command') or '')[:160]}")
            elif kind == "item.completed" and item.get("type") == "file_change":
                changes = item.get("changes") or []
                progress("Modificó: " + ", ".join(str(c.get("path", "")) for c in changes if isinstance(c, dict))[:200])
            elif kind == "turn.completed":
                outcome.usage = event.get("usage") or {}
            elif kind in ("turn.failed", "error"):  # item-level "error"s are config warnings, not failures
                failures.append(str((event.get("error") or {}).get("message") or event.get("message") or kind))

        code, err = await run_jsonl(self.command(task, cwd, resume), cwd, task.request if not resume else "Continúa la tarea.", on_line)
        outcome.text = messages[-1] if messages else ""
        outcome.ok = code == 0 and not failures and bool(messages)
        outcome.error = "" if outcome.ok else ("; ".join(failures) or err or f"codex terminó con código {code}")
        return outcome


class ClaudeCodeAgent:
    name = "claude"

    def __init__(self, exe: Optional[str] = None) -> None:
        self._exe = exe if exe is not None else shutil.which("claude")

    def probe(self) -> Capability:
        if not self._exe:
            return Capability(self.name, "Claude Code", False, "Claude Code no instalado", "unavailable", True, True, True, True)
        code, out = _status([self._exe, "auth", "status"])
        status = _json(out) or {}
        if code != 0 or status.get("loggedIn") is not True:
            return Capability(self.name, "Claude Code", False, "Claude Code sin sesión iniciada (ejecute «claude» y /login)",
                              "unavailable", True, True, True, True)
        billing = "api" if status.get("authMethod") in ("api_key", "apiKey") else "subscription_cli"
        return Capability(self.name, "Claude Code", True, "CLI oficial con la sesión del operador", billing, True, True, True, True)

    def command(self, task: Task, resume: bool) -> list[str]:
        mode = "acceptEdits" if task.scope == WORKSPACE_WRITE else "plan"
        argv = [self._exe or "claude", "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", mode]
        return argv + (["--resume", task.session_id] if resume and task.session_id else [])

    async def run(self, task: Task, cwd: Path, *, resume: bool, progress: Callable[[str], None]) -> Outcome:
        outcome, final = Outcome(ok=False), {}

        def on_line(line: str) -> None:
            event = _json(line)
            if event is None:
                return
            if event.get("session_id"):
                outcome.session_id = str(event["session_id"])
            if event.get("type") == "assistant":
                for block in (event.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
                        progress(str(block["text"])[:200])
                    elif isinstance(block, dict) and block.get("type") == "tool_use":
                        progress(f"Usa {block.get('name', 'una herramienta')}")
            elif event.get("type") == "result":
                final.update(event)

        code, err = await run_jsonl(self.command(task, resume), cwd, task.request if not resume else "Continúa la tarea.", on_line)
        outcome.text = str(final.get("result") or "")
        outcome.ok = code == 0 and bool(final) and not final.get("is_error")
        outcome.usage = {k: final[k] for k in ("usage", "total_cost_usd", "num_turns", "duration_ms") if k in final}
        outcome.error = "" if outcome.ok else (outcome.text or err or f"claude terminó con código {code}")
        return outcome


class HermesAgent:
    """Jarvis's own local agent child: research and planning in text, no tools, nothing leaves the PC."""
    name = "hermes"

    def __init__(self, env: Optional[dict[str, str]] = None, ollama: str = "127.0.0.1:11434") -> None:
        self._env = env or {}
        self._ollama = ollama

    def probe(self) -> Capability:
        host, _, port = self._env.get("JARVIS_OLLAMA_BASE_URL", self._ollama).split("//")[-1].partition(":")
        if not _listening(host, int(port or 11434)):
            return Capability(self.name, "Hermes (local)", False, "Ollama no responde", "unavailable", False, False, False, False)
        return Capability(self.name, "Hermes (local)", True,
                          f"Agente local de Jarvis con {self._env.get('JARVIS_OLLAMA_MODEL', 'Ollama')}; Hermes Agent de Nous no está instalado",
                          "local", False, False, False, False)

    async def run(self, task: Task, cwd: Path, *, resume: bool, progress: Callable[[str], None]) -> Outcome:
        tokens: list[str] = []
        state: dict[str, str] = {}

        def on_line(line: str) -> None:
            event = _json(line)
            if event is None:
                return
            kind, payload = event.get("event_type"), event.get("payload") or {}
            if kind == "partial_response":
                tokens.append(str(payload.get("text", "")))
                if len(tokens) % 20 == 0:
                    progress("".join(tokens)[-200:])
            elif kind in ("completed", "failed"):
                state[kind] = str(payload.get("detail", ""))

        request = json.dumps({"request_id": task.task_id, "turn_id": task.task_id, "event_type": "request",
                              "payload": {"text": task.request}, "timestamp": 0}) + "\n"
        src = str(Path(__file__).resolve().parents[2])  # the child runs in another folder: import jarvis from here
        env = {**self._env, "PYTHONPATH": os.pathsep.join(filter(None, (src, os.environ.get("PYTHONPATH"))))}
        code, err = await run_jsonl([sys.executable, "-m", "jarvis.adapters.hermes.agent_child"], cwd, request,
                                    on_line, env=env, timeout=600)
        text = "".join(tokens).strip()
        ok = "completed" in state and bool(text)
        return Outcome(ok=ok, text=text, error="" if ok else (state.get("failed") or err or f"código {code}"))


def _hermes_base() -> Optional[list[str]]:
    """The `hermes` launcher: on PATH, else where the official Windows installer puts it."""
    home = Path(os.environ.get("HERMES_HOME") or Path(os.environ.get("LOCALAPPDATA", "")) / "hermes")
    exe = shutil.which("hermes") or next((str(p) for p in (home / "bin" / "hermes.exe",) if p.is_file()), None)
    return [exe] if exe else None


class HermesNousAgent:
    """Hermes Agent (Nous Research) as a supervised, replaceable child: one non-interactive turn per task.

    It is an external agent with tools of its own, so Jarvis never hands it the keys: every task waits for the
    owner's approval (``cloud=True``), runs in the task folder under a timeout, and is killed with its whole
    process tree on cancel. It never gets ``--yolo``: when it wants a command its own policy calls dangerous,
    the one-shot run stops (exit 3) and the task fails saying so. Jarvis's own tools stay behind the gateway.
    """
    name = "hermes_agent"
    label = "Hermes Agent (Nous)"
    # Jarvis picks what Hermes may use: research and files. Its terminal, code execution, browser, computer use,
    # scheduler and delegation stay off, so acting on this PC keeps going through Jarvis's own gateway.
    TOOLSETS = "web,file,todo"

    def __init__(self, extra: Optional[list[str]] = None, base: Optional[list[str]] = None) -> None:
        self._extra = list(extra or [])  # e.g. --provider deepseek -m <model>, from Jarvis's own model config
        self._base = base if base is not None else _hermes_base()

    def probe(self) -> Capability:
        if not self._base:
            return Capability(self.name, self.label, False, "No está instalado en este equipo (instalador oficial de Nous Research)",
                              "unavailable", True, False, False, False)
        code, out = _status([*self._base, "--version"], timeout=30.0)
        if code != 0:
            return Capability(self.name, self.label, False, "`hermes --version` no responde", "unavailable", True, False, False, False)
        version = out.strip().splitlines()[0][:60] if out.strip() else "instalado"
        using = f"con {self._extra[self._extra.index('-m') + 1]}" if "-m" in self._extra else "con el modelo configurado en Hermes"
        return Capability(self.name, self.label, True, f"{version}, {using}", "api", True, False, False, False)

    def command(self) -> list[str]:
        # The request travels on stdin (--query-file -): nothing of it is ever parsed as an argument.
        return [*(self._base or []), "chat", "--query-file", "-", "--format", "stream-json", "--source", "tool",
                "--max-turns", "30", "--toolsets", self.TOOLSETS, *self._extra]

    async def run(self, task: Task, cwd: Path, *, resume: bool, progress: Callable[[str], None]) -> Outcome:
        if not self._base:
            return Outcome(ok=False, error="Hermes Agent no está instalado.")
        parts: list[str] = []
        final: dict[str, Any] = {}

        def on_line(line: str) -> None:  # hermes_cli/stream_json.py: system/init, text, tool_use, tool_result, result
            event = _json(line)
            if event is None:
                return
            kind = event.get("type")
            if kind == "text":
                parts.append(str(event.get("text", "")))
                progress("".join(parts)[-200:])
            elif kind == "tool_use":
                progress(f"Hermes usa {event.get('name', 'una herramienta')}")
            elif kind == "result":
                final.update(event)

        code, err = await run_jsonl(self.command(), cwd, task.request, on_line, timeout=900)
        text = str(final.get("text") or "".join(parts)).strip()
        ok = code == 0 and bool(text)
        error = "" if ok else ("Hermes se detuvo porque necesitaba una aprobación que Jarvis no da en su nombre." if code == 3
                               else str(final.get("error") or err or f"código {code}"))
        return Outcome(ok=ok, text=text, error=error, session_id=str(final.get("session_id") or ""))


class OpenClawAgent:
    """One agent turn through the local OpenClaw Gateway; the reply comes back here, never to a channel."""
    name = "openclaw"

    def __init__(self, base: Optional[list[str]] = None, port: int = 18789) -> None:
        self._base = base if base is not None else _npm_script("openclaw", "openclaw/openclaw.mjs")
        self._port = port
        self._agent_id = ""

    def probe(self) -> Capability:
        if not self._base:
            return Capability(self.name, "OpenClaw", False, "OpenClaw no instalado", "unavailable", True, True, False, False)
        if not _listening("127.0.0.1", self._port):
            return Capability(self.name, "OpenClaw", False, f"Gateway de OpenClaw detenido (puerto {self._port})",
                              "unavailable", True, True, False, False)
        code, out = _status([*self._base, "agents", "list", "--json"], timeout=60)
        listed = _json(out)
        rows = listed.get("agents") if listed else _json_list(out)
        default = next((r for r in rows or [] if isinstance(r, dict) and r.get("default")), None) or next(iter(rows or []), None)
        if code != 0 or not isinstance(default, dict) or not default.get("id"):
            return Capability(self.name, "OpenClaw", False, "OpenClaw no tiene ningún agente configurado", "unavailable", True, True, False, False)
        self._agent_id = str(default["id"])
        return Capability(self.name, "OpenClaw", True, f"Gateway local, agente «{self._agent_id}»; las herramientas las aprueba OpenClaw",
                          "subscription_cli", True, True, False, False)

    async def run(self, task: Task, cwd: Path, *, resume: bool, progress: Callable[[str], None]) -> Outcome:
        lines: list[str] = []
        # shortcut: the success reply's JSON shape is unverified (the operator's OpenClaw model was rejected by its
        # provider, so no turn succeeded); common keys are tried, else the raw output is kept.
        code, err = await run_jsonl([*(self._base or []), "agent", "--json", "--agent", self._agent_id or "main",
                                     "--session-id", f"jarvis-{task.task_id}", "--message", task.request], cwd, "",
                                    lines.append, timeout=900)
        raw = "\n".join(lines)
        data = _json(raw) or {}
        text = next((str(data[k]) for k in ("reply", "text", "result", "message", "output") if data.get(k)), raw)
        ok = code == 0 and bool(text)
        return Outcome(ok=ok, text=text[:4000], error="" if ok else (err or f"openclaw terminó con código {code}"))


def _json_list(text: str) -> Optional[list]:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, list) else None


def _listening(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host or "127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def default_agents(hermes_env: Optional[dict[str, str]] = None, hermes_agent_args: Optional[list[str]] = None) -> dict[str, Any]:
    return {a.name: a for a in (CodexAgent(), ClaudeCodeAgent(), HermesAgent(hermes_env), HermesNousAgent(hermes_agent_args),
                                OpenClawAgent())}
