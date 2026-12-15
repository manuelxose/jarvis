/**
 * The holographic configuration engine. One table of controls, one set of presets; the result is written to CSS
 * custom properties (design-system/tokens.css reads them) and to the live reactor look. Nothing here is decorative:
 * every control below changes something drawn on screen.
 */
import { DEFAULT_LOOK, look, type QualityLevel } from '../components/jarvis/visual-core/engine/reactorLook'

export type AppearanceValue = number | boolean | string
export type AppearanceValues = Record<string, AppearanceValue>

export interface Control {
  key: string
  label: string
  group: 'Transparencia' | 'Óptica' | 'Movimiento' | 'Reactor'
  min: number
  max: number
  step: number
  hint?: string
}

const slider = (group: Control['group'], key: string, label: string, min = 0, max = 1, hint?: string): Control => ({ group, key, label, min, max, step: (max - min) / 100, hint })

export const CONTROLS: readonly Control[] = [
  slider('Transparencia', 'backgroundOpacity', 'Fondo del espacio de trabajo', 0, 1, 'Cuánto del escritorio cubre el Centro de mando.'),
  slider('Transparencia', 'panelOpacity', 'Superficie de los paneles', 0, 1, 'El cristal detrás de cada panel. El texto conserva su propia opacidad.'),
  slider('Transparencia', 'textOpacity', 'Texto', 0.55, 1),
  slider('Transparencia', 'instrumentOpacity', 'Instrumentación'),
  slider('Transparencia', 'readability', 'Protección de legibilidad', 0, 1, 'Un halo oscuro detrás del texto, para escritorios claros o recargados.'),
  slider('Transparencia', 'blur', 'Desenfoque interno', 0, 24, 'Desenfoca las capas de J.A.R.V.I.S. detrás de un panel. Las aplicaciones de Windows que quedan detrás de la ventana no se desenfocan: eso necesita un material nativo.'),
  slider('Óptica', 'borderOpacity', 'Bordes'),
  slider('Óptica', 'borderGlow', 'Luminosidad de los bordes'),
  slider('Óptica', 'glow', 'Resplandor holográfico'),
  slider('Óptica', 'tint', 'Tinte de los paneles'),
  slider('Óptica', 'gridOpacity', 'Rejilla de fondo'),
  slider('Óptica', 'gridDensity', 'Densidad de la rejilla', 0.5, 2),
  slider('Óptica', 'scanlines', 'Líneas de barrido'),
  slider('Óptica', 'noise', 'Ruido de proyección'),
  slider('Óptica', 'density', 'Densidad visual', 0.75, 1.25, 'Espaciado de todos los paneles: más bajo es más denso.'),
  slider('Movimiento', 'motionSpeed', 'Velocidad de animación', 0.5, 2),
  slider('Movimiento', 'motionIntensity', 'Intensidad de animación', 0, 1, 'Haces de barrido, pulsos de energía y barridos.'),
  slider('Reactor', 'reactorBrightness', 'Brillo', 0.4, 1.6),
  slider('Reactor', 'reactorScale', 'Tamaño', 0.5, 1.2),
  slider('Reactor', 'reactorBacking', 'Fondo oscuro', 0, 1, 'El disco detrás del cuerpo del reactor. A cero solo se dibuja su luz sobre el escritorio.'),
  slider('Reactor', 'bloom', 'Bloom', 0, 1.5),
  slider('Reactor', 'scatter', 'Dispersión óptica'),
  slider('Reactor', 'distortion', 'Distorsión óptica'),
  slider('Reactor', 'audioSensitivity', 'Sensibilidad al audio', 0.5, 2),
]

export const QUALITY_OPTIONS = ['auto', 'LOW', 'MEDIUM', 'HIGH', 'ULTRA'] as const

const CINEMATIC: AppearanceValues = {
  backgroundOpacity: 0.78, panelOpacity: 0.55, textOpacity: 1, instrumentOpacity: 1, readability: 0.3, blur: 6,
  borderOpacity: 0.8, borderGlow: 0.5, glow: 0.5, tint: 0.5, gridOpacity: 0.8, gridDensity: 1, scanlines: 0.15, noise: 0.5, density: 1,
  motionSpeed: 1, motionIntensity: 1, reducedMotion: false,
  reactorBrightness: 1, reactorScale: 1, reactorBacking: 0.85, bloom: DEFAULT_LOOK.bloomIntensity, scatter: DEFAULT_LOOK.scatter, distortion: DEFAULT_LOOK.distortion, audioSensitivity: 1, quality: 'auto',
}

