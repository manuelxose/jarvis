"""Remote access (JARVIS-C08): paired devices may call a scoped, allowlisted subset of the gateway.

A request is a signed body (HMAC-SHA256 over the same canonical JSON as the remote-job contract) carrying the
device id, a one-use nonce and a timestamp. Devices are paired from the owner's own terminal, hold scopes,
expire and can be revoked; one kill switch turns the whole surface off. Calls run through the daemon's
unattended gateway as ``origin="remote"``: there is no confirmer there, so nothing that needs the owner's «sí»
can be approved from far away, and a scope only ever names tools from the fixed lists below.

The listener stays on loopback. Reaching it from another machine is the tunnel's job (Tailscale, an OpenClaw
node); Jarvis never opens a port to the network by itself.
"""

from __future__ import annotations

import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from jarvis.application.remote_contract import MAX_SKEW, ContractError, sign

# What each scope may call. Everything else is unreachable remotely, whatever its risk class.
SCOPES: dict[str, frozenset[str]] = {
    "read": frozenset({"system_stats", "system_info", "process_list", "gpu_processes", "network_stats", "disk_usage", "windows_list",
                       "monitors_list", "services_list", "time", "date", "volume_get", "automation_list", "automation_preview", "repos_status", "project_list",
                       "apps_installed", "audio_devices", "startup_apps", "event_log", "network_connections",
                       "network_status", "battery_status", "hardware_health"}),
    # Each of these still passes the unattended gateway: an action it rates MEDIUM or higher (sleep, restart, radio
    # off, a display mode change...) is refused there, because nobody far away can give the owner's «sí».
    "control": frozenset({"volume_up", "volume_down", "volume_set", "mute", "unmute", "media_play_pause", "media_next", "media_previous",
                          "open_application", "window_manage", "window_focus", "window_move", "window_layout", "workspace",
                          "automation_control", "notify", "brightness", "power_plan", "power_action", "radio", "audio_app_volume"}),
    "files": frozenset({"file_read", "file_search", "file_info", "file_duplicates"}),
    "computer": frozenset({"ui_inspect", "ui_read", "ui_click", "ui_type", "ui_keys", "ui_scroll", "browser_open", "browser_read",
                           "browser_click", "browser_fill", "browser_tabs", "screen_observe", "screen_click", "screen_type", "screen_wait"}),
    # Ask an agent for read-only work, follow it, cancel it. Approving a task is never remote.
    "tasks": frozenset({"agent_task"}),
}
ALWAYS = frozenset({"emergency_stop"})  # any paired device may stop Jarvis; none may resume it
RATE_PER_MINUTE = 30

Execute = Callable[[str, dict[str, Any]], Awaitable[Any]]


