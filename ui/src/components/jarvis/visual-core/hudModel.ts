/** Pure geometry and motion for the arc reactor (a Mark VI triangle in its coil ring) around the semantic core.
 * Unit = half the core side, like visualCoreGeometry. No clock inside: callers pass dt and the measured level.
 * The waveform is the recent history of that level, never invented audio.
 */
import type { VariantId } from './visualCoreGeometry.ts'
import type { StartupPhase, VisualState } from './visualCoreMachine.ts'

type Arc = readonly [startDeg: number, sweepDeg: number]

const polar = (deg: number, r: number): [number, number] => {
  const a = ((deg - 90) * Math.PI) / 180
  return [r * Math.cos(a), r * Math.sin(a)]
}
const pair = ([x, y]: readonly [number, number]) => `${x.toFixed(4)} ${y.toFixed(4)}`
const point = (deg: number, r: number) => pair(polar(deg, r))
const arcs = (r: number, list: readonly Arc[]) =>
  list.map(([start, sweep]) => `M ${point(start, r)} A ${r} ${r} 0 ${sweep > 180 ? 1 : 0} 1 ${point(start + sweep, r)}`).join(' ')
const ticks = (count: number, from: number, to: number, longEvery = 0, longTo = to) =>
  Array.from({ length: count }, (_, i) => {
    const deg = (i * 360) / count
    return `M ${point(deg, from)} L ${point(deg, longEvery && i % longEvery === 0 ? longTo : to)}`
  }).join(' ')

/** Inverted triangle with rounded corners; *round* is the share of each side spent on a corner. */
export function trianglePath(circumradius: number, round = 0.12): string {
  const v = [60, 180, 300].map(deg => polar(deg, circumradius))
  const toward = (a: [number, number], b: [number, number]): [number, number] => [a[0] + (b[0] - a[0]) * round, a[1] + (b[1] - a[1]) * round]
  return v.map((c, i) => {
    const before = v[(i + 2) % 3]!
    const after = v[(i + 1) % 3]!
    return `${i ? 'L' : 'M'} ${pair(toward(c, before))} Q ${pair(c)} ${pair(toward(c, after))}`
  }).join(' ') + ' Z'
}

export const TRIANGLE_RADIUS = 1.62
export const COILS = 12
const COIL_PITCH = 360 / COILS
const COIL_SWEEP = 23
export const COIL_RADIUS = 1.44
export const COIL_WIDTH = 0.44
/** The first *lit* coils, centred on their pitch so none hides entirely behind a triangle corner. */
export const coilPath = (lit: number) => arcs(COIL_RADIUS, Array.from({ length: lit }, (_, i) => [i * COIL_PITCH + (COIL_PITCH - COIL_SWEEP) / 2, COIL_SWEEP] as const))

/** Text baseline inside the engraved band, in hundredths: browsers round glyph widths at font sizes below one unit. */
export const BAND_TEXT_RADIUS = 240
export const bandTextPath = arcs(BAND_TEXT_RADIUS, [[0, 180], [180, 180]]).replace(/ M [-\d. ]+ A/, ' A')

export interface HudRing {
  readonly id: string
  /** Lowest detail level that draws this ring: 1 = compact overlay, 3 = Command Center. */
  readonly tier: 1 | 2 | 3
  readonly d: string
  readonly width: number
  readonly opacity: number
  /** Degrees per second at spin 1; the sign is the direction. */
  readonly speed: number
  readonly warm?: boolean
  readonly halo?: boolean
}

/** Inner to outer: this is also the order in which rings lock into place. The coils and the triangle are drawn apart. */
export const HUD_RINGS: readonly HudRing[] = [
  { id: 'collar', tier: 3, d: ticks(60, 1.7, 1.74), width: 0.03, opacity: 0.7, speed: 10 },
  { id: 'teeth', tier: 1, d: ticks(72, 1.8, 1.93), width: 0.055, opacity: 1, speed: -14 },
  { id: 'shield', tier: 3, d: arcs(2.74, [[8, 72], [96, 18], [120, 50], [206, 30], [244, 7], [255, 7], [266, 7], [290, 46]]), width: 0.07, opacity: 0.75, speed: -10, halo: true },
  { id: 'warm', tier: 3, d: arcs(2.74, [[178, 20], [342, 16]]), width: 0.07, opacity: 0.95, speed: -10, warm: true },
  { id: 'dial', tier: 3, d: ticks(120, 2.82, 2.86, 10, 2.9), width: 0.012, opacity: 0.6, speed: 5 },
  // A comet: each arc is thinner in angle than the one it trails, so the head reads brighter.
  { id: 'comet', tier: 3, d: [100, 70, 44, 24, 10].map(sweep => arcs(2.64, [[360 - sweep, sweep - 0.01]])).join(' '), width: 0.035, opacity: 0.9, speed: 64 },
  { id: 'outer', tier: 3, d: arcs(2.95, [[20, 128], [172, 58], [252, 92]]), width: 0.018, opacity: 0.85, speed: 9 },
]

