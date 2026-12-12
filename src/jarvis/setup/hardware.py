"""Hardware Discovery and Capability Profiler.

``discover`` collects facts about this Windows computer; ``profile`` turns facts into what the
computer can actually run (never nominal VRAM alone: integrated memory, the operating system's
share and what is free right now are all accounted for). ``SIMULATED`` holds named fact sets for
tests; a simulated profile always carries ``"simulated": True``.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from .store import data_dir, now

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# One PowerShell round trip (Windows PowerShell 5.1 ships with every supported Windows). Read-only queries.
_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object {
  $name = $_.Name  # AdapterRAM is 32-bit: the driver's registry value has the real dedicated memory
  $reg = Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' |
    ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DriverDesc -eq $name } | Select-Object -First 1
  $dedicated = if ($reg.'HardwareInformation.qwMemorySize') { [int64]$reg.'HardwareInformation.qwMemorySize' } else { [int64]$_.AdapterRAM }
  [pscustomobject]@{ name = $name; vendor = $_.AdapterCompatibility; driver = $_.DriverVersion; driver_date = "$($_.DriverDate)"; dedicated_bytes = $dedicated; status = $_.Status }
})
$disks = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { [pscustomobject]@{ drive = $_.DeviceID; size_bytes = [int64]$_.Size; free_bytes = [int64]$_.FreeSpace } })
$physical = @(Get-PhysicalDisk | ForEach-Object { [pscustomobject]@{ name = $_.FriendlyName; media = "$($_.MediaType)"; bus = "$($_.BusType)"; size_bytes = [int64]$_.Size } })
$battery = Get-CimInstance Win32_Battery | Select-Object -First 1
Add-Type -AssemblyName System.Windows.Forms
$screens = @([System.Windows.Forms.Screen]::AllScreens | ForEach-Object { [pscustomobject]@{ name = $_.DeviceName; width = $_.Bounds.Width; height = $_.Bounds.Height; primary = $_.Primary } })
$endpoints = @(Get-PnpDevice -Class AudioEndpoint -Status OK | ForEach-Object { [pscustomobject]@{ name = $_.FriendlyName; id = $_.InstanceId } })
$npus = @(Get-PnpDevice -Class ComputeAccelerator -Status OK | ForEach-Object { $_.FriendlyName })
$cameras = if ($env:JARVIS_SCAN_CAMERAS -eq '1') { @(Get-PnpDevice -Class Camera,Image -Status OK | ForEach-Object { $_.FriendlyName }) } else { $null }
$plan = (powercfg /getactivescheme) -replace '.*\((.*)\).*', '$1'
Add-Type -AssemblyName System.Speech
$voices = @((New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { [pscustomobject]@{ name = $_.VoiceInfo.Name; culture = $_.VoiceInfo.Culture.Name; gender = "$($_.VoiceInfo.Gender)" } })
$recognizers = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | ForEach-Object { [pscustomobject]@{ name = $_.Name; culture = $_.Culture.Name } })
[pscustomobject]@{
  cpu = [pscustomobject]@{ name = $cpu.Name.Trim(); cores = $cpu.NumberOfCores; threads = $cpu.NumberOfLogicalProcessors; arch = $env:PROCESSOR_ARCHITECTURE; max_mhz = $cpu.MaxClockSpeed }
  ram_total_bytes = [int64]$cs.TotalPhysicalMemory
  os = [pscustomobject]@{ name = $os.Caption; version = $os.Version; build = $os.BuildNumber; arch = $os.OSArchitecture; locale = (Get-Culture).Name }
  model = "$($cs.Manufacturer) $($cs.Model)"
  gpus = $gpus; disks = $disks; physical_disks = $physical
  battery = if ($battery) { [pscustomobject]@{ present = $true; charge = $battery.EstimatedChargeRemaining; on_ac = ($battery.BatteryStatus -ne 1) } } else { [pscustomobject]@{ present = $false; on_ac = $true } }
  power_plan = "$plan"
  monitors = $screens; audio_endpoints = $endpoints; npus = $npus; cameras = $cameras
  sapi_voices = $voices; sapi_recognizers = $recognizers
} | ConvertTo-Json -Depth 5 -Compress
"""

