import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createAudioReactive, stepAudioReactive, type RawAudio } from '../src/components/jarvis/visual-core/engine/audioReactive.ts'
import { DEFAULT_LOOK, LOOK_VERSION, QUALITY, QUALITY_LEVELS, createQualityGovernor, governQuality, type ReactorLook } from '../src/components/jarvis/visual-core/engine/reactorLook.ts'
import { MAX_PULSES, SECTORS, advanceReactor, createReactorFrame, type ReactorSignals } from '../src/components/jarvis/visual-core/engine/reactorState.ts'
import { audioFixture } from '../src/components/jarvis/visual-core/fixtureSource.ts'
import { normalizeCoreEvent } from '../src/services/core-signal-normalizer.ts'
import { createVisualCoreService } from '../src/services/visual-core-service.ts'

const look = DEFAULT_LOOK as ReactorLook
const FRAME_MS = 1000 / 60
const quiet: RawAudio = { output: 0, peak: 0, bands: [0, 0, 0, 0], flux: 0 }
const settleAudio = (raw: RawAudio, ms = 600) => {
  const a = createAudioReactive()
  for (let t = 0; t < ms; t += FRAME_MS) stepAudioReactive(a, raw, FRAME_MS, look.audio)
  return a
}
const run = (state: Parameters<typeof advanceReactor>[1]['state'], signals: ReactorSignals, ms = 800, frame = createReactorFrame()) => {
  for (let t = 0; t < ms; t += FRAME_MS) advanceReactor(frame, { state, assembled: 1, brightness: 1, signals, dtMs: FRAME_MS }, look)
  return frame
}
const livePulses = (f: ReturnType<typeof createReactorFrame>) => Array.from({ length: MAX_PULSES }, (_, i) => f.pulses[i * 4]!).filter(age => age >= 0).length

test('the look is versioned and every quality level keeps the same layers', () => {
  assert.equal(look.version, LOOK_VERSION)
  assert.deepEqual(Object.keys(QUALITY), [...QUALITY_LEVELS])
  for (const level of QUALITY_LEVELS) assert.ok(QUALITY[level].steps >= 12 && QUALITY[level].octaves >= 3, `${level} still integrates a volume`)
  assert.ok(Object.values(look.layers).every(Boolean))
})

test('1. silence produces no energy and no pulses', () => {
  const a = settleAudio(quiet, 2000)
  assert.deepEqual([a.rms, a.peak, a.bass, a.lowMid, a.highMid, a.treble, a.flux, a.pulse, a.speech], [0, 0, 0, 0, 0, 0, 0, 0, 0])
  const f = run('SPEAKING', { ...quiet, microphone: 0 }, 2000)
  assert.equal(livePulses(f), 0)
  assert.equal(f.audio.onset, false)
})

test('1b. flux below the noise floor is not an onset', () => {
  const f = run('SPEAKING', { output: 0.005, peak: 0.01, bands: [0, 0, 0, 0], flux: 1, microphone: 0 }, 1000)
  assert.equal(livePulses(f), 0)
  assert.equal(f.audio.pulse, 0)
})

test('2. more amplitude gives more emission, monotonically', () => {
  const levels = [0.02, 0.05, 0.1, 0.2, 0.28].map(output => settleAudio({ output, peak: output, bands: [output, output, output, output], flux: 0 }))
  for (const key of ['rms', 'peak', 'bass', 'lowMid', 'highMid', 'treble'] as const) {
    const values = levels.map(a => a[key])
    assert.deepEqual(values, [...values].sort((x, y) => x - y), key)
    assert.ok(values[4]! > values[0]! + 0.3, `${key} spans a visible range`)
    assert.ok(values.every(v => v >= 0 && v <= 1), `${key} stays in 0..1`)
  }
})

test('3. each band drives its own channel and nothing else', () => {
  const names = ['bass', 'lowMid', 'highMid', 'treble'] as const
  names.forEach((name, index) => {
    const a = settleAudio({ output: 0.2, peak: 0.28, bands: names.map((_, i) => (i === index ? 0.28 : 0)), flux: 0 })
    assert.ok(a[name] > 0.6, `${name} follows its band`)
    for (const other of names) if (other !== name) assert.equal(a[other], 0, `${other} ignores the ${name} band`)
  })
})

