import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  advanceHud, coilPath, COILS, createHudMotion, HISTORY, HUD_PROFILES, HUD_RINGS, HUD_VARIANTS, reactorPose, ringPose, ringPresence, ringsFor, settleHud,
  spinFor, trianglePath, wavePath,
  type HudMotion,
} from '../src/components/jarvis/visual-core/hudModel.ts'
import { VARIANT_SPECS, type VariantId } from '../src/components/jarvis/visual-core/visualCoreGeometry.ts'
import { VISUAL_STATES, type StartupPhase, type VisualState } from '../src/components/jarvis/visual-core/visualCoreMachine.ts'

const run = (m: HudMotion, state: VisualState, ms: number, level = 0, startup: StartupPhase = 'idle') => {
  for (let t = 0; t < ms; t += 20) advanceHud(m, { state, variant: 'command-center', startup, level, dtMs: 20 })
}
const coordinates = (d: string) => [...d.matchAll(/[ML] (-?[\d.]+) (-?[\d.]+)/g)].map(c => Math.hypot(Number(c[1]), Number(c[2])))

describe('HUD rings', () => {
  it('stay inside the space each variant reserves and inside its element budget', () => {
    for (const variant of Object.keys(HUD_VARIANTS) as VariantId[]) {
      const { extent, bars } = HUD_VARIANTS[variant]
      const rings = ringsFor(variant)
      for (const ring of rings) for (const r of coordinates(ring.d)) assert.ok(r + ring.width / 2 <= extent, `${variant}/${ring.id}`)
      for (const r of coordinates(wavePath(Array(HISTORY).fill(1), bars))) assert.ok(r <= extent, `${variant}/wave`)
      // Coils, triangle, wave, core arc and glyph; the larger ones add glow and charge, then text band and shock ring.
      assert.ok(rings.length + [5, 7, 9][HUD_VARIANTS[variant].tier - 1]! <= VARIANT_SPECS[variant].elements, variant)
    }
  })

  it('the triangle points down and leaves the state glyph free', () => {
    const points = [...trianglePath(1.62).matchAll(/Q (-?[\d.]+) (-?[\d.]+)/g)].map(c => [Number(c[1]), Number(c[2])] as const)
    assert.equal(points.length, 3)
    const tip = points.reduce((low, c) => (c[1] > low[1] ? c : low))
    assert.ok(Math.abs(tip[0]) < 0.001)
    assert.ok(Math.abs(Math.min(...points.map(c => c[1]))) > 0.62, 'the top side passes above the core ring')
  })

  it('the waveform only shows measured levels: silence is an even rest ring, the newest level enters at the top', () => {
    const tips = (d: string) => coordinates(d).filter((_, i) => i % 2 === 1)
    const rest = tips(wavePath(Array(HISTORY).fill(0), 72))
    assert.ok(Math.max(...rest) - Math.min(...rest) < 0.001)
    const history = Array<number>(HISTORY).fill(0)
    history[0] = 1
    const t = tips(wavePath(history, 72))
    assert.equal(t.indexOf(Math.max(...t)), 0)
    assert.ok(t[0]! > t[36]!)
  })
})

