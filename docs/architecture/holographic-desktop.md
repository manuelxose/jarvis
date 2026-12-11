# Holographic desktop (milestone JARVIS-HDE-01)

Written 2026-12-11. What was built, how it fits together, what was checked in the real Electron shell on this computer, and what is still missing. Statuses use five words: FUNCTIONAL, PARTIALLY_FUNCTIONAL, PLANNED, BLOCKED, UNSUPPORTED.

## 1. What exists

| Operating mode | How it is built | Status |
|---|---|---|
| Command Center | The existing center window, frameless, around the unchanged reactor. Module rail, command palette, instrument dock. | FUNCTIONAL |
| Holographic Workspace | Every module can leave the center as a real operating-system window (`app://panel/?module=<id>`), translucent, with its own position, size, opacity, keep-on-top and click-through. | FUNCTIONAL |
| Companion | The existing overlay window (compact core), now above the taskbar and above full-screen applications. | FUNCTIONAL. Size presets were not added. |
| Operations | A built-in workspace: Agents in the center, Control and System in their own windows. Shows live Core events, read-only. | PARTIALLY_FUNCTIONAL: nothing can be started, paused or cancelled from the interface. |
| Ambient HUD | A small always-on-top window that takes no focus and lets every mouse event through to the application underneath. Unlock to move it, lock again. | FUNCTIONAL |

Modes are ordinary workspaces (`ui/src/desk/workspaces.ts`). The user can save, rename, duplicate, reorder, export, import and delete their own (up to 24).

## 2. Architecture

```
desktop/src/desk.js        pure reducer: reduceDesk(state, action) -> { state, effects } | null
desktop/src/main.js        owns the one desk state, validates the sender, runs the effects on native windows
desktop/src/preload.js     jarvisDesktop.desk = { get, act, onState, onPalette }   (contextBridge, nothing else)
ui/src/desk/desk-store.ts  useDesk(): the same snapshot in every window, optimistic for appearance and layout
ui/src/desk/modules.tsx    module registry: navigation, palette, dock, detached windows and the status table come from it
ui/src/desk/appearance.ts  controls, presets, applyAppearance(): writes --holo-* variables and the reactor look
ui/src/desk/PanelApp.tsx   the content of a detached window and of the ambient HUD
```