Runner = Callable[[list[str], float], str]


def _run(argv: list[str], timeout: float, env: Optional[dict[str, str]] = None) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
                              env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _ram_available() -> Optional[int]:
    if sys.platform != "win32":
        return None
    status = _MEMORYSTATUSEX(dwLength=ctypes.sizeof(_MEMORYSTATUSEX))
    return int(status.ullAvailPhys) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None


# IsProcessorFeaturePresent ids (winnt.h)
_FEATURES = {"sse4_2": 38, "avx": 39, "avx2": 40, "avx512f": 41, "arm_neon": 19}


def _instruction_sets() -> list[str]:
    if sys.platform != "win32":
        return []
    present = ctypes.windll.kernel32.IsProcessorFeaturePresent
    return [name for name, ident in _FEATURES.items() if present(ident)]


def _nvidia(run: Runner) -> list[dict[str, Any]]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    out = run([exe, "--query-gpu=name,memory.total,memory.free,driver_version,temperature.gpu", "--format=csv,noheader,nounits"], 8)
    rows = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 5 and parts[1].isdigit():
            rows.append({"name": parts[0], "total_mb": int(parts[1]), "free_mb": int(parts[2]) if parts[2].isdigit() else None,
                         "driver": parts[3], "temperature_c": int(parts[4]) if parts[4].isdigit() else None})
    return rows


def _ollama(base: str = "http://127.0.0.1:11434") -> dict[str, Any]:
    info: dict[str, Any] = {"installed": bool(shutil.which("ollama")), "running": False, "version": None, "models": []}
    try:
        with urllib.request.urlopen(base + "/api/version", timeout=1.5) as reply:
            info["version"] = json.loads(reply.read()).get("version")
        with urllib.request.urlopen(base + "/api/tags", timeout=3) as reply:
            info["models"] = [{"name": m["name"], "bytes": m.get("size")} for m in json.loads(reply.read()).get("models", [])]
        info["running"] = True
    except (OSError, ValueError, KeyError):
        pass
    return info


def _online(host: str = "ollama.com", timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            return True
    except OSError:
        return False


def runtime_python() -> Optional[Path]:
    """The interpreter that can run the full Jarvis runtime, if one is installed.

    The development fallbacks (repository .venv, the legacy venv) only count for the default data
    folder: an installation pointed at its own folder must not borrow another one's interpreter.
    """
    root = data_dir()
    candidates: list[Any] = [os.environ.get("JARVIS_PYTHON"), root / "runtime" / "venv" / "Scripts" / "python.exe"]
    if not os.environ.get("JARVIS_DATA_DIR"):
        candidates += [Path(__file__).resolve().parents[3] / ".venv" / "Scripts" / "python.exe",
                       Path(os.environ.get("LOCALAPPDATA", "")) / "jarvis-m002-venv" / "Scripts" / "python.exe"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


_RUNTIME_PROBE = (
    "import importlib.util as u, json\n"
    "mods = {m: bool(u.find_spec(m)) for m in ('faster_whisper','sounddevice','numpy','psutil','comtypes','openwakeword','torch','TTS','dashscope','playwright','pycaw','requests')}\n"
    "cuda = 0\n"
    "try:\n    import ctranslate2; cuda = ctranslate2.get_cuda_device_count()\nexcept Exception: pass\n"
    "print(json.dumps({'modules': mods, 'ctranslate2_cuda_devices': cuda}))\n"
)


def _runtime(run: Runner) -> dict[str, Any]:
    python = runtime_python()
    if python is None:
        return {"python": None, "modules": {}, "ctranslate2_cuda_devices": 0}
    out = run([str(python), "-c", _RUNTIME_PROBE], 40)
    try:
        return {"python": str(python), **json.loads(out.strip().splitlines()[-1])}
    except (ValueError, IndexError):
        return {"python": str(python), "modules": {}, "ctranslate2_cuda_devices": 0, "error": "probe failed"}


def _local_models() -> dict[str, Any]:
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    whisper = sorted(p.name.removeprefix("models--").replace("--", "/") for p in hub.glob("models--*whisper*")) if hub.is_dir() else []
    voice_root = data_dir() / "voice"
    profiles = sorted(p.name for p in voice_root.iterdir() if p.is_dir()) if voice_root.is_dir() else []
    return {"whisper": whisper, "voice_profiles": profiles, "tts_worker": (data_dir() / "venv-tts" / "Scripts" / "python.exe").is_file()}


def discover(*, cameras: bool = False, run: Runner = _run) -> dict[str, Any]:
    """Facts about this computer. Read-only; cameras are listed only when the owner allowed it."""
    started = time.monotonic()
    env = {**os.environ, "JARVIS_SCAN_CAMERAS": "1" if cameras else "0"}
    raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS], 60, env) if run is _run else run(["powershell"], 60)
    try:
        facts: dict[str, Any] = json.loads(raw) if raw.strip() else {}
    except ValueError:
        facts = {}
    for key in ("gpus", "disks", "physical_disks", "monitors", "audio_endpoints", "npus", "sapi_voices", "sapi_recognizers"):
        value = facts.get(key)
        facts[key] = value if isinstance(value, list) else ([] if value is None else [value])  # PS unwraps 1-item arrays
    facts["cpu"] = {**(facts.get("cpu") or {}), "instruction_sets": _instruction_sets()}
    facts["ram_available_bytes"] = _ram_available()
    facts["nvidia"] = _nvidia(run)
    facts["ollama"] = _ollama()
    facts["online"] = _online()
    facts["runtime"] = _runtime(run)
    facts["local_models"] = _local_models()
    facts["install_drive_free_bytes"] = shutil.disk_usage(data_dir().anchor or "C:\\").free
    facts["scanned"] = now()
    facts["scan_seconds"] = round(time.monotonic() - started, 1)
    facts["simulated"] = False
    if not raw.strip():
        facts["error"] = "Windows no ha respondido a la consulta de hardware; los datos son parciales."
    return facts


