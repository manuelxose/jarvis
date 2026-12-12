"""What the Core already keeps on disk, read for the Command Center: spend, tool audit, memory facts, busy processes.

Each reader returns a plain-JSON payload for one EventHub event and never raises: a missing or damaged file reads as
empty, so a fresh install shows "nothing yet" instead of an error. Nothing here writes.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path, PureWindowsPath
from typing import Any, Optional

logger = logging.getLogger("jarvis.records")

AUDIT_ENTRIES = 40
AUDIT_TAIL_BYTES = 64 * 1024
ARGS_CHARS = 160
FACT_TIERS = ("long_term", "preference", "operational")  # conversation turns are counted, never listed
FACTS = 60
TOP_PROCESSES = 8


def usage(spend_path: Path, max_daily_usd: float, pricing: dict[str, Any]) -> dict[str, Any]:
    """Today's cloud spend by provider from the spend ledger, its cap, and which providers are priced at all."""
    today = time.strftime("%Y-%m-%d")
    try:
        data = json.loads(spend_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict) or data.get("date") != today:
        data = {"usd": 0.0, "by_provider": {}}
    by_provider = {str(k): float(v) for k, v in dict(data.get("by_provider") or {}).items() if isinstance(v, (int, float))}
    return {"date": today, "spent_usd": round(float(data.get("usd") or 0.0), 6), "by_provider": by_provider,
            "max_daily_usd": max_daily_usd,
            "rates": {name: {"input": rate.input_token_per_million, "output": rate.output_token_per_million,
                             "character": rate.character} for name, rate in pricing.items()}}


