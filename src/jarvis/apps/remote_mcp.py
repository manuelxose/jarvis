"""MCP stdio bridge: OpenClaw (or any MCP client) reaches Jarvis as ONE paired remote device.

    Remote user -> OpenClaw channel -> OpenClaw agent -> this bridge -> POST /remote (loopback) -> gateway

The bridge has no authority of its own. Every call is signed with the key of a device the owner paired
(``jarvis remote pair OpenClaw read tasks``) and sent to the daemon, where that device's scopes, expiry,
revocation, replay window and rate limit apply, and where the unattended gateway refuses anything that needs
the owner's confirmation. Revoke the device, or turn remote access off, and the bridge can do nothing.

    python -m jarvis.apps.remote_mcp --credentials %LOCALAPPDATA%\\jarvis\\openclaw-device.json

The credentials file is the JSON that ``jarvis remote pair`` prints ({"device_id": ..., "key": ...}).
Newline-delimited JSON-RPC 2.0 on stdin/stdout (the MCP stdio transport); nothing else is written to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from typing import Any, Callable, Optional, TextIO

from jarvis.application.remote_access import signed_request

Call = Callable[[str, dict[str, Any]], dict[str, Any]]

_OBJECT = {"type": "object", "additionalProperties": True}
TOOLS = [
    {"name": "jarvis_call", "description": "Call one Jarvis tool on the owner's computer (e.g. system_stats, battery_status, volume_set, "
     "automation_list). Jarvis decides whether this device may: out-of-scope or confirmation-requiring actions are refused.",
     "inputSchema": {"type": "object", "required": ["tool"], "properties": {"tool": {"type": "string"}, "arguments": _OBJECT}}},
    {"name": "jarvis_task", "description": "Agent tasks on the owner's computer: submit a read-only request to an agent, list tasks, read "
     "a task's status/result, or cancel it. Tasks for cloud agents wait for the owner's approval at the machine.",
     "inputSchema": {"type": "object", "required": ["action"], "properties": {
         "action": {"type": "string", "enum": ["submit", "status", "list", "cancel"]}, "request": {"type": "string"},
         "agent": {"type": "string"}, "task_id": {"type": "string"}}}},
    {"name": "jarvis_emergency_stop", "description": "Emergency stop: cancel everything Jarvis is doing and block new actions. "
     "Only the owner, at the machine, can lift it.", "inputSchema": {"type": "object", "properties": {}}},
]


def http_call(credentials: dict[str, str], url: str) -> Call:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback only: never through a proxy

    def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(signed_request(credentials["device_id"], credentials["key"], tool, arguments)).encode("utf-8")
        request = urllib.request.Request(url, payload, {"Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=70) as response:
                reply = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError) as error:
            return {"ok": False, "error": "unreachable", "say": f"Jarvis no responde en este equipo ({type(error).__name__})."}
        return reply if isinstance(reply, dict) else {"ok": False, "error": "malformed"}

    return call


def _tool_call(params: dict[str, Any], call: Call) -> dict[str, Any]:
    name, arguments = params.get("name"), params.get("arguments") or {}
    if not isinstance(arguments, dict):
        arguments = {}
    if name == "jarvis_call" and isinstance(arguments.get("tool"), str):
        inner = arguments.get("arguments")
        reply = call(arguments["tool"], inner if isinstance(inner, dict) else {})
    elif name == "jarvis_task":
        reply = call("agent_task", arguments)
    elif name == "jarvis_emergency_stop":
        reply = call("emergency_stop", {})
    else:
        reply = {"ok": False, "error": "unknown_tool"}
    text = str(reply.get("say") or reply.get("error") or "")
    if reply.get("data") is not None:
        text += "\n" + json.dumps(reply["data"], ensure_ascii=False, default=str)[:6000]
    return {"content": [{"type": "text", "text": text or "sin respuesta"}], "isError": reply.get("ok") is not True}


def serve(stdin: TextIO, stdout: TextIO, call: Call) -> None:
    for line in stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue  # a notification (notifications/initialized...) expects no answer
        method, params = message.get("method"), message.get("params")
        params = params if isinstance(params, dict) else {}
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params.get("protocolVersion") or "2024-11-05", "capabilities": {"tools": {}},
                               "serverInfo": {"name": "jarvis-remote", "version": "1"}}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": TOOLS}
        elif method == "tools/call":
            reply["result"] = _tool_call(params, call)
        else:
            reply["error"] = {"code": -32601, "message": "method not found"}
        stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
        stdout.flush()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis MCP bridge for one paired remote device")
    parser.add_argument("--credentials", required=True, help="JSON file printed by `jarvis remote pair` (device_id, key)")
    parser.add_argument("--url", default="http://127.0.0.1:47812/remote")
    args = parser.parse_args(argv)
    try:
        with open(args.credentials, encoding="utf-8-sig") as handle:
            credentials = json.load(handle)
        bytes.fromhex(credentials["key"]), credentials["device_id"]  # noqa: B018 - shape check only
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.stderr.write(f"jarvis-remote: credenciales ilegibles ({type(error).__name__})\n")
        return 2
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    serve(sys.stdin, sys.stdout, http_call(credentials, args.url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
