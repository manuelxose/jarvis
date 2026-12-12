"""R07: the persistent task system, the agent adapters' parsers, delegation and the remote contract."""

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis.adapters import agents  # noqa: E402
from jarvis.application import tasks as T  # noqa: E402
from jarvis.application.remote_contract import ContractError, RemoteNode, job_request  # noqa: E402
from jarvis.application.routing import FastCommandClassifier  # noqa: E402


def cap(name, *, cloud=False, writes=False, pause=False, available=True):
    return T.Capability(name, name.title(), available, "test", "local", cloud, writes, pause, pause)


class FakeAgent:
    def __init__(self, name, *, cloud=False, writes=False, pause=False, available=True, block=False, ok=True):
        self.name, self.block, self.ok = name, block, ok
        self.cap = cap(name, cloud=cloud, writes=writes, pause=pause, available=available)
        self.calls = []
        self.started = asyncio.Event()

    def probe(self):
        return self.cap

    async def run(self, task, cwd, *, resume, progress):
        self.calls.append((task.task_id, Path(cwd), resume))
        progress("working")
        self.started.set()
        if self.block:
            await asyncio.sleep(3600)
        return T.Outcome(ok=self.ok, text="hecho" if self.ok else "", error="" if self.ok else "boom",
                         session_id="sess-1", usage={"tokens": 3})


