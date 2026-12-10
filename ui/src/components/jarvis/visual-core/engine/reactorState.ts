/** From the authoritative state and the measured levels to the numbers the shaders read. Pure: callers pass dt.
 * The state decides which input may move the energy at all, so an offline or silent reactor cannot look like speech.
 */
import type { VisualState } from '../visualCoreMachine.ts'
import { createAudioReactive, createDelayLine, delayAudio, resetAudioReactive, resetDelayLine, stepAudioReactive, type AudioReactive, type DelayLine, type RawAudio } from './audioReactive.ts'

/** The measured levels as the visual-core service reports them. */
export interface ReactorSignals extends RawAudio {
  readonly microphone: number
  /** Output latency the device reported for the playback, in ms. */
  readonly latencyMs?: number
}
const MAX_DELAY_MS = 400
import type { ReactorLook } from './reactorLook.ts'

export const SECTORS = 10
export const MAX_PULSES = 4
const PULSE_LIFE_S = 0.9
/** Seconds of motion a still frame is drawn at. */
const REST_FLOW = 6

/** Share of the full energy each state shows. Offline keeps a silhouette, never a lit reactor. */
const POWER: Partial<Record<VisualState, number>> = { DISCONNECTED: 0.07, STOPPING: 0.22, ERROR: 0.42 }
const SPEECH_STATES: readonly VisualState[] = ['SPEAKING', 'STARTING']
const THINKING: Partial<Record<VisualState, number>> = { THINKING: 1, EXECUTING: 0.7 }

export interface ReactorFrame {
  state: VisualState
  time: number
  dt: number
  power: number
  /** Boot sequence, each 0..1 and each later than the one before: sectors, plasma, core. */
  ignition: number
  formation: number
  coreIgnite: number
  assembled: number
  listen: number
  think: number
  error: number
  mic: number
  /** Accumulated phases: speed can follow the audio without the motion ever jumping. */
  flow: number
  waveOut: number
  waveIn: number
  thinkPhase: number
  scan: number
  /** Outward push of the containment field, from the low band. */
  field: number
  readonly audio: AudioReactive
  /** The output levels wait here for the device to play them. */
  readonly line: DelayLine
  delayMs: number
  /** Sound accepted before the reply ended and still to be heard, in ms. */
  tailMs: number
  readonly sectors: Float32Array
  /** x = age in seconds or -1, y = strength, per pulse. */
  readonly pulses: Float32Array
}

export function createReactorFrame(): ReactorFrame {
  return {
    state: 'DISCONNECTED', time: 0, dt: 0, power: POWER.DISCONNECTED!, ignition: 1, formation: 1, coreIgnite: 1, assembled: 1,
    listen: 0, think: 0, error: 0, mic: 0, flow: REST_FLOW, waveOut: 0, waveIn: 0, thinkPhase: 0, scan: 40, field: 0,
    audio: createAudioReactive(), line: createDelayLine(), delayMs: 0, tailMs: 0, sectors: new Float32Array(SECTORS).fill(0.6), pulses: new Float32Array(MAX_PULSES * 4).fill(-1),
  }
}

export interface ReactorStep {
  readonly state: VisualState
  /** Share of the reactor assembled so far and its brightness, both from the HUD motion model. */
  readonly assembled: number
  readonly brightness: number
  readonly signals: ReactorSignals
  readonly dtMs: number
  /** Jump to the final frame of the state: reduced motion and the states that do not animate. */
  readonly settle?: boolean
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v))
const SILENCE: ReactorSignals = { output: 0, peak: 0, microphone: 0 }

