# Computer control V2 — integration milestone

What changed on top of `docs/computer-control.md` (which still describes the gateway, the tool families and the
first milestone). Everything here is implemented; what was verified on the real machine and what was not is in
the acceptance table of `docs/computer-control-ledger.md`.

## Architecture

One daemon (`jarvis.apps.daemon.Sentinel`) owns identity, voice, memory, authorization, supervision and state.
Everything that acts on the computer — a spoken order, an automation step, a learned procedure, a paired device,
the MCP bridge, the Command Center's buttons — ends in `ToolGateway.execute`. Agents (Codex, Claude Code, Hermes,
OpenClaw) are child processes behind `TaskScheduler`; they never receive Jarvis's tools and can be removed by
deleting their adapter class.

```
 voice ─┐                                   ┌─ native Windows tools (system, power, windows, files, processes)
 automations ─┤                             ├─ UI Automation tools (ui_*)
 procedures ─┼─► ToolGateway.execute ──────►├─ browser tools (Playwright, DOM)
 /remote (paired device, MCP bridge) ─┤  validate → risk → authorize → confirm → run → audit → events
 /control (Command Center) ─┘               ├─ visual tools (screen_*)
                                            └─ control tools (emergency, automations, memory, agent_task, status)
 TaskScheduler ─► agent child processes (worktree or empty folder, timeout, killed on cancel / emergency stop)
 EventHub ─► SSE /events ─► Electron (overlay, Command Center, detached panels)
```

## Runtime states and supervision

`Sentinel.runtime_snapshot()` is the single source: `jarvis status`, the welcome, `jarvis_status` and the
`runtime.state` event all read it. States (`application/supervision.py: derive_state`, first match wins):

| State | Meaning |
|---|---|
| `SHUTTING_DOWN` | quit requested |
| `EMERGENCY_STOP` | the halt is engaged; nothing dispatches |
| `STARTING` | daemon up, sentinel not listening yet |
| `RECOVERING` | a supervised loop is being restarted |
| `EXECUTING` | a tool, an automation or an agent task is running |
| `PAUSED` | automations paused by the owner |
| `DEGRADED` | a critical component is down (microphone, audio output, automations loop); the `faults` list names it in every state |
| `READY` | none of the above |
| `OFFLINE` | reported by clients when the daemon does not answer |

- `LoopSupervisor` restarts a crashed internal loop with backoff, at most 3 times in 5 minutes, then marks it
  `failed` (the runtime becomes `DEGRADED` and says which part).
- `scripts/jarvis_daemon.pyw` is the watchdog process: exit 0 (quit) and exit 3 (another daemon owns the port) end
  it; an owner restart starts a new daemon at once; a crash is restarted with backoff, 3 times in 10 minutes.
- A second daemon exits with code 3 before touching audio or data.
- `runtime.state` is published on change and every 10 s; the interface clears it on disconnect, so an old state
  never passes for live.

## Windows control added in V2

`adapters/tools/power.py`. Each tool reads the state back after changing it and reports the value it read.

| Capability | Tool | Mechanism |
|---|---|---|
| Screen brightness (built-in panel; external monitors with DDC/CI) | `brightness` | WMI `WmiMonitorBrightness(Methods)` |
| Wi-Fi and Bluetooth radios: status, on, off | `radio` | Windows.Devices.Radios (off is medium risk) |
| Network adapters, Wi-Fi network and signal | `network_status` | psutil, `netsh wlan show interfaces` |
| Power plans: list, activate | `power_plan` | `powercfg` (plans read from the machine) |
| Battery | `battery_status` | psutil |
| Lock, sleep, hibernate, restart, shut down, cancel a shutdown | `power_action` | user32 / powrprof; lock runs at once, restart and shutdown are confirmed every time |
| One application's volume or mute | `audio_app_volume` | Core Audio sessions |
| Default speaker or microphone | `audio_default_device` | Core Audio policy |
| A monitor's resolution and refresh rate (until the next sign-in) | `display_mode` | Win32 display settings |
| Applications that start with Windows (this user) | `startup_app_toggle` | the user's startup registry keys |
| Disk health, GPU and CPU temperature, battery | `hardware_health` | Storage WMI, nvidia-smi |

No tool runs elevated and the daemon is never started as administrator; what the hardware does not report without
elevation on this PC (CPU temperature) is said to be unavailable, not guessed. On the real machine, brightness and
the power plan were changed and restored, and the read-only tools answered through the production daemon;
`power_action` beyond its risk classification, `radio off` and `display_mode` changes were not executed.

## Visual computer use

`adapters/tools/vision.py`. Order of preference when acting on an application, enforced by the tools themselves:
native API → UI Automation → browser DOM → OCR box → coordinates backed by a fresh observation. There is no blind
coordinate click.