- **One state, many windows.** The main process holds the desk state and broadcasts it (`desk:state`) to the center, the overlay and every panel. A renderer never talks to another renderer. Each window opens its own read-only connection to the Core event stream, as the center already did.
- **State is saved** under `desk` in `window-state.json` (the shell's existing file, written atomically, sanitised on load). A file that fails validation falls back to defaults field by field.
- **A typed presentation intent** (`{ type: 'present', moduleId, presentationMode, focusPolicy, preferredDisplay, context }`) is the single way to show a module. Navigation, the palette and workspaces use it. The assistant does not send intents yet (PLANNED): the Core publishes no such event.
- **Closing a window closes a view.** No action in the reducer signals an agent, an automation or the Core.

### Native compositor profiles

Chosen in Desktop → Native compositor. Changing it rebuilds the windows, because it is a creation-time property.

| Profile | Electron options | Seen on this computer (Windows 11 build 26300, RTX 3070 Laptop, 4K at 150 %) |
|---|---|---|
| `true-alpha` (default) | `transparent: true`, frameless | Per-pixel transparency over another process's window: `cinematic.jpg`, `hologram.jpg`, `ghost.jpg` |
| `acrylic` | `backgroundMaterial: 'acrylic'`, frameless | Blurred backdrop, dark: `acrylic.jpg` |
| `mica` | `backgroundMaterial: 'mica'`, frameless | Captured (`mica.jpg`); the capture taken after forcing the dark theme was not inspected |
| `opaque` | native frame, dark background | `opaque.jpg`. The stock Electron menu bar is visible in this profile. |
| low power | `true-alpha` + the PERFORMANCE preset (no blur, no bloom, reduced motion) | Not measured |

Capabilities are reported at run time in `state.capabilities`; a profile the system cannot provide is shown as unavailable and `opaque` always works. A transparent window cannot be maximised or made full-screen by Windows, so full screen is emulated by sizing the window to the whole display (`fullscreen.jpg`: 3840x2160, taskbar below it).

## 3. Appearance

Settings (or Appearance in its own window) changes the running interface at once, in every window, and survives a restart.

- Presets: CINEMATIC, PURE HOLOGRAM, GHOST, COMMAND, NIGHT, PERFORMANCE. They are starting points; any control can be moved afterwards. User presets can be saved, deleted, exported and imported as JSON. Built-in names cannot be overwritten.
- Controls: workspace background, panel surfaces, text, instruments, readability protection, internal blur, borders and their glow, holographic glow, tint, grid opacity and density, scanlines, noise, density, animation speed and intensity, reduced motion, reactor brightness, scale, backing disc, bloom, scatter, distortion, audio sensitivity, render quality.
- A detached window can override panel and background opacity for itself and return to the global values.
- **Recovery**: `Control+Alt+Shift+R`, the tray menu and Desktop → Recovery reset appearance and window opacity, turn off click-through, re-centre every window on the primary display and show the Command Center. Nothing running is stopped.

Other shortcuts: overlay `Control+Alt+Shift+J`, Command Center `Control+Alt+Shift+C`, ambient HUD `Control+Alt+Shift+H`, command palette `Control+Alt+Shift+K`.

## 4. Adding a module

Add one entry to `MODULES` in `ui/src/desk/modules.tsx`: id, name, icon, `presentationModes` (`embedded`, `native`, `widget`), minimum and preferred window size, `serviceDependencies`, `implementationStatus`, an honest `statusNote`, the roadmap line it belongs to, and `render(context)`. Navigation, palette commands ("Go to", "Open in its own window"), the dock list, the detached window and the status table appear without further code. `context` gives the Core state, host metrics and the activity events; a module with no data source renders the shared "not available" panel and says why.

## 5. Security model

- Renderers stay sandboxed with `contextIsolation`, no Node integration, a strict CSP, denied permissions and blocked navigation, new windows and webviews; panels have the same guards as the center.
- The bridge exposes `desk.get`, `desk.act` and two subscriptions. `desk:act` checks that the sender is one of the application's own windows, then the reducer validates every field against a fixed list of actions, module ids, numeric ranges and name patterns; anything else returns `false` and changes nothing. Checked live: an unknown action type, a path-like module id and a compositor change sent from a panel were all rejected.
- No action reaches a process, a shell, a file path or a credential. The interface cannot run a tool: it lists what the Core's tool gateway executed (`command.executed`). Authorisation and audit stay in the Core ([desktop-control.md](../desktop-control.md)).
- Click-through is never permanent or invisible: the ambient HUD is the only window that starts passive, it is small, and the recovery shortcut undoes every click-through setting.
- No screen or audio capture was added.

## 6. Roadmap traceability

Scope is [roadmap.md](../roadmap.md). Nothing outside it was presented as working.

| Roadmap item | Module | Status | What is missing |
|---|---|---|---|
| §1 reactor, Command Center, host panels | Overview, System, instruments | FUNCTIONAL | — |
| §2 agent activity from `agent.*` | Agents, Hermes | PARTIALLY_FUNCTIONAL | Read-only, this session only. Hermes sessions, memory, skills and toolsets are not published by the Core. |
| §2 `system.metrics` history in System | System | FUNCTIONAL | — |
| §2 transcript event | Conversation | PLANNED | Core event does not exist; the screen is marked as sample data. |
| §2 memory read API | Memory | PLANNED | Core API does not exist; marked as sample data. |
| §2 Development and Media | Development, Media | PLANNED | No data source decided; marked as sample data. |
| not in the roadmap | Control | PARTIALLY_FUNCTIONAL | Lists executed tools; approving an action from the window is not built. |
| not in the roadmap | Automation | PLANNED | The Core has no scheduler. Nothing is simulated. |
| not in the roadmap | OpenClaw | UNSUPPORTED | No OpenClaw code, adapter or configuration in this repository. |
| not in the roadmap | SSH, servers, terminals, code editor | not built | No data source and no approved execution channel. |
| milestone | Desktop, Appearance, Settings | FUNCTIONAL | — |

## 7. What was verified

Real Electron 44.4.5 on this computer, a scratch profile, a Jarvis Core already running (live metrics, "4 of 4 ready"), and a full-screen test card from another process behind the application so that the captures show real transparency and no private content. Images are in [docs/evidence/hde-01](../evidence/hde-01/).

| Check | Result |
|---|---|
| Desktop shell unit tests (visual probe excluded, as before) | 230 pass, 0 fail |
| UI type check, build, activity and reactor tests | pass |
| Per-pixel transparency of the center, panels, HUD and overlay | seen in captures |
| Module detached through a presentation intent, at the requested position and size | native window measured at the expected pixels |
| Keep on top, opacity 0.6 and click-through on a panel | window styles `TOPMOST`, `LAYERED`, `TRANSPARENT` measured |
| Panels, HUD and overlay stay on top with a full-screen application in front | measured after the fix below |
| Emulated full screen and back | window 3840x2160, then previous bounds |
| Save a workspace, switch to Ambient HUD, recover, restore the workspace | state and windows matched at each step |
| Renderer console during all runs | no errors |

One fault found and fixed by these runs: Electron's `'floating'` level puts a window behind the Windows taskbar, and under a full-screen application the taskbar sinks to the bottom of the stack and took the panels with it. The level is now `'pop-up-menu'`.

## 8. Known limits

- **Not checked with a real mouse**: dragging by the title bar, the resize grip, snapping to edges, clicks passing through a click-through window. The native styles and the IPC behind them were measured; the gestures were not.
- **Intermittent, cause unknown**: in 3 of about 15 launches with a full-screen window of another process in front, one restored panel appeared on another display (this computer has three, with mixed scaling). It did not recur in the last 6 launches and no move event was logged in those. Recover re-centres it.
- Monitor unplugging, the browser (Playwright) suites and the visual baselines were not run; the baselines show the previous design.
- Performance with transparency was not measured. The Command Center was already above the Phase 4 CPU limit (roadmap §1).
- Resizing a frameless window uses the corner grip only; there is no keyboard resize.
- PURE HOLOGRAM and GHOST are hard to read over a bright, busy background by design. Readability protection and the COMMAND preset are the remedy.
- Monaco and xterm are not included: there is no editor content and no approved terminal channel to put in them. There is no in-page floating window manager either; windows are native.

## 9. Companion core, Overview and motion (2026-12-12)

- **Companion (compact overlay)**: the GPU reactor now draws in every size, so the small core is the same reactor as the Command Center, floating on the desktop with no card around it. Its readout sits on a glass plate that starts behind the core; the whole window drags. The compact window is 420 x 200 (was 420 x 160). The SVG reactor remains the fallback without a real GPU.
- **Overview**: four load arcs concentric with the reactor (processor, memory, graphics, storage, from `system.metrics`), corner readouts that decode when their value changes, and a load-history chart under the projection in windows at least 900 px tall.
- **GSAP 3.15** (`ui/src/desk/motion.ts`): views assemble part by part when they open (Overview, every module, detached windows, the companion), readouts decode, arcs sweep. All of it stops with reduced motion and follows the Appearance speed and intensity controls.
- **ECharts 6.1** (`ui/src/desk/LoadChart.tsx`, loaded on demand, canvas renderer, no tooltip because the strict CSP forbids its inline styles): load history in the Overview and in System.
- Checked: type check, build, 273 UI unit tests and 230 shell tests pass (the 3 that need `python3` do not run on this computer). In the real shell there were no console errors and the chart fits a full-screen window. The Overview with numbers was only seen in a browser fixture with synthetic data, because Jarvis Core was not running; with the Core offline the real shell shows the arcs empty and the reactor dark, as it should.
- A fault from the first pass was fixed: the motion duration tokens had been divided by the speed control, which broke the reactive-core specification test. The specified values are the default again; the speed control scales them only when it is not 1.