GB = 1024 ** 3


def _endpoints(facts: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(microphones, speakers) from PnP endpoint ids: {0.0.1...} is capture, {0.0.0...} is render."""
    microphones, speakers = [], []
    for endpoint in facts.get("audio_endpoints", []):
        (microphones if "{0.0.1." in str(endpoint.get("id", "")) else speakers).append(endpoint.get("name") or "?")
    return microphones, speakers


def profile(facts: dict[str, Any]) -> dict[str, Any]:
    """What this computer can really run, with the reasoning kept in ``notes``."""
    notes: list[str] = []
    ram_total = (facts.get("ram_total_bytes") or 0) / GB
    ram_free = (facts.get("ram_available_bytes") or 0) / GB or None
    # The operating system and the desktop keep their share: 4 GB or a quarter, whichever is larger.
    ram_usable = max(0.0, ram_total - max(4.0, ram_total * 0.25))
    nvidia = facts.get("nvidia") or []
    discrete = [g for g in facts.get("gpus", []) if (g.get("dedicated_bytes") or 0) >= 2 * GB
                and not any(word in str(g.get("name", "")).lower() for word in ("uhd", "iris", "radeon(tm) graphics", "vega", "basic"))]
    backend, vram_total, vram_free = "cpu", 0.0, None
    if nvidia:
        best = max(nvidia, key=lambda g: g["total_mb"])
        backend, vram_total = "cuda", best["total_mb"] / 1024
        vram_free = best["free_mb"] / 1024 if best.get("free_mb") is not None else None
        notes.append(f"{best['name']}: {vram_total:.0f} GB dedicados, controlador {best['driver']}, respondió a nvidia-smi.")
    elif discrete:
        best = max(discrete, key=lambda g: g["dedicated_bytes"])
        vendor = str(best.get("vendor", "")).lower()
        vram_total = best["dedicated_bytes"] / GB
        backend = "unverified"
        notes.append(f"{best['name']} ({vram_total:.0f} GB): gráfica {('AMD' if 'amd' in vendor or 'advanced' in vendor else 'Intel' if 'intel' in vendor else 'dedicada')} "
                     "sin aceleración comprobada para los motores que Jarvis usa; se trata como procesador hasta que una prueba real diga lo contrario.")
    elif facts.get("gpus"):
        notes.append("Gráfica integrada: su memoria es la del sistema y no acelera los modelos; se usará el procesador.")
    # The compositor and other windows keep about 0.8 GB of a discrete card.
    vram_usable = max(0.0, vram_total - 0.8) if backend == "cuda" else 0.0
    battery = facts.get("battery") or {}
    on_battery = bool(battery.get("present")) and not battery.get("on_ac", True)
    if on_battery:
        notes.append("Funciona con batería: se recomiendan modelos ligeros para no agotarla ni calentar el equipo.")
    if ram_total and ram_total < 8:
        tier = "minimal"
    elif backend != "cuda" or vram_usable < 3.5:
        tier = "cpu" if ram_total >= 12 else "cpu_light"
    elif vram_usable < 9:
        tier = "gpu"
    else:
        tier = "gpu_large"
    microphones, speakers = _endpoints(facts)
    disk_free = (facts.get("install_drive_free_bytes") or 0) / GB
    if disk_free < 10:
        notes.append(f"Quedan {disk_free:.0f} GB libres: no caben los modelos locales grandes.")
    runtime = facts.get("runtime") or {}
    if backend == "cuda" and runtime.get("python") and not runtime.get("ctranslate2_cuda_devices"):
        notes.append("La gráfica existe, pero el motor de reconocimiento instalado no ve CUDA: la escucha irá por procesador.")
    return {
        "tier": tier, "backend": backend, "simulated": bool(facts.get("simulated")),
        "ram_total_gb": round(ram_total, 1), "ram_usable_gb": round(ram_usable, 1), "ram_free_gb": round(ram_free, 1) if ram_free else None,
        "vram_total_gb": round(vram_total, 1), "vram_usable_gb": round(vram_usable, 1), "vram_free_gb": round(vram_free, 1) if vram_free is not None else None,
        "threads": (facts.get("cpu") or {}).get("threads"), "avx2": "avx2" in ((facts.get("cpu") or {}).get("instruction_sets") or []),
        "npu": bool(facts.get("npus")), "on_battery": on_battery, "laptop": bool(battery.get("present")),
        "disk_free_gb": round(disk_free, 1), "online": bool(facts.get("online")),
        "microphones": microphones, "speakers": speakers, "monitors": len(facts.get("monitors", [])),
        "whisper_cuda": bool(runtime.get("ctranslate2_cuda_devices")),
        "spanish_voice": any(str(v.get("culture", "")).startswith("es") for v in facts.get("sapi_voices", [])),
        "spanish_recognizer": any(str(r.get("culture", "")).startswith("es") for r in facts.get("sapi_recognizers", [])),
        "notes": notes,
    }


def summary(prof: dict[str, Any]) -> str:
    """The profile in words anyone understands (spoken during onboarding)."""
    local = {
        "minimal": "Este equipo tiene poca memoria: puedo funcionar con él, pero la inteligencia local sería muy limitada, así que un servicio externo dará mejores resultados.",
        "cpu_light": "Puede ejecutar sistemas de inteligencia artificial pequeños directamente, sin conexión a Internet, aunque con respuestas pausadas.",
        "cpu": "Puede ejecutar determinados sistemas de inteligencia artificial directamente, sin conexión a Internet, usando el procesador.",
        "gpu": "Su tarjeta gráfica puede ejecutar sistemas de inteligencia artificial directamente, sin conexión a Internet y con buena velocidad.",
        "gpu_large": "Su tarjeta gráfica es potente: puede ejecutar sistemas de inteligencia artificial avanzados directamente, sin conexión a Internet.",
    }[prof["tier"]]
    extra = "" if prof["tier"] == "gpu_large" else " Para tareas especialmente complejas podría obtener mejores resultados utilizando un servicio externo."
    audio = ""
    if not prof["microphones"]:
        audio += " No he encontrado ningún micrófono: podremos seguir con teclado y ratón."
    if not prof["speakers"]:
        audio += " No he encontrado altavoces: le mostraré todo por escrito."
    net = "" if prof["online"] else " Ahora mismo no hay conexión a Internet: solo le ofreceré lo que ya está en este equipo."
    return "He analizado su ordenador. " + local + extra + audio + net


def cached(refresh: bool = False, **options: Any) -> dict[str, Any]:
    """The last scan (hardware.json), or a new one."""
    path = data_dir() / "hardware.json"
    if not refresh:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    facts = discover(**options)
    result = {"facts": facts, "profile": profile(facts)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def _sim(ram_gb: float, *, nvidia_mb: int = 0, gpu: Optional[dict[str, Any]] = None, **extra: Any) -> dict[str, Any]:
    facts: dict[str, Any] = {
        "simulated": True, "cpu": {"name": "Simulated CPU", "cores": 4, "threads": 8, "instruction_sets": ["sse4_2", "avx", "avx2"]},
        "ram_total_bytes": int(ram_gb * GB), "ram_available_bytes": int(ram_gb * GB * 0.6),
        "gpus": [gpu] if gpu else [], "nvidia": [{"name": "Simulated NVIDIA", "total_mb": nvidia_mb, "free_mb": nvidia_mb - 600, "driver": "560.00", "temperature_c": 45}] if nvidia_mb else [],
        "battery": {"present": False, "on_ac": True}, "monitors": [{"name": "1", "width": 1920, "height": 1080, "primary": True}],
        "audio_endpoints": [{"name": "Mic", "id": "SWD\\MMDEVAPI\\{0.0.1.00000000}.x"}, {"name": "Speakers", "id": "SWD\\MMDEVAPI\\{0.0.0.00000000}.y"}],
        "npus": [], "sapi_voices": [{"name": "Helena", "culture": "es-ES"}], "sapi_recognizers": [],
        "install_drive_free_bytes": 200 * GB, "online": True, "runtime": {"python": None}, "ollama": {"installed": False, "running": False, "models": []},
        "local_models": {"whisper": [], "voice_profiles": [], "tts_worker": False},
    }
    facts.update(extra)
    return facts


# Simulated computers for tests and for "what would Jarvis recommend on…". Never reported as real.
SIMULATED: dict[str, dict[str, Any]] = {
    "cpu_only": _sim(16),
    "low_memory": _sim(6),
    "integrated_gpu": _sim(16, gpu={"name": "Intel(R) UHD Graphics 770", "vendor": "Intel Corporation", "dedicated_bytes": 1 * GB}),
    "nvidia_8gb": _sim(32, nvidia_mb=8192, gpu={"name": "NVIDIA GeForce RTX 3070", "vendor": "NVIDIA", "dedicated_bytes": 8 * GB}),
    "amd_gpu": _sim(32, gpu={"name": "AMD Radeon RX 7800 XT", "vendor": "Advanced Micro Devices, Inc.", "dedicated_bytes": 16 * GB}),
    "intel_arc": _sim(32, gpu={"name": "Intel(R) Arc(TM) A770 Graphics", "vendor": "Intel Corporation", "dedicated_bytes": 16 * GB}),
    "workstation": _sim(128, nvidia_mb=24576, gpu={"name": "NVIDIA GeForce RTX 4090", "vendor": "NVIDIA", "dedicated_bytes": 24 * GB}),
    "multi_monitor": _sim(32, nvidia_mb=8192, monitors=[{"name": str(i), "width": 2560, "height": 1440, "primary": i == 1} for i in (1, 2, 3)]),
    "no_microphone": _sim(16, audio_endpoints=[{"name": "Speakers", "id": "SWD\\MMDEVAPI\\{0.0.0.00000000}.y"}]),
    "no_speakers": _sim(16, audio_endpoints=[{"name": "Mic", "id": "SWD\\MMDEVAPI\\{0.0.1.00000000}.x"}]),
    "offline": _sim(16, online=False),
    "low_disk": _sim(16, install_drive_free_bytes=6 * GB),
    "laptop_on_battery": _sim(16, nvidia_mb=6144, battery={"present": True, "on_ac": False, "charge": 40}),
}