class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.events = []

    def scheduler(self, *fakes, path=None):
        store = T.TaskStore(path or self.dir / "tasks.db")
        return T.TaskScheduler(store, {f.name: f for f in fakes}, worktrees=self.dir / "wt",
                               publish=lambda name, **p: self.events.append((name, p)), heartbeat_seconds=0.05)

    async def settle(self, scheduler, task_id, *states):
        for _ in range(200):
            if scheduler.store.get(task_id).state in states:
                return scheduler.store.get(task_id)
            await asyncio.sleep(0.01)
        self.fail(f"task stayed {scheduler.store.get(task_id).state}")

    async def test_agent_task_tool_submits_follows_and_cancels_but_never_approves(self):
        from jarvis.adapters.tools.control import AgentTaskTool
        from jarvis.application.remote_access import SCOPES
        from jarvis.core.contracts import TurnContext

        s = self.scheduler(FakeAgent("hermes"), FakeAgent("codex", cloud=True, writes=True))
        tool, loop = AgentTaskTool(s), asyncio.ensure_future(s.run_forever())
        finished = []
        s.on_finished = lambda task: finished.append((task.agent, task.state))  # what the daemon announces and automations react to

        async def call(**arguments):
            return await tool.execute(arguments, TurnContext.fresh("t"))

        local = await call(action="submit", request="investiga X", agent="hermes")
        await self.settle(s, local.data["task_id"], T.COMPLETED)
        status = await call(action="status", task_id=local.data["task_id"])
        self.assertEqual((status.data["state"], status.data["result"]), (T.COMPLETED, "hecho"))
        cloud = await call(action="submit", request="revisa el repo", agent="codex")
        self.assertEqual((cloud.data["state"], cloud.data["scope"]), (T.WAITING_APPROVAL, T.READ_ONLY))  # the owner's «sí» stays local
        self.assertNotIn("approve", tool.input_schema["action"]["enum"])
        await call(action="cancel", task_id=cloud.data["task_id"])
        self.assertEqual(s.store.get(cloud.data["task_id"]).state, T.CANCELLED)
        self.assertFalse((await call(action="status", task_id="nope")).ok)
        self.assertFalse((await call(action="submit", request="x", agent="desconocido")).ok)
        self.assertEqual(len((await call(action="list")).data["tasks"]), 2)
        self.assertEqual(SCOPES["tasks"], {"agent_task"})
        self.assertEqual(finished, [("hermes", T.COMPLETED), ("codex", T.CANCELLED)])  # each end reported exactly once
        loop.cancel()

    async def test_local_task_runs_and_persists(self):
        hermes = FakeAgent("hermes")
        s = self.scheduler(hermes)
        loop = asyncio.ensure_future(s.run_forever())
        task = s.submit("investiga X", "hermes", None)
        self.assertEqual(task.state, T.QUEUED)  # local and read-only: no approval needed
        done = await self.settle(s, task.task_id, T.COMPLETED)
        loop.cancel()
        self.assertEqual((done.result, done.usage, done.progress), ("hecho", {"tokens": 3}, "Terminada."))
        self.assertIsNotNone(done.finished_at)
        self.assertEqual(self.events[-1][0], "tasks.snapshot")
        self.assertNotIn("session_id", self.events[-1][1]["tasks"][0])  # the HUD never sees resumable ids
        reopened = T.TaskStore(self.dir / "tasks.db")
        self.assertEqual(reopened.get(task.task_id).state, T.COMPLETED)

    async def test_cloud_agent_waits_for_approval_and_cancel_works(self):
        codex = FakeAgent("codex", cloud=True, block=True)
        s = self.scheduler(codex)
        loop = asyncio.ensure_future(s.run_forever())
        task = s.submit("revisa", "codex", self.dir)
        await asyncio.sleep(0.1)
        self.assertEqual((s.store.get(task.task_id).state, codex.calls), (T.WAITING_APPROVAL, []))
        s.approve(task.task_id)
        await asyncio.wait_for(codex.started.wait(), 2)
        self.assertEqual(s.store.get(task.task_id).state, T.RUNNING)
        with self.assertRaises(T.TaskError):  # the fake does not support pause: said honestly
            s.pause(task.task_id)
        s.cancel(task.task_id)
        done = await self.settle(s, task.task_id, T.CANCELLED)
        loop.cancel()
        self.assertTrue(done.cancel_requested)
        with self.assertRaises(T.TaskError):
            s.approve(task.task_id)

    async def test_pause_and_resume_reuse_the_agent_session(self):
        codex = FakeAgent("codex", cloud=True, pause=True, block=True)
        s = self.scheduler(codex)
        loop = asyncio.ensure_future(s.run_forever())
        task = s.submit("revisa", "codex", self.dir)
        s.approve(task.task_id)
        await asyncio.wait_for(codex.started.wait(), 2)
        s.pause(task.task_id)
        await self.settle(s, task.task_id, T.PAUSED)
        codex.block = False
        s.resume(task.task_id)
        await self.settle(s, task.task_id, T.COMPLETED)
        loop.cancel()
        self.assertEqual([c[2] for c in codex.calls], [False, False])  # no session id was known before the pause

    async def test_restart_recovers_resumable_tasks_and_fails_the_rest(self):
        store = T.TaskStore(self.dir / "tasks.db")
        for task_id, agent, session in (("a" * 12, "codex", "s1"), ("b" * 12, "hermes", "")):
            store.save(T.Task(task_id, "x", agent, "local", "", T.READ_ONLY, T.RUNNING, created_at=1, session_id=session))
        codex, hermes = FakeAgent("codex", cloud=True, pause=True), FakeAgent("hermes")
        s = self.scheduler(codex, hermes)
        loop = asyncio.ensure_future(s.run_forever())
        resumed = await self.settle(s, "a" * 12, T.COMPLETED)
        failed = await self.settle(s, "b" * 12, T.FAILED)
        loop.cancel()
        self.assertEqual(codex.calls[0][2], True)
        self.assertIn("reinicio", failed.error)
        self.assertEqual(resumed.result, "hecho")

    async def test_dependencies_order_and_failure_propagates(self):
        hermes = FakeAgent("hermes", ok=False)
        s = self.scheduler(hermes)
        loop = asyncio.ensure_future(s.run_forever())
        first = s.submit("uno", "hermes", None)
        second = s.submit("dos", "hermes", None, depends_on=(first.task_id,))
        await self.settle(s, first.task_id, T.FAILED)
        failed = await self.settle(s, second.task_id, T.FAILED)
        loop.cancel()
        self.assertIn("depende", failed.error)
        self.assertEqual(len(hermes.calls), 1)

    async def test_writing_task_gets_its_own_worktree(self):
        repo = self.dir / "repo"
        repo.mkdir()
        for args in (["init", "-q"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        codex = FakeAgent("codex", cloud=True, writes=True)
        s = self.scheduler(codex)
        loop = asyncio.ensure_future(s.run_forever())
        task = s.submit("arregla", "codex", repo, T.WORKSPACE_WRITE)
        s.approve(task.task_id)
        done = await self.settle(s, task.task_id, T.COMPLETED)
        loop.cancel()
        cwd = codex.calls[0][1]
        self.assertEqual(cwd, self.dir / "wt" / task.task_id)
        self.assertEqual(done.location, f"worktree:{cwd}")
        branch = subprocess.run(["git", "branch", "--list", f"jarvis/task-{task.task_id}"], cwd=repo, capture_output=True, text=True)
        self.assertIn(task.task_id, branch.stdout)

    def test_refusals_are_honest(self):
        s = self.scheduler(FakeAgent("claude", cloud=True, available=False), FakeAgent("codex", cloud=True, writes=True))
        with self.assertRaisesRegex(T.TaskError, "no está disponible"):
            s.submit("x", "claude", self.dir)
        with self.assertRaisesRegex(T.TaskError, "repositorio Git"):
            s.submit("x", "codex", self.dir, T.WORKSPACE_WRITE)  # not a repo: no worktree, no writing
        with self.assertRaisesRegex(T.TaskError, "No conozco"):
            s.submit("x", "skynet", None)


class AgentParserTests(unittest.IsolatedAsyncioTestCase):
    def task(self, scope=T.READ_ONLY, session=""):
        return T.Task("c" * 12, "revisa el README", "codex", "x", "C:/repo", scope, T.RUNNING, session_id=session)

    def test_codex_command_keeps_the_prompt_off_argv_and_sandboxes(self):
        codex = agents.CodexAgent(base=["node", "codex.js"])
        argv = codex.command(self.task(), Path("C:/repo"), resume=False)
        self.assertEqual(argv, ["node", "codex.js", "exec", "--json", "-s", "read-only", "-C", "C:\\repo" if sys.platform == "win32" else "C:/repo", "-"])
        resumed = codex.command(self.task(T.WORKSPACE_WRITE, "s9"), Path("w"), resume=True)
        self.assertEqual(resumed[4:6], ["-s", "workspace-write"])
        self.assertEqual(resumed[-3:], ["resume", "s9", "-"])
        self.assertNotIn("revisa el README", " ".join(argv))

    async def test_codex_parses_the_real_event_stream(self):
        lines = [
            '{"type":"thread.started","thread_id":"t-1"}',
            '{"type":"item.completed","item":{"id":"item_0","type":"error","message":"Codex is ignoring 1 unrecognized configuration setting."}}',
            '{"type":"turn.started"}',
            '{"type":"item.completed","item":{"id":"item_4","type":"agent_message","text":"listo"}}',
            '{"type":"turn.completed","usage":{"input_tokens":21547,"output_tokens":6}}',
        ]
        progress = []

        async def fake_run(argv, cwd, stdin, on_line, **_):
            self.assertEqual(stdin, "revisa el README")
            for line in lines:
                on_line(line)
            return 0, ""

        with mock.patch.object(agents, "run_jsonl", fake_run):
            outcome = await agents.CodexAgent(base=["codex"]).run(self.task(), Path("."), resume=False, progress=progress.append)
        self.assertEqual((outcome.ok, outcome.text, outcome.session_id), (True, "listo", "t-1"))  # config warnings are not failures
        self.assertEqual(outcome.usage["output_tokens"], 6)
        self.assertEqual(progress, ["listo"])

    async def test_claude_reports_its_error_result(self):
        async def fake_run(argv, cwd, stdin, on_line, **_):
            self.assertIn("plan", argv)  # reading never gets edit permission
            on_line('{"type":"system","subtype":"init","session_id":"s-2"}')
            on_line('{"type":"result","is_error":true,"result":"Not logged in","total_cost_usd":0}')
            return 1, ""

        with mock.patch.object(agents, "run_jsonl", fake_run):
            outcome = await agents.ClaudeCodeAgent(exe="claude").run(self.task(), Path("."), resume=False, progress=lambda d: None)
        self.assertEqual((outcome.ok, outcome.error, outcome.session_id), (False, "Not logged in", "s-2"))

    def test_claude_probe_needs_a_real_sign_in(self):
        with mock.patch.object(agents, "_status", return_value=(1, '{"loggedIn": false, "authMethod": "none"}')):
            self.assertFalse(agents.ClaudeCodeAgent(exe="claude").probe().available)
        with mock.patch.object(agents, "_status", return_value=(0, '{"loggedIn": true, "authMethod": "claude.ai"}')):
            probed = agents.ClaudeCodeAgent(exe="claude").probe()
        self.assertEqual((probed.available, probed.billing), (True, "subscription_cli"))

    async def test_openclaw_targets_the_default_agent_in_its_own_session_and_never_delivers(self):
        claw = agents.OpenClawAgent(base=["node", "openclaw.mjs"])
        with mock.patch.object(agents, "_listening", return_value=True), \
             mock.patch.object(agents, "_status", return_value=(0, '[{"id": "ops"}, {"id": "main", "default": true}]')):
            self.assertTrue(claw.probe().available)

        async def fake_run(argv, cwd, stdin, on_line, **_):
            self.assertEqual(argv[argv.index("--agent") + 1], "main")
            self.assertEqual(argv[argv.index("--session-id") + 1], "jarvis-" + "c" * 12)
            self.assertNotIn("--deliver", argv)
            return 1, 'GatewayClientRequestError: model_not_found'

        with mock.patch.object(agents, "run_jsonl", fake_run):
            outcome = await claw.run(self.task(), Path("."), resume=False, progress=lambda d: None)
        self.assertEqual((outcome.ok, outcome.error), (False, "GatewayClientRequestError: model_not_found"))
        with mock.patch.object(agents, "_listening", return_value=False):
            self.assertIn("detenido", agents.OpenClawAgent(base=["node", "x"]).probe().reason)

    async def test_run_jsonl_streams_and_kills_on_cancel(self):
        seen = []
        script = "import sys,time\nprint(sys.stdin.read().upper(), flush=True)\ntime.sleep(30)\n"
        job = asyncio.ensure_future(agents.run_jsonl([sys.executable, "-c", script], Path("."), "hola", seen.append))
        for _ in range(300):
            if seen:
                break
            await asyncio.sleep(0.01)
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.assertEqual(seen, ["HOLA"])


class DelegationTests(unittest.IsolatedAsyncioTestCase):
    def test_router_reads_the_cue_and_keeps_the_request(self):
        match = FastCommandClassifier().match("Encárgale a Claude Code que revise el archivo README.md en el proyecto jarvis")
        self.assertEqual((match.name, match.arguments["agent"]), ("delegate", "claude"))
        self.assertEqual(match.arguments["request"], "revise el archivo README.md en el proyecto jarvis")

    async def test_turn_manager_creates_a_task_and_refuses_credentials(self):
        from jarvis.adapters.fakes import EchoTTS, RecordingAudioPlayer, ScriptedModel
        from jarvis.application.routing import Router
        from jarvis.application.turn_manager import TurnManager

        root = Path(tempfile.mkdtemp())
        (root / "jarvis" / ".git").mkdir(parents=True)
        store = T.TaskStore(":memory:")
        s = T.TaskScheduler(store, {"codex": FakeAgent("codex", cloud=True, writes=True)}, worktrees=root / "wt")

        async def no_tools(*_):
            raise AssertionError("delegation never runs a desktop tool")

        manager = TurnManager(router=Router(), model=ScriptedModel(lambda _p: "?"), tools=no_tools, tts=EchoTTS(),
                              audio=RecordingAudioPlayer(), tasks=s)
        with mock.patch.dict("os.environ", {"JARVIS_WORKSPACE_ROOT": str(root)}):
            asked = await manager.handle("encarga a codex que revise los tests")
            made = await manager.handle("encarga a codex que arregle los tests en el proyecto jarvis")
            secret = await manager.handle("encarga a codex que use mi contraseña es hunter2 en el proyecto jarvis")
        self.assertIn("qué proyecto", asked.response)
        self.assertIn("aprobación", made.response)
        self.assertIn("credencial", secret.response)
        [task] = store.recent()
        self.assertEqual((task.agent, task.scope, task.state, task.project), ("codex", T.WORKSPACE_WRITE, T.WAITING_APPROVAL, str(root / "jarvis")))


class RemoteContractTests(unittest.TestCase):
    KEY = b"k" * 32

    def setUp(self):
        self.now = 1000.0
        self.audit = Path(tempfile.mkdtemp()) / "audit.jsonl"
        self.node = RemoteNode(self.KEY, self.audit, max_concurrent=2, clock=lambda: self.now)

    def request(self, job_id="j1", nonce="n1", key=KEY, **overrides):
        args = {"agent": "codex", "prompt": "revisa", "repository": "jarvis", **overrides}
        return job_request(key, job_id=job_id, nonce=nonce, now=self.now, **args)

    def refused(self, request):
        with self.assertRaises(ContractError) as caught:
            self.node.submit(request)
        return caught.exception.code

    def test_authentication_replay_and_skew(self):
        self.assertEqual(self.refused(self.request(key=b"x" * 32)), "unauthenticated")
        tampered = self.request()
        tampered["body"]["scope"] = "workspace_write"
        self.assertEqual(self.refused(tampered), "unauthenticated")
        self.node.submit(self.request())
        self.assertEqual(self.refused(self.request(job_id="j2", nonce="n1")), "replay")
        old = self.request(job_id="j3", nonce="n3")
        self.now += 500
        self.assertEqual(self.refused(old), "stale")

    def test_idempotent_retry_after_a_network_cut(self):
        first = self.node.submit(self.request())
        self.assertIs(self.node.submit(self.request(nonce="n2")), first)  # same job, new nonce: same answer
        self.assertEqual(self.refused(self.request(nonce="n3", prompt="otra cosa")), "conflict")

    def test_scope_quota_cancel_and_audit(self):
        self.assertEqual(self.refused(self.request(agent="windows_desktop")), "forbidden")
        self.assertEqual(self.refused(self.request(nonce="q", max_seconds=99999)), "quota")
        self.node.submit(self.request(job_id="a", nonce="a"))
        self.node.submit(self.request(job_id="b", nonce="b"))
        self.assertEqual(self.refused(self.request(job_id="c", nonce="c")), "busy")
        self.assertEqual(self.node.cancel("a").state, "cancelled")
        job = self.node.claim()
        self.assertEqual((job.job_id, job.state), ("b", "running"))
        self.now += 4000
        self.assertEqual(self.node.status("b").state, "failed")  # runtime quota enforced
        log = self.audit.read_text(encoding="utf-8")
        self.assertNotIn("revisa", log)  # hashes, never the prompt
        self.assertEqual({json.loads(l)["event"] for l in log.splitlines()},
                         {"refused", "submitted", "cancelled", "started", "timed_out"})


if __name__ == "__main__":
    unittest.main()
