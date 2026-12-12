"""Hardware, radios and power through the operating system's own interfaces (control plane V2, phase D).

Brightness uses WMI for the built-in panel and DDC/CI (dxva2) for external monitors; Bluetooth and Wi-Fi use the
Windows.Devices.Radios API; power plans use ``powercfg``; lock, sleep and shutdown use user32 / powrprof /
``shutdown.exe``. Nothing here needs elevation, a screenshot or the foreground. What a driver does not support is
reported as unsupported, never simulated; every change is read back and returned as ``verification``.
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping, Optional

from jarvis.core.contracts import TurnContext

from .desktop import _IS_WINDOWS, DesktopTool, _norm, _windows_only, gpu_status
from .gateway import Risk, Tool, ToolResult

_NO_WINDOW = 0x08000000


def _ps(script: str, timeout: float = 20.0, **env: str) -> tuple[int, str]:
    """Windows PowerShell 5.1 (it projects WinRT and CIM without modules); values travel in the environment, never in the script."""
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, timeout=timeout,
                              env={**os.environ, **env}, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return -1, ""
    return done.returncode, done.stdout.decode("oem", "replace").strip()


def _oem(argv: list[str], timeout: float = 15.0) -> tuple[int, str]:
    """A console tool's output, decoded with the console code page it writes in."""
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return -1, ""
    return done.returncode, done.stdout.decode("oem", "replace")


# -- brightness -----------------------------------------------------------------------

class _PhysicalMonitor(ctypes.Structure):
    _fields_ = [("handle", ctypes.c_void_p), ("description", ctypes.c_wchar * 128)]


