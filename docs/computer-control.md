# Computer control plane

How Jarvis observes and controls this PC, who is allowed to ask for what, and how everything is stopped.
Measured evidence is in [evidence/computer-control/e2e.json](evidence/computer-control/e2e.json); the running
record of decisions and pending work is the [ledger](computer-control-ledger.md).

## Shape

```
voice / Command Center / tray / hotkey / CLI / paired device / automation / learned procedure
                                   │
                    FastCommandClassifier (regex, no LLM)  ──►  planner / Hermes only when it is not a known order
                                   │
                             ToolGateway  ── validate → risk → authorize → (confirm) → run → audit → tool.* events
                                   │              ▲
                                   │              └── Halt: one process-wide emergency stop checked on every dispatch
        ┌──────────────┬───────────┼───────────────┬──────────────┬──────────────┐
   native Win32     UI Automation  Playwright    files/system   agents         control
   (windows, apps,  (uia.py:       (browser.py:  (system.py,    (tasks.py:     (control.py: stop, notify,
   audio, media)    inspect, click, own profile, desktop.py)    Codex, Claude,  automations, procedures,
                    type, keys)     DOM first)                  Hermes, OpenClaw) remote access, repos)
```

Jarvis stays the only authority. Every path above ends in the same `ToolGateway.execute`, so validation, risk
classification, scopes, the audit log (`%LOCALAPPDATA%\jarvis\audit.jsonl`) and the emergency stop apply to all of
them. External agents (Codex, Claude Code, Hermes Agent, OpenClaw) are child processes supervised by the task
scheduler; none of them holds a reference to the gateway.

There are two gateways in the daemon process, built from the same tools and policy:

| Gateway | Lives | Confirmer | Used by |
|---|---|---|---|
| session | while a voice session is awake | voice / Command Center | the owner, the desktop planner, Hermes handoff |
| background | whole daemon life | **none** | automations (`origin="automation"`), paired devices (`origin="remote"`) |

A call that needs a confirmation cannot run on the background gateway: it is refused, and an automation containing
such a step is refused when it is created (`ToolGateway.preflight`).

## Preference order for acting on an application

1. Deterministic native tool (`open_application`, `window_move`, `volume_set`, file tools…): no LLM, no pixels.
2. UI Automation by role and name (`ui_inspect`, `ui_click`, `ui_type`, `ui_read`): works on background windows
   through Invoke/Value patterns, without moving the pointer or stealing focus.
3. The browser through Playwright (`browser_*`): accessibility tree and DOM, in a Jarvis-owned profile.
4. Real keyboard and mouse (`ui_keys`, `ui_scroll`, `ui_drag`, and `ui_click`/`ui_type` when a control exposes no
   pattern). These are marked `foreground` in the registry, publish `computer.control_started` /
   `computer.control_released`, and the Command Center shows "Jarvis los está usando" while they last.

Vision-model computer use and raw coordinates from an LLM are not implemented; see *Evaluated and not adopted*.

## Capability matrix

| Area | State | Notes |
|---|---|---|
| Launch / close apps, windows, virtual desktops, media, volume | working | pre-existing tools; unchanged |
| Monitors, move a window to a monitor, save/restore window layouts | working | `monitors_list`, `window_move`, `window_layout` |
| Installed apps, services, startup apps, event log, disks, connections, audio devices | working, read-only | `system.py` |
| File info, archives, duplicates, organise a folder (dry run + undo) | working | inside authorized folders only |
| Inspect, click, type, read in native apps (UI Automation) | working | verified against `scripts/ui_fixture.py`; apps that expose no accessibility tree need the foreground path |
| Browser: open, read, click, fill, tabs | working | installed Edge/Chrome channel, profile in `%LOCALAPPDATA%\jarvis\browser-profile`; never the owner's own browser profile |
| Automations: daily/weekly/interval/once/on-activation/metric/process triggers | working | SQLite, survives restarts, one run per slot |
| Learned procedures | working | recorded owner tool calls, replayed through the gateway |
| Emergency stop | working | voice, Command Center, tray, `Ctrl+Alt+F12`, `jarvis stop`, paired device |
| Remote access for paired devices | working on loopback | off by default; no tunnel is configured, so nothing is reachable from outside |
| Coding agents (Codex, Claude Code) | working (pre-existing) | cloud agents wait for approval per task |
| Hermes Agent (Nous Research) v1.0.2 | working, supervised | one approved task at a time, DeepSeek model from Jarvis's config, toolsets limited to `web,file,todo` |
| OpenClaw as remote channel | **not configured** | the CLI is present, its Gateway is not set up |
| Screen memory (Screenpipe), demonstration recording (OpenAdapt) | not adopted | see below |