class RemoteAccess:
    """Paired devices in one JSON file (re-read on every request, so the CLI can pair and revoke while the daemon runs)."""

    def __init__(self, path: Path, *, execute: Optional[Execute] = None, publish: Optional[Callable[..., None]] = None,
                 audit: Any = None, clock: Callable[[], float] = time.time) -> None:
        self.path, self._execute, self._publish, self._audit, self._clock = path, execute, publish, audit, clock
        self._started = clock()  # nothing signed before this process started is accepted: no replay across a restart
        self._nonces: dict[str, dict[str, float]] = {}
        self._calls: dict[str, list[float]] = {}

    # -- store -----------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        return {"enabled": bool(state.get("enabled", False)), "devices": dict(state.get("devices") or {})}

    def _save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

    def pair(self, name: str, scopes: list[str], days: float = 30.0) -> dict[str, str]:
        """Create a device and return its id and key. The key is shown once, here; :meth:`snapshot` never includes it."""
        unknown = sorted(set(scopes) - set(SCOPES))
        if unknown or not scopes:
            raise ValueError(f"scopes must be among {sorted(SCOPES)}; got {unknown or scopes}")
        state = self._load()
        device_id, key = secrets.token_hex(6), secrets.token_hex(32)
        now = self._clock()
        state["devices"][device_id] = {"name": " ".join(name.split())[:60] or device_id, "key": key, "scopes": sorted(set(scopes)),
                                       "created_at": round(now, 3), "expires_at": round(now + days * 86400, 3), "revoked": False, "last_seen": None}
        self._save(state)
        return {"device_id": device_id, "key": key}

    def revoke(self, reference: str) -> str:
        state = self._load()
        hits = [(device_id, device) for device_id, device in state["devices"].items()
                if device_id == reference or reference.lower() in device["name"].lower()]
        if len(hits) != 1:
            raise LookupError("No encuentro ese dispositivo." if not hits else "Hay varios dispositivos con ese nombre.")
        hits[0][1]["revoked"] = True
        self._save(state)
        return hits[0][1]["name"]

    def set_enabled(self, enabled: bool) -> None:
        state = self._load()
        state["enabled"] = enabled
        self._save(state)

    def snapshot(self) -> dict[str, Any]:
        state = self._load()
        return {"enabled": state["enabled"],
                "devices": [{"device_id": device_id, **{k: v for k, v in device.items() if k != "key"}} for device_id, device in state["devices"].items()]}

    # -- requests --------------------------------------------------------------------

    def authorize(self, request: Any) -> tuple[str, str, dict[str, Any]]:
        """(device name, tool, arguments) for a request that may run; ContractError says why not."""
        state = self._load()
        if not state["enabled"]:
            raise ContractError("disabled", "remote access is off")
        body = request.get("body") if isinstance(request, dict) else None
        signature = request.get("signature") if isinstance(request, dict) else None
        if not isinstance(body, dict) or not isinstance(signature, str):
            raise ContractError("malformed", "body and signature are required")
        device = state["devices"].get(str(body.get("device", "")))
        now = self._clock()
        if device is None or device["revoked"] or device["expires_at"] <= now:
            raise ContractError("unknown_device", "device is not paired, was revoked or has expired")
        if not hmac.compare_digest(sign(bytes.fromhex(device["key"]), body), signature):
            raise ContractError("bad_signature", "signature does not match")
        device_id, ts, nonce = str(body["device"]), body.get("ts"), body.get("nonce")
        if not isinstance(ts, (int, float)) or abs(now - ts) > MAX_SKEW or ts < self._started:
            raise ContractError("stale", "timestamp outside the accepted window")
        seen = self._nonces.setdefault(device_id, {})
        for old in [n for n, at in seen.items() if now - at > 2 * MAX_SKEW]:
            del seen[old]
        if not isinstance(nonce, str) or not 8 <= len(nonce) <= 64 or nonce in seen:
            raise ContractError("replay", "nonce missing or already used")
        seen[nonce] = now
        calls = self._calls[device_id] = [at for at in self._calls.get(device_id, []) if now - at < 60]
        if len(calls) >= RATE_PER_MINUTE:
            raise ContractError("rate_limited", "too many requests")
        calls.append(now)
        tool, arguments = body.get("tool"), body.get("arguments", {})
        allowed = ALWAYS.union(*(SCOPES[scope] for scope in device["scopes"] if scope in SCOPES))
        if not isinstance(tool, str) or not isinstance(arguments, dict) or tool not in allowed:
            raise ContractError("forbidden", "tool outside this device's scopes")
        device["last_seen"] = round(now, 3)
        self._save(state)
        return device["name"], tool, arguments

    async def handle(self, request: Any) -> dict[str, Any]:
        """Authorize and run one request; the reply is what travels back to the device."""
        claimed = request.get("body", {}) if isinstance(request, dict) and isinstance(request.get("body"), dict) else {}
        try:
            device, tool, arguments = self.authorize(request)
        except ContractError as error:
            self._record(str(claimed.get("device", "?"))[:20], str(claimed.get("tool", "?"))[:60], error.code)
            return {"ok": False, "error": error.code}
        if self._execute is None:
            return {"ok": False, "error": "unavailable"}
        try:
            result = await self._execute(tool, arguments)
        except Exception as error:  # noqa: BLE001 - a refused or failed tool is an answer, not a crash
            self._record(device, tool, "refused")
            return {"ok": False, "error": "refused", "say": str(error)[:300]}
        self._record(device, tool, "executed")
        return {"ok": getattr(result, "ok", True) is not False, "say": str(result)[:2000], "data": getattr(result, "data", None)}

    def _record(self, device: str, tool: str, decision: str) -> None:
        if self._audit is not None:
            self._audit.write(tool=tool, origin=f"remote:{device}", decision=decision)
        if self._publish is not None:
            self._publish("remote.request", device=device, tool=tool, decision=decision)


def signed_request(device_id: str, key: str, tool: str, arguments: Optional[dict[str, Any]] = None, *, now: Optional[float] = None) -> dict[str, Any]:
    """What a paired device sends (also the client used by the tests and the E2E script)."""
    body = {"device": device_id, "tool": tool, "arguments": arguments or {}, "nonce": secrets.token_hex(8),
            "ts": round(now if now is not None else time.time(), 3)}
    return {"body": body, "signature": sign(bytes.fromhex(key), body)}