export interface HudVariant { readonly tier: 1 | 2 | 3; readonly extent: number; readonly bars: number }
export const HUD_VARIANTS: Readonly<Record<VariantId, HudVariant>> = {
  'compact-overlay': { tier: 1, extent: 2.3, bars: 36 },
  'expanded-overlay': { tier: 2, extent: 2.3, bars: 72 },
  'command-center': { tier: 3, extent: 3, bars: 120 },
  startup: { tier: 3, extent: 3, bars: 120 },
}
export const ringsFor = (variant: VariantId) => HUD_RINGS.filter(r => r.tier <= HUD_VARIANTS[variant].tier)

interface HudProfile { readonly spin: number; readonly brightness: number; readonly input: 'output' | 'microphone' | null }
/** spin 0 marks the states that snap: levels are cleared at once and nothing eases into them. */
export const HUD_PROFILES: Readonly<Record<VisualState, HudProfile>> = {
  IDLE: { spin: 0.6, brightness: 0.9, input: null },
  LISTENING: { spin: 1.1, brightness: 1, input: 'microphone' },
  THINKING: { spin: 4, brightness: 1, input: null },
  SPEAKING: { spin: 1.6, brightness: 1, input: 'output' },
  EXECUTING: { spin: 6, brightness: 1, input: null },
  SUCCESS: { spin: 1, brightness: 1, input: null },
  STARTING: { spin: 3, brightness: 1, input: 'output' },
  ERROR: { spin: 0, brightness: 0.9, input: null },
  DISCONNECTED: { spin: 0, brightness: 0.7, input: null },
  STOPPING: { spin: 0, brightness: 0.5, input: null },
}

/** Standby turn of the large core while offline: decoration only, it carries no level. The overlays stay still. */
const STANDBY_SPIN = 0.5
export const spinFor = (state: VisualState, variant: VariantId) =>
  state === 'DISCONNECTED' && HUD_VARIANTS[variant].tier === 3 ? STANDBY_SPIN : HUD_PROFILES[state].spin

/** Share of the rings locked in for each real startup phase; never a function of elapsed time. */
const ASSEMBLED: Partial<Record<StartupPhase, number>> = { idle: 0.2, acknowledged: 0.4, initializing: 0.65, announcing: 0.9 }
const assembledFor = (state: VisualState, startup: StartupPhase) => (state === 'STARTING' ? (ASSEMBLED[startup] ?? 1) : 1)

export const HISTORY = 48
const HISTORY_STEP_S = 0.04
const ASSEMBLE_S = 2.4
const SHOCK_S = 0.9
const RETRACT_S = 0.4
const EASE_RATE = 4

export interface HudMotion {
  /** Accumulated spin-seconds; each ring angle is speed * turn, so a state change alters speed without a jump. */
  turn: number
  spin: number
  brightness: number
  assembled: number
  /** The first live state plays the assembly once; a reconnect does not repeat it. */
  booted: boolean
  readonly history: number[]
  sinceSample: number
  state: VisualState | null
  /** Progress of the ring that leaves the core when the state changes; 1 = gone. */
  shock: number
}

const REST_TURN = 4

export const createHudMotion = (): HudMotion =>
  ({ turn: REST_TURN, spin: 0, brightness: HUD_PROFILES.DISCONNECTED.brightness, assembled: 1, booted: false, history: Array<number>(HISTORY).fill(0), sinceSample: 0, state: null, shock: 1 })

/** Snap to the still frame of a state: reduced motion and the safety states. Startup phases stay readable in the core's own ticks. */
export function settleHud(m: HudMotion, state: VisualState): void {
  m.spin = 0
  m.brightness = HUD_PROFILES[state].brightness
  m.assembled = 1
  m.history.fill(0)
  m.sinceSample = 0
  m.state = state
  m.shock = 1
}