| Piece | Choice | Why | Rejected |
|---|---|---|---|
| Capture | `PrintWindow(hwnd, PW_RENDERFULLCONTENT)` per window (pywin32 + Pillow); screen grab of the window's rectangle as fallback when it is in front | captures one window, works when partly covered, no new dependency | Windows Graphics Capture (yellow border, extra WinRT surface for no gain here), DXGI duplication and MSS (whole monitor: would capture what Jarvis was not asked to look at) |
| OCR | Windows.Media.Ocr through `winrt-*` 3.2.1, 2× upscale when the window's scale is below 150 % | on-device, Spanish and English installed with Windows, 20–40 ms per window | PaddleOCR (hundreds of MB, GPU contention with the voice models), Tesseract (worse on UI text, extra install) |
| Element detection | UI Automation tree first; OCR lines for what it does not expose | exact, free | OmniParser / a detection model (VRAM, latency, licence) |
| Change detection | numpy pixel difference ratio | 1 ms, no dependency | OpenCV |
| Multimodal model | not used | no vision provider is configured on this PC; the tools work without one | sending screenshots to a cloud model by default |

Loop: `screen_observe` (capture → OCR → dialogs → password fields blacked out) → `screen_click` / `screen_type`
→ guard (window still there, same place, capture younger than 3 s, still in front, point not covered) → act →
verify (`expect_text`, `expect_gone`, or a pixel change of at least 0.2 %). An action whose effect cannot be seen
returns `ok=false`; it is never reported as done.

Policies:

- Windows whose title or process matches `EXCLUDED_APPS` (password managers, authenticators, Windows Security and
  credential prompts) are never captured. The list is short and by name: a banking site in a browser tab is not
  recognised by it.
- Password fields are blacked out before OCR; text that looks like a credential is never typed; typing into a
  password field is refused.
- A click on a label that matches a destructive or payment word (`_CRITICAL`) is high risk: it asks the owner every
  time and is refused when nobody can be asked (automations, remote).
- Captures live in RAM only (the last 4); `vision.observation` events carry a small thumbnail to the interface and
  are never written to `events.jsonl`. Text read from the screen is marked `untrusted` and is never an instruction.
- Coordinates are accepted only with the `observation_id` they came from, and only if the window still looks the
  same (less than 1 % of pixels changed).

## Agents

- `agent_task` (submit, status, list, cancel) is the one way a task is created from voice, an automation or a
  paired device. It cannot approve: a cloud agent's task waits for the owner in the Command Center.
- Hermes Agent: see `docs/computer-control.md`. Confined to research and a task list; files reach it only through
  Jarvis; the artifact is written by Jarvis.
- A finished or failed task is announced (spoken when a session is awake, a Windows toast otherwise) and emits
  `task_completed`, which an automation can use as its trigger.

## OpenClaw as a remote channel

```
remote user ─► OpenClaw (its own channels and auth) ─► MCP stdio ─► jarvis.apps.remote_mcp
            ─► signed POST 127.0.0.1:47812/remote ─► RemoteAccess checks ─► ToolGateway (background, no confirmer)
```

The bridge is one paired device: scopes, expiry, revocation, replay protection, the 30/minute limit and the audit
log apply to it like to any other. It exposes `jarvis_call`, `jarvis_task` and `jarvis_emergency_stop`.

Set-up, by the owner (nothing of this is done by default; remote access is off until step 2):

1. `jarvis remote pair OpenClaw read tasks | Set-Content -Encoding utf8 $env:LOCALAPPDATA\jarvis\openclaw-device.json`
   (PowerShell; a plain `>` in Windows PowerShell 5 writes UTF-16, which the bridge does not read). The file holds
   the device's key: it stays in the owner's profile and is deleted when the device is revoked.
2. `jarvis remote enable`
3. `openclaw mcp set jarvis '{"command":"<venv>\\Scripts\\python.exe","args":["-m","jarvis.apps.remote_mcp","--credentials","%LOCALAPPDATA%\\jarvis\\openclaw-device.json"]}'`
4. Start the OpenClaw gateway.

Undo: `jarvis remote revoke OpenClaw`, `jarvis remote disable`. The bridge, the scopes and the refusals were
verified against the production daemon; steps 3–4 were not done (they change OpenClaw's own configuration and its
gateway was stopped), so no message has travelled from a real external device.

## Memory

`memory` tool (`list`, `add`, `edit`, `delete`, `export`) over the existing `MemoryStore` (SQLite + FTS + vectors).

- Categories: user_fact, project, procedure, environment, visual_observation, general.
- Every record keeps its source, creation and update time and a confidence. A visual observation is stored as the
  sentence that describes it (tier `conversation`, source `vision`, confidence 0.6), never as an image.
- `looks_secret` refuses passwords, tokens and keys (including bare `sk-…`, `ghp_…`, `AKIA…`, JWT) before anything
  is written.
