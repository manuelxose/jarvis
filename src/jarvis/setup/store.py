"""Configuration Store, Credential Store and profile backup.

``settings.json`` under the Jarvis data folder is the one place the owner's decisions live.
Onboarding, the Configuration Center and voice commands all write it through ``Store.update``;
the runtime configuration is generated from it (``onboarding.compile_config``), never edited.
"""

from __future__ import annotations

import contextlib
import copy
import ctypes
import datetime
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

SCHEMA_VERSION = 1
_CRED_PREFIX = "Jarvis/"


def data_dir() -> Path:
    """Where Jarvis keeps local data. JARVIS_DATA_DIR redirects it (tests, portable installs)."""
    override = os.environ.get("JARVIS_DATA_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")) / "jarvis"


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def blank() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "created": now(),
        # stage: the stage shown next; done/skipped: ids; mode: "voice" or "manual"
        "onboarding": {"stage": None, "done": [], "skipped": [], "finished": False, "mode": "manual"},
        "decisions": {},  # stage id -> {field id: value}
        "startup": None,  # the startup sequence (startup_seq.py); None = shipped default
        # policy: how a better model reaches production; active/previous: workload -> catalogue id
        "models": {"policy": "notify", "pins": {}, "active": {}, "previous": {}, "candidates": {}, "measured": {}},
        "install": {"components": {}, "checkpoint": None},
    }


# version found on disk -> function that returns the document one version newer
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def migrate(document: dict[str, Any]) -> dict[str, Any]:
    version = document.get("schema_version")
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise ValueError(f"settings.json has schema {version!r}; this Jarvis understands up to {SCHEMA_VERSION}")
    while version < SCHEMA_VERSION:
        document = MIGRATIONS[version](document)
        version = document["schema_version"]
    merged = blank()
    for key, value in document.items():  # keys added by a newer minor release keep their defaults
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged


