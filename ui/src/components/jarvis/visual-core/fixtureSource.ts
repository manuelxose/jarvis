import type { VisualCoreSignals, VisualCoreSource } from '../../../services/visual-core-service.ts'
import { STATE_SPECS } from './visualCoreGeometry.ts'
import type { VisualState } from './visualCoreMachine.ts'

/** Fixture-only static source for the browser review harness and visual specs; never use when a bridge or endpoint exists. */
export function fakeSource(state: VisualState): VisualCoreSource {
  const snapshot = {
    state,
    label: STATE_SPECS[state].label,
    detail: null,
    connection: state === 'DISCONNECTED' ? ('disconnected' as const) : ('connected' as const),
    awaitingSnapshot: false,
    reason: null,
    partial: false,
    startup: 'idle' as const,
    session: false,
    apps: null,
  }
  const output = state === 'SPEAKING' || state === 'STARTING' ? 0.5 : 0
  const signals = { output, peak: output, microphone: 0 }
  return { getSnapshot: () => snapshot, subscribe: () => () => {}, readSignals: () => signals }
}

export const STARTUP_SCENARIOS = ['startup-full', 'startup-reduced', 'startup-fast', 'startup-muted', 'startup-interrupted'] as const
export type StartupScenario = (typeof STARTUP_SCENARIOS)[number]

/** Fixture-only startup sources for the review harness; never used in production paths. */
export function startupSource(scenario: StartupScenario): VisualCoreSource {
  const interrupted = scenario === 'startup-interrupted'
  const state: VisualState = interrupted ? 'STOPPING' : 'STARTING'
  const snapshot = {
    state,
    label: STATE_SPECS[state].label,
    detail: interrupted ? null : 'Welcome',
    connection: 'connected' as const,
    awaitingSnapshot: false,
    reason: null,
    partial: false,
    startup: interrupted ? ('cancelled' as const) : ('announcing' as const),
    session: false,
    apps: interrupted ? null : { ready: 2, failed: 0, pending: 0, total: 2 },
  }
  const output = scenario === 'startup-full' || scenario === 'startup-reduced' || scenario === 'startup-fast' ? 0.5 : 0
  const signals = { output, peak: output, microphone: 0 }
  return { getSnapshot: () => snapshot, subscribe: () => () => {}, readSignals: () => signals }
}

export const AUDIO_FIXTURES = ['silence', 'speech', 'ramp', 'tone-low', 'tone-low-mid', 'tone-high-mid', 'tone-high', 'mic'] as const
export type AudioFixture = (typeof AUDIO_FIXTURES)[number]

/** Loudest raw level the fixtures produce: about what a loud spoken phrase measures at the device. */
const LOUD = 0.28
const noBands = [0, 0, 0, 0]

/** Fixture-only synthetic levels, a pure function of the time asked for. They stand in for the Core's measurements
 * in the laboratory and in captures, and are never evidence of real playback.
 */
export function audioFixture(kind: AudioFixture, amp: number): (nowMs: number) => VisualCoreSignals {
  const tone = AUDIO_FIXTURES.indexOf(kind) - 3
  return nowMs => {
    const t = nowMs / 1000
    if (kind === 'silence') return { output: 0, peak: 0, microphone: 0, bands: noBands, flux: 0 }
    if (kind === 'mic') return { output: 0, peak: 0, microphone: amp * LOUD * (0.55 + 0.45 * Math.sin(t * 5.3) * Math.sin(t * 1.7)), bands: noBands, flux: 0 }
    if (tone >= 0) {
      const level = amp * LOUD
      return { output: level * Math.SQRT1_2, peak: level, microphone: 0, bands: noBands.map((_, i) => (i === tone ? level : 0)), flux: 0 }
    }
    if (kind === 'ramp') {
      const level = amp * LOUD * Math.min(1, t / 4)
      return { output: level, peak: level * 1.3, microphone: 0, bands: [level * 0.7, level, level * 0.6, level * 0.3], flux: 0 }
    }
    // Speech-like: about three syllables a second, each with its own balance of bands and a sharp start.
    const syllable = Math.floor(t * 3.1)
    const phase = t * 3.1 - syllable
    const pause = syllable % 7 === 6 ? 0 : 1
    const envelope = pause * Math.sin(Math.PI * Math.min(1, phase * 1.25)) ** 0.6
    const level = amp * LOUD * envelope
    const tilt = (syllable * 0.618) % 1
    return {
      output: level, peak: Math.min(1, level * 1.6), microphone: 0,
      bands: [level * (0.9 - 0.5 * tilt), level * 0.9, level * (0.3 + 0.6 * tilt), level * 0.5 * tilt],
      flux: pause * (phase < 0.12 ? 0.6 : 0.05),
    }
  }
}

/** A static state with fixture levels driven by the clock. */
export function audioSource(state: VisualState, kind: AudioFixture, amp: number): VisualCoreSource {
  const base = fakeSource(state)
  const read = audioFixture(kind, amp)
  return { ...base, readSignals: now => read(now ?? performance.now()) }
}