test('3b. bands reach different visual systems', () => {
  const base = { output: 0.2, peak: 0.28, flux: 0, microphone: 0 }
  const bass = run('SPEAKING', { ...base, bands: [0.28, 0, 0, 0] })
  const high = run('SPEAKING', { ...base, bands: [0, 0, 0, 0.28] })
  const lowMid = run('SPEAKING', { ...base, bands: [0, 0.28, 0, 0] })
  const highMid = run('SPEAKING', { ...base, bands: [0, 0, 0.28, 0] })
  assert.ok(bass.field > 0.6 && high.field === 0, 'only the low band pushes the containment field')
  assert.ok(bass.waveOut > high.waveOut, 'low frequencies speed the long waves')
  assert.ok(highMid.flow > bass.flow, 'upper mids speed the turbulence')
  assert.ok(bass.sectors[0]! > bass.sectors[5]! && high.sectors[5]! > high.sectors[0]!, 'sectors follow the band their position stands for')
  const mean = (f: typeof bass) => f.sectors.reduce((s, v) => s + v, 0) / SECTORS
  assert.ok(mean(lowMid) > mean(run('SPEAKING', { ...base, bands: [0, 0, 0, 0] })) + 0.2, 'lower mids lift every sector')
})

test('4. a speech onset launches one coherent pulse', () => {
  const f = createReactorFrame()
  const onset = { output: 0.2, peak: 0.3, bands: [0.1, 0.2, 0.1, 0.05], flux: 0.8, microphone: 0 }
  advanceReactor(f, { state: 'SPEAKING', assembled: 1, brightness: 1, signals: onset, dtMs: FRAME_MS }, look)
  assert.equal(f.audio.onset, true)
  assert.equal(f.audio.pulse, 1)
  assert.equal(livePulses(f), 1)
  // The same 40 ms slice is read by the next frames too: it must not fire again inside the refractory window.
  for (let i = 0; i < 3; i++) advanceReactor(f, { state: 'SPEAKING', assembled: 1, brightness: 1, signals: onset, dtMs: FRAME_MS }, look)
  assert.equal(livePulses(f), 1)
  const age = f.pulses[0]!
  assert.ok(age > 0 && age < 0.1, 'the shell travels with the clock')
  run('SPEAKING', { ...onset, flux: 0 }, 1200, f)
  assert.equal(livePulses(f), 0, 'and is gone after its life')
})

test('5. stopping speech returns smoothly to idle', () => {
  const f = run('SPEAKING', { output: 0.25, peak: 0.3, bands: [0.2, 0.25, 0.2, 0.1], flux: 0, microphone: 0 })
  const loud = f.audio.rms
  assert.ok(loud > 0.8)
  advanceReactor(f, { state: 'IDLE', assembled: 1, brightness: 1, signals: { ...quiet, microphone: 0 }, dtMs: FRAME_MS }, look)
  assert.ok(f.audio.rms < loud && f.audio.rms > loud * 0.8, 'one frame later it has only begun to fall')
  run('IDLE', { ...quiet, microphone: 0 }, 1500, f)
  assert.ok(f.audio.rms < 0.001 && f.audio.bass < 0.001 && f.audio.pulse < 0.001)
  assert.equal(f.field < 0.001, true)
})

test('5b. smoothing does not depend on the frame rate', () => {
  const at = (hz: number) => {
    const a = createAudioReactive()
    for (let t = 0; t < 100; t += 1000 / hz) stepAudioReactive(a, { output: 0.2, peak: 0.2 }, 1000 / hz, look.audio)
    return a.rms
  }
  assert.ok(Math.abs(at(30) - at(120)) < 0.03)
})

test('6. the microphone never drives the output energy, and the output never drives listening', () => {
  const speaking = run('SPEAKING', { output: 0, peak: 0, microphone: 0.9 })
  assert.equal(speaking.audio.rms, 0)
  assert.equal(speaking.mic, 0)
  const listening = run('LISTENING', { output: 0.25, peak: 0.3, bands: [0.2, 0.2, 0.2, 0.2], flux: 0.9, microphone: 0.1 })
  assert.equal(listening.audio.rms, 0)
  assert.equal(livePulses(listening), 0)
  assert.ok(listening.mic > 0.2 && listening.listen > 0.9)
})

test('7. offline, error and idle cannot look like speech', () => {
  const loud = { output: 0.28, peak: 0.4, bands: [0.28, 0.28, 0.28, 0.28], flux: 1, microphone: 0.5 }
  for (const state of ['DISCONNECTED', 'ERROR', 'STOPPING', 'IDLE', 'THINKING'] as const) {
    const f = run(state, loud)
    assert.equal(f.audio.rms, 0, state)
    assert.equal(f.audio.pulse, 0, state)
    assert.equal(livePulses(f), 0, state)
  }
  assert.ok(run('DISCONNECTED', loud).power < 0.1, 'offline stays a silhouette')
})