def audit(path: Path, limit: int = AUDIT_ENTRIES) -> dict[str, Any]:
    """The newest tool decisions, newest first, read from the end of the append-only audit log."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - AUDIT_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return {"entries": [], "total_bytes": 0}
    lines = tail.splitlines()[1:] if size > AUDIT_TAIL_BYTES else tail.splitlines()  # the first may be cut
    entries = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        args = json.dumps(row.get("args", {}), ensure_ascii=False, default=str)
        entries.append({"ts": row.get("ts"), "tool": str(row.get("tool", "")), "risk": str(row.get("risk", "")),
                        "origin": str(row.get("origin", "")), "decision": str(row.get("decision", "")),
                        "outcome": str(row.get("outcome", "")), "ms": row.get("ms"),
                        "args": args if len(args) <= ARGS_CHARS else args[: ARGS_CHARS - 1] + "…"})
        if len(entries) >= limit:
            break
    return {"entries": entries, "total_bytes": size}


def memory(store: Any) -> dict[str, Any]:
    """Counts per tier and the remembered facts (never the conversation turns themselves)."""
    if store is None:
        return {"available": False, "counts": {}, "facts": []}
    try:
        counts = store.counts()
        facts = [r for tier in FACT_TIERS for r in store.list(tier, FACTS)]
    except Exception:  # noqa: BLE001 - a locked or damaged database reads as unavailable
        logger.warning("memory not readable", exc_info=True)
        return {"available": False, "counts": {}, "facts": []}
    facts.sort(key=lambda r: r.created_at, reverse=True)
    return {"available": True, "counts": counts,
            "facts": [{"id": r.id, "tier": r.tier, "category": r.category, "content": r.content, "source": r.source,
                       "created_at": round(r.created_at, 3), "last_used": round(r.last_used, 3)} for r in facts[:FACTS]]}


def _processes_windows() -> list[tuple[int, str, float, int]]:
    """(pid, name, cpu seconds, working set) for every process from one NtQuerySystemInformation call.

    psutil reads each process on its own and, for the ~140 protected ones it cannot open, takes a whole-system
    snapshot per process: 600 ms of CPU per sample on this machine, against ~2 ms here. Offsets are the x64
    SYSTEM_PROCESS_INFORMATION layout.
    """
    import ctypes  # noqa: PLC0415
    import struct  # noqa: PLC0415

    ntdll = ctypes.WinDLL("ntdll")
    size = ctypes.c_ulong(1 << 20)
    while True:
        buffer = ctypes.create_string_buffer(size.value)
        status = ntdll.NtQuerySystemInformation(5, buffer, size, ctypes.byref(size))  # 5 = SystemProcessInformation
        if status & 0xFFFFFFFF != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH: grow and retry
            break
        size.value += 1 << 16
    if status != 0:
        raise OSError(f"NtQuerySystemInformation failed: {status & 0xFFFFFFFF:#x}")
    base, offset, rows = ctypes.addressof(buffer), 0, []
    while True:
        user, kernel = struct.unpack_from("<qq", buffer, offset + 40)
        name_length, name_pointer = struct.unpack_from("<H6xQ", buffer, offset + 56)
        pid, = struct.unpack_from("<Q", buffer, offset + 80)
        working_set, = struct.unpack_from("<Q", buffer, offset + 144)
        name = ctypes.wstring_at(name_pointer, name_length // 2) if name_pointer and base <= name_pointer < base + size.value else ""
        if pid:  # 0 is the idle process: its "CPU" is the machine's idle time
            rows.append((pid, name or "?", (user + kernel) / 1e7, working_set))
        step, = struct.unpack_from("<I", buffer, offset)
        if not step:
            return rows
        offset += step


def _processes_psutil() -> list[tuple[int, str, float, int]]:
    import psutil  # noqa: PLC0415

    rows = []
    for proc in psutil.process_iter(["pid", "name", "cpu_times", "memory_info"]):
        times, mem = proc.info.get("cpu_times"), proc.info.get("memory_info")
        if times is not None and proc.info["pid"]:
            rows.append((proc.info["pid"], str(proc.info.get("name") or "?"), times.user + times.system,
                         getattr(mem, "rss", 0)))
    return rows


TITLE_CHARS = 120
REPOSITORIES = 40
# Process names that mean a development tool is running. claude.exe is both the Claude app and Claude Code.
DEV_TOOLS = (("VS Code", ("code.exe",)), ("Claude (app o Claude Code)", ("claude.exe",)), ("Codex", ("codex.exe",)),
             ("Windows Terminal", ("windowsterminal.exe",)), ("PowerShell", ("pwsh.exe", "powershell.exe")),
             ("WSL", ("wsl.exe", "wslhost.exe")), ("Git", ("git.exe",)))


def cloaked(hwnd: int) -> bool:
    """True for windows Windows reports visible but keeps hidden (suspended Store apps, the input host)."""
    import ctypes  # noqa: PLC0415

    value = ctypes.c_int(0)
    result = ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))  # 14 = DWMWA_CLOAKED
    return result == 0 and value.value != 0


def windows(titles: list[tuple[int, str, int]], names: dict[int, str], foreground: str) -> dict[str, Any]:
    """Visible windows grouped by the application that owns them; titles are cut, never stored."""
    apps: dict[str, list[str]] = {}
    for _, title, pid in titles:
        apps.setdefault(names.get(pid, "?"), []).append(title if len(title) <= TITLE_CHARS else title[: TITLE_CHARS - 1] + "…")
    return {"available": True, "foreground": foreground[:TITLE_CHARS], "count": len(titles),
            "apps": [{"process": name, "titles": found} for name, found in sorted(apps.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))]}


def dev_tools(names: dict[int, str]) -> list[dict[str, Any]]:
    running = [name.lower() for name in names.values()]
    return [{"name": label, "processes": sum(running.count(exe) for exe in exes)} for label, exes in DEV_TOOLS]


TERMINAL_APPS = {"windowsterminal.exe": "Windows Terminal", "pwsh.exe": "PowerShell", "powershell.exe": "Windows PowerShell",
                 "cmd.exe": "Símbolo del sistema", "conhost.exe": "Consola", "mintty.exe": "Git Bash",
                 "wezterm-gui.exe": "WezTerm", "alacritty.exe": "Alacritty"}
COMMANDS = 10
TAIL_LINES = 40


def terminals(context_path: Path, open_windows: dict[str, Any]) -> dict[str, Any]:
    """Commands Jarvis ran (run_command keeps them in the desktop context) and the terminal windows open now.

    Terminals Jarvis did not start are only seen by their window title: their output is not readable from outside.
    Output lines that look like a credential are hidden before they leave the Core.
    """
    from jarvis.adapters.memory.store import looks_secret  # noqa: PLC0415

    try:
        data = json.loads(context_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    rows = data.get("commands")
    if not isinstance(rows, list):  # written before the history existed: the last command alone
        rows = [data["last_command"]] if isinstance(data.get("last_command"), dict) else []
    commands = []
    for row in rows[:COMMANDS]:
        if not isinstance(row, dict):
            continue
        lines = str(row.get("tail") or "").splitlines()[-TAIL_LINES:]
        commands.append({"command": " ".join(str(a) for a in row.get("argv") or []), "cwd": str(row.get("cwd") or ""),
                         "exit_code": row.get("exit_code"), "at": row.get("at"),
                         "output": "\n".join("[oculto: parece una credencial]" if looks_secret(line) else line for line in lines)})
    return {"commands": commands,
            "windows": [{"app": TERMINAL_APPS[app["process"].lower()], "titles": app["titles"]}
                        for app in open_windows.get("apps", []) if app.get("process", "").lower() in TERMINAL_APPS]}


def _git_dir(path: Path) -> Optional[Path]:
    dot = path / ".git"
    if dot.is_dir():
        return dot
    try:  # a worktree or submodule: ".git" is a file pointing at the real directory
        line = dot.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    target = Path(line[len("gitdir:"):].strip()) if line.startswith("gitdir:") else None
    if target is not None and not target.is_absolute():
        target = path / target
    return target if target is not None and target.is_dir() else None


def repositories(roots: list[str]) -> list[dict[str, Any]]:
    """Git repositories in or directly under each root, with branch and last activity read from .git (no git process)."""
    found: dict[str, dict[str, Any]] = {}
    for root in roots:
        base = Path(root)
        # On Windows a path without a drive is a WSL or remote folder: not walked from here
        if (sys.platform == "win32" and not base.drive) or not base.is_dir():
            continue
        try:
            candidates = [base] + sorted(child for child in base.iterdir() if child.is_dir())
        except OSError:
            continue
        for path in candidates:
            git = _git_dir(path)
            if git is None or str(path).lower() in found:
                continue
            try:
                head = (git / "HEAD").read_text(encoding="utf-8").strip()
            except OSError:
                continue
            stamps = [p.stat().st_mtime for p in (git / "HEAD", git / "index", git / "logs" / "HEAD") if p.exists()]
            found[str(path).lower()] = {"name": path.name, "path": str(path),
                                         "branch": head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else head[:7],
                                         "detached": not head.startswith("ref:"), "last_activity": round(max(stamps, default=0.0), 3)}
    return sorted(found.values(), key=lambda r: r["last_activity"], reverse=True)[:REPOSITORIES]


def git_status(path: str, timeout: float = 5.0) -> dict[str, Any]:
    """Changed, untracked and ahead/behind counts from one `git status` (porcelain v2, no window on Windows)."""
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415

    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        done = subprocess.run(["git", "-C", path, "status", "--porcelain=v2", "--branch"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"error": type(error).__name__}
    if done.returncode != 0:
        return {"error": (done.stderr.strip().splitlines() or ["git failed"])[-1][:160]}
    status: dict[str, Any] = {"changed": 0, "untracked": 0, "conflicts": 0, "ahead": None, "behind": None, "upstream": None}
    for line in done.stdout.splitlines():
        if line.startswith("# branch.upstream "):
            status["upstream"] = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            ahead, behind = line.split()[2:4]
            status["ahead"], status["behind"] = int(ahead), -int(behind)
        elif line.startswith(("1 ", "2 ")):
            status["changed"] += 1
        elif line.startswith("u "):
            status["conflicts"] += 1
        elif line.startswith("? "):
            status["untracked"] += 1
    return status


SESSIONS = 12
SESSION_DAYS = 7
SESSION_HEAD_BYTES = 16 * 1024


def _claude_meta(path: Path) -> Optional[dict[str, Any]]:
    """Where and how a Claude Code session ran, from its first lines. Never message content: the file holds the
    whole conversation and more."""
    with path.open("rb") as handle:
        raw = handle.read(SESSION_HEAD_BYTES)
    head = raw.decode("utf-8", "replace").splitlines()
    if len(raw) == SESSION_HEAD_BYTES:
        head = head[:-1]  # the buffer filled up: its last line is cut
    for line in head:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("cwd"), str):
            return {"cwd": row["cwd"], "branch": row.get("gitBranch"), "version": row.get("version"),
                    "via": row.get("entrypoint"), "started": row.get("timestamp")}
    return None


def _codex_meta(path: Path) -> Optional[dict[str, Any]]:
    """The session_meta record Codex writes first: folder, branch, version and how it was started."""
    with path.open(encoding="utf-8", errors="replace") as handle:
        try:
            row = json.loads(handle.readline(SESSION_HEAD_BYTES * 4))  # base instructions ride in it
        except ValueError:
            return None
    meta = row.get("payload") if isinstance(row, dict) and row.get("type") == "session_meta" else None
    if not isinstance(meta, dict) or not isinstance(meta.get("cwd"), str):
        return None
    git = meta.get("git") if isinstance(meta.get("git"), dict) else {}
    return {"cwd": meta["cwd"], "branch": git.get("branch"), "version": meta.get("cli_version"),
            "via": meta.get("originator"), "started": meta.get("timestamp")}


SESSION_ACTIVE_SECONDS = 120


class _Usage:
    """Token counts of one session file, read incrementally: only the bytes appended since the last read."""

    __slots__ = ("offset", "replies", "model", "total", "context")

    def __init__(self) -> None:
        self.offset = 0
        self.replies: dict[str, tuple[int, int, int, int]] = {}  # Claude Code: one entry per reply id, the last seen
        self.model: Optional[str] = None
        self.total: Optional[dict[str, int]] = None  # Codex keeps its own running total
        self.context: Optional[int] = None


def _new_lines(path: Path, state: _Usage) -> list[bytes]:
    """Complete lines appended since the last read; a line still being written waits for the next read."""
    with path.open("rb") as handle:
        handle.seek(state.offset)
        data = handle.read()
    end = data.rfind(b"\n") + 1
    state.offset += end
    return data[:end].splitlines()


def _number(mapping: dict[str, Any], key: str) -> int:
    value = mapping.get(key)
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _claude_usage(lines: list[bytes], state: _Usage) -> None:
    """Usage of each reply. A reply is written as several lines with the same id: the last one counts once.

    The lines hold the conversation; it is parsed here only to reach the usage numbers and is never kept.
    """
    for raw in lines:
        if b'"usage"' not in raw or b'"assistant"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        message = row.get("message") if isinstance(row, dict) and row.get("type") == "assistant" else None
        if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
            continue
        usage = message["usage"]
        state.replies[str(message.get("id") or len(state.replies))] = (
            _number(usage, "input_tokens"), _number(usage, "cache_read_input_tokens"),
            _number(usage, "cache_creation_input_tokens"), _number(usage, "output_tokens"))
        model = message.get("model")
        if isinstance(model, str) and not model.startswith("<"):  # "<synthetic>": a message Claude Code made up itself
            state.model = model


def _codex_usage(lines: list[bytes], state: _Usage) -> None:
    """Codex writes a running total (token_count) after each turn, and the model in turn_context."""
    for raw in lines:
        if b'"token_count"' not in raw and b'"turn_context"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        payload = row.get("payload") if isinstance(row, dict) and isinstance(row.get("payload"), dict) else {}
        if row.get("type") == "turn_context" and isinstance(payload.get("model"), str):
            state.model = payload["model"]
        info = payload.get("info") if payload.get("type") == "token_count" else None
        if isinstance(info, dict) and isinstance(info.get("total_token_usage"), dict):
            total = info["total_token_usage"]
            state.total = {"input": _number(total, "input_tokens"), "cached": _number(total, "cached_input_tokens"),
                           "cache_write": _number(total, "cache_write_input_tokens"), "output": _number(total, "output_tokens")}
            state.replies[str(len(state.replies))] = (0, 0, 0, 0)  # one per turn, for the count
            last, window = info.get("last_token_usage"), _number(info, "model_context_window")
            if isinstance(last, dict) and window:
                state.context = min(100, round(100 * _number(last, "input_tokens") / window))


def session_usage(path: Path, codex: bool, cache: dict[str, _Usage]) -> Optional[dict[str, Any]]:
    """Tokens a session used so far (input includes cached), its model and, for Codex, how full its context is."""
    key = str(path)
    state = cache.get(key)
    try:
        if state is None or path.stat().st_size < state.offset:  # new, or rewritten from scratch
            state = cache[key] = _Usage()
        (_codex_usage if codex else _claude_usage)(_new_lines(path, state), state)
    except OSError:
        return None
    if state.total is not None:
        tokens = dict(state.total)
    elif state.replies:
        sums = [sum(column) for column in zip(*state.replies.values())]
        tokens = {"input": sums[0] + sums[1] + sums[2], "cached": sums[1], "cache_write": sums[2], "output": sums[3]}
    else:
        return None
    return {**tokens, "replies": len(state.replies), "model": state.model, "context_percent": state.context}


def agent_sessions(home: Path, cache: dict[str, Optional[dict[str, Any]]], now: Optional[float] = None,
                   usage: Optional[dict[str, _Usage]] = None) -> dict[str, Any]:
    """Recent Claude Code and Codex sessions on this computer, newest first: metadata and token counts, never content.

    *cache* maps a file to its metadata: the first lines never change, so each file is read once. *usage* keeps each
    file's read position, so a later call reads only what the session appended since.
    """
    usage = {} if usage is None else usage
    now = time.time() if now is None else now
    sources = (("Claude Code", home / ".claude" / "projects", "*/*.jsonl", _claude_meta),
               ("Codex", home / ".codex" / "sessions", "*/*/*/*.jsonl", _codex_meta))
    result: dict[str, Any] = {}
    for tool, base, pattern, read in sources:
        recent = []
        for path in base.glob(pattern) if base.is_dir() else ():
            try:
                stat = path.stat()
            except OSError:
                continue
            if now - stat.st_mtime <= SESSION_DAYS * 86400:
                recent.append((stat.st_mtime, stat.st_size, path))
        recent.sort(reverse=True)
        rows = []
        for mtime, size, path in recent[:SESSIONS]:
            key = str(path)
            if key not in cache:
                try:
                    cache[key] = read(path)
                except OSError:
                    cache[key] = None
            meta = cache[key]
            if meta is not None:
                rows.append({**meta, "project": PureWindowsPath(meta["cwd"]).name or meta["cwd"],  # \ or / alike "last_activity": round(mtime, 3),
                             "bytes": size, "active": now - mtime <= SESSION_ACTIVE_SECONDS,
                             "usage": session_usage(path, tool == "Codex", usage)})
        shown = {str(path) for _, _, path in recent[:SESSIONS]}
        for key in [key for key in usage if key not in shown and Path(key).is_relative_to(base)]:
            del usage[key]  # a session that left the list is read again from the start if it comes back
        result[tool] = {"available": base.is_dir(), "recent": len(recent), "sessions": rows}
    return {"days": SESSION_DAYS, "tools": result}


class ProcessSampler:
    """Busiest processes by CPU since the previous sample, and largest by working set."""

    def __init__(self) -> None:
        import sys  # noqa: PLC0415

        self._read = _processes_windows if sys.platform == "win32" else _processes_psutil
        self._previous: dict[int, tuple[float, float]] = {}
        self.names: dict[int, str] = {}  # pid -> name from the last sample, for windows and development tools

    def sample(self, limit: int = TOP_PROCESSES) -> dict[str, Any]:
        import os  # noqa: PLC0415

        now, cores = time.monotonic(), os.cpu_count() or 1
        seen: dict[int, tuple[float, float]] = {}
        rows = []
        for pid, name, busy, rss in self._read():
            seen[pid] = (busy, now)
            before = self._previous.get(pid)
            cpu: Optional[float] = None
            if before and now > before[1]:
                cpu = round(100 * max(0.0, busy - before[0]) / (now - before[1]) / cores, 1)  # share of the machine
            rows.append({"pid": pid, "name": name, "cpu_percent": cpu, "rss": rss})
        first = not self._previous
        self._previous = seen
        self.names = {row["pid"]: row["name"] for row in rows}
        by_cpu = sorted((r for r in rows if r["cpu_percent"] is not None), key=lambda r: r["cpu_percent"], reverse=True)
        return {"warming": first, "count": len(rows), "cores": cores, "by_cpu": by_cpu[:limit],
                "by_memory": sorted(rows, key=lambda r: r["rss"], reverse=True)[:limit]}