/** The same rendering system under different values. Every preset is a starting point the user can edit and save. */
export const PRESETS: Readonly<Record<string, AppearanceValues>> = {
  CINEMATIC,
  'PURE HOLOGRAM': { ...CINEMATIC, backgroundOpacity: 0.04, panelOpacity: 0.14, readability: 0.9, blur: 0, borderOpacity: 1, borderGlow: 0.7, glow: 0.6, gridOpacity: 0.15, scanlines: 0.1, noise: 0.1, reactorBacking: 0.3 },
  GHOST: { ...CINEMATIC, backgroundOpacity: 0, panelOpacity: 0.06, instrumentOpacity: 0.5, readability: 1, blur: 0, borderOpacity: 0.45, borderGlow: 0.2, glow: 0.15, gridOpacity: 0, scanlines: 0, noise: 0, density: 0.9, motionIntensity: 0.3, reactorBrightness: 0.8, reactorBacking: 0.1 },
  COMMAND: { ...CINEMATIC, backgroundOpacity: 0.97, panelOpacity: 0.9, readability: 0, blur: 0, borderOpacity: 0.9, glow: 0.25, gridOpacity: 0.5, scanlines: 0, noise: 0.2, density: 0.85, motionIntensity: 0.5, reactorBacking: 1 },
  NIGHT: { ...CINEMATIC, backgroundOpacity: 0.94, panelOpacity: 0.72, textOpacity: 0.85, instrumentOpacity: 0.7, borderOpacity: 0.5, borderGlow: 0.15, glow: 0.15, gridOpacity: 0.35, scanlines: 0, noise: 0.3, motionSpeed: 0.75, motionIntensity: 0.4, reactorBrightness: 0.6, bloom: 0.4 },
  PERFORMANCE: { ...CINEMATIC, backgroundOpacity: 0.92, panelOpacity: 0.82, blur: 0, glow: 0, borderGlow: 0, scanlines: 0, noise: 0, gridOpacity: 0.4, motionIntensity: 0, bloom: 0, quality: 'LOW' },
}

export interface Appearance { preset: string; values: AppearanceValues }

/** Preset, then the user's changes on top, then the overrides of this window. Unknown keys are dropped, numbers clamped. */
export function effective(appearance: Appearance, userPresets: Readonly<Record<string, AppearanceValues>>, overrides: AppearanceValues = {}): AppearanceValues {
  const base = PRESETS[appearance.preset] ?? { ...CINEMATIC, ...userPresets[appearance.preset] }
  const merged = { ...base, ...appearance.values, ...overrides }
  const out: AppearanceValues = { reducedMotion: merged.reducedMotion === true, quality: QUALITY_OPTIONS.includes(merged.quality as never) ? merged.quality! : 'auto' }
  for (const { key, min, max } of CONTROLS) {
    const value = merged[key]
    out[key] = typeof value === 'number' && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : (CINEMATIC[key] as number)
  }
  return out
}

const CSS_NAME: Record<string, string> = {
  backgroundOpacity: 'bg', panelOpacity: 'panel', textOpacity: 'text', instrumentOpacity: 'instrument', readability: 'readability', borderOpacity: 'border', borderGlow: 'border-glow',
  glow: 'glow', tint: 'tint', gridOpacity: 'grid', gridDensity: 'grid-size', scanlines: 'scanlines', noise: 'noise', density: 'density', motionSpeed: 'speed', motionIntensity: 'motion',
  reactorScale: 'reactor-scale', reactorBacking: 'reactor-backing',
}

/** Writes effective values where they are read: CSS custom properties on the root, and the look the reactor engine reads each frame. */
export function applyAppearance(values: AppearanceValues, root: HTMLElement = document.documentElement): void {
  const n = (key: string) => values[key] as number
  for (const [key, name] of Object.entries(CSS_NAME)) root.style.setProperty(`--holo-${name}`, String(n(key)))
  root.style.setProperty('--holo-blur', `${n('blur')}px`)
  root.toggleAttribute('data-holo-blur', n('blur') > 0) // no backdrop pass at all when the blur is off
  root.toggleAttribute('data-reduced-motion', values.reducedMotion === true)
  root.toggleAttribute('data-holo-speed', n('motionSpeed') !== 1) // the specified durations apply untouched at speed 1
  look.exposure = DEFAULT_LOOK.exposure * n('reactorBrightness')
  look.bloomIntensity = n('bloom')
  look.scatter = n('scatter')
  look.distortion = n('distortion')
  look.speed = DEFAULT_LOOK.speed * n('motionSpeed')
  look.quality = values.quality as QualityLevel | 'auto'
  const gain = n('audioSensitivity'), base = DEFAULT_LOOK.audio.sensitivity
  look.audio.sensitivity = { rms: base.rms * gain, bass: base.bass * gain, lowMid: base.lowMid * gain, highMid: base.highMid * gain, treble: base.treble * gain }
}
