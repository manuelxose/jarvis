/** The cinematic holographic engine: six shader layers drawn into a linear half-float buffer, bloom on whatever
 * is brighter than display white, one tone-mapping step, sRGB out. Loaded on demand, so windows that never show the
 * large reactor never download three.js.
 */
import {
  Color, DataTexture, HalfFloatType, LinearFilter, Mesh, NoToneMapping, OrthographicCamera, PlaneGeometry, RepeatWrapping, RGFormat,
  Scene, ShaderMaterial, SRGBColorSpace, UnsignedByteType, Vector2, Vector4, WebGLRenderer, type IUniform,
} from 'three'
import { BloomEffect, ChromaticAberrationEffect, EffectComposer, EffectPass, RenderPass, ToneMappingEffect, ToneMappingMode } from 'postprocessing'
import { VISUAL_STATES } from '../visualCoreMachine.ts'
import { LAYERS, QUALITY, createQualityGovernor, governQuality, look, type LayerId, type QualityLevel } from './reactorLook.ts'
import { MAX_PULSES, SECTORS, type ReactorFrame } from './reactorState.ts'
import common from './shaders/common.glsl?raw'
import vertexShader from './shaders/layer.vert.glsl?raw'
import containment from './shaders/containment.frag.glsl?raw'
import electromagnetic from './shaders/electromagnetic.frag.glsl?raw'
import plasma from './shaders/plasma.frag.glsl?raw'
import core from './shaders/energy-core.frag.glsl?raw'
import hologram from './shaders/hologram.frag.glsl?raw'
import waves from './shaders/radial-wave.frag.glsl?raw'

/** Back to front. The plasma is the only layer that also hides what is behind it. */
const FRAGMENTS: Readonly<Record<LayerId, string>> = { containment, electromagnetic, plasma, core, hologram, waves }

export interface EngineStats {
  /** Measured GPU time of the last frames, or null where the browser has no timer query. */
  readonly gpuMs: number | null
  /** JavaScript time spent in one draw call. */
  readonly cpuMs: number
  /** Time between the last two drawn frames. */
  readonly intervalMs: number
  readonly quality: QualityLevel
  readonly steps: number
  readonly pixels: readonly [number, number]
  readonly frames: number
  readonly contextLost: boolean
  readonly renderer: string
}

export interface ReactorEngine {
  /** Draw one frame. *tint* is the state colour, sRGB 0..1. */
  draw(frame: ReactorFrame, tint: readonly [number, number, number]): void
  /** Draw the last frame again: a still state has no loop to show a changed look. */
  redraw(): void
  stats(): EngineStats
  dispose(): void
}

/** Live engines, for the laboratory and the capture fixtures. */
export const engines = new Set<ReactorEngine>()

/** 256 x 256 value noise; green is red moved by (37, 17) so one fetch yields two neighbouring slices. Seeded: frames are reproducible. */
function noiseTexture(): DataTexture {
  const size = 256
  let seed = 0x9e3779b9
  const random = () => {
    seed = (seed + 0x6d2b79f5) | 0
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
  const red = new Uint8Array(size * size)
  for (let i = 0; i < red.length; i++) red[i] = Math.floor(random() * 256)
  const data = new Uint8Array(size * size * 2)
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      data[(y * size + x) * 2] = red[y * size + x]!
      data[(y * size + x) * 2 + 1] = red[((y - 17 + size) % size) * size + ((x - 37 + size) % size)]!
    }
  }
  const texture = new DataTexture(data, size, size, RGFormat, UnsignedByteType)
  texture.wrapS = texture.wrapT = RepeatWrapping
  texture.magFilter = texture.minFilter = LinearFilter
  texture.needsUpdate = true
  return texture
}

const u = <T>(value: T): IUniform<T> => ({ value })

