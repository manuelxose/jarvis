/** Turns the measured playback telemetry into the smooth values the shaders read. No clock, no randomness and no
 * audio of its own: silence in is silence out. The Core measures the spectrum of every slice the device accepted
 * (see core_signals.pcm_bands); a Core that sends no bands still drives everything that depends on the level alone.
 */
import type { AudioLook } from './reactorLook.ts'

export interface RawAudio {
  /** RMS of the slice the device accepted, 0..1 of full scale. */
  readonly output: number
  readonly peak: number
  /** Amplitude in 80-250, 250-800, 800-2500 and 2500-8000 Hz, 0..1 of full scale. */
  readonly bands?: readonly number[]
  /** Spectral flux against the previous slice, 0..1. */
  readonly flux?: number
}

export interface AudioFrame {
  rms: number
  peak: number
  bass: number
  lowMid: number
  highMid: number
  treble: number
  flux: number
  /** 1 at a speech onset, then decaying. */
  pulse: number
  /** 0..1: something audible is playing. */
  speech: number
  /** True only on the frame an onset is detected. */
  onset: boolean
}

export interface AudioReactive extends AudioFrame { sinceOnsetMs: number; lastLevel: number }

const PULSE_DECAY_MS = 220
const SPEECH_RELEASE_MS = 250
const CHANNELS = ['bass', 'lowMid', 'highMid', 'treble'] as const

export const createAudioReactive = (): AudioReactive =>
  ({ rms: 0, peak: 0, bass: 0, lowMid: 0, highMid: 0, treble: 0, flux: 0, pulse: 0, speech: 0, onset: false, sinceOnsetMs: Infinity, lastLevel: 0 })

export function resetAudioReactive(a: AudioReactive): void {
  Object.assign(a, createAudioReactive())
}

const finite = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 0)

/** Noise-floor compensation, gain and a soft knee: quiet speech stays visible and loud speech does not clip flat. */
function normalise(raw: number, floor: number, gain: number): number {
  const v = Math.max(0, finite(raw) - floor) / (1 - floor)
  return Math.min(1, v * gain) ** 0.75
}

/** alpha = 1 - exp(-dt / tau): the same curve at any frame rate. */
const ease = (current: number, target: number, dtMs: number, tauMs: number) => current + (target - current) * (1 - Math.exp(-dtMs / tauMs))

export function stepAudioReactive(a: AudioReactive, raw: RawAudio, dtMs: number, cfg: AudioLook): AudioFrame {
  const dt = Number.isFinite(dtMs) ? Math.min(100, Math.max(0, dtMs)) : 0
  const level = finite(raw.output)
  const audible = level > cfg.noiseFloor
  const follow = (current: number, target: number) => ease(current, target, dt, target > current ? cfg.attackMs : cfg.releaseMs)

  a.rms = follow(a.rms, normalise(level, cfg.noiseFloor, cfg.sensitivity.rms))
  a.peak = follow(a.peak, normalise(raw.peak, cfg.noiseFloor, cfg.sensitivity.rms * 0.6))
  CHANNELS.forEach((name, i) => {
    a[name] = follow(a[name], audible ? normalise(raw.bands?.[i] ?? 0, cfg.noiseFloor * 0.5, cfg.sensitivity[name]) : 0)
  })
  // Without a measured spectrum the rise of the level is the only onset evidence there is.
  const flux = audible ? (raw.flux === undefined ? Math.min(1, Math.max(0, level - a.lastLevel) * 6) : finite(raw.flux)) : 0
  a.lastLevel = level
  a.flux = follow(a.flux, flux)
  a.speech = ease(a.speech, audible ? 1 : 0, dt, audible ? cfg.attackMs : SPEECH_RELEASE_MS)

  a.sinceOnsetMs += dt
  a.onset = dt > 0 && audible && flux >= cfg.onsetThreshold && a.sinceOnsetMs >= cfg.onsetRefractoryMs
  if (a.onset) {
    a.sinceOnsetMs = 0
    a.pulse = 1
  } else {
    a.pulse *= Math.exp(-dt / PULSE_DECAY_MS)
  }
  return a
}
