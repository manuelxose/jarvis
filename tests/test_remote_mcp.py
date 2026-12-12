"""The MCP bridge is a thin, signed client of /remote: it lists three tools and forwards calls, nothing more."""

import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.apps.remote_mcp import TOOLS, http_call, serve  # noqa: E402


def talk(messages, call):
    out = io.StringIO()
    serve(io.StringIO("".join(json.dumps(m) + "\n" for m in messages) + "not json\n"), out, call)
    return [json.loads(line) for line in out.getvalue().splitlines()]


class RemoteMcpTest(unittest.TestCase):
    def test_handshake_listing_and_forwarding(self) -> None:
        calls = []

        def call(tool, arguments):
            calls.append((tool, arguments))
            return {"ok": tool != "run_command", "say": f"hecho {tool}", "data": {"n": 1}} if tool != "run_command" else {"ok": False, "error": "forbidden"}

        replies = talk([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},  # no id: no answer
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "jarvis_call", "arguments": {"tool": "system_stats"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "jarvis_task", "arguments": {"action": "list"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "jarvis_emergency_stop"}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "jarvis_call", "arguments": {"tool": "run_command", "arguments": {"command": "whoami"}}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "otra_cosa"}},
            {"jsonrpc": "2.0", "id": 8, "method": "resources/list"},
        ], call)
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], [t["name"] for t in TOOLS])
        self.assertEqual(calls, [("system_stats", {}), ("agent_task", {"action": "list"}), ("emergency_stop", {}),
                                 ("run_command", {"command": "whoami"})])
        self.assertFalse(replies[2]["result"]["isError"])
        self.assertIn('"n": 1', replies[2]["result"]["content"][0]["text"])
        self.assertTrue(replies[5]["result"]["isError"])  # Jarvis refused: the bridge reports it, it does not decide
        self.assertTrue(replies[6]["result"]["isError"])
        self.assertEqual(replies[7]["error"]["code"], -32601)

    def test_an_unreachable_daemon_is_an_error_not_a_crash(self) -> None:
        reply = http_call({"device_id": "abc", "key": "00" * 32}, "http://127.0.0.1:9/remote")("time", {})
        self.assertEqual((reply["ok"], reply["error"]), (False, "unreachable"))


if __name__ == "__main__":
    unittest.main()