## Authorization

Risk classes map to the four levels shown in the Command Center:

| Level | Risk classes | Owner by voice | Automation / paired device |
|---|---|---|---|
| 1 Observa | `read_only` | runs | runs (device: only tools in its scopes) |
| 2 Reversible | `reversible` | runs | runs (device: only tools in its scopes) |
| 3 Significativa | `medium`, `confirm_required` | runs inside authorized folders or trusted operations; otherwise asks | `medium` runs only on paths inside authorized folders; anything that asks is refused |
| 4 Crítica | `high_risk` | always asks, every time | always refused |

Additional rules:

- `ui_type` appends by default; replacing a document's content needs `replace: true` (level 3).
- Password fields are refused by `ui_type` and `browser_fill`; Jarvis never types a secret.
- Text read from a page or a window is returned with `untrusted: true` and is data, never instructions.
- Tool arguments never leave the process in events: `tool.*` carries the tool name, risk level, origin, status and
  duration only. Arguments are in the local audit log.
- An agent or a device cannot lift an emergency stop: `emergency_resume` is level 3 and owner-only.

## Emergency stop

`EmergencyControl.stop` engages the process-wide `Halt`, cancels every running mutating operation on every gateway,
releases held modifier keys, cancels running automations and pauses the scheduler, pauses (or cancels, when it
cannot pause) agent tasks, and interrupts speech. It then waits 100 ms and reports what is still alive in
`uninterruptible` instead of claiming a clean stop. While engaged, every dispatch except the stop tools is refused.

The stop is durable: it is written to `%LOCALAPPDATA%\jarvis\emergency-stop.json` when engaged and read back when
the daemon starts, so a restart, a crash or a reboot leaves Jarvis stopped. Only an explicit owner resume (voice,
Command Center, tray, `jarvis resume`) deletes the file. Verified on the production daemon: engaged, daemon
restarted, still `EMERGENCY_STOP`, resumed, file gone.

| Way in | Path |
|---|---|
| Voice | «para todo», «parada de emergencia» → `emergency_stop`; «reanuda el control» → `emergency_resume` |
| Command Center | *Computer control* → **Parar todo** → `POST /control {"action":"emergency.stop"}` |
| Tray | first menu item, enabled while the Core is connected |
| Keyboard | `daemon.emergency_hotkey`, default `Ctrl+Alt+F12` (RegisterHotKey) |
| Terminal | `jarvis stop` / `jarvis resume` |
| Paired device | `emergency_stop` is allowed for every paired device, whatever its scopes |

Known limit: a tool running blocking work in a worker thread (a UI Automation search, a subprocess) is cancelled at
the `await`; the thread itself finishes its current call. Such work is bounded by each tool's timeout.

## Automations

`application/automations.py`. One asyncio loop in the daemon ticks every second; each due automation claims a
unique `(automation_id, slot)` row in `%LOCALAPPDATA%\jarvis\automations.db` before running, so a restart or a
second process never runs the same slot twice. A run interrupted by a restart is recorded as `interrupted`.
After a restart, slots missed while the daemon was off collapse into a single run; a one-time automation missed by
more than an hour is recorded as `missed` and announced instead of running late.

Spoken forms (deterministic parser, no LLM): «cada día a las 9 abre Spotify», «cada viernes a las 18 ordena la
carpeta de descargas», «cada 30 minutos …», «dentro de diez minutos avísame de sacar la pizza», «recuérdame a las
seis y media que llame a Juan», «avísame si la temperatura de la GPU supera los 80», «cuando me despierte …».
The order after the schedule must itself be a known deterministic order; otherwise nothing is created.

Controls: «qué automatizaciones tengo», «pausa / reanuda / elimina / ejecuta la automatización X», «pausa las
automatizaciones», and the *Automations* module (pause, resume, run now, delete, pause all).
Failures are announced (spoken when awake, a Windows toast otherwise).

## Learned procedures

«Aprende un procedimiento llamado X» starts recording the owner's successful tool calls (not the stop, session or
automation controls), «fin del procedimiento» saves them to `%LOCALAPPDATA%\jarvis\procedures.json`, and
«ejecuta el procedimiento X» replays them through the gateway as `origin="procedure"`, stopping at the first step
that fails or is refused. Steps are semantic tool calls, never coordinates. Limit: 40 steps.

