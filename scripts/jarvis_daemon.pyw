"""Headless entry point for the Jarvis sentinel (started by the launcher and the Startup-folder shortcut).

Started plainly, this process is only the watchdog: it runs the daemon as a child (``--child``) and starts it again
when it dies abnormally, at most three times in ten minutes. A clean quit ends both; an owner-requested restart
starts a fresh daemon at once. Whatever happened, the emergency stop is on disk and still holds.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.chdir(ROOT)
# pythonw.exe has no console: give print() somewhere harmless to go.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

if "--child" in sys.argv[1:]:
    from jarvis.apps.cli import main  # noqa: E402

    sys.exit(main(["daemon", *[arg for arg in sys.argv[1:] if arg != "--child"]]))

from jarvis.application.supervision import watchdog  # noqa: E402


def _child() -> int:
    return subprocess.call([sys.executable, str(Path(__file__).resolve()), "--child", *sys.argv[1:]], cwd=str(ROOT),
                           env={**os.environ, "JARVIS_SUPERVISED": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _gave_up(code: int) -> None:
    from jarvis.adapters.tools.control import toast  # noqa: PLC0415

    toast(f"Jarvis se ha detenido tras fallos repetidos (código {code}). Registro: %LOCALAPPDATA%\\jarvis\\logs\\daemon.log")


sys.exit(watchdog(_child, on_give_up=_gave_up))