describe('HUD motion', () => {
  it('assembles once on the first live state and never replays it after a reconnect', () => {
    const m = createHudMotion()
    settleHud(m, 'DISCONNECTED')
    assert.equal(m.assembled, 1)
    advanceHud(m, { state: 'IDLE', variant: 'command-center', startup: 'idle', level: 0, dtMs: 20 })
    assert.ok(m.assembled < 0.05)
    run(m, 'IDLE', 3000)
    assert.equal(m.assembled, 1)
    settleHud(m, 'DISCONNECTED')
    run(m, 'IDLE', 20)
    assert.equal(m.assembled, 1)
  })

  it('startup assembly follows the real phase and waits there, whatever time passes', () => {
    const m = createHudMotion()
    let last = 0
    for (const phase of ['idle', 'acknowledged', 'initializing', 'announcing'] as const) {
      run(m, 'STARTING', 5000, 0, phase)
      assert.ok(m.assembled > last && m.assembled < 1, phase)
      const held = m.assembled
      run(m, 'STARTING', 5000, 0, phase)
      assert.equal(m.assembled, held, phase)
      last = held
    }
  })

  it('changing state changes the speed without a jump in angle', () => {
    const m = createHudMotion()
    run(m, 'IDLE', 4000)
    const before = m.turn
    advanceHud(m, { state: 'EXECUTING', variant: 'command-center', startup: 'idle', level: 0, dtMs: 33 })
    assert.ok(m.turn - before < 0.1)
    run(m, 'EXECUTING', 3000)
    assert.ok(Math.abs(m.spin - HUD_PROFILES.EXECUTING.spin) < 0.01)
  })

  it('keeps history bounded and clears it when a state settles', () => {
    const m = createHudMotion()
    run(m, 'SPEAKING', 10_000, 0.7)
    assert.equal(m.history.length, HISTORY)
    assert.ok(m.history.every(v => v === 0.7))
    settleHud(m, 'DISCONNECTED')
    assert.ok(m.history.every(v => v === 0))
  })

  it('invalid level or time never reaches the geometry', () => {
    const m = createHudMotion()
    for (const bad of [Number.NaN, Infinity, -Infinity, -5, 99]) {
      advanceHud(m, { state: 'SPEAKING', variant: 'command-center', startup: 'idle', level: bad, dtMs: 50 })
      advanceHud(m, { state: 'SPEAKING', variant: 'command-center', startup: 'idle', level: 0.5, dtMs: bad })
    }
    assert.ok(m.history.every(v => v >= 0 && v <= 1))
    HUD_RINGS.forEach((ring, i) => {
      const pose = ringPose(m, ring, i, HUD_RINGS.length)
      assert.ok([pose.rotate, pose.scale, pose.opacity].every(Number.isFinite), ring.id)
    })
    assert.ok(Object.values(reactorPose(m)).every(Number.isFinite))
  })

  it('failure and stop are still; offline only the large core turns, without any level', () => {
    const still = (variant: VariantId) => VISUAL_STATES.filter(s => spinFor(s, variant) === 0).sort()
    assert.deepEqual(still('command-center'), ['ERROR', 'STOPPING'])
    assert.deepEqual(still('compact-overlay'), ['DISCONNECTED', 'ERROR', 'STOPPING'])
    assert.equal(HUD_PROFILES.DISCONNECTED.input, null)
  })

  it('coils ignite one by one and all of them end up lit', () => {
    const m = createHudMotion()
    const seen = new Set<number>()
    for (let t = 0; t < 3000; t += 20) {
      advanceHud(m, { state: 'IDLE', variant: 'command-center', startup: 'idle', level: 0, dtMs: 20 })
      seen.add(reactorPose(m).coils)
    }
    assert.equal(seen.size, COILS + 1)
    assert.equal(reactorPose(m).coils, COILS)
    assert.equal(coilPath(COILS).match(/M /g)!.length, COILS)
  })

  it('a state change sends one shock ring; the first state and a safety state send none', () => {
    const m = createHudMotion()
    run(m, 'IDLE', 20)
    assert.equal(m.shock, 1)
    run(m, 'THINKING', 20)
    assert.ok(m.shock < 0.1)
    run(m, 'THINKING', 1000)
    assert.equal(reactorPose(m).shockOpacity, 0)
    settleHud(m, 'ERROR')
    assert.equal(m.shock, 1)
  })

  it('the measured level raises the light of the reactor', () => {
    const quiet = createHudMotion()
    const loud = createHudMotion()
    loud.history[0] = 0.5
    assert.ok(reactorPose(loud).energy > reactorPose(quiet).energy)
  })

  it('ring presence reaches both ends for every ring', () => {
    for (let i = 0; i < 10; i++) {
      assert.equal(ringPresence(0, i, 10), 0)
      assert.equal(ringPresence(1, i, 10), 1)
    }
  })
})