/** Null when WebGL2 is missing or software-only, or a shader fails: the caller keeps its SVG reactor. */
export function createReactorEngine(canvas: HTMLCanvasElement, extent: number): ReactorEngine | null {
  let renderer: WebGLRenderer
  try {
    renderer = new WebGLRenderer({ canvas, antialias: false, alpha: true, depth: false, stencil: false, powerPreference: 'high-performance', failIfMajorPerformanceCaveat: true })
  } catch {
    return null
  }
  const gl = renderer.getContext() as WebGL2RenderingContext
  if (!gl.getExtension('EXT_color_buffer_half_float') && !gl.getExtension('EXT_color_buffer_float')) {
    renderer.dispose()
    return null
  }
  renderer.toneMapping = NoToneMapping   // tone mapping happens exactly once, in the effect pass
  renderer.outputColorSpace = SRGBColorSpace
  renderer.setClearColor(0x000000, 0)   // premultiplied canvas: nothing drawn means nothing covered, in a transparent window too
  const info = gl.getExtension('WEBGL_debug_renderer_info')
  const rendererName = info ? String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)) : 'unknown'

  const noise = noiseTexture()
  const pulses = Array.from({ length: MAX_PULSES }, () => new Vector4(-1, 0, 0, 0))
  const sectors = Array<number>(SECTORS).fill(0)
  const uniforms = {
    uTime: u(0), uDeltaTime: u(0), uExtent: u(extent), uPx: u(0.01), uResolution: u(new Vector2(1, 1)), uExposure: u(1), uPower: u(0), uState: u(0), uSpeechActive: u(0),
    uAudioRMS: u(0), uAudioPeak: u(0), uBass: u(0), uLowMid: u(0), uHighMid: u(0), uTreble: u(0), uSpectralFlux: u(0), uPulse: u(0),
    uPlasmaDensity: u(1), uTurbulence: u(0.5), uCoreIntensity: u(1), uHologramOpacity: u(1), uOpticalDistortion: u(0.6),
    uFlow: u(0), uWaveOut: u(0), uWaveIn: u(0), uThinkPhase: u(0), uScan: u(0), uField: u(0),
    uIgnition: u(1), uFormation: u(1), uCoreIgnite: u(1), uAssembled: u(1), uListen: u(0), uThink: u(0), uError: u(0), uMic: u(0),
    uDeep: u(new Color()), uBlue: u(new Color()), uCyan: u(new Color()), uPlasma: u(new Color()), uHighlight: u(new Color()), uHot: u(new Color()), uWarn: u(new Color()), uTint: u(new Color()),
    uNoise: u(noise), uSeg: u(sectors), uSegGain: u(4.5), uPulses: u(pulses), uInterference: u(0.6), uSteps: u(36), uOctaves: u(4),
  }

  const scene = new Scene()
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0, 1)
  const quad = new PlaneGeometry(2, 2)
  const meshes = {} as Record<LayerId, Mesh<PlaneGeometry, ShaderMaterial>>
  LAYERS.forEach((id, order) => {
    // Premultiplied output everywhere: alpha 0 adds light, alpha above 0 also hides what is behind.
    const material = new ShaderMaterial({ uniforms, vertexShader, fragmentShader: `${common}\n${FRAGMENTS[id]}`, transparent: true, premultipliedAlpha: true, depthTest: false, depthWrite: false })
    const mesh = new Mesh(quad, material)
    mesh.renderOrder = order
    mesh.frustumCulled = false
    scene.add(mesh)
    meshes[id] = mesh
  })

  const composer = new EffectComposer(renderer, { frameBufferType: HalfFloatType, depthBuffer: false, stencilBuffer: false })
  composer.addPass(new RenderPass(scene, camera))
  const bloom = new BloomEffect({ mipmapBlur: true, luminanceThreshold: look.bloomThreshold, luminanceSmoothing: look.bloomSmoothing, intensity: look.bloomIntensity, radius: look.bloomRadius, levels: 7 })
  const fringe = new ChromaticAberrationEffect({ offset: new Vector2(0, 0), radialModulation: true, modulationOffset: 0.25 })
  composer.addPass(new EffectPass(camera, fringe, bloom, new ToneMappingEffect({ mode: ToneMappingMode.ACES_FILMIC })))

  // Programs compile on first use; a broken shader must fall back now, not show an empty canvas later.
  renderer.compile(scene, camera)
  const failed = Object.values(meshes).some(mesh => {
    const program = (renderer.properties.get(mesh.material) as { currentProgram?: { program: WebGLProgram } }).currentProgram?.program
    return !program || !gl.getProgramParameter(program, gl.LINK_STATUS)
  })
  const release = () => {
    composer.dispose()
    quad.dispose()
    Object.values(meshes).forEach(mesh => mesh.material.dispose())
    noise.dispose()
    renderer.dispose()
  }
  if (failed) {
    console.error('Reactor shaders failed; using the SVG reactor')
    release()
    return null
  }

  const governor = createQualityGovernor()
  let quality: QualityLevel = look.quality === 'auto' ? governor.level : look.quality
  let ratio = 0
  let last: { frame: ReactorFrame; tint: readonly [number, number, number] } | null = null
  let lost = false
  let frames = 0
  let cpuMs = 0
  let intervalMs = 0
  let lastDrawAt = 0

  const timer = gl.getExtension('EXT_disjoint_timer_query_webgl2') as { TIME_ELAPSED_EXT: number; GPU_DISJOINT_EXT: number } | null
  let query: WebGLQuery | null = null
  let gpuMs: number | null = null
  const readTimer = () => {
    if (!timer || !query || !gl.getQueryParameter(query, gl.QUERY_RESULT_AVAILABLE)) return
    if (!gl.getParameter(timer.GPU_DISJOINT_EXT)) {
      const ms = (gl.getQueryParameter(query, gl.QUERY_RESULT) as number) / 1e6
      gpuMs = gpuMs === null ? ms : gpuMs + (ms - gpuMs) * 0.1
    }
    gl.deleteQuery(query)
    query = null
  }

  const resize = () => {
    const side = canvas.clientWidth
    if (!side) return false
    const next = Math.min((window.devicePixelRatio || 1) * QUALITY[quality].scale, look.maxPixelRatio)
    if (next === ratio && Math.round(side * next) === canvas.width) return false
    ratio = next
    renderer.setPixelRatio(ratio)
    composer.setSize(side, canvas.clientHeight, false)
    return true
  }

  const srgb = (target: Color, hex: string) => target.set(hex)
  const draw = (frame: ReactorFrame, tint: readonly [number, number, number]) => {
    last = { frame, tint }
    if (lost) return
    const started = performance.now()
    if (lastDrawAt) intervalMs += (started - lastDrawAt - intervalMs) * 0.1
    lastDrawAt = started
    readTimer()

    const wanted = look.quality === 'auto' ? governor.level : look.quality
    if (wanted !== quality) { quality = wanted; ratio = 0 }
    resize()

    const a = frame.audio
    const v = uniforms
    v.uTime.value = frame.time
    v.uDeltaTime.value = frame.dt
    v.uResolution.value.set(canvas.width, canvas.height)
    v.uPx.value = (2 * extent) / Math.max(1, canvas.width)
    v.uExposure.value = look.exposure
    v.uPower.value = frame.power
    v.uState.value = VISUAL_STATES.indexOf(frame.state)
    v.uSpeechActive.value = a.speech
    v.uAudioRMS.value = a.rms
    v.uAudioPeak.value = a.peak
    v.uBass.value = a.bass
    v.uLowMid.value = a.lowMid
    v.uHighMid.value = a.highMid
    v.uTreble.value = a.treble
    v.uSpectralFlux.value = a.flux
    v.uPulse.value = a.pulse
    v.uPlasmaDensity.value = look.plasmaDensity
    v.uTurbulence.value = look.turbulence
    v.uCoreIntensity.value = look.coreIntensity
    v.uHologramOpacity.value = look.hologramOpacity
    v.uOpticalDistortion.value = look.distortion
    v.uInterference.value = look.interference
    v.uSegGain.value = look.segmentGain
    v.uFlow.value = frame.flow
    v.uWaveOut.value = frame.waveOut
    v.uWaveIn.value = frame.waveIn
    v.uThinkPhase.value = frame.thinkPhase
    v.uScan.value = frame.scan
    v.uField.value = frame.field
    v.uIgnition.value = frame.ignition
    v.uFormation.value = frame.formation
    v.uCoreIgnite.value = frame.coreIgnite
    v.uAssembled.value = frame.assembled
    v.uListen.value = frame.listen
    v.uThink.value = frame.think
    v.uError.value = frame.error
    v.uMic.value = frame.mic
    v.uSteps.value = QUALITY[quality].steps
    v.uOctaves.value = QUALITY[quality].octaves
    for (let i = 0; i < SECTORS; i++) sectors[i] = frame.sectors[i]!
    for (let i = 0; i < MAX_PULSES; i++) {
      pulses[i]!.x = frame.pulses[i * 4]!
      pulses[i]!.y = frame.pulses[i * 4 + 1]!
    }
    // The energy keeps its own colours; a fault takes them towards the state colour, and the instruments always follow it.
    const p = look.palette
    v.uTint.value.setRGB(tint[0], tint[1], tint[2], SRGBColorSpace)
    srgb(v.uDeep.value, p.deep).lerp(v.uTint.value, frame.error * 0.5)
    srgb(v.uBlue.value, p.blue).lerp(v.uTint.value, frame.error * 0.85)
    srgb(v.uCyan.value, p.cyan).lerp(v.uTint.value, frame.error * 0.9)
    srgb(v.uPlasma.value, p.plasma).lerp(v.uTint.value, frame.error * 0.8)
    srgb(v.uHighlight.value, p.highlight).lerp(v.uTint.value, frame.error * 0.4)
    srgb(v.uHot.value, p.hot).lerp(v.uTint.value, frame.error * 0.3)   // white over red reads pink; a fault burns red
    srgb(v.uWarn.value, p.warn)

    for (const id of LAYERS) meshes[id].visible = look.layers[id]
    bloom.intensity = look.bloom ? look.bloomIntensity : 0
    bloom.luminanceMaterial.threshold = look.bloomThreshold
    bloom.luminanceMaterial.smoothing = look.bloomSmoothing
    bloom.mipmapBlurPass.radius = look.bloomRadius
    fringe.offset.setScalar(look.scatter * 0.0012)

    const timed = timer && !query ? gl.createQuery() : null
    if (timed) gl.beginQuery(timer!.TIME_ELAPSED_EXT, timed)
    composer.render(frame.dt)
    if (timed) { gl.endQuery(timer!.TIME_ELAPSED_EXT); query = timed }

    frames++
    cpuMs += (performance.now() - started - cpuMs) * 0.1
    // Only moving frames say anything about the frame rate.
    if (look.quality === 'auto' && frame.dt > 0 && frames > 30) governQuality(governor, gpuMs, intervalMs, 1000 / 60)
  }

  const observer = new ResizeObserver(() => { if (last && resize()) draw(last.frame, last.tint) })   // a still state has no loop to redraw it
  observer.observe(canvas)
  // While the GPU is gone the host shows its SVG reactor: a driver that never comes back must not leave a black hole.
  const fallback = (on: boolean) => canvas.closest('[data-reactor]')?.setAttribute('data-reactor', on ? 'svg' : 'gl')
  const onLost = (event: Event) => { event.preventDefault(); lost = true; query = null; fallback(true) }
  const onRestored = () => { lost = false; ratio = 0; fallback(false); if (last) draw(last.frame, last.tint) }
  canvas.addEventListener('webglcontextlost', onLost)
  canvas.addEventListener('webglcontextrestored', onRestored)

  const engine: ReactorEngine = {
    draw,
    redraw: () => { if (last) draw(last.frame, last.tint) },
    stats: () => ({ gpuMs, cpuMs, intervalMs, quality, steps: QUALITY[quality].steps, pixels: [canvas.width, canvas.height], frames, contextLost: lost, renderer: rendererName }),
    dispose() {
      engines.delete(engine)
      observer.disconnect()
      canvas.removeEventListener('webglcontextlost', onLost)
      canvas.removeEventListener('webglcontextrestored', onRestored)
      if (query) gl.deleteQuery(query)
      release()
    },
  }
  engines.add(engine)
  return engine
}