test('8. the light waits for the device latency at any frame rate, plays the tail of a finished reply and drops a cancelled one', () => {
  const delay = 200
  const loud: ReactorSignals = { output: 0.5, peak: 0.6, microphone: 0, bands: [0.3, 0.3, 0.3, 0.3], flux: 0.5, latencyMs: delay + look.audio.displayLagMs }
  const step = (f: ReturnType<typeof createReactorFrame>, state: Parameters<typeof advanceReactor>[1]['state'], signals: ReactorSignals, dtMs = FRAME_MS) =>
    advanceReactor(f, { state, assembled: 1, brightness: 1, signals, dtMs }, look)
  const firstLight = (signals: ReactorSignals, frameMs: number) => {
    const f = createReactorFrame()
    for (let t = frameMs; t < 800; t += frameMs) if (step(f, 'SPEAKING', signals, frameMs).audio.rms > 0.01) return t
    return Infinity
  }
  for (const frameMs of [1000 / 60, 1000 / 30]) {
    const t = firstLight(loud, frameMs)
    assert.ok(t >= delay && t <= delay + 2 * frameMs, `first light at ${t} ms with ${frameMs.toFixed(1)} ms frames`)
  }
  assert.ok(firstLight({ ...loud, latencyMs: undefined }, FRAME_MS) <= 2 * FRAME_MS, 'no reported latency, no delay')

  const none: ReactorSignals = { output: 0, peak: 0, microphone: 0 }
  const after = (state: 'SUCCESS' | 'LISTENING', ms: number) => {
    const f = run('SPEAKING', loud, 800)
    const lit = f.audio.rms
    for (let t = 0; t < ms; t += FRAME_MS) step(f, state, none)
    return f.audio.rms / lit
  }
  assert.ok(after('SUCCESS', 100) > 0.95, 'the reply ended but its last slices are still to be heard')
  assert.ok(after('SUCCESS', 1200) < 0.02, 'and then it fades')
  assert.ok(after('LISTENING', 100) < 0.65, 'a cancelled reply stops sounding at once, so its light does too')
})

test('a settled frame is still and reproducible', () => {
  const a = advanceReactor(createReactorFrame(), { state: 'SPEAKING', assembled: 1, brightness: 1, signals: { output: 0.3, peak: 0.3, microphone: 0 }, dtMs: 0, settle: true }, look)
  const b = advanceReactor(run('SPEAKING', { output: 0.3, peak: 0.3, flux: 1, microphone: 0 }), { state: 'SPEAKING', assembled: 1, brightness: 1, signals: { output: 0.3, peak: 0.3, microphone: 0 }, dtMs: 0, settle: true }, look)
  assert.equal(a.flow, b.flow)
  assert.equal(a.audio.rms, 0)
  assert.equal(livePulses(b), 0)
})

test('the boot sequence lights sectors, then plasma, then the core', () => {
  const at = (assembled: number) => advanceReactor(createReactorFrame(), { state: 'STARTING', assembled, brightness: 1, signals: { output: 0, peak: 0, microphone: 0 }, dtMs: FRAME_MS }, look)
  const early = at(0.25)
  assert.ok(early.ignition > 0.3 && early.formation === 0 && early.coreIgnite === 0)
  const mid = at(0.6)
  assert.ok(mid.ignition > 0.9 && mid.formation > 0.5 && mid.coreIgnite === 0)
  const done = at(1)
  assert.deepEqual([done.ignition, done.formation, done.coreIgnite], [1, 1, 1])
})

test('fixtures are a pure function of the time asked for', () => {
  const speech = audioFixture('speech', 0.5)
  assert.deepEqual(speech(1234), speech(1234))
  assert.deepEqual(audioFixture('silence', 1)(500), { output: 0, peak: 0, microphone: 0, bands: [0, 0, 0, 0], flux: 0 })
  assert.equal(audioFixture('mic', 1)(500).output, 0)
})