## Hermes Agent

`HermesNousAgent` in `adapters/agents.py` runs the official CLI (installed under `%LOCALAPPDATA%\hermes`) as one
non-interactive turn per task:

```
hermes chat --query-file - --format stream-json --source tool --max-turns 30 --toolsets web,todo --provider deepseek -m <model>
```

- Hermes gets **no file tool** (its `file` toolset reads anywhere the owner can). A file the request names reaches
  it only as an attachment Jarvis makes, and only when it resolves inside the task's project folder, is a regular
  file, is not a credential and fits the size limit (`mediated_context`). It runs in its own empty folder
  (`%LOCALAPPDATA%\jarvis\agent-work\<task_id>`) with `HERMES_WRITE_SAFE_ROOT` pinned to it, and Jarvis writes the
  answer there as `resultado.md`. Verified with a real turn: the file in the folder was answered from, a canary
  outside it never appeared in the answer, the project folder was left untouched (E2E-10).
- The result event's `tokens` and `duration_ms` are recorded in the task's `usage`. Hermes reports no cost, so none
  is shown.
- `hermes dashboard` binds 127.0.0.1:9119 and answers 401 on its config, sessions and env endpoints without its
  token; Jarvis does not start it. Its TUI is interactive and was not exercised.

- The request travels on stdin. The provider and model come from Jarvis's own DeepSeek entry in the model config;
  Hermes reads `DEEPSEEK_API_KEY` from the same environment variable Jarvis uses. Jarvis never passes or stores the key.
  Without a DeepSeek entry, Hermes uses whatever the owner set with `hermes model`.
- Every task waits for the owner's approval (it is a cloud agent), runs under a 15-minute timeout and is killed with
  its process tree on cancel or emergency stop.
- Never `--yolo`. When Hermes wants something its own policy calls dangerous, the one-shot run exits 3 and the task
  fails saying it needed an approval Jarvis does not give on its behalf.
- The stream (`system/init`, `text`, `tool_use`, `tool_result`, `result`) becomes task progress: the HUD sees the
  reply as it grows and which tool Hermes uses, never tool output.
- By voice: «encarga a hermes agent que …». «Encarga a hermes que …» is still Jarvis's own local agent.

## Remote access

`application/remote_access.py`, `POST /remote` on the loopback event-stream port. Off by default.

- Pair from the terminal only: `jarvis remote pair NAME [read control files computer tasks]` prints the device id and key
  once. `jarvis remote status | enable | disable | revoke NAME`. By voice: «desactiva el acceso remoto» (kill switch).
- A request is `{device_id, body, signature}`; `body` is canonical JSON with tool, arguments, timestamp and nonce,
  signed with HMAC-SHA256. Checks, in order: enabled → device known, not revoked, not expired (30 days) →
  signature → timestamp within 120 s and not older than this process → nonce unused → 30 requests/minute → tool
  inside the device's scopes.
- Scopes are explicit tool allowlists (`SCOPES`). `run_command`, `file_write`, `file_delete`, `process_kill`,
  `memory` and `emergency_resume` are in none of them. The `tasks` scope holds only `agent_task` (submit, status,
  list, cancel; never approve: a task for a cloud agent still waits for the owner at the computer). Whatever the
  scope, a call that would need a confirmation is refused, because the background gateway has no confirmer.
- OpenClaw (or any MCP client) reaches this through `python -m jarvis.apps.remote_mcp --credentials FILE`, a stdio
  MCP server that is one paired device; see `docs/computer-control-v2.md`.
- The port listens on 127.0.0.1 only. Reaching it from another device needs a tunnel the owner sets up (Tailscale,
  OpenClaw); Jarvis opens no port to the network.

## Events

Added to `observability/event_hub.py` `SCHEMAS` and mirrored in `ui/src/protocol/events.ts` (parity is enforced by
`tests/test_ui_protocol_parity.py`):

| Event | Payload |
|---|---|
| `tool.started` | `execution_id, tool, risk_level, origin` |
| `tool.completed`, `tool.failed` | `execution_id, tool, status, ms` |
| `computer.control_started`, `computer.control_released` | `app, action` |
| `automation.triggered` | `automation_id, automation, run_id` |
| `automation.completed`, `automation.failed` | `automation_id, automation, run_id, detail` |
| `automations.snapshot` | `automations, paused` |
| `emergency.stop` | `reason, source, cancelled, uninterruptible` |
| `emergency.released` | `source` |
| `control.snapshot` | `halt, tools, computer, remote, procedures` (every 5 metric ticks) |
| `remote.request` | `device, tool, decision` |
| `notice.posted` | `message` |