class Store:
    """Atomic, versioned, self-recovering settings file."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else data_dir()
        self.path = self.root / "settings.json"
        self.backup = self.root / "settings.json.bak"
        self.recovered = ""  # what load() had to do to return a usable document

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> dict[str, Any]:
        for candidate in (self.path, self.backup):
            try:
                document = json.loads(candidate.read_text(encoding="utf-8"))
                if not isinstance(document, dict):
                    raise ValueError("not an object")
                document = migrate(document)
            except FileNotFoundError:
                continue
            except (ValueError, KeyError, OSError) as error:
                # Keep the unreadable file for the owner; never overwrite evidence.
                quarantine = candidate.with_name(f"{candidate.stem}.corrupt-{int(time.time())}.json")
                with contextlib.suppress(OSError):
                    shutil.copy2(candidate, quarantine)
                self.recovered = f"{candidate.name} ilegible ({error}); copia en {quarantine.name}"
                continue
            if candidate is self.backup:
                self.recovered = (self.recovered + "; " if self.recovered else "") + "restaurado desde la copia anterior"
            return document
        return blank()

    def save(self, document: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        document["schema_version"] = SCHEMA_VERSION
        document["updated"] = now()
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        if self.path.is_file():
            with contextlib.suppress(ValueError, OSError):
                json.loads(self.path.read_text(encoding="utf-8"))  # only a readable file becomes the backup
                shutil.copy2(self.path, self.backup)
        os.replace(temporary, self.path)

    @contextlib.contextmanager
    def _lock(self) -> Iterator[None]:
        """One writer at a time across processes (the setup service and the daemon share the file)."""
        self.root.mkdir(parents=True, exist_ok=True)
        lock = self.root / "settings.lock"
        deadline = time.monotonic() + 5
        while True:
            try:
                lock.mkdir()
                break
            except FileExistsError:
                stale = time.time() - lock.stat().st_mtime > 30 if lock.exists() else False
                if stale or time.monotonic() > deadline:
                    with contextlib.suppress(OSError):
                        lock.rmdir()
                    deadline = time.monotonic() + 5
                time.sleep(0.05)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                lock.rmdir()

    def update(self, change: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
        """Load, let *change* mutate the document, save. Nothing is written if *change* raises."""
        with self._lock():
            document = self.load()
            change(document)
            self.save(document)
            return document

    # ---- profiles -------------------------------------------------------------------------------

    def export_profile(self, portable_fields: Callable[[str, str], bool]) -> dict[str, Any]:
        """Hardware-independent preferences. Never credentials: secrets are not in this file at all."""
        document = self.load()
        decisions = {stage: {field: value for field, value in fields.items() if portable_fields(stage, field)}
                     for stage, fields in document["decisions"].items()}
        return {"jarvis_profile": 1, "exported": now(), "schema_version": SCHEMA_VERSION,
                "decisions": {stage: fields for stage, fields in decisions.items() if fields},
                "startup": document["startup"],
                "models": {"policy": document["models"]["policy"], "pins": document["models"]["pins"]}}

    def reset_settings(self) -> Path:
        """Forget every decision but keep personal data (memory, voice, logs). Returns the saved copy."""
        with self._lock():
            kept = self.root / f"settings.before-reset-{int(time.time())}.json"
            if self.path.is_file():
                shutil.copy2(self.path, kept)
            for file in (self.path, self.backup):
                with contextlib.suppress(FileNotFoundError):
                    file.unlink()
            return kept


# Personal data a factory reset may delete, by what it is. Settings are NOT in this list.
PERSONAL_DATA = {
    "memory": ("jarvis.db", "jarvis.db-wal", "jarvis.db-shm", "exports"),
    "voice": ("voice", "cache"),
    "history": ("logs", "audit.jsonl", "tasks.db", "tasks.db-wal", "tasks.db-shm", "agent-work", "desktop_context.json",
                "workspace-state.json", "startup-report.json", "spend.json"),
    "automations": ("automations.db", "procedures.json"),
}


def personal_data_report(root: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    root = root or data_dir()
    report = {}
    for kind, names in PERSONAL_DATA.items():
        paths = [root / name for name in names if (root / name).exists()]
        size = sum(f.stat().st_size for p in paths for f in ([p] if p.is_file() else p.rglob("*")) if f.is_file())
        report[kind] = {"paths": [str(p) for p in paths], "bytes": size}
    return report


def delete_personal_data(kinds: list[str], confirm: str, root: Optional[Path] = None) -> list[str]:
    """Delete the chosen kinds of personal data. *confirm* must be the literal word, typed by the owner."""
    if confirm != "BORRAR":
        raise PermissionError("escriba BORRAR para confirmar que quiere eliminar esos datos personales")
    root = root or data_dir()
    removed = []
    for kind in kinds:
        for name in PERSONAL_DATA[kind]:  # an unknown kind raises KeyError: nothing outside the table is ever touched
            target = root / name
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
                removed.append(str(target))
            elif target.is_file():
                target.unlink()
                removed.append(str(target))
    return removed


# ---- credentials (Windows Credential Manager, per user, encrypted by Windows) ---------------------

class _CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("TargetName", ctypes.c_wchar_p),
                ("Comment", ctypes.c_wchar_p), ("LastWritten", ctypes.c_uint64), ("CredentialBlobSize", ctypes.c_uint32),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", ctypes.c_uint32),
                ("AttributeCount", ctypes.c_uint32), ("Attributes", ctypes.c_void_p), ("TargetAlias", ctypes.c_wchar_p),
                ("UserName", ctypes.c_wchar_p)]


def _advapi() -> Any:
    if sys.platform != "win32":
        raise OSError("el almacén de credenciales de Windows no está disponible en este sistema")
    return ctypes.WinDLL("advapi32", use_last_error=True)


def _valid_name(name: str) -> str:
    if not isinstance(name, str) or not name.replace("_", "").isalnum() or not 1 <= len(name) <= 64:
        raise ValueError("nombre de credencial no válido")
    return _CRED_PREFIX + name


def set_secret(name: str, value: str) -> None:
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValueError("la credencial está vacía o es demasiado larga")
    blob = value.encode("utf-16-le")
    buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    credential = _CREDENTIAL(Type=1, TargetName=_valid_name(name), CredentialBlobSize=len(blob),
                             CredentialBlob=buffer, Persist=2, UserName="jarvis")  # generic, local machine
    if not _advapi().CredWriteW(ctypes.byref(credential), 0):
        raise OSError(ctypes.get_last_error(), "Windows no ha guardado la credencial")


def get_secret(name: str) -> Optional[str]:
    try:
        advapi = _advapi()
        target = _valid_name(name)
    except (OSError, ValueError):
        return None
    pointer = ctypes.POINTER(_CREDENTIAL)()
    if not advapi.CredReadW(target, 1, 0, ctypes.byref(pointer)):
        return None
    try:
        credential = pointer.contents
        return ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize).decode("utf-16-le")
    finally:
        advapi.CredFree(pointer)


def delete_secret(name: str) -> bool:
    return bool(_advapi().CredDeleteW(_valid_name(name), 1, 0))


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """*patch* over a copy of *base*; dicts merge, everything else replaces."""
    merged = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged
