# Roadmap

Started 2026-12-10. The repository had phase reports but no single list of what is left; this file is that list. Each item links to the document or source it comes from. Order is the working order.

## 1. Interface

- [x] Mark VI arc reactor around the core: coils ignite with the real startup phases, rings turn by state and the waveform draws the measured voice level. See [visual directions](design/visual-directions.md#current-direction-stark-hud).
- [x] Command Center and overlay restyled around it, with film icons and the J.A.R.V.I.S. initials. The Overview shows only live facts.
- [x] Moving panels with this computer's real processor, memory, network, storage and GPU data, published by the daemon every 2 s while the interface is open.
- [x] Reactor drawn by a GPU shader engine in the Command Center (`ui/src/components/jarvis/visual-core/engine/`, see [engineering/cinematic-reactor-engine.md](engineering/cinematic-reactor-engine.md)): volumetric plasma, HDR bloom, and light that follows the spectrum of the voice as measured in the playback loop. The SVG reactor stays as the fallback and in the overlays. Measured 2026-12-10 in headless Edge on the RTX 3070 Laptop: 60 Hz held at 1920x1080 with 1-5 ms of GPU per frame, depending on what else uses the GPU. Verdict PARTIAL: not yet run in the Electron shell or against the real Core and voice.
- [ ] Connect the sections that still show sample data, all marked as such on screen: Conversation, Memory, Development and Media (`ui/src/mocks/fixtures.ts`), plus the conversation in the expanded overlay. System and Agents show live data since 2026-12-11. What each one needs is in section 2.
- [ ] Regenerate the reference screenshots. The Linux ones (`ui/src/testing/*-snapshots`), the Windows ones (`desktop/visual-baselines`) and the Phase 4 evidence images show the previous design.
- [x] Try the new interface in the real Electron shell, with synthetic voice levels and this computer's real metrics (2026-12-10). Hardware acceleration is now on. CPU is a share of one core on a 20-thread machine that was busy with other work, so read it as approximate:

  | Window | Software: CPU, reactor frames/s | GPU: CPU, reactor frames/s |
  |---|---|---|
  | Compact overlay, idle | 7 %, 13 | 6-18 %, 15 |
  | Compact overlay, speaking | 12 %, 27 | 13-19 %, 26-28 |
  | Command Center, window, idle | 183 %, 21 | 73-98 %, 20 |
  | Command Center, full screen at 4K, idle | 253 %, 10 | 141 %, 20-26 |

  The GPU process adds about 100 MB to the overlay.
- [ ] Lower the Command Center's cost further. It is still above the Phase 4 limit of 2 % of the whole machine (40 % of one core here). The reactor redraw is most of it.
- [x] Try it with the real daemon, voice and microphone (2026-12-10). Two claps started it, the owner's four commands were understood, and the core followed both voices through listening, thinking and speaking. It found two faults, fixed the same day: "Jarvis, a dormir" right after a reply went to the model, and SPEAKING flickered when the cloned voice arrived in pieces. Both fixes have tests. "Jarvis, a dormir" was then repeated by voice and works. The flicker fix was not exercised: that reply used the fallback voice, which does not arrive in pieces.
- [ ] **Resume here.** Repeat two checks by voice, with the interface open: (1) the time to the first reply after two claps. It was 41 s; the model now answers while the cloned voice loads, and the wait is 5 s instead of 25 (`tts.warmup_wait_seconds`), so 15-20 s is expected but not measured. (2) A long reply once the cloned voice is ready, about 80 s after starting: SPEAKING must not flicker.
- [ ] Interrupt Jarvis in the middle of a reply. Not tried yet with the new interface.
- [ ] Disable Sleep while there is no voice session. The daemon rejects it, and the button looks available.
- [ ] Remove the unused `voiceState` / `speaking` path (`useJarvisEvents.ts`, `orbModel.ts`). The header now reads the same source as the core.

## 2. Live data for the interface

From the [Phase 5 handoff](engineering/phase-5-handoff.md):

- [ ] A transcript event with turn ids, for Conversation and the expanded overlay.
- [ ] A read API for memory, with redaction and ownership checks, for Memory.
- [x] Agent activity mapped from the existing `agent.*` events, for Agents and Hermes (2026-12-11). Read-only and for the current session; starting or cancelling a run from the interface is not built.
- [x] Put the live history of `system.metrics`, which the Overview already draws, in System (2026-12-11).
- [ ] Decide whether Development and Media stay. Neither has a data source today.

## 2b. Holographic desktop

Milestone JARVIS-HDE-01, 2026-12-11: transparent frameless windows, modules in their own windows, ambient HUD, workspaces, appearance settings with presets, compositor profiles. Details, evidence and the status of every module are in [architecture/holographic-desktop.md](architecture/holographic-desktop.md).

- [ ] Try the window gestures with a real mouse: drag, resize grip, edge snapping and click-through into another application.
- [ ] Find why a restored panel sometimes opens on another display when a full-screen application is in front (seen 3 times in about 15 launches, three displays with mixed scaling).
- [ ] Measure CPU and GPU with transparency on, for each compositor profile and the PERFORMANCE preset.
- [ ] Presentation intents sent by the assistant. The interface accepts them; the Core publishes no event for them.
- [ ] Approve or reject a tool action from the Control window. Today the gateway asks elsewhere and the window only lists what ran.

## 3. Windows checks that need a person

- [ ] Click-through from the overlay into Explorer, VS Code and a terminal ([Phase 3 report](phase-3-report.md), C02 and S03).
- [ ] Window position after unplugging a monitor (C05 and S07).
- [ ] The rows still open in the [Phase 4 report](engineering/phase-4-report.md).

## 4. Tests on Windows

- [ ] `npm --prefix desktop start` exits at once (code 3) on this computer: the copy of Electron in `desktop/node_modules` does not start, while the identical files in `%LOCALAPPDATA%\jarvis\electron-runtime\44.4.5` do. The visible difference is the folder permissions (low integrity label and sandbox accounts inherited from the workspace); not confirmed as the cause.
- [ ] The browser suites, 3 UI unit tests and 2 tests in `desktop/scripts` call `python3`, which is an empty alias on a standard Windows install. With a working `python3` on the PATH the unit and script tests pass.
- [ ] `controls.spec.ts`, "disconnected stream disables controls", fails on Windows: the closed connection is reported as `ERR_CONNECTION_RESET`, and the test only allows `ERR_CONNECTION_REFUSED`.
- [ ] `npm test` in `desktop` fails 14 tests on Windows, all from the visual probe (`visual-probe.test.js`). They also fail on commit `0240e3b`, before the new interface.

## Later

3D scenes, hand tracking and spatial panels: [future capabilities](frontend/future-capabilities.md).