export function advanceHud(m: HudMotion, input: { state: VisualState; variant: VariantId; startup: StartupPhase; level: number; dtMs: number }): void {
  const profile = HUD_PROFILES[input.state]
  const dt = Number.isFinite(input.dtMs) ? Math.min(0.1, Math.max(0, input.dtMs / 1000)) : 0
  const level = Number.isFinite(input.level) ? Math.min(1, Math.max(0, input.level)) : 0
  if (!m.booted) {
    m.booted = true
    m.assembled = 0
  }
  if (m.state !== input.state) {
    if (m.state) m.shock = 0
    m.state = input.state
  }
  m.shock = Math.min(1, m.shock + dt / SHOCK_S)
  const k = 1 - Math.exp(-EASE_RATE * dt)
  m.spin += (spinFor(input.state, input.variant) - m.spin) * k
  m.brightness += (profile.brightness - m.brightness) * k
  m.turn += m.spin * (1 + level) * dt
  const target = assembledFor(input.state, input.startup)
  m.assembled = m.assembled < target ? Math.min(target, m.assembled + dt / ASSEMBLE_S) : Math.max(target, m.assembled - dt / RETRACT_S)
  m.sinceSample += dt
  while (m.sinceSample >= HISTORY_STEP_S) {
    m.sinceSample -= HISTORY_STEP_S
    m.history.pop()
    m.history.unshift(level)
  }
}

/** 0..1 lock-in of ring i of n, eased and overlapping so neighbours chase each other. */
export function ringPresence(assembled: number, i: number, n: number): number {
  const overlap = 3
  const p = Math.min(1, Math.max(0, (assembled * (n - 1 + overlap) - i) / overlap))
  return 1 - (1 - p) ** 3
}

export interface RingPose { readonly rotate: number; readonly scale: number; readonly opacity: number }
export function ringPose(m: HudMotion, ring: HudRing, i: number, n: number): RingPose {
  const p = ringPresence(m.assembled, i, n)
  const swing = (1 - p) * (i % 2 ? 120 : -120)
  return { rotate: (ring.speed * m.turn + swing) % 360, scale: 1 + (1 - p) * 0.22, opacity: ring.opacity * p * m.brightness }
}

export interface ReactorPose {
  /** Coils lit so far: they ignite one by one while the reactor assembles. */
  readonly coils: number
  readonly coilOpacity: number
  /** Angle of the charge that jumps from coil to coil. */
  readonly charge: number
  /** 0..1 position of the spark on the triangle outline. */
  readonly spark: number
  /** 0..1 light of the triangle and the glow: a slow breath, raised by the measured level. */
  readonly energy: number
  readonly shockScale: number
  readonly shockOpacity: number
}
export function reactorPose(m: HudMotion): ReactorPose {
  const breath = 0.5 + 0.5 * Math.sin(m.turn * 3)
  const energy = Math.min(1, 0.55 + 0.25 * breath + 0.45 * m.history[0]!) * m.brightness
  const ignition = Math.min(1, m.assembled * 1.6)
  return {
    coils: Math.round(ignition * COILS),
    coilOpacity: (0.45 + 0.45 * energy) * m.brightness,
    charge: (Math.floor(m.turn * 8) % COILS) * COIL_PITCH,
    spark: (m.turn * 0.35) % 1,
    energy: energy * ignition,
    shockScale: 1 + 2 * (1 - (1 - m.shock) ** 3),
    shockOpacity: (1 - m.shock) * 0.8 * m.brightness,
  }
}

const WAVE_INNER = 1.99
const WAVE_REST = 0.025
const WAVE_REACH = 0.24

/** Radial bars, mirrored left/right: the newest level sits at the top and travels down both sides. */
export function wavePath(history: readonly number[], bars: number): string {
  const half = bars / 2
  let d = ''
  for (let i = 0; i < bars; i++) {
    const distance = i <= half ? i : bars - i
    const level = history[Math.min(history.length - 1, Math.floor((distance / half) * (history.length - 1)))] ?? 0
    const deg = (i * 360) / bars
    d += `M ${point(deg, WAVE_INNER)} L ${point(deg, WAVE_INNER + WAVE_REST + WAVE_REACH * level)} `
  }
  return d.trimEnd()
}