test('the quality governor lowers on a slow GPU and only raises on measured headroom', () => {
  const g = createQualityGovernor('HIGH')
  for (let i = 0; i < 44; i++) assert.equal(governQuality(g, 20, 16.7, 16.7), false)
  assert.equal(governQuality(g, 20, 16.7, 16.7), true)
  assert.equal(g.level, 'MEDIUM')
  for (let i = 0; i < 300; i++) governQuality(g, null, 16.7, 16.7)
  assert.equal(g.level, 'MEDIUM', 'no timer query: nothing says there is headroom')
  for (let i = 0; i < 240; i++) governQuality(g, 2, 16.7, 16.7)
  assert.equal(g.level, 'HIGH')
  const blind = createQualityGovernor('LOW')
  for (let i = 0; i < 200; i++) governQuality(blind, null, 40, 16.7)
  assert.equal(blind.level, 'LOW', 'never below the lowest level')
})

test('the measured spectrum travels from the wire to readSignals, and expires with the level', () => {
  let now = 1000
  const service = createVisualCoreService({ clock: () => now, scheduler: { set: () => 0, clear: () => {} } })
  service.setConnection('connected')
  const wire = (seq: number, fields: Record<string, unknown>) => normalizeCoreEvent({ name: 'core.signal', session: 's', generation: 1, seq, age_ms: 0, ...fields })
  const snapshot = normalizeCoreEvent({
    name: 'core.snapshot', session: 's', replaces_session: null, generation: 1, watermark: 0, age_ms: 0,
    facts: { turn: null, thinking: false, executing: null, listening: false, generated: false, playback: null, startup: 'idle', partial: false, apps: null, failed_turn: false, persistent_error: false },
    fences: { cancelled: false, stopped: false, cleaned_up: false, turn_ended: false, overflow: false, playbacks: [], commands: [], candidates: [] },
    output: null, microphone: null, candidate: null,
  })
  assert.ok(service.ingest(snapshot))
  assert.ok(service.ingest(wire(1, { kind: 'turn-start', turn: 't' })))
  assert.ok(service.ingest(wire(2, { kind: 'playback-start', turn: 't', playback: 't:1', confirmed: true })))
  assert.ok(service.ingest(wire(3, { kind: 'output', turn: 't', playback: 't:1', level: 0.2, peak: 0.3, bands: [0.1, 0.2, 2, -1], flux: 0.7 })))
  assert.equal(service.getSnapshot().state, 'SPEAKING')
  assert.deepEqual(service.readSignals(now), { output: 0.2, peak: 0.3, microphone: 0, bands: [0.1, 0.2, 1, 0], flux: 0.7 })
  // An older Core sends no spectrum: the level still arrives, alone.
  assert.ok(service.ingest(wire(4, { kind: 'output', turn: 't', playback: 't:1', level: 0.25, peak: 0.3 })))
  assert.deepEqual(service.readSignals(now), { output: 0.25, peak: 0.3, microphone: 0 })
  // A malformed spectrum is dropped without losing the level.
  assert.ok(service.ingest(wire(5, { kind: 'output', turn: 't', playback: 't:1', level: 0.3, peak: 0.3, bands: [0.1, 'x'], flux: 0.2 })))
  assert.deepEqual(service.readSignals(now), { output: 0.3, peak: 0.3, microphone: 0 })
  assert.ok(service.ingest(wire(6, { kind: 'output', turn: 't', playback: 't:1', level: 0.3, peak: 0.3, bands: [0.3, 0.3, 0.3, 0.3], flux: 0.2 })))
  now += 300
  assert.deepEqual(service.readSignals(now), { output: 0, peak: 0, microphone: 0 }, 'stale levels take their spectrum with them')
  // A new reply on a device that reports its latency: the duration reaches the reader, bounded.
  now += 10
  assert.ok(service.ingest(wire(7, { kind: 'playback-end', turn: 't', playback: 't:1', outcome: 'ended' })))
  assert.ok(service.ingest(wire(8, { kind: 'playback-start', turn: 't', playback: 't:2', confirmed: true, latency_ms: 182.9 })))
  assert.ok(service.ingest(wire(9, { kind: 'output', turn: 't', playback: 't:2', level: 0.2, peak: 0.3 })))
  assert.deepEqual(service.readSignals(now), { output: 0.2, peak: 0.3, microphone: 0, latencyMs: 182.9 })
  assert.ok(service.ingest(wire(10, { kind: 'playback-end', turn: 't', playback: 't:2', outcome: 'ended' })))
  assert.ok(service.ingest(wire(11, { kind: 'playback-start', turn: 't', playback: 't:3', confirmed: true, latency_ms: 60000 })))
  assert.ok(service.ingest(wire(12, { kind: 'output', turn: 't', playback: 't:3', level: 0.2, peak: 0.3 })))
  assert.equal(service.readSignals(now).latencyMs, 1000)
  service.dispose()
})
