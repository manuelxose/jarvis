/** The approved look of the reactor, as data. Bump LOOK_VERSION whenever a value changes: screenshots are only
 * comparable within one version. The VFX laboratory edits the live copy below; production never writes to it.
 */
export const LOOK_VERSION = 2

export type QualityLevel = 'LOW' | 'MEDIUM' | 'HIGH' | 'ULTRA'
export const QUALITY_LEVELS: readonly QualityLevel[] = ['LOW', 'MEDIUM', 'HIGH', 'ULTRA']

export interface QualityProfile {
  /** Integration steps through the plasma volume. */
  readonly steps: number
  readonly octaves: number
  /** Backing-store pixels per CSS pixel, before the device ratio cap. */
  readonly scale: number
}
/** Every level keeps the same layers and the same look; only sampling and resolution change. */
export const QUALITY: Readonly<Record<QualityLevel, QualityProfile>> = {
  LOW: { steps: 14, octaves: 3, scale: 0.6 },
  MEDIUM: { steps: 22, octaves: 3, scale: 0.8 },
  HIGH: { steps: 36, octaves: 4, scale: 1 },
  ULTRA: { steps: 56, octaves: 5, scale: 2 },
}

export const LAYERS = ['containment', 'electromagnetic', 'plasma', 'core', 'hologram', 'waves'] as const
export type LayerId = (typeof LAYERS)[number]

export interface AudioLook {
  /** Raw level below this is silence. */
  noiseFloor: number
  attackMs: number
  releaseMs: number
  /** Gain from measured full-scale amplitude to the 0..1 the shaders use. */
  sensitivity: { rms: number; bass: number; lowMid: number; highMid: number; treble: number }
  /** Spectral flux (0..1) that counts as a speech onset. */
  onsetThreshold: number
  onsetRefractoryMs: number
  /** What transport, smoothing and the screen already add between a level and its light, in ms. The light waits for the device latency less this. */
  displayLagMs: number
}

export interface ReactorLook {
  version: number
  exposure: number
  coreIntensity: number
  plasmaDensity: number
  turbulence: number
  segmentGain: number
  bloomThreshold: number
  bloomSmoothing: number
  bloomIntensity: number
  bloomRadius: number
  /** Chromatic fringe of the lens, 0..1. */
  scatter: number
  hologramOpacity: number
  interference: number
  distortion: number
  /** Multiplier of every motion clock. */
  speed: number
  quality: QualityLevel | 'auto'
  maxPixelRatio: number
  layers: Record<LayerId, boolean>
  bloom: boolean
  audio: AudioLook
  /** sRGB. The brightest regions go white through tone mapping, not through these. */
  palette: { deep: string; blue: string; cyan: string; plasma: string; highlight: string; hot: string; warn: string }
}

export const DEFAULT_LOOK: Readonly<ReactorLook> = {
  version: LOOK_VERSION,
  exposure: 1,
  coreIntensity: 1,
  plasmaDensity: 1,
  turbulence: 0.5,
  segmentGain: 3.2,
  bloomThreshold: 1.1,
  bloomSmoothing: 0.25,
  bloomIntensity: 0.7,
  bloomRadius: 0.7,
  scatter: 0.5,
  hologramOpacity: 1,
  interference: 0.6,
  distortion: 0.6,
  speed: 1,
  quality: 'auto',
  maxPixelRatio: 2,
  layers: { containment: true, electromagnetic: true, plasma: true, core: true, hologram: true, waves: true },
  bloom: true,
  audio: {
    noiseFloor: 0.012,
    attackMs: 35,
    releaseMs: 180,
    sensitivity: { rms: 3.5, bass: 5, lowMid: 4, highMid: 5, treble: 8 },
    onsetThreshold: 0.2,
    onsetRefractoryMs: 140,
    displayLagMs: 80,   // measured: light followed an accepted slice by 80 ms (speech-sync report)
  },
  palette: { deep: '#03304f', blue: '#057EBD', cyan: '#27CFFF', plasma: '#73E5FF', highlight: '#C4F5FF', hot: '#F7FDFF', warn: '#E8AC46' },
}

/** The values the engine reads on every frame. */
export const look: ReactorLook = structuredClone(DEFAULT_LOOK) as ReactorLook

/** Capture and laboratory controls. Null in production: the reactor then runs on the real clock. */
export const lab: { freezeAt: number | null } = { freezeAt: null }

/** GPU milliseconds per frame the governor aims to stay under, and the headroom it wants before it raises quality. */
const BUDGET_MS = 11
const HEADROOM_MS = 4.5
const DOWN_AFTER = 45
const UP_AFTER = 240

export interface QualityGovernor { level: QualityLevel; over: number; under: number }
export const createQualityGovernor = (level: QualityLevel = 'HIGH'): QualityGovernor => ({ level, over: 0, under: 0 })

/** Feed one frame. *gpuMs* is the measured GPU time, or null where the timer query is missing; then only late frames
 * (the interval between two drawn frames) can lower quality and nothing raises it again. Returns true when the level changed.
 */
export function governQuality(g: QualityGovernor, gpuMs: number | null, intervalMs: number, targetIntervalMs: number): boolean {
  const late = gpuMs === null ? intervalMs > targetIntervalMs * 1.35 : gpuMs > BUDGET_MS
  const idle = gpuMs !== null && gpuMs < HEADROOM_MS
  g.over = late ? g.over + 1 : 0
  g.under = idle ? g.under + 1 : 0
  const i = QUALITY_LEVELS.indexOf(g.level)
  if (g.over >= DOWN_AFTER && i > 0) {
    g.level = QUALITY_LEVELS[i - 1]!
    g.over = g.under = 0
    return true
  }
  if (g.under >= UP_AFTER && i < QUALITY_LEVELS.length - 1) {
    g.level = QUALITY_LEVELS[i + 1]!
    g.over = g.under = 0
    return true
  }
  return false
}