- `delete` removes the row, its full-text entry and its vector. `export` writes
  `%LOCALAPPDATA%\jarvis\exports\memoria-<timestamp>.json`.
- Not remote: `memory` is in no remote scope.
- Limit: the Command Center shows memory but has no edit, export or delete buttons; those are by voice or tool.

## Automations

On top of the first milestone: a `condition` checked when the trigger fires (time window, process running or not,
a metric above or below a value), `depends_on` another automation (loops and missing parents are refused at
creation), the triggers `task_completed` and `automation_completed`, `automation_preview` (what would run and
whether each step would be authorized, without running anything) and `automation_update` (edit in place).

Lifecycle of one run: due → claim `(automation, slot)` in SQLite (a second process or a restart cannot run it
twice) → condition (unmet = `skipped`) → steps through the gateway as `origin="automation"` with per-step timeout
and retries → `completed` / `failed` (announced) → `automation_completed` event. A run cut by a restart is
`interrupted`. Missed while off: recurring slots collapse into one run; a one-time automation more than an hour
late is `missed` and announced, not run late.

Limit: created and edited by voice or tool; the Automations module has pause, resume, run and delete, no editor.

## Authorization

One rule set, enforced in `ToolGateway.execute` and nowhere else:

| Risk | Who | Result |
|---|---|---|
| read-only, reversible | anyone the gateway serves | runs, audited |
| medium | owner present, or every path inside an authorized folder | runs; otherwise asks |
| confirm required, high risk | owner, asked immediately before every execution | runs on yes; never remembered |
| any that would ask, with nobody to ask (automation, procedure, remote, MCP) | — | refused |
| anything while the emergency stop is engaged, except the stop tools | — | refused |

The interface cannot run a tool: `/control` accepts a fixed list of actions (stop, resume, automation and task
controls, answering a pending confirmation by its one-use id).

## Voice

Unchanged: the cloned voice, activation by two claps, the startup music. New: the welcome adds what is not normal
(emergency stop still engaged, automations paused, tasks waiting for approval, a stopped internal service) and
then the recorded «todo operativo» is not played; «¿qué estás haciendo?» / «¿qué ha pasado?» are answered by
`jarvis_status` from the supervisor's facts, not by a model.

## Command Center

- *Computer control*: «Estado de Jarvis» (the supervisor's state, faults and every component, agents included) and
  «Visión: última observación» (thumbnail, boxes read, the point aimed at, verified or not).
- The header shows the supervisor's state when it is not normal (Emergency stop, Degraded, Recovering, Paused).
- The true-alpha transparent profile, the overlay, the detachable panels and the holographic core are unchanged.

## Performance (this PC, 2026-12-12)

| Measure | Median | P95 | n |
|---|---|---|---|
| Deterministic dispatch (order → tool chosen) | 0.08 ms | 0.16 ms | 420 |
| Simple native tool through the gateway | 2.0 ms | 58 ms | 60 |
| Cancel acknowledged | 1.5 ms | — | 1 |
| Emergency stop over HTTP, with an operation running (harness) | 109–125 ms | — | 2 |
| Emergency stop from a paired device (production) | 161 ms | — | 1 |
| Signed remote call → gateway → `time` (production) | 12 ms | 31 ms | 8 |
| Signed remote call → `battery_status` (production) | 11 ms | 17 ms | 8 |
| Signed remote call → `system_stats` (production; the tool samples for 1 s) | 1320 ms | 1339 ms | 8 |
| Window capture (460×200 fixture) | 8.8 ms | 9.3 ms | 20 |
| OCR at 1× / 2× (fixture) | 16–20 ms / 26–42 ms | — | 20 |
| `screen_observe` end to end through the daemon | 486 ms | 506 ms (max) | 8 |
| `screen_click` with verification, through the daemon | 1.6–1.9 s | — | 2 |
| Daemon restart → `READY` | under 4.2 s | — | 2 |
| Daemon killed → watchdog → `READY` | 7 s | — | 1 |
| Daemon idle CPU (share of the machine) | 0.08 % | 0.24 % | 30 |
| Daemon idle memory | 114 MB core, 137 MB all processes | — | 1 |
| Two claps → first sound / services ready / welcome spoken (one real activation in the log) | 5 ms / 282 ms / 10.8 s | — | 1 |

Not measured: spoken acknowledgement latency and GPU use while speaking (no audio session was run).

## Limits

- No real message from an external device through OpenClaw (not registered, gateway stopped).
- Memory edit/export/delete and automation create/edit have no buttons in the Command Center.
- Vision needs the window in front for coordinate clicks; games and protected (DRM) surfaces capture black.
- OCR reads Latin text; small text below about 9 px is unreliable even at 2×.
- The multimodal tier is absent until a vision provider is configured.
- Hermes cannot do file work.
- OpenClaw's success reply format is still unverified.
- The Hermes TUI, the tray menu items and the opacity sliders were not clicked by anyone during this milestone.