def _ddc(level: Optional[int] = None) -> list[dict[str, Any]]:
    """External monitors that answer DDC/CI: read (and optionally set) their brightness. Empty when none supports it."""
    import win32api  # noqa: PLC0415

    dxva2, rows = ctypes.windll.dxva2, []
    for monitor, _, _ in win32api.EnumDisplayMonitors():
        count = ctypes.c_ulong()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(int(monitor), ctypes.byref(count)) or not count.value:
            continue
        physical = (_PhysicalMonitor * count.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(int(monitor), count.value, physical):
            continue
        try:
            for item in physical:
                low, current, high = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
                if not dxva2.GetMonitorBrightness(item.handle, ctypes.byref(low), ctypes.byref(current), ctypes.byref(high)) or high.value <= low.value:
                    continue  # no DDC/CI on this cable, dock or panel
                if level is not None:
                    dxva2.SetMonitorBrightness(item.handle, low.value + round((high.value - low.value) * level / 100))
                    dxva2.GetMonitorBrightness(item.handle, ctypes.byref(low), ctypes.byref(current), ctypes.byref(high))
                rows.append({"monitor": item.description, "kind": "external", "level": round(100 * (current.value - low.value) / (high.value - low.value))})
        finally:
            dxva2.DestroyPhysicalMonitors(count.value, physical)
    return rows


_WMI_GET = "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | Select-Object -First 1).CurrentBrightness"
_WMI_SET = ("Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1 | "
            "Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{Timeout=[uint32]1;Brightness=[byte]$env:JARVIS_LEVEL} | Out-Null")


def brightness(level: Optional[int] = None) -> list[dict[str, Any]]:
    """Every display whose brightness the OS can drive, after applying *level* (0-100) when given."""
    rows = []
    if level is not None:
        _ps(_WMI_SET, JARVIS_LEVEL=str(level))
    code, out = _ps(_WMI_GET)
    if code == 0 and out.isdigit():
        rows.append({"monitor": "pantalla integrada", "kind": "internal", "level": int(out)})
    return rows + _ddc(level)


class BrightnessTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("brightness", "Read or set the screen brightness (built-in panel, and external monitors that support DDC/CI).",
                         Risk.REVERSIBLE, {"action": {"type": "string", "enum": ["get", "set"]}, "level": {"type": "integer", "min": 0, "max": 100}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.REVERSIBLE if arguments.get("action") == "set" or arguments.get("level") is not None else Risk.READ_ONLY

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("El brillo")
        level = arguments.get("level") if arguments.get("action") != "get" else None
        if arguments.get("action") == "set" and level is None:
            return ToolResult("¿A qué nivel, señor?", ok=False)
        rows = await asyncio.to_thread(brightness, level)
        if not rows:
            return ToolResult("Ninguna pantalla de este equipo permite controlar el brillo por software.", {"displays": [], "supported": False}, ok=False)
        spoken = "; ".join(f"{row['monitor']} al {row['level']} por ciento" for row in rows)
        if level is None:
            return ToolResult(f"Brillo: {spoken}.", {"displays": rows, "supported": True})
        reached = all(abs(row["level"] - level) <= 3 for row in rows)  # panels round to their own steps
        return ToolResult(f"Brillo: {spoken}." if reached else f"He pedido {level} por ciento, pero queda en: {spoken}.",
                          {"displays": rows, "supported": True}, ok=reached, verification={"read_back": [row["level"] for row in rows]})


# -- radios ---------------------------------------------------------------------------

_RADIOS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($op, $type) { $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $task.Wait(15000) | Out-Null; $task.Result }
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
if ($env:JARVIS_RADIO_STATE) {
  $access = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
  foreach ($radio in $radios) { if ("$($radio.Kind)" -eq $env:JARVIS_RADIO_KIND) {
    $result = Await ($radio.SetStateAsync([Windows.Devices.Radios.RadioState]$env:JARVIS_RADIO_STATE)) ([Windows.Devices.Radios.RadioAccessStatus])
    "ACCESS|$access|$result" } }
  $radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
}
$radios | ForEach-Object { "RADIO|$($_.Kind)|$($_.Name)|$($_.State)" }
"""
_RADIO_KINDS = {"bluetooth": "Bluetooth", "wifi": "WiFi"}


def radios(kind: str = "", state: str = "") -> tuple[list[dict[str, str]], str]:
    """(radios, access): the Bluetooth and Wi-Fi radios, after switching *kind* to *state* (On/Off) when given."""
    env = {"JARVIS_RADIO_KIND": _RADIO_KINDS[kind], "JARVIS_RADIO_STATE": state} if kind and state else {}
    _code, out = _ps(_RADIOS, timeout=40.0, **env)
    rows, access = [], ""
    for line in out.splitlines():
        parts = line.strip().split("|")
        if parts[0] == "RADIO" and len(parts) == 4:
            rows.append({"kind": parts[1], "name": parts[2], "state": parts[3]})
        elif parts[0] == "ACCESS":
            access = parts[-1]
    return rows, access


class RadioTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("radio", "Bluetooth and Wi-Fi radios: status, or switch one on or off.", Risk.REVERSIBLE,
                         {"action": {"required": True, "type": "string", "enum": ["status", "on", "off"]},
                          "kind": {"type": "string", "enum": ["bluetooth", "wifi"]}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        # Switching a radio off can cut Jarvis's own cloud models, the remote channel and the owner's headset:
        # the owner may, unattended callers may not.
        return {"status": Risk.READ_ONLY, "off": Risk.MEDIUM}.get(arguments.get("action", ""), Risk.REVERSIBLE)

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"apagar {'el Bluetooth' if arguments.get('kind') == 'bluetooth' else 'el Wi-Fi'}"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Las radios")
        action, kind = arguments["action"], arguments.get("kind") or ""
        if action != "status" and not kind:
            return ToolResult("¿Bluetooth o Wi-Fi, señor?", ok=False)
        wanted = {"on": "On", "off": "Off"}.get(action, "")
        rows, access = await asyncio.to_thread(radios, kind if wanted else "", wanted)
        if not rows:
            return ToolResult("Este equipo no expone ninguna radio que pueda controlar.", {"radios": [], "supported": False}, ok=False)
        spoken = ", ".join(f"{row['name']} {'encendido' if row['state'] == 'On' else 'apagado'}" for row in rows)
        if not wanted:
            return ToolResult(f"{spoken}.", {"radios": rows, "supported": True})
        target = next((row for row in rows if row["kind"] == _RADIO_KINDS[kind]), None)
        if target is None:
            return ToolResult(f"Este equipo no tiene radio {kind}.", {"radios": rows}, ok=False)
        ok = target["state"] == wanted
        return ToolResult(f"{spoken}." if ok else f"Windows no me ha dejado cambiar {target['name']} ({access or 'sin respuesta'}).",
                          {"radios": rows, "access": access}, ok=ok, verification={"state": target["state"]})


# -- network --------------------------------------------------------------------------

def network_status() -> dict[str, Any]:
    import psutil  # noqa: PLC0415

    stats, addresses = psutil.net_if_stats(), psutil.net_if_addrs()
    adapters = [{"name": name, "up": stat.isup, "speed_mbps": stat.speed,
                 "ipv4": next((a.address for a in addresses.get(name, []) if getattr(a.family, "name", "") == "AF_INET"), "")}
                for name, stat in stats.items() if "loopback" not in name.lower()]
    wifi: dict[str, Any] = {}
    code, out = _oem(["netsh", "wlan", "show", "interfaces"])
    if code == 0:  # labels are localized; SSID, BSSID and the percentage are not
        ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.MULTILINE)
        signal = re.search(r":\s*(\d{1,3})%", out)
        wifi = {"ssid": ssid.group(1).strip() if ssid else "", "signal_percent": int(signal.group(1)) if signal else None,
                "connected": bool(ssid)}
    return {"adapters": adapters, "wifi": wifi}


class NetworkStatusTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("network_status", "Network adapters, their addresses, and the Wi-Fi network and signal.", Risk.READ_ONLY)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        status = await asyncio.to_thread(network_status)
        up = [a for a in status["adapters"] if a["up"] and a["ipv4"]]
        wifi = status["wifi"]
        spoken = f"{len(up)} adaptador(es) con conexión" + (f"; Wi-Fi {wifi['ssid']} al {wifi['signal_percent']} por ciento" if wifi.get("connected") else "")
        return ToolResult(f"{spoken}.", status, ok=bool(status["adapters"]))


# -- power ----------------------------------------------------------------------------

_PLAN = re.compile(r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\s+\((.+?)\)\s*(\*)?", re.IGNORECASE)


def power_plans() -> list[dict[str, Any]]:
    _code, out = _oem(["powercfg", "/list"])
    return [{"guid": guid, "name": name, "active": bool(star)} for guid, name, star in _PLAN.findall(out)]


class PowerPlanTool(DesktopTool):
    category = "power"

    def __init__(self, seen_path: Optional[Path] = None) -> None:
        super().__init__("power_plan", "List the Windows power plans or activate one by name.", Risk.REVERSIBLE,
                         {"action": {"type": "string", "enum": ["list", "set"]}, "name": {"type": "string", "max_length": 80}})
        self._seen_path = seen_path

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.REVERSIBLE if arguments.get("action") == "set" else Risk.READ_ONLY

    def _plans(self) -> list[dict[str, Any]]:
        """Listed plans plus the ones seen before. On Modern Standby PCs `powercfg /list` hides a custom plan while
        Balanced is active, although it can still be activated by GUID: without this the way back would be lost."""
        plans = power_plans()
        seen: dict[str, str] = {}
        if self._seen_path is not None:
            try:
                seen = dict(json.loads(self._seen_path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                seen = {}
            merged = {**seen, **{p["guid"]: p["name"] for p in plans}}
            if merged != seen:
                try:
                    self._seen_path.parent.mkdir(parents=True, exist_ok=True)
                    self._seen_path.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
        listed = {p["guid"] for p in plans}
        return plans + [{"guid": guid, "name": name, "active": False} for guid, name in seen.items() if guid not in listed]

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Los planes de energía")
        plans = await asyncio.to_thread(self._plans)
        if arguments.get("action") != "set":
            active = next((p["name"] for p in plans if p["active"]), "ninguno")
            return ToolResult(f"Plan activo: {active}. Disponibles: {', '.join(p['name'] for p in plans)}.", {"plans": plans}, ok=bool(plans))
        wanted = _norm(arguments.get("name") or "")
        plan = next((p for p in plans if wanted and wanted in _norm(p["name"])), None)
        if plan is None:
            return ToolResult(f"No hay ningún plan de energía llamado {arguments.get('name')}.", {"plans": plans}, ok=False)
        code, _ = await asyncio.to_thread(_oem, ["powercfg", "/setactive", plan["guid"]])
        active = next((p for p in await asyncio.to_thread(power_plans) if p["active"]), None)
        ok = code == 0 and active is not None and active["guid"] == plan["guid"]
        return ToolResult(f"Plan de energía: {plan['name']}." if ok else f"Windows no ha activado {plan['name']}.",
                          {"active": active}, ok=ok, verification={"active": active["name"] if active else None})


class BatteryTool(DesktopTool):
    category = "power"

    def __init__(self) -> None:
        super().__init__("battery_status", "Battery charge, whether it is plugged in, and the time left.", Risk.READ_ONLY)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        import psutil  # noqa: PLC0415

        battery = psutil.sensors_battery()
        if battery is None:
            return ToolResult("Este equipo no tiene batería.", {"present": False})
        minutes = None if battery.secsleft is None or battery.secsleft < 0 else round(battery.secsleft / 60)
        say = f"Batería al {round(battery.percent)} por ciento, {'enchufado' if battery.power_plugged else 'con batería'}"
        return ToolResult(say + (f", quedan unos {minutes} minutos." if minutes else "."),
                          {"present": True, "percent": battery.percent, "plugged": bool(battery.power_plugged), "minutes_left": minutes})


_POWER_SAY = {"lock": "bloquear la sesión", "sleep": "suspender el equipo", "hibernate": "hibernar el equipo",
              "restart": "reiniciar el equipo", "shutdown": "apagar el equipo", "cancel": "cancelar el apagado pendiente"}


def power_action(action: str, delay: int) -> bool:
    if action == "lock":
        return bool(ctypes.windll.user32.LockWorkStation())
    if action in ("sleep", "hibernate"):
        return bool(ctypes.windll.powrprof.SetSuspendState(action == "hibernate", False, False))
    argv = {"restart": ["shutdown", "/r", "/t", str(delay)], "shutdown": ["shutdown", "/s", "/t", str(delay)], "cancel": ["shutdown", "/a"]}[action]
    return _oem(argv)[0] == 0


class PowerActionTool(DesktopTool):
    """Lock runs at once; sleep and hibernate are the owner's to ask; restart and shutdown are confirmed every time
    and are scheduled with a delay, so «cancel» still works after the «sí»."""

    category = "power"

    def __init__(self, act: Any = power_action) -> None:
        super().__init__("power_action", "Lock the session, sleep, hibernate, restart or shut down the PC, or cancel a pending shutdown.",
                         Risk.HIGH_RISK, {"action": {"required": True, "type": "string", "enum": sorted(_POWER_SAY)},
                                          "delay_seconds": {"type": "integer", "min": 10, "max": 3600}})
        self._act = act

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return {"lock": Risk.REVERSIBLE, "cancel": Risk.REVERSIBLE, "sleep": Risk.MEDIUM, "hibernate": Risk.MEDIUM}.get(
            arguments.get("action", ""), Risk.HIGH_RISK)

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return _POWER_SAY.get(arguments.get("action", ""), "cambiar el estado de energía")

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("El control de energía")
        action, delay = arguments["action"], arguments.get("delay_seconds") or 30
        done = await asyncio.to_thread(self._act, action, delay)
        if not done:
            return ToolResult(f"Windows no me ha dejado {_POWER_SAY[action]}.", ok=False)
        if action in ("restart", "shutdown"):
            return ToolResult(f"Voy a {_POWER_SAY[action]} en {delay} segundos. Diga «cancela el apagado» para evitarlo.", {"delay_seconds": delay})
        return ToolResult(f"Hecho: {_POWER_SAY[action]}.")


# -- audio ----------------------------------------------------------------------------

def app_volumes(app: str = "", level: Optional[int] = None, mute: Optional[bool] = None) -> list[dict[str, Any]]:
    """Per-application audio sessions (Core Audio), after applying *level*/*mute* to those whose process matches *app*."""
    from pycaw.pycaw import AudioUtilities  # noqa: PLC0415

    rows, wanted = [], _norm(app)
    for session in AudioUtilities.GetAllSessions():
        name = session.Process.name() if session.Process else "Sonidos del sistema"
        volume = session.SimpleAudioVolume
        match = bool(wanted) and wanted in _norm(name)
        if match and level is not None:
            volume.SetMasterVolume(level / 100, None)
        if match and mute is not None:
            volume.SetMute(int(mute), None)
        rows.append({"app": name, "level": round(volume.GetMasterVolume() * 100), "muted": bool(volume.GetMute()), "matched": match})
    return rows


class AppVolumeTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("audio_app_volume", "List what each application's volume is, or set or mute one application's volume.",
                         Risk.REVERSIBLE, {"app": {"type": "string", "max_length": 80}, "level": {"type": "integer", "min": 0, "max": 100},
                                           "mute": {"type": "boolean"}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.READ_ONLY if arguments.get("level") is None and arguments.get("mute") is None else Risk.REVERSIBLE

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        app, level, mute = arguments.get("app") or "", arguments.get("level"), arguments.get("mute")
        try:
            rows = await asyncio.to_thread(app_volumes, app, level, mute)
        except ImportError:
            return ToolResult("No puedo ver el audio por aplicación sin pycaw instalado.", ok=False)
        if level is None and mute is None:
            return ToolResult(f"{len(rows)} aplicación(es) con audio: " + ", ".join(f"{r['app']} al {r['level']}" for r in rows[:6]) + ".", {"sessions": rows})
        changed = [r for r in rows if r["matched"]]
        if not changed:
            return ToolResult(f"{app or 'Esa aplicación'} no está reproduciendo audio ahora mismo.", {"sessions": rows}, ok=False)
        ok = all((level is None or abs(r["level"] - level) <= 1) and (mute is None or r["muted"] == mute) for r in changed)
        return ToolResult(f"{changed[0]['app']}: volumen {changed[0]['level']}{', silenciado' if changed[0]['muted'] else ''}.",
                          {"sessions": changed}, ok=ok, verification={"read_back": [r["level"] for r in changed]})


class DefaultAudioDeviceTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("audio_default_device", "Make a speaker or microphone the default device, by (part of) its name.", Risk.REVERSIBLE,
                         {"name": {"required": True, "type": "string", "max_length": 120}})

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        from .system import audio_devices  # noqa: PLC0415

        def switch() -> Optional[dict[str, Any]]:
            from pycaw.pycaw import AudioUtilities  # noqa: PLC0415

            wanted = _norm(arguments["name"])
            device = next((d for d in audio_devices() if wanted in _norm(d["name"])), None)
            if device is not None:
                AudioUtilities.SetDefaultDevice(device["id"])
            return device

        try:
            device = await asyncio.to_thread(switch)
        except ImportError:
            return ToolResult("No puedo cambiar el dispositivo de audio sin pycaw instalado.", ok=False)
        except Exception as error:  # noqa: BLE001 - the policy interface is undocumented; say what Windows answered
            return ToolResult(f"Windows no ha cambiado el dispositivo: {str(error)[:120]}", ok=False)
        if device is None:
            return ToolResult(f"No encuentro ningún dispositivo de audio llamado {arguments['name']}.", ok=False)
        return ToolResult(f"{device['name']} es ahora {'la salida' if device['flow'] == 'output' else 'el micrófono'} por defecto.", device)


# -- display --------------------------------------------------------------------------

def display_modes(index: int) -> tuple[dict[str, int], list[dict[str, int]], str]:
    """(current mode, supported modes, device name) of monitor *index* (1-based)."""
    import win32api  # noqa: PLC0415

    handles = win32api.EnumDisplayMonitors()
    device = win32api.GetMonitorInfo(handles[index - 1][0])["Device"]
    def row(mode: Any) -> dict[str, int]:
        return {"width": mode.PelsWidth, "height": mode.PelsHeight, "hz": mode.DisplayFrequency}
    current = row(win32api.EnumDisplaySettings(device, -1))  # ENUM_CURRENT_SETTINGS
    modes, number = [], 0
    while True:
        try:
            modes.append(row(win32api.EnumDisplaySettings(device, number)))
        except win32api.error:
            break
        number += 1
    unique = sorted({(m["width"], m["height"], m["hz"]) for m in modes}, reverse=True)
    return current, [{"width": w, "height": h, "hz": hz} for w, h, hz in unique], device


class DisplayModeTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("display_mode", "A monitor's resolution and refresh rate: current, supported, or change it (until the next sign-in).",
                         Risk.MEDIUM, {"action": {"type": "string", "enum": ["get", "list", "set"]}, "monitor": {"type": "integer", "min": 1, "max": 8},
                                       "width": {"type": "integer", "min": 640, "max": 16384}, "height": {"type": "integer", "min": 480, "max": 16384},
                                       "hz": {"type": "integer", "min": 24, "max": 500}})

    def risk_for(self, arguments: Mapping[str, Any]) -> Risk:
        return Risk.MEDIUM if arguments.get("action") == "set" else Risk.READ_ONLY

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"cambiar la resolución del monitor {arguments.get('monitor') or 1} a {arguments.get('width')} por {arguments.get('height')}"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("La configuración de pantalla")
        index = arguments.get("monitor") or 1
        try:
            current, modes, device = await asyncio.to_thread(display_modes, index)
        except IndexError:
            return ToolResult(f"No hay monitor {index}.", ok=False)
        if arguments.get("action") != "set":
            return ToolResult(f"Monitor {index}: {current['width']} por {current['height']} a {current['hz']} hercios.",
                              {"current": current, "modes": modes[:60] if arguments.get("action") == "list" else []})
        width, height, hz = arguments.get("width"), arguments.get("height"), arguments.get("hz") or current["hz"]
        if {"width": width, "height": height, "hz": hz} not in modes:
            return ToolResult(f"El monitor {index} no admite {width} por {height} a {hz} hercios.", {"current": current}, ok=False)

        def apply() -> int:
            import win32api  # noqa: PLC0415
            import win32con  # noqa: PLC0415

            mode = win32api.EnumDisplaySettings(device, -1)
            mode.PelsWidth, mode.PelsHeight, mode.DisplayFrequency = width, height, hz
            mode.Fields = win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT | win32con.DM_DISPLAYFREQUENCY
            if win32api.ChangeDisplaySettingsEx(device, mode, win32con.CDS_TEST) != win32con.DISP_CHANGE_SUCCESSFUL:
                return -1
            return win32api.ChangeDisplaySettingsEx(device, mode, 0)  # not CDS_UPDATEREGISTRY: a sign-out restores the old mode

        result = await asyncio.to_thread(apply)
        after = (await asyncio.to_thread(display_modes, index))[0]
        ok = result == 0 and (after["width"], after["height"]) == (width, height)
        return ToolResult(f"Monitor {index} a {after['width']} por {after['height']}." if ok else "Windows ha rechazado ese modo de pantalla.",
                          {"current": after}, ok=ok, verification={"read_back": after})


# -- startup applications -------------------------------------------------------------

_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def set_startup_enabled(name: str, enabled: bool) -> Optional[str]:
    """Enable or disable one per-user startup entry the way Task Manager does (the program stays registered). Returns its name."""
    import winreg  # noqa: PLC0415

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as run:
        names = [winreg.EnumValue(run, index)[0] for index in range(winreg.QueryInfoKey(run)[1])]
    entry = next((n for n in names if _norm(name) in _norm(n)), None)
    if entry is None:
        return None
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _APPROVED) as approved:
        winreg.SetValueEx(approved, entry, 0, winreg.REG_BINARY, bytes([2 if enabled else 3]) + bytes(11))
    return entry


class StartupToggleTool(DesktopTool):
    category = "system"

    def __init__(self) -> None:
        super().__init__("startup_app_toggle", "Enable or disable an application that starts with Windows for this user (it stays installed).",
                         Risk.MEDIUM, {"name": {"required": True, "type": "string", "max_length": 120}, "enabled": {"required": True, "type": "boolean"}})

    def describe(self, arguments: Mapping[str, Any]) -> str:
        return f"{'activar' if arguments.get('enabled') else 'desactivar'} {arguments.get('name')} en el inicio de Windows"

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("Las aplicaciones de inicio")
        entry = await asyncio.to_thread(set_startup_enabled, arguments["name"], arguments["enabled"])
        if entry is None:
            return ToolResult(f"{arguments['name']} no está entre sus aplicaciones de inicio (las de todo el equipo necesitan administrador).", ok=False)
        return ToolResult(f"{entry} {'arrancará' if arguments['enabled'] else 'ya no arrancará'} con Windows.", {"name": entry, "enabled": arguments["enabled"]})


# -- hardware health ------------------------------------------------------------------

_DISKS = 'Get-PhysicalDisk | ForEach-Object { "$($_.FriendlyName)|$($_.MediaType)|$($_.HealthStatus)|$($_.Size)" }'
_CPU_TEMP = "(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | Select-Object -First 1).CurrentTemperature"


def hardware_health() -> dict[str, Any]:
    import psutil  # noqa: PLC0415

    _code, out = _ps(_DISKS)
    disks = [{"name": name, "media": media, "health": health, "size_gb": round(int(size) / 1e9) if size.isdigit() else None}
             for name, media, health, size in (line.split("|") for line in out.splitlines() if line.count("|") == 3)]
    code, raw = _ps(_CPU_TEMP)  # tenths of a kelvin; most firmware only answers an elevated caller
    cpu = round(int(raw) / 10 - 273.15, 1) if code == 0 and raw.isdigit() else None
    battery = psutil.sensors_battery()
    return {"disks": disks, "gpu": gpu_status(), "cpu_temperature_c": cpu,
            "cpu_temperature_note": "" if cpu is not None else "el firmware no expone la temperatura de la CPU sin privilegios de administrador",
            "battery_percent": battery.percent if battery else None}


class HardwareHealthTool(DesktopTool):
    category = "hardware"

    def __init__(self) -> None:
        super().__init__("hardware_health", "Disk health, GPU and CPU temperature (where the hardware reports it) and battery.", Risk.READ_ONLY, timeout=60.0)

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        if not _IS_WINDOWS:
            return _windows_only("El estado del hardware")
        health = await asyncio.to_thread(hardware_health)
        unhealthy = [d["name"] for d in health["disks"] if d["health"].lower() != "healthy"]
        parts = [f"{len(health['disks'])} disco(s), " + ("todos sanos" if not unhealthy else f"revise {', '.join(unhealthy)}")]
        gpu = health["gpu"] or {}
        if gpu.get("temperature_c") is not None:
            parts.append(f"GPU a {round(gpu['temperature_c'])} grados")
        parts.append(f"CPU a {health['cpu_temperature_c']} grados" if health["cpu_temperature_c"] is not None else "temperatura de CPU no disponible")
        return ToolResult("; ".join(parts) + ".", health, ok=not unhealthy)


def build_power_tools(data_dir: Optional[Path] = None) -> list[Tool]:
    return [BrightnessTool(), RadioTool(), NetworkStatusTool(), PowerPlanTool(data_dir / "power-plans.json" if data_dir else None), BatteryTool(), PowerActionTool(), AppVolumeTool(),
            DefaultAudioDeviceTool(), DisplayModeTool(), StartupToggleTool(), HardwareHealthTool()]
