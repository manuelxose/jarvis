# Cinematic reactor engine (Mark VI holographic renderer)

The command-center reactor is drawn by a GPU shader engine: light is the subject and structure only shows where it blocks
light. It replaced the metallic WebGL painter (`reactorGl.ts`, deleted). Layout, state machine, labels, announcements and
the Mark VI geometry (frontal, inverted triangle, circular containment, concentric instrumentation, same footprint) are
unchanged. State and audio contracts are in [visual-core-contract.md](./visual-core-contract.md) and
[audio-visualization.md](./audio-visualization.md).

## Modules

All under `ui/src/components/jarvis/visual-core/engine/`.

| File | Responsibility |
|---|---|
| `reactorEngine.ts` | three.js `WebGLRenderer` (WebGL2), one quad per layer, half-float HDR composer, bloom, tone mapping, resize, quality switching, GPU timing, context loss, disposal |
| `reactorState.ts` | Pure controller: authoritative state + measured levels + `dt` -> one `ReactorFrame` (power, boot stages, phases, pulses, ten sector levels). No DOM, no GPU; unit tested |
| `audioReactive.ts` | Pure audio stage: noise floor, gain, attack/release (`alpha = 1 - exp(-dt/tau)`), onset detection with a refractory window, speech activity |
| `reactorLook.ts` | Versioned look (`LOOK_VERSION`, `DEFAULT_LOOK`), quality profiles, quality governor |
| `shaders/common.glsl` | Shared uniforms, signed-distance helpers, lens warp, noise |
| `shaders/containment.frag.glsl` | Dark cage: separator bars, hairlines, collar. The only "structure" |
| `shaders/electromagnetic.frag.glsl` | Ten sectors with independent intensity, sequential ignition, serrated calibration ring |
| `shaders/plasma.frag.glsl` | Volumetric plasma inside the triangle: front-to-back integration (emission + absorption), domain-warped fbm, filaments |
| `shaders/energy-core.frag.glsl` | Singularity: white-hot centre, corona, limb-brightened shells, interference wavefronts, lens streak |
| `shaders/hologram.frag.glsl` | Projection band, Fresnel rim, interference fringes, scan line, polar grid, glass dome, error brackets |
| `shaders/radial-wave.frag.glsl` | Onset shells travelling outward, bass waves, inward listening waves, contracting thinking shells |

`VisualCore.tsx` is the integration shell: it owns the state machine subscription, the paced loop and the SVG
instrumentation (text stays crisp DOM/SVG above the canvas). It loads the engine with a dynamic `import()`, so the
619 kB chunk (155 kB gzip) is fetched only where a reactor is shown. The state glyph left the core and sits in the lower
notch of the projection band; label and glyph still carry the state without colour.

## Frame

1. `advanceReactor` turns state, levels and `dt` into uniforms. No allocation, no React render, no shader recompilation per frame.
2. Six layers draw in order into a half-float target, in linear light, premultiplied alpha (alpha 0 = light adds, alpha 1 = occludes).
   Radiance goes above 1 on purpose (sector hearts about 3x, core about 5x).
3. One effect pass: chromatic fringe, bloom on luminance above 1.1 (so only energy blooms, never the instrumentation), ACES tone mapping, sRGB. Tone mapping happens once.
4. CSS composites the canvas with `screen` and a radial mask, so there is no visible canvas edge and no full-screen haze.

Edges are anti-aliased analytically in the distance functions, so there is no SMAA pass.

## Audio

Voice is played by Python through PortAudio, so the browser cannot tap it and never opens audio itself. The measurement
happens where the sound is written: `StreamRenderer._blocking` computes, for each 40 ms slice the device accepted, the RMS
envelope plus a Hann-windowed 2048-point FFT (`pcm_bands` in `observability/core_signals.py`): four band amplitudes
(80-250, 250-800, 800-2500, 2500-8000 Hz, bins from the real sample rate, capped at Nyquist) and spectral flux. They
travel as optional `bands` / `flux` on the existing `output` event, at most 25 Hz, clamped 0..1, expiring with the level.

| Signal | Drives |
|---|---|
| RMS | plasma emission, core intensity, overall energy |
| 80-250 Hz | containment field expansion, long radial waves, deep plasma swell |
| 250-800 Hz | sector intensity and the energy travelling between sectors |
| 800-2500 Hz | plasma turbulence, hologram oscillation |
| 2500-8000 Hz | filaments, scintillation, interference contrast |
| Onset (flux over threshold, 140 ms refractory) | one shell leaving the core, up to four alive |
| Silence | everything decays with the 180 ms release; no idle wobble is added to fake activity |