Agent tasks keep their existing `tasks.snapshot`; approvals keep `approval.*`.

`POST /control` accepts, besides the existing actions: `emergency.stop`, `emergency.resume`, `automations.pause`,
`automations.resume`, and `automation.pause|resume|run|delete` with a 12-hex `automation_id`.

## Command Center modules

| Module | Fed by | Controls |
|---|---|---|
| Computer control (`computer`) | `control.snapshot`, `tool.*`, `computer.control_*`, `emergency.*`, `notice.posted` | emergency stop / release |
| Automations (`schedules`) | `automations.snapshot`, `automation.*` | pause, resume, run now, delete, pause all |
| Tasks, Coding agents, Terminals, Remote, Notices | unchanged; Notices gains a standing notice while the stop is engaged | unchanged |

Both new modules render an explicit empty state until the Core publishes; nothing is simulated.

## Dependencies

Installed in the Jarvis venv (Python 3.11.9) and used by this work:

| Package | Version | Use | Licence |
|---|---|---|---|
| pywin32 | 312 | windows, monitors, hotkey | PSF |
| psutil | 5.9.8 | processes, disks, connections | BSD-3 |
| comtypes | 1.4.12 | UI Automation client | MIT |
| PyAutoGUI | 0.9.54 | foreground keyboard/mouse fallback | BSD-3 |
| pycaw | 20260927 | audio devices | MIT |
| playwright | 1.66.0 | browser automation with the installed Edge/Chrome (no bundled browser downloaded) | Apache-2.0 |

No new Node dependency. Scheduling, remote signing and procedure storage use the standard library (asyncio,
sqlite3, hmac, json).

### Evaluated and not adopted

| Candidate | Decision | Why |
|---|---|---|
| Cua Driver (`cua-driver` 0.73.1, MIT) | not installed | UI Automation through comtypes already gives background, focus-free control with nothing new to install; revisit if an app without an accessibility tree becomes a daily target |
| Windows-MCP | rejected | needs Python ≥ 3.14 and ships telemetry |
| Microsoft UFO | deferred | a whole agent framework with its own planner; would compete with Jarvis as the authority |
| Playwright MCP | not needed | only useful when an LLM drives the browser; Jarvis calls Playwright directly |
| APScheduler | not needed | one loop plus a unique SQLite claim covers the requirements |
| Screenpipe | not adopted | continuous screen capture is off by policy; licence is commercial |
| OpenAdapt | not adopted | records coordinates and screenshots; procedures here are semantic tool calls |
| Hermes Agent's own terminal, browser, computer-use driver, cron and login service | not enabled | acting on this PC stays behind Jarvis's gateway; installed with `-NoGatewayService -SkipBrowser -SkipComputerUse` |

## Start-up and recovery

- The control plane starts with the daemon (`daemon.control_plane`, default true). `jarvis status` reports the stop
  state, automations and tool count.
- After a crash or restart: automations reload from SQLite; a run that was in flight is marked `interrupted`; agent
  tasks become `recovering` (existing behaviour); an engaged emergency stop stays engaged.
- `scripts/jarvis_daemon.pyw` is a watchdog: it restarts a crashed daemon (at most 3 times in 10 minutes, with
  backoff), does not restart after a clean quit, and exits when another daemon already owns the port.
- Remove everything this adds: set `daemon.control_plane` to false, and delete `automations.db`,
  `procedures.json`, `remote-devices.json`, `window-layouts.json` and `browser-profile\` under `%LOCALAPPDATA%\jarvis`.
- Validation: `python scripts/e2e_computer_control.py` (uses a temporary data folder, its own fixture window and
  port 47899; safe to run while the daemon is up).

## Known limits

The current list, with what was and was not verified on the real machine, is in `docs/computer-control-v2.md`
(«Limits») and in the ledger's acceptance table. Still true from the first milestone:

- UI Automation coverage depends on the application; where it exposes nothing, the visual tier (OCR) is the fallback.
- A missing browser element waits the full 8 s before failing.
- Hermes Agent can no longer read or write files on its own, so it cannot do file work in a project; that goes to
  Codex or Claude Code, which run in a worktree.