export function advanceReactor(f: ReactorFrame, input: ReactorStep, look: ReactorLook): ReactorFrame {
  const dtMs = Number.isFinite(input.dtMs) ? Math.min(100, Math.max(0, input.dtMs)) : 0
  const dt = (dtMs / 1000) * look.speed
  const settle = input.settle === true
  const k = settle ? 1 : 1 - Math.exp(-dt * 5)
  const toward = (current: number, target: number) => current + (target - current) * k
  const speaking = SPEECH_STATES.includes(input.state)
  const listening = input.state === 'LISTENING'

  // Outside speech the input is silence, so the energy releases over the configured time; a still frame has none.
  // The device plays a slice some time after accepting it: the light waits that long, less what the screen adds anyway.
  // A reply that ended is still sounding for that time; a cancelled one is not, so only SUCCESS plays the tail.
  const reported = input.signals.latencyMs
  if (speaking) {
    if (typeof reported === 'number' && Number.isFinite(reported)) f.delayMs = Math.min(MAX_DELAY_MS, Math.max(0, reported - look.audio.displayLagMs))
    f.tailMs = f.delayMs
  } else {
    f.tailMs = input.state === 'SUCCESS' ? Math.max(0, f.tailMs - dtMs) : 0
    if (f.tailMs <= 0) f.delayMs = 0
  }
  if (settle) { resetAudioReactive(f.audio); resetDelayLine(f.line) }
  const heard = delayAudio(f.line, speaking ? input.signals : SILENCE, dtMs, f.delayMs)
  const audio = settle ? f.audio : stepAudioReactive(f.audio, speaking || f.tailMs > 0 ? heard : SILENCE, dtMs, look.audio)

  f.state = input.state
  f.dt = dt
  f.time = settle ? REST_FLOW : f.time + dt
  f.power = toward(f.power, (POWER[input.state] ?? 1) * clamp01(input.brightness + 0.1))
  f.assembled = clamp01(input.assembled)
  f.ignition = clamp01(f.assembled * 1.6)
  f.formation = clamp01((f.assembled - 0.3) / 0.45)
  f.coreIgnite = clamp01((f.assembled - 0.65) / 0.3)
  f.listen = toward(f.listen, listening ? 1 : 0)
  f.think = toward(f.think, THINKING[input.state] ?? 0)
  f.error = toward(f.error, input.state === 'ERROR' ? 1 : 0)
  const mic = listening && Number.isFinite(input.signals.microphone) ? clamp01(input.signals.microphone * look.audio.sensitivity.rms) : 0
  f.mic = settle ? 0 : f.mic + (mic - f.mic) * (1 - Math.exp(-dtMs / (mic > f.mic ? look.audio.attackMs : look.audio.releaseMs)))
  f.field = audio.bass

  if (settle) {
    f.flow = REST_FLOW
    f.waveOut = f.waveIn = f.thinkPhase = 0
    f.scan = 40
    f.pulses.fill(-1)
  } else {
    f.flow += dt * (0.55 + 0.9 * audio.highMid + 0.5 * f.think)
    f.waveOut += dt * (0.6 + 1.8 * audio.bass + 0.8 * audio.rms)
    f.waveIn += dt * (0.5 + 1.2 * f.mic)
    f.thinkPhase = (f.thinkPhase + dt * 0.55 * f.think) % 1
    f.scan = (f.scan + dt * 16) % 360
    for (let i = 0; i < MAX_PULSES; i++) {
      const age = f.pulses[i * 4]!
      if (age >= 0) f.pulses[i * 4] = age + dt > PULSE_LIFE_S ? -1 : age + dt
    }
    if (audio.onset) {
      // Reuse an idle slot, or the oldest shell if all four are still travelling.
      let slot = 0
      for (let i = 0; i < MAX_PULSES; i++) {
        if (f.pulses[i * 4]! < 0) { slot = i; break }
        if (f.pulses[i * 4]! > f.pulses[slot * 4]!) slot = i
      }
      f.pulses[slot * 4] = 0
      f.pulses[slot * 4 + 1] = 0.45 + 0.55 * audio.flux
    }
  }

  // Each sector follows the band its position stands for (low at the top, high at the bottom, mirrored left and right),
  // the lower mids lift all of them and carry a brightness around the ring, and thought pulls them into step.
  const bands = [audio.bass, audio.lowMid, audio.highMid, audio.treble]
  const beat = 0.5 + 0.5 * Math.sin(f.thinkPhase * 2 * Math.PI)
  for (let i = 0; i < SECTORS; i++) {
    const deg = i * (360 / SECTORS)
    const x = (Math.min(deg, 360 - deg) / 180) * 3
    const lo = Math.floor(x)
    const band = bands[lo]! + (bands[Math.min(3, lo + 1)]! - bands[lo]!) * (x - lo)
    const transfer = Math.max(0, Math.cos(((deg * Math.PI) / 180) - f.waveOut * 2))
    const idle = 0.05 * Math.sin(f.flow * 0.8 + i * 2.4)
    f.sectors[i] = 0.58 + idle + 0.3 * audio.lowMid + 0.5 * band + 0.25 * audio.lowMid * transfer + 0.3 * f.think * beat
  }
  return f
}