Only SPEAKING and STARTING pass output levels to the look; only LISTENING passes the microphone level (inward waves).
The microphone has a level only, no spectrum. Without a spectrum (older Core) the look falls back to the level alone.

The device plays a slice some time after accepting it and says how long (`latency_ms` on `playback-start`). The
controller keeps about a second of levels in a fixed ring and feeds the look the ones from that long ago, less the lag
the screen adds anyway. A reply that ended (SUCCESS) plays out its tail; a cancelled one is cut at once, like its sound.

## States

| State | Look |
|---|---|
| DISCONNECTED | Silhouette at 7 % power, no motion claims |
| STARTING | Staged from the HUD's `assembled` value: field, sectors one by one, plasma forming, core, hologram |
| IDLE | Slow plasma drift, steady core |
| LISTENING | Inward wavefronts scaled by the measured microphone level |
| THINKING / EXECUTING | Energy concentrates toward the core, contracting shells, sector beat. No progress is implied |
| SPEAKING | Audio table above |
| ERROR | Reduced power (42 %), state tint, amber brackets on the projection band |

Reduced or disabled motion draws one settled frame and runs no loop. A hidden document stops the loop.

## Quality and fallbacks

| Profile | Ray steps | Noise octaves | Resolution scale |
|---|---|---|---|
| LOW | 14 | 3 | 0.6 |
| MEDIUM | 22 | 3 | 0.8 |
| HIGH | 36 | 4 | 1 |
| ULTRA | 56 | 5 | 2 |

Pixel ratio is capped at 2. With `quality: 'auto'` a governor reads the GPU timer query: above 11 ms for 45 frames it
steps down, below 4.5 ms for 240 frames it steps up. Every profile runs the same shaders; LOW is coarser, not a different look.

The engine refuses software rendering (`failIfMajorPerformanceCaveat`). Without a real GPU, on a shader compile failure,
or while the WebGL context is lost, the SVG reactor shows instead (`data-reactor="svg"`). The overlay variants always use the SVG reactor.

## Look and laboratory

`DEFAULT_LOOK` in `reactorLook.ts` is the approved look, version 1. `ui/vfx-lab.html` (development server only, not a
build input, throws outside `import.meta.env.DEV`) edits the live `look` object of the same engine: state, labelled audio
fixtures, exposure, core, plasma, bloom, hologram, audio response, quality, per-pass toggles, frame statistics, a
reference image beside the reactor, and the real dashboard on the real Core link. "Copy look JSON" gives the values to
paste into `DEFAULT_LOOK`; bump `LOOK_VERSION` when they change.

## Dependencies

| Package | Version (pinned) | License | Use |
|---|---|---|---|
| `three` | 0.187.0 | MIT | Renderer, shader materials, render targets |
| `postprocessing` | 6.39.6 | Zlib | Composer, bloom, tone mapping, chromatic fringe |
| `@types/three` (dev) | 0.187.0 | MIT | Types |

Departures from the suggested stack, each because the simpler thing does the same job here:

- Audio analysis is in Python, not Web Audio: the browser never has the voice signal (see Audio).
- `BloomEffect` with a luminance threshold instead of `SelectiveBloomEffect`: with HDR radiance the threshold already selects energy only, with one scene instead of two.
- No SMAA: analytic edges.
- No GSAP: boot staging and transitions are functions of state and `dt` in `reactorState.ts`, which is what makes frames reproducible.
- One composer, one renderer per reactor.

## Tests and evidence

- `ui/node-tests/reactor-engine.test.ts`: silence, monotonic amplitude, band independence, onset and refractory, smooth return, frame-rate independence, microphone never drives output visuals, offline/idle cannot speak, boot order, wire spectrum incl. stale expiry.
- `tests/test_core_signal_bands.py`: tones land in their band, silence, linearity, Nyquist cap, stereo, flux, emission and clamping.
- `ui/scripts/capture-reactor.mjs`: frozen-clock frames on a real GPU -> [`cinematic-reactor-evidence/after`](./cinematic-reactor-evidence/after), baseline in `before`. The side-by-side sheet with the reference (`comparison.png`) is local only: it embeds a third-party picture.
- `ui/scripts/speech-sync.mjs` + `speech_sync_report.py`: real `StreamRenderer` and event stream playing synthesized speech into a silent stand-in device, screen frames with timestamps -> [`speech-sync/report.json`](./cinematic-reactor-evidence/speech-sync/report.json), `strip.png`.
- `ui/scripts/measure-reactor.mjs`: the numbers below -> `performance/performance.json`.

## Measured performance

Machine: NVIDIA GeForce RTX 3070 Laptop GPU, ANGLE Direct3D 11, headless Edge 158, 2026-12-10. GPU time is the
`EXT_disjoint_timer_query_webgl2` reading for the whole frame; state SPEAKING with the labelled speech fixture.
Full table: [`performance/performance.json`](./cinematic-reactor-evidence/performance/performance.json).

