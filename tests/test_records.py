import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from jarvis.adapters.memory.store import MemoryStore
from jarvis.observability import records
from jarvis.observability.cost import ProviderRate
from jarvis.observability.event_hub import validate


class RecordsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_usage_reads_today_and_resets_a_previous_day(self) -> None:
        spend = self.dir / "spend.json"
        rates = {"deepseek": ProviderRate(0.14, 0.28)}
        spend.write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "usd": 0.0123, "by_provider": {"deepseek": 0.0123}}))
        today = records.usage(spend, 1.0, rates)
        self.assertEqual((today["spent_usd"], today["by_provider"], today["max_daily_usd"]), (0.0123, {"deepseek": 0.0123}, 1.0))
        self.assertEqual(today["rates"]["deepseek"], {"input": 0.14, "output": 0.28, "character": 0.0})
        spend.write_text(json.dumps({"date": "2000-01-01", "usd": 9.0, "by_provider": {"deepseek": 9.0}}))
        self.assertEqual(records.usage(spend, 1.0, rates)["spent_usd"], 0.0)
        self.assertEqual(records.usage(self.dir / "missing.json", 0.0, {})["by_provider"], {})

    def test_audit_lists_newest_first_and_skips_a_cut_or_damaged_line(self) -> None:
        log = self.dir / "audit.jsonl"
        rows = [{"ts": i, "tool": f"t{i}", "risk": "low", "origin": "voice", "trace": "x", "args": {"n": i},
                 "decision": "auto", "outcome": "ok", "ms": 3} for i in range(5)]
        log.write_text("\n".join(json.dumps(r) for r in rows[:3]) + "\n{broken\n" + "\n".join(json.dumps(r) for r in rows[3:]) + "\n")
        got = records.audit(log, limit=3)
        self.assertEqual([e["tool"] for e in got["entries"]], ["t4", "t3", "t2"])
        self.assertEqual(got["entries"][0]["args"], '{"n": 4}')
        log.write_text("x" * 10 + "\n" + json.dumps({**rows[0], "args": {"text": "y" * 500}}) + "\n" * 1)
        long = records.audit(log)["entries"][0]["args"]
        self.assertEqual(len(long), records.ARGS_CHARS)
        self.assertTrue(long.endswith("…"))
        big = self.dir / "big.jsonl"  # past the tail window the first (cut) line is dropped
        big.write_text("\n".join(json.dumps({**rows[0], "tool": f"t{i}"}) for i in range(2000)) + "\n")
        entries = records.audit(big, limit=1000)["entries"]
        self.assertEqual(entries[0]["tool"], "t1999")
        self.assertTrue(all(e["tool"] for e in entries))
        self.assertEqual(records.audit(self.dir / "none.jsonl"), {"entries": [], "total_bytes": 0})

    def test_memory_counts_every_tier_but_lists_only_facts(self) -> None:
        store = MemoryStore(self.dir / "memory.db")
        try:
            store.add("hola", tier="conversation")
            store.add("el coche está en la plaza 14", tier="long_term", category="fact")
            store.add("café sin azúcar", tier="preference")
            got = records.memory(store)
        finally:
            store.close()
        self.assertTrue(got["available"])
        self.assertEqual(got["counts"], {"conversation": 1, "long_term": 1, "preference": 1})
        self.assertEqual(sorted(f["content"] for f in got["facts"]), ["café sin azúcar", "el coche está en la plaza 14"])
        self.assertFalse(records.memory(None)["available"])

    def test_process_sampler_needs_a_baseline_and_ranks_by_cpu_share(self) -> None:
        reads = iter([[(10, "a", 1.0, 100), (11, "b", 1.0, 900)], [(10, "a", 1.0, 100), (11, "b", 1.5, 900), (12, "c", 0.0, 5)]])
        sampler = records.ProcessSampler()
        sampler._read = lambda: next(reads)
        first = sampler.sample()
        self.assertTrue(first["warming"])
        self.assertEqual(first["by_cpu"], [])
        sampler._previous = {pid: (busy, at - 1.0) for pid, (busy, at) in sampler._previous.items()}  # one second ago
        second = sampler.sample()
        self.assertFalse(second["warming"])
        self.assertEqual(second["by_cpu"][0]["name"], "b")
        self.assertAlmostEqual(second["by_cpu"][0]["cpu_percent"], round(50 / second["cores"], 1), delta=0.2)
        self.assertEqual([p["name"] for p in second["by_memory"]], ["b", "a", "c"])
        self.assertNotIn("c", [p["name"] for p in second["by_cpu"]])  # new since the last sample: no rate yet

    @unittest.skipUnless(sys.platform == "win32", "Windows process reader")
    def test_windows_reader_agrees_with_psutil_for_this_process(self) -> None:
        import psutil

        mine = {row[0]: row for row in records._processes_windows()}[os.getpid()]
        times = psutil.Process().cpu_times()
        self.assertTrue(mine[1].lower().startswith("python"))
        self.assertAlmostEqual(mine[2], times.user + times.system, delta=0.1)
        self.assertAlmostEqual(mine[3], psutil.Process().memory_info().rss, delta=8 << 20)

    def test_windows_group_by_application_and_cut_long_titles(self) -> None:
        titles = [(1, "a.txt - Bloc de notas", 10), (2, "x" * 300, 11), (3, "b.txt - Bloc de notas", 10)]
        got = records.windows(titles, {10: "notepad.exe", 11: "chrome.exe"}, "a.txt - Bloc de notas")
        self.assertEqual(got["count"], 3)
        self.assertEqual([app["process"] for app in got["apps"]], ["notepad.exe", "chrome.exe"])
        self.assertEqual(len(got["apps"][1]["titles"][0]), records.TITLE_CHARS)
        tools = {t["name"]: t["processes"] for t in records.dev_tools({1: "Code.exe", 2: "code.exe", 3: "pwsh.exe"})}
        self.assertEqual((tools["VS Code"], tools["PowerShell"], tools["Codex"]), (2, 1, 0))

    def test_repositories_read_branch_and_activity_from_git_alone(self) -> None:
        root = self.dir / "workspace"
        (root / "alpha" / ".git" / "logs").mkdir(parents=True)
        (root / "alpha" / ".git" / "HEAD").write_text("ref: refs/heads/feat/x\n")
        (root / "beta" / ".git").mkdir(parents=True)
        (root / "beta" / ".git" / "HEAD").write_text("0123456789abcdef\n")
        real = self.dir / "worktrees" / "gamma"
        real.mkdir(parents=True)
        (real / "HEAD").write_text("ref: refs/heads/main\n")
        (root / "gamma").mkdir()
        (root / "gamma" / ".git").write_text(f"gitdir: {real}\n")
        (root / "plain").mkdir()
        os.utime(root / "beta" / ".git" / "HEAD", (time.time() + 60, time.time() + 60))
        got = records.repositories([str(root), str(root / "alpha"), "/home/user/remote"])
        self.assertEqual(got[0]["name"], "beta")  # most recent activity first; "plain" has no .git, the WSL path is skipped
        self.assertEqual(sorted(r["name"] for r in got), ["alpha", "beta", "gamma"])
        self.assertEqual({r["name"]: (r["branch"], r["detached"]) for r in got},
                         {"alpha": ("feat/x", False), "beta": ("0123456", True), "gamma": ("main", False)})

    def test_git_status_counts_untracked_files(self) -> None:
        import shutil
        import subprocess

        if shutil.which("git") is None:
            self.skipTest("git not installed")
        subprocess.run(["git", "init", "-q", str(self.dir)], check=True)
        (self.dir / "new.txt").write_text("x")
        got = records.git_status(str(self.dir))
        self.assertEqual((got["untracked"], got["changed"], got["upstream"]), (1, 0, None))
        self.assertIn("error", records.git_status(str(self.dir / "nowhere")))

    def test_terminals_read_command_history_hide_secrets_and_list_terminal_windows(self) -> None:
        context = self.dir / "desktop_context.json"
        open_windows = {"apps": [{"process": "WindowsTerminal.exe", "titles": ["C:\\work"]},
                                 {"process": "chrome.exe", "titles": ["x"]}]}
        self.assertEqual(records.terminals(context, open_windows)["commands"], [])  # nothing run yet
        context.write_text(json.dumps({"last_command": {"argv": ["git", "status"], "cwd": "C:\\w", "exit_code": 0, "tail": "ok"}}))
        self.assertEqual(records.terminals(context, open_windows)["commands"][0]["command"], "git status")  # older file
        context.write_text(json.dumps({"commands": [
            {"argv": ["npm", "test"], "cwd": "C:\\w", "exit_code": 1, "at": 5.0, "tail": "fail\nAPI_KEY=sk-hunter2\nend"}]}))
        got = records.terminals(context, open_windows)
        self.assertEqual(got["commands"][0]["output"], "fail\n[oculto: parece una credencial]\nend")
        self.assertNotIn("hunter2", json.dumps(got))
        self.assertEqual(got["windows"], [{"app": "Windows Terminal", "titles": ["C:\\work"]}])

    def test_agent_sessions_list_recent_metadata_and_never_content(self) -> None:
        project = self.dir / ".claude" / "projects" / "C--work-jarvis"
        project.mkdir(parents=True)
        secret = "mi contraseña es hunter2"
        (project / "new.jsonl").write_text(
            json.dumps({"type": "queue-operation"}) + "\n"
            + json.dumps({"type": "user", "cwd": "C:\\work\\jarvis", "gitBranch": "main", "version": "2.1",
                          "entrypoint": "cli", "timestamp": "2026-12-11T10:00:00Z", "message": {"content": secret}}) + "\n")
        old = project / "old.jsonl"
        old.write_text(json.dumps({"cwd": "C:\\work\\old"}) + "\n")
        os.utime(old, (time.time() - 30 * 86400, time.time() - 30 * 86400))
        codex = self.dir / ".codex" / "sessions" / "2026" / "12" / "11"
        codex.mkdir(parents=True)
        (codex / "rollout.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {
            "cwd": "C:\\work\\web", "cli_version": "0.164.0", "originator": "codex_exec", "timestamp": "t",
            "git": {"branch": "dev"}, "base_instructions": "x" * 5000}}) + "\n")
        cache: dict = {}
        got = records.agent_sessions(self.dir, cache)
        claude, codex_tool = got["tools"]["Claude Code"], got["tools"]["Codex"]
        self.assertEqual((claude["recent"], len(claude["sessions"])), (1, 1))
        self.assertEqual({k: claude["sessions"][0][k] for k in ("project", "branch", "version", "via")},
                         {"project": "jarvis", "branch": "main", "version": "2.1", "via": "cli"})
        self.assertEqual((codex_tool["sessions"][0]["project"], codex_tool["sessions"][0]["branch"]), ("web", "dev"))
        self.assertNotIn("hunter2", json.dumps(got))
        self.assertNotIn("xxxxx", json.dumps(got))
        self.assertEqual(len(cache), 2)  # each file read once, then served from the cache
        self.assertTrue(claude["sessions"][0]["active"])
        self.assertIsNone(claude["sessions"][0]["usage"])  # no reply yet
        self.assertFalse(records.agent_sessions(self.dir / "nobody", {})["tools"]["Codex"]["available"])

    def test_session_usage_counts_each_reply_once_and_reads_only_what_was_appended(self) -> None:
        path = self.dir / "s.jsonl"

        def reply(rid: str, out: int, text: str = "hunter2") -> str:
            return json.dumps({"type": "assistant", "message": {"id": rid, "model": "claude-x", "content": text,
                               "usage": {"input_tokens": 10, "cache_read_input_tokens": 100,
                                         "cache_creation_input_tokens": 5, "output_tokens": out}}}) + "\n"

        # one reply written as two lines (the last counts), a user line quoting "usage", and a line still being written
        path.write_text(reply("a", 1) + reply("a", 7) + json.dumps({"type": "user", "message": {"content": '"usage"'}}) + "\n"
                        + reply("b", 3)[:40])
        cache: dict = {}
        got = records.session_usage(path, False, cache)
        self.assertEqual(got, {"input": 115, "cached": 100, "cache_write": 5, "output": 7, "replies": 1, "model": "claude-x",
                               "context_percent": None})
        offset = cache[str(path)].offset
        with path.open("a", encoding="utf-8") as handle:
            handle.write(reply("b", 3)[40:] + json.dumps({"type": "assistant", "message": {"id": "c", "model": "<synthetic>",
                                                                                        "usage": {"output_tokens": 0}}}) + "\n")
        got = records.session_usage(path, False, cache)
        self.assertEqual((got["replies"], got["output"], got["model"]), (3, 10, "claude-x"))
        self.assertGreater(cache[str(path)].offset, offset)
        self.assertNotIn("hunter2", json.dumps(got))
        path.write_text("")  # rewritten: read again from the start
        self.assertIsNone(records.session_usage(path, False, cache))

    def test_codex_usage_takes_the_running_total_model_and_context(self) -> None:
        path = self.dir / "rollout.jsonl"
        total = {"input_tokens": 1000, "cached_input_tokens": 800, "cache_write_input_tokens": 0, "output_tokens": 50}
        path.write_text(
            json.dumps({"type": "turn_context", "payload": {"model": "gpt-x"}}) + "\n"
            + json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": None}}) + "\n"
            + json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
                "total_token_usage": total, "last_token_usage": {"input_tokens": 500}, "model_context_window": 2000}}}) + "\n")
        self.assertEqual(records.session_usage(path, True, {}),
                         {"input": 1000, "cached": 800, "cache_write": 0, "output": 50, "replies": 1, "model": "gpt-x",
                          "context_percent": 25})

    def test_snapshot_payload_passes_the_event_schema(self) -> None:
        store = MemoryStore(self.dir / "memory.db")
        sampler = records.ProcessSampler()
        sampler._read = lambda: [(4, "a.exe", 1.0, 1024)]  # psutil is not installed everywhere (CI)
        try:
            payload = {"usage": records.usage(self.dir / "s.json", 0.0, {}), "audit": records.audit(self.dir / "a.jsonl"),
                       "memory": records.memory(store), "processes": sampler.sample(),
                       "windows": records.windows([], {}, ""), "development": {"repositories": []}}
        finally:
            store.close()
        self.assertEqual(validate("records.snapshot", payload), "")
        json.dumps(payload)


if __name__ == "__main__":
    unittest.main()
