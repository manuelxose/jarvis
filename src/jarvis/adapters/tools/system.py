"""Native Windows capabilities beyond the desktop basics (JARVIS-C02).

Direct OS APIs only: Win32 through pywin32, the registry, ``psutil``, the event
log and the standard library. Nothing here needs a model, a screenshot or the
foreground; every tool goes through the :class:`ToolGateway` like the rest.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any, Mapping, Optional

from jarvis.core.contracts import TurnContext

from .desktop import (_IS_WINDOWS, DesktopTool, _FileTool, _norm, _process_names, _window_process_names, _windows,
                      _windows_only, find_windows)
from .gateway import Risk, Tool, ToolResult

_STR = {"type": "string", "max_length": 400}


# -- applications -------------------------------------------------------------------

def installed_apps() -> list[dict[str, str]]:
    """Start Menu shortcuts (what the owner can launch by name) plus registered App Paths."""
    import winreg  # noqa: PLC0415

    apps: dict[str, dict[str, str]] = {}
    for base in (os.environ.get("APPDATA"), os.environ.get("ProgramData")):
        if not base:
            continue
        for link in (Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs").rglob("*.lnk"):
            if "uninstall" not in link.stem.lower() and "desinstalar" not in link.stem.lower():
                apps.setdefault(_norm(link.stem), {"name": link.stem, "source": "start_menu", "path": str(link)})
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as key:
                for index in range(winreg.QueryInfoKey(key)[0]):
                    exe = winreg.EnumKey(key, index)
                    apps.setdefault(_norm(Path(exe).stem), {"name": Path(exe).stem, "source": "app_paths", "path": exe})
        except OSError:
            continue
    return sorted(apps.values(), key=lambda app: app["name"].lower())


class InstalledAppsTool(DesktopTool):
    category = "applications"

    def __init__(self) -> None:
        super().__init__("apps_installed", "List installed applications, optionally filtered by name.", Risk.READ_ONLY,
                         {"query": {"type": "string", "max_length": 80}})

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("El inventario de aplicaciones")
        apps = await asyncio.to_thread(installed_apps)
        query = _norm(arguments.get("query") or "")
        if query:
            apps = [app for app in apps if query in _norm(app["name"])]
        names = ", ".join(app["name"] for app in apps[:6])
        return ToolResult(f"Encuentro {len(apps)} aplicaciones" + (f": {names}." if query and apps else "."), {"apps": apps[:300]})


# -- monitors and window geometry ---------------------------------------------------

def dpi_aware() -> None:
    """Make the calling thread see physical pixels, so coordinates match UI Automation and every monitor's real size.

    Thread-scoped on purpose: the rest of the process keeps the DPI mode it started with.
    """
    try:
        import ctypes  # noqa: PLC0415

        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except (AttributeError, OSError):  # not Windows, or older than Windows 10 1703
        pass


def monitors() -> list[dict[str, Any]]:
    import win32api  # noqa: PLC0415

    dpi_aware()
    rows = []
    for index, (handle, _, _) in enumerate(win32api.EnumDisplayMonitors(), start=1):
        info = win32api.GetMonitorInfo(handle)
        left, top, right, bottom = info["Monitor"]
        rows.append({"index": index, "device": info["Device"], "primary": bool(info["Flags"] & 1),
                     "x": left, "y": top, "width": right - left, "height": bottom - top, "work": list(info["Work"])})
    return rows


class MonitorsTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("monitors_list", "List connected monitors with their resolution and position.", Risk.READ_ONLY)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Los monitores")
        rows = await asyncio.to_thread(monitors)
        text = "; ".join(f"{m['index']}: {m['width']} por {m['height']}" + (" principal" if m["primary"] else "") for m in rows)
        return ToolResult(f"Hay {len(rows)} monitor(es). {text}.", {"monitors": rows})


def _place(hwnd: int, x: int, y: int, width: int, height: int) -> list[int]:
    import win32con  # noqa: PLC0415
    import win32gui  # noqa: PLC0415

    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)  # a maximized window ignores MoveWindow
    win32gui.MoveWindow(hwnd, x, y, width, height, True)
    return list(win32gui.GetWindowRect(hwnd))


class WindowMoveTool(DesktopTool):
    """Move/resize a window, or send it to another monitor, without taking the focus."""

    category = "windows"

    def __init__(self) -> None:
        integer = {"type": "integer", "min": -20000, "max": 20000}
        super().__init__("window_move", "Move or resize a window, or send it to a monitor (1-based), optionally maximized.",
                         Risk.REVERSIBLE,
                         {"target": {"required": True, "type": "string", "max_length": 120},
                          "monitor": {"type": "integer", "min": 1, "max": 8}, "maximize": {"type": "boolean"},
                          "x": integer, "y": integer, "width": {"type": "integer", "min": 100, "max": 20000},
                          "height": {"type": "integer", "min": 100, "max": 20000}})

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Mover ventanas")
        found = await asyncio.to_thread(find_windows, arguments["target"])
        if not found:
            return ToolResult(f"No encuentro ninguna ventana de {arguments['target']}.", ok=False)
        hwnd, title, _ = found[0]
        return await asyncio.to_thread(self._move, hwnd, title, dict(arguments))

    @staticmethod
    def _move(hwnd: int, title: str, arguments: dict[str, Any]) -> ToolResult:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415

        dpi_aware()
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        x, y = arguments.get("x", left), arguments.get("y", top)
        width, height = arguments.get("width", right - left), arguments.get("height", bottom - top)
        if arguments.get("monitor"):
            screens = monitors()
            if arguments["monitor"] > len(screens):
                return ToolResult(f"Solo hay {len(screens)} monitor(es), señor.", ok=False)
            wl, wt, wr, wb = screens[arguments["monitor"] - 1]["work"]
            width, height = min(width, wr - wl), min(height, wb - wt)
            x, y = wl + (wr - wl - width) // 2, wt + (wb - wt - height) // 2
        rect = _place(hwnd, x, y, width, height)
        if arguments.get("maximize"):
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        # Verified against what Windows reports, not what was asked (DPI and min sizes can differ).
        moved = abs(rect[0] - x) <= 16 and abs(rect[1] - y) <= 16
        return ToolResult(f"He colocado {title}." if moved else f"Windows no ha movido {title} donde pedí.",
                          {"hwnd": hwnd, "rect": rect}, ok=moved, verification={"rect": rect})


class WindowLayoutTool(DesktopTool):
    """Save and restore where every window is (by process and title), across monitors."""

    category = "windows"

    def __init__(self, path: Path) -> None:
        super().__init__("window_layout", "Save, restore or list named desktop window layouts.", Risk.REVERSIBLE,
                         {"action": {"required": True, "type": "string", "enum": ["save", "restore", "list"]},
                          "name": {"type": "string", "max_length": 60}})
        self.path = path

    def _load(self) -> dict[str, list[dict[str, Any]]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Las disposiciones de ventanas")
        return await asyncio.to_thread(self._run, arguments["action"], _norm(arguments.get("name") or "principal"))

    def _run(self, action: str, name: str) -> ToolResult:
        import win32gui  # noqa: PLC0415

        dpi_aware()
        layouts = self._load()
        if action == "list":
            return ToolResult(f"Tengo {len(layouts)} disposición(es): {', '.join(layouts) or 'ninguna'}.", {"layouts": sorted(layouts)})
        open_now = _windows()
        names = _window_process_names(open_now)
        if action == "save":
            rows = []
            for hwnd, title, pid in open_now:
                try:
                    flags, show, _, _, rect = win32gui.GetWindowPlacement(hwnd)
                except win32gui.error:  # closed since it was listed
                    continue
                rows.append({"process": names.get(pid, ""), "title": title, "show": show, "rect": list(rect)})
            layouts[name] = rows
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(layouts, ensure_ascii=False, indent=1), encoding="utf-8")
            return ToolResult(f"Disposición {name} guardada con {len(rows)} ventanas.", {"windows": len(rows)})
        saved = layouts.get(name)
        if saved is None:
            return ToolResult(f"No tengo ninguna disposición llamada {name}.", ok=False)
        open_windows = [(hwnd, title, names.get(pid, "")) for hwnd, title, pid in open_now]
        restored = 0
        for row in saved:
            # Same process and title first; a document title changes, so the process alone is the fallback.
            match = next((w for w in open_windows if w[2] == row["process"] and w[1] == row["title"]), None) \
                or next((w for w in open_windows if w[2] == row["process"]), None)
            if match is None:
                continue
            open_windows.remove(match)
            try:
                _, show, _, _, rect = win32gui.GetWindowPlacement(match[0])
                if (show, list(rect)) != (row["show"], row["rect"]):  # a window already in place is left alone (no flicker, no focus change)
                    win32gui.SetWindowPlacement(match[0], (0, row["show"], (-1, -1), (-1, -1), tuple(row["rect"])))
                restored += 1
            except Exception:  # noqa: BLE001 - elevated windows refuse; the rest still move
                continue
        return ToolResult(f"He restaurado {restored} de {len(saved)} ventanas de {name}.", {"restored": restored, "saved": len(saved)},
                          ok=restored > 0, verification={"restored": restored})


# -- system administration (read-only) ----------------------------------------------

class ServicesTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("services_list", "List Windows services, filtered by name or status.", Risk.READ_ONLY,
                         {"query": {"type": "string", "max_length": 80},
                          "status": {"type": "string", "enum": ["running", "stopped"]}})

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Los servicios")
        rows = await asyncio.to_thread(self._services, _norm(arguments.get("query") or ""), arguments.get("status"))
        running = sum(1 for row in rows if row["status"] == "running")
        return ToolResult(f"{len(rows)} servicio(s), {running} en ejecución.", {"services": rows[:200]})

    @staticmethod
    def _services(query: str, status: Optional[str]) -> list[dict[str, Any]]:
        import psutil  # noqa: PLC0415

        rows = []
        for service in psutil.win_service_iter():
            try:
                info = service.as_dict()
            except Exception:  # noqa: BLE001 - a service can vanish or deny access mid-iteration
                continue
            if query and query not in _norm(info["name"]) and query not in _norm(info.get("display_name") or ""):
                continue
            if status and info["status"] != status:
                continue
            rows.append({"name": info["name"], "display_name": info.get("display_name"), "status": info["status"],
                         "start_type": info.get("start_type"), "pid": info.get("pid")})
        return rows


def startup_entries() -> list[dict[str, str]]:
    import winreg  # noqa: PLC0415

    rows = []
    for hive, label in ((winreg.HKEY_CURRENT_USER, "usuario"), (winreg.HKEY_LOCAL_MACHINE, "equipo")):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run") as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    name, command, _ = winreg.EnumValue(key, index)
                    rows.append({"name": name, "command": str(command)[:300], "scope": label})
        except OSError:
            continue
    folder = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if folder.is_dir():
        rows += [{"name": item.stem, "command": str(item), "scope": "carpeta de inicio"} for item in folder.iterdir() if item.suffix != ".ini"]
    return rows


class StartupAppsTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("startup_apps", "List the applications that start with Windows.", Risk.READ_ONLY)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Las aplicaciones de inicio")
        rows = await asyncio.to_thread(startup_entries)
        return ToolResult(f"{len(rows)} aplicaciones arrancan con Windows: {', '.join(r['name'] for r in rows[:6])}.", {"startup": rows})


class EventLogTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("event_log", "Read recent errors and warnings from the Windows event log.", Risk.READ_ONLY,
                         {"log": {"type": "string", "enum": ["System", "Application"]},
                          "limit": {"type": "integer", "min": 1, "max": 50}}, timeout=20.0)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("El registro de eventos")
        rows = await asyncio.to_thread(self._read, arguments.get("log") or "System", arguments.get("limit") or 10)
        if not rows:
            return ToolResult("No hay errores ni avisos recientes en el registro.", {"events": []})
        last = rows[0]
        return ToolResult(f"{len(rows)} errores o avisos recientes. El último, de {last['source']}: {last['message'][:160]}", {"events": rows})

    @staticmethod
    def _read(log: str, limit: int) -> list[dict[str, Any]]:
        import win32evtlog  # noqa: PLC0415
        import win32evtlogutil  # noqa: PLC0415

        handle = win32evtlog.OpenEventLog(None, log)
        rows: list[dict[str, Any]] = []
        try:
            flags = win32evtlog.EVENTLOG_BACKWARDS_READ | win32evtlog.EVENTLOG_SEQUENTIAL_READ
            scanned = 0
            while len(rows) < limit and scanned < 2000:
                batch = win32evtlog.ReadEventLog(handle, flags, 0)
                if not batch:
                    break
                for event in batch:
                    scanned += 1
                    if event.EventType not in (win32evtlog.EVENTLOG_ERROR_TYPE, win32evtlog.EVENTLOG_WARNING_TYPE):
                        continue
                    try:
                        message = win32evtlogutil.SafeFormatMessage(event, log)
                    except Exception:  # noqa: BLE001 - message DLL missing: keep the raw inserts
                        message = " ".join(event.StringInserts or ())
                    rows.append({"time": event.TimeGenerated.Format("%Y-%m-%d %H:%M:%S"), "source": event.SourceName,
                                 "id": event.EventID & 0xFFFF, "level": "error" if event.EventType == win32evtlog.EVENTLOG_ERROR_TYPE else "warning",
                                 "message": " ".join(message.split())[:400]})
                    if len(rows) >= limit:
                        break
        finally:
            win32evtlog.CloseEventLog(handle)
        return rows


class DiskUsageTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("disk_usage", "Report free and used space on every drive.", Risk.READ_ONLY)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        import psutil  # noqa: PLC0415

        rows = []
        for part in psutil.disk_partitions(all=False):
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except OSError:  # an empty card reader
                continue
            rows.append({"drive": part.device, "total_gb": round(usage.total / 2**30, 1), "free_gb": round(usage.free / 2**30, 1), "percent": usage.percent})
        text = "; ".join(f"{r['drive']} al {r['percent']:.0f} por ciento, {r['free_gb']:.0f} gigas libres" for r in rows)
        return ToolResult(text + "." if rows else "No he podido leer los discos.", {"disks": rows}, ok=bool(rows))


class NetworkConnectionsTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("network_connections", "List processes with open network connections.", Risk.READ_ONLY)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        rows = await asyncio.to_thread(self._connections)
        top = ", ".join(f"{r['process']} ({r['connections']})" for r in rows[:5])
        return ToolResult(f"{len(rows)} procesos con conexiones abiertas: {top}.", {"connections": rows[:60]})

    @staticmethod
    def _connections() -> list[dict[str, Any]]:
        import psutil  # noqa: PLC0415

        names, counts, remotes = _process_names(), {}, {}
        for conn in psutil.net_connections(kind="inet"):
            if conn.status != "ESTABLISHED" or not conn.raddr or conn.raddr.ip.startswith("127."):
                continue
            name = names.get(conn.pid or 0, "?")
            counts[name] = counts.get(name, 0) + 1
            remotes.setdefault(name, set()).add(conn.raddr.ip)
        return sorted(({"process": n, "connections": c, "remote_hosts": len(remotes[n])} for n, c in counts.items()),
                      key=lambda row: -row["connections"])


def audio_devices() -> list[dict[str, Any]]:
    """Active playback and recording endpoints (pycaw over Core Audio)."""
    from pycaw.pycaw import AudioUtilities  # noqa: PLC0415

    rows = []
    for device in AudioUtilities.GetAllDevices():
        if str(device.state).endswith("Active"):
            flow = "output" if str(device.id).startswith("{0.0.0.") else "input"  # endpoint id prefix: 0.0.0 render, 0.0.1 capture
            rows.append({"name": device.FriendlyName, "flow": flow, "id": device.id})
    return rows


class AudioDevicesTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("audio_devices", "List active speakers and microphones.", Risk.READ_ONLY)

    def available(self) -> tuple[bool, str]:
        try:
            import pycaw  # noqa: F401, PLC0415
        except ImportError:
            return False, "pycaw no está instalado"
        return True, ""

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        try:
            rows = await asyncio.to_thread(audio_devices)
        except ImportError:
            return ToolResult("No puedo listar el audio sin pycaw instalado.", ok=False)
        outputs = [r["name"] for r in rows if r["flow"] == "output"]
        inputs = [r["name"] for r in rows if r["flow"] == "input"]
        return ToolResult(f"Salidas: {', '.join(outputs) or 'ninguna'}. Micrófonos: {', '.join(inputs) or 'ninguno'}.", {"devices": rows})


# -- files --------------------------------------------------------------------------

class FileInfoTool(_FileTool):
    category = "files"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("file_info", "Size, dates and type of a file or folder.", Risk.READ_ONLY, {"path": {"required": True, **_STR}}, **kwargs)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        path = self._path(arguments["path"])
        try:
            stat = path.stat()
        except OSError:
            return ToolResult(f"No existe {path.name}.", ok=False)
        modified = datetime.datetime.fromtimestamp(stat.st_mtime)
        data = {"path": str(path), "is_dir": path.is_dir(), "bytes": stat.st_size, "modified": modified.isoformat(timespec="seconds"),
                "created": datetime.datetime.fromtimestamp(stat.st_ctime).isoformat(timespec="seconds"), "suffix": path.suffix}
        kind = "carpeta" if path.is_dir() else f"archivo de {stat.st_size / 1024:.0f} KB"
        return ToolResult(f"{path.name} es {'una ' if path.is_dir() else 'un '}{kind}, modificado el {modified:%d/%m/%Y a las %H:%M}.", data)


class ArchiveTool(_FileTool):
    """Zip a file/folder or extract a zip; both ends must be inside an authorized scope to run unasked."""

    category = "files"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("archive", "Create a .zip from a file or folder, or extract one.", Risk.MEDIUM,
                         {"action": {"required": True, "type": "string", "enum": ["create", "extract"]},
                          "source": {"required": True, **_STR}, "destination": _STR}, timeout=300.0, **kwargs)

    def _ends(self, arguments: Mapping[str, Any]) -> tuple[Path, Path]:
        source = self._path(arguments["source"])
        if arguments.get("destination"):
            return source, self._path(arguments["destination"])
        return source, source.with_suffix(".zip") if arguments["action"] == "create" else source.with_suffix("")

    def scope_paths(self, arguments: Mapping[str, Any]) -> list[str]:
        return [str(path) for path in self._ends(arguments)]

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"{'comprimir' if arguments['action'] == 'create' else 'extraer'} {arguments['source']}"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        source, destination = self._ends(arguments)
        if not source.exists():
            return ToolResult(f"No existe {source.name}.", ok=False)
        if destination.exists():
            return ToolResult(f"Ya existe {destination.name}; no lo sobrescribo.", ok=False)
        count = await asyncio.to_thread(self._create if arguments["action"] == "create" else self._extract, source, destination)
        return ToolResult(f"Hecho: {destination.name}, {count} elemento(s).", {"path": str(destination), "entries": count},
                          verification={"exists": destination.exists()})

    @staticmethod
    def _create(source: Path, destination: Path) -> int:
        files = [source] if source.is_file() else [p for p in source.rglob("*") if p.is_file()]
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in files:
                archive.write(file, file.name if source.is_file() else file.relative_to(source))
        return len(files)

    @staticmethod
    def _extract(source: Path, destination: Path) -> int:
        with zipfile.ZipFile(source) as archive:
            root = destination.resolve()
            for member in archive.namelist():  # zip-slip: no entry may land outside the destination
                if not (root / member).resolve().is_relative_to(root):
                    raise ValueError(f"entrada insegura en el zip: {member}")
            archive.extractall(destination)
            return len(archive.namelist())


def duplicate_groups(root: Path, limit: int = 50, max_files: int = 20000) -> list[list[str]]:
    """Files with identical content under *root*: grouped by size first, hashed only on a size tie."""
    by_size: dict[int, list[Path]] = {}
    for index, path in enumerate(p for p in root.rglob("*") if p.is_file()):
        if index >= max_files:
            break
        try:
            by_size.setdefault(path.stat().st_size, []).append(path)
        except OSError:
            continue
    groups: list[list[str]] = []
    for size, paths in by_size.items():
        if size == 0 or len(paths) < 2:
            continue
        by_hash: dict[str, list[str]] = {}
        for path in paths:
            try:
                with path.open("rb") as handle:
                    by_hash.setdefault(hashlib.file_digest(handle, "sha256").hexdigest(), []).append(str(path))
            except OSError:
                continue
        groups += [sorted(group) for group in by_hash.values() if len(group) > 1]
        if len(groups) >= limit:
            break
    return groups[:limit]


class DuplicatesTool(_FileTool):
    category = "files"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("file_duplicates", "Find files with identical content under a folder.", Risk.READ_ONLY,
                         {"root": {"required": True, **_STR}}, timeout=120.0, **kwargs)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        root = self._path(arguments["root"])
        if not root.is_dir():
            return ToolResult(f"No existe la carpeta {root.name}.", ok=False)
        groups = await asyncio.to_thread(duplicate_groups, root)
        return ToolResult(f"He encontrado {len(groups)} grupo(s) de archivos duplicados en {root.name}.", {"groups": groups})


_KINDS = {"Imágenes": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".heic"},
          "Documentos": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".odt", ".csv"},
          "Vídeo": {".mp4", ".mkv", ".mov", ".avi", ".webm"}, "Audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg"},
          "Comprimidos": {".zip", ".rar", ".7z", ".tar", ".gz"}, "Instaladores": {".exe", ".msi", ".msix"}}


class OrganizeDirectoryTool(_FileTool):
    """Sort a folder's loose files into subfolders by type. Every run writes a manifest so it can be undone."""

    category = "files"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__("directory_organize", "Sort loose files in a folder into subfolders by type; dry_run previews, undo reverts the last run.",
                         Risk.MEDIUM, {"path": {"required": True, **_STR}, "dry_run": {"type": "boolean"}, "undo": {"type": "boolean"}},
                         timeout=120.0, **kwargs)

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.READ_ONLY if arguments.get("dry_run") else Risk.MEDIUM

    def scope_paths(self, arguments: Mapping[str, Any]) -> list[str]:
        return [str(self._path(arguments["path"]))]

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"reorganizar los archivos de {arguments['path']} en subcarpetas"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        root = self._path(arguments["path"])
        if not root.is_dir():
            return ToolResult(f"No existe la carpeta {root.name}.", ok=False)
        return await asyncio.to_thread(self._undo if arguments.get("undo") else self._organize, root, bool(arguments.get("dry_run")))

    def _manifest(self, root: Path) -> Path:
        return self.backup_dir / f"organize-{hashlib.sha256(str(root).encode()).hexdigest()[:12]}.json"

    def _organize(self, root: Path, dry_run: bool) -> ToolResult:
        moves = []
        for file in sorted(p for p in root.iterdir() if p.is_file() and not p.name.startswith(".")):
            folder = next((name for name, suffixes in _KINDS.items() if file.suffix.lower() in suffixes), None)
            if folder and not (root / folder / file.name).exists():  # never overwrite: a name clash stays where it is
                moves.append((str(file), str(root / folder / file.name)))
        if dry_run:
            return ToolResult(f"Movería {len(moves)} archivo(s) en {root.name}.", {"moves": moves})
        for source, target in moves:
            Path(target).parent.mkdir(exist_ok=True)
            shutil.move(source, target)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._manifest(root).write_text(json.dumps(moves), encoding="utf-8")
        return ToolResult(f"He ordenado {len(moves)} archivo(s) en {root.name}.", {"moves": moves}, verification={"moved": len(moves)})

    def _undo(self, root: Path, _: bool) -> ToolResult:
        try:
            moves = json.loads(self._manifest(root).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ToolResult(f"No tengo ninguna reorganización que deshacer en {root.name}.", ok=False)
        restored = 0
        for source, target in moves:
            if Path(target).exists() and not Path(source).exists():
                shutil.move(target, source)
                restored += 1
        self._manifest(root).unlink(missing_ok=True)
        return ToolResult(f"He devuelto {restored} archivo(s) a su sitio.", {"restored": restored})


def build_system_tools(*, files: Mapping[str, Any], data_dir: Path) -> list[Tool]:
    """Every C02 tool; *files* are the collaborators the desktop file tools already use."""
    return [InstalledAppsTool(), MonitorsTool(), WindowMoveTool(), WindowLayoutTool(data_dir / "window-layouts.json"),
            ServicesTool(), StartupAppsTool(), EventLogTool(), DiskUsageTool(), NetworkConnectionsTool(), AudioDevicesTool(),
            FileInfoTool(**files), ArchiveTool(**files), DuplicatesTool(**files), OrganizeDirectoryTool(**files)]