| Viewport @ pixel ratio | Profile | Canvas px | GPU ms (median / max) | JS ms | Frame interval ms |
|---|---|---|---|---|---|
| 1920x1080 @1 | LOW | 432 | 1.5 / 2.9 | 0.8 | 16.9 |
| 1920x1080 @1 | HIGH | 720 | 1.1 / 1.3 | 0.7 | 16.7 |
| 1920x1080 @1 | ULTRA | 1440 | 2.4 / 2.6 | 0.7 | 16.7 |
| 1920x1080 @2 | HIGH | 1440 | 1.5 / 1.6 | 0.8 | 16.6 |
| 1920x1080 @2 | ULTRA | 1440 | 2.2 / 2.3 | 0.8 | 16.6 |
| Dashboard 1920x1080 @1, offline | auto -> ULTRA | 1672 | 2.9 / 3.3 | 1.0 | 40.9 (resting states are paced near 30 fps by design) |

This is the run on the final code with nothing else using the GPU. The readings depend heavily on what else the laptop
GPU is doing: a run with other windows open read 3.8-4.7 ms for ULTRA, and one taken while a second reactor was rendering
in another window read 9.4 ms (HIGH) and 14.9 ms (ULTRA, interval 17.9 ms) at 1440 px. Read the table as "60 Hz held with
headroom on this GPU", not as exact costs. Not measured: the Electron shell, integrated GPUs, battery mode.

- Reduced motion: 0 frames drawn in 2 s; one engine alive after remounts (the old one was disposed).
- Context loss: reported lost, SVG reactor shown meanwhile, restored and drawing again (61 frames in the next second).
- Hidden document: the loop stops on `visibilitychange` (read in code, not measured).

## Speech synchronisation (measured)

Synthesized speech (7.3 s) through the real playback loop and event stream: 178 slices, all with a spectrum; states
IDLE -> THINKING -> SPEAKING -> SUCCESS -> IDLE. Correlation of played level with screen luminance: core 0.74,
triangle 0.75, sectors 0.71, outer field 0.61; at the best lag (80 ms; outer field 100 ms) 0.85 / 0.87 / 0.85 / 0.75.
The device was a silent stand-in: this proves the path from accepted slice to pixels, not audibility.

The same speech played aloud through the real output device (`SPEECH_DEVICE=real`, MME, 2 channels at 44.1 kHz;
[`speech-sync-real-device/report.json`](./cinematic-reactor-evidence/speech-sync-real-device/report.json)): 178 slices
accepted, all with a spectrum. PortAudio reports 183 ms of output latency for that stream: the sound is heard that long
after a slice is accepted. Without compensation the light followed the accepted slice by 80 ms, so it led the sound by
about 100 ms. The light now waits for the reported latency less `look.audio.displayLagMs` (80 ms): it follows the
accepted slice by 160 ms in core, triangle and sectors (correlation 0.82 / 0.85 / 0.84 at that lag; the capture resolves
20 ms), which puts it within about 20 ms of the sound on this device.

## Limitations

- Not run against the real Core and cloned voice. `SPEECH_DEVICE=real node scripts/speech-sync.mjs <wav> <dir>` plays the test speech aloud through the real device path (done once, see above; it needs `sounddevice` on the Python it runs under). Neither Python on the machine used for this report has the Core's dependencies installed, so the Core itself could not be started there.
- The delay uses the latency PortAudio reports (capped at 400 ms). Bluetooth and driver latency beyond that figure is unknown to the Core, so on such devices the light still leads the sound.
- The microphone gives a level only (no spectrum); LISTENING reacts to loudness alone.
- Overlay variants and machines without a real GPU keep the SVG reactor.
- Committed Playwright snapshots are `-linux`; they were not regenerated here (specs were run with `--ignore-snapshots` on Edge).
- The protractor's ticks end exactly at the edge of the reactor box and its degree figures are very small. The figure at 180 was removed because the state title sits there.
- The reference's wide horizontal light beams are subtle here: two thin beams leave the reactor sideways and fade inside the canvas.

## Verdict: PARTIAL

An independent review of the frames before the last correction pass scored the visual part 47/80 (plasma washed to
white, weak sectors, flat blue band). That pass addressed those three points (blue plasma with white only in filaments, larger sectors without the grille, a
soft dim band, dark offline, red fault); the corrected frames were inspected by the author only. The owner decided no
independent re-score is needed, so this score is not updated. Functional parts are measured: real speech synchronisation, tests, performance.
No automatic-fail condition applies. The 90/100 target is not demonstrated.
