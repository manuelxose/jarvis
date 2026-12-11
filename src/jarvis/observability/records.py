"""What the Core already keeps on disk, read for the Command Center: spend, tool audit, memory facts, busy processes.

Each reader returns a plain-JSON payload for one EventHub event and never raises: a missing or damaged file reads as
empty, so a fresh install shows "nothing yet" instead of an error. Nothing here writes.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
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


class ProcessSampler:
    """Busiest processes by CPU since the previous sample, and largest by working set."""

    def __init__(self) -> None:
        import sys  # noqa: PLC0415

        self._read = _processes_windows if sys.platform == "win32" else _processes_psutil
        self._previous: dict[int, tuple[float, float]] = {}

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
        by_cpu = sorted((r for r in rows if r["cpu_percent"] is not None), key=lambda r: r["cpu_percent"], reverse=True)
        return {"warming": first, "count": len(rows), "cores": cores, "by_cpu": by_cpu[:limit],
                "by_memory": sorted(rows, key=lambda r: r["rss"], reverse=True)[:limit]}
