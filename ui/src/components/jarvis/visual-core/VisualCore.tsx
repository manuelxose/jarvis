import { Component, memo, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type ErrorInfo, type ReactNode } from 'react'
import type { VisualCoreSemantic, VisualCoreSource } from '../../../services/visual-core-service.ts'
import {
  GEOMETRY, GLYPHS, PHASE_TICK_PATHS, STATE_SPECS, VARIANT_SPECS, frameFor, resolveMotionMode,
  type Frame, type MotionMode, type Primitive, type VariantId,
} from './visualCoreGeometry.ts'
import {
  BAND_TEXT_RADIUS, COIL_WIDTH, COILS, HUD_PROFILES, HUD_VARIANTS, TRIANGLE_RADIUS, advanceHud, bandTextPath, coilPath, createHudMotion,
  reactorPose, ringPose, ringsFor, settleHud, spinFor, trianglePath, wavePath, type HudMotion,
} from './hudModel.ts'
import type { StartupPhase, VisualState } from './visualCoreMachine.ts'
import { lab, look } from './engine/reactorLook.ts'
import { advanceReactor, createReactorFrame } from './engine/reactorState.ts'
import type { ReactorEngine } from './engine/reactorEngine.ts'
import { cx } from '../../../lib/cx'
import styles from './VisualCore.module.css'

export interface VisualCoreProps {
  source?: VisualCoreSource
  variant: VariantId
  motion?: MotionMode
  className?: string
}

const OFFLINE: VisualCoreSemantic = {
  state: 'DISCONNECTED', label: STATE_SPECS.DISCONNECTED.label, detail: null,
  connection: 'disconnected', awaitingSnapshot: false, reason: 'disconnected', partial: false, startup: 'idle', session: false, apps: null,
}
const SILENT = { output: 0, peak: 0, microphone: 0 }
const noopSubscribe = () => () => {}
const offlineSnapshot = () => OFFLINE
const REDUCED_QUERY = '(prefers-reduced-motion: reduce)'

function subscribeReduced(cb: () => void) {
  if (typeof matchMedia !== 'function') return () => {}
  const mq = matchMedia(REDUCED_QUERY)
  mq.addEventListener('change', cb)
  return () => mq.removeEventListener('change', cb)
}
const reducedSnapshot = () => typeof matchMedia === 'function' && matchMedia(REDUCED_QUERY).matches

const PHASE_TICKS_PATH = GLYPHS.phaseTicks[0]!.kind === 'path' ? (GLYPHS.phaseTicks[0] as { d: string }).d : ''
const LIT_TICKS: Record<StartupPhase, number> = { idle: 1, acknowledged: 2, initializing: 3, announcing: 4, ready: 5, degraded: 5, failed: 5, cancelled: 5 }

function Glyph({ items, startup }: { items: readonly Primitive[]; startup?: StartupPhase }) {
  const lit = startup ? LIT_TICKS[startup] : 0
  return (
    <>
      {items.map((p, i) => {
        if (lit && p.kind === 'path' && p.d === PHASE_TICKS_PATH) {
          return (
            <g key={i}>
              {PHASE_TICK_PATHS.map((d, n) => <path key={n} className={styles.glyph} data-tick={n < lit ? 'lit' : 'dim'} d={d} />)}
            </g>
          )
        }
        if (p.kind === 'circle') return <circle key={i} className={styles.glyphFill} cx={p.cx} cy={p.cy} r={p.r} />
        if (p.kind === 'rect') return <rect key={i} className={styles.glyph} x={p.x} y={p.y} width={p.width} height={p.height} />
        return <path key={i} className={styles.glyph} d={p.d} />
      })}
    </>
  )
}

function dashAttr(dash: readonly number[]) {
  return dash.length ? dash.join(' ') : undefined
}

function appsLine(apps: VisualCoreSemantic['apps']) {
  return apps ? `Apps: ${apps.ready} ready, ${apps.failed} failed` : 'Apps: status unavailable'
}

/** Minimum spacing between polite live-region writes; the latest text always wins when the window closes. */
export const ANNOUNCE_INTERVAL_MS = 500

function announcementText(snap: VisualCoreSemantic) {
  return [snap.label, snap.detail, snap.startup !== 'idle' ? appsLine(snap.apps) : null].filter(Boolean).join('. ')
}

function useAnnouncement(text: string, source: VisualCoreSource | undefined) {
  const [announced, setAnnounced] = useState(text)
  const latest = useRef(text)
  const lastWrite = useRef(0)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  latest.current = text
  useEffect(() => {
    const wait = lastWrite.current + ANNOUNCE_INTERVAL_MS - performance.now()
    if (wait <= 0) {
      lastWrite.current = performance.now()
      setAnnounced(text)
    } else if (!timer.current) {
      timer.current = setTimeout(() => {
        timer.current = null
        lastWrite.current = performance.now()
        setAnnounced(latest.current)
      }, wait)
    }
  }, [text])
  useEffect(() => {
    setAnnounced(latest.current)
    return () => {
      if (timer.current) clearTimeout(timer.current)
      timer.current = null
      lastWrite.current = 0
    }
  }, [source])
  return announced
}

function Label({ snap, announced }: { snap: VisualCoreSemantic; announced: string }) {
  return (
    <div className={styles.label}>
      {snap.label}
      {snap.detail ? <span className={styles.detail}>{snap.detail}</span> : null}
      {snap.startup !== 'idle' ? <span className={styles.detail}>{appsLine(snap.apps)}</span> : null}
      <span className={styles.srOnly} role="status" aria-live="polite" aria-atomic="true" data-announcement="">{announced}</span>
    </div>
  )
}

// Minimum ms between drawn frames. Software rendering repaints every ring per frame, and levels arrive at 25 Hz at most,
// so nothing gains from more than 30 fps. The small always-on overlay idles at 15. Without GPU vsync (the shell disables
// acceleration) rAF itself fires 200+ times a second, so frames are paced with a timer and rAF only draws one.
const ACTIVE_FRAME_MS = 33
// At rest the reactor only breathes and its rings turn under 9°/s. Measured on the Mini (RTX 3070, 1.5x): the whole
// Electron tree takes 10 % of a core at 15 fps and 4.4 % at 8, where a ring moves under a pixel a frame. The large
// reactor's outer ring would jump 6-7 px at 8 fps, so it rests at 15.
const STANDBY_SMALL_FRAME_MS = 125
const STANDBY_LARGE_FRAME_MS = 66
// With the engine the GPU is known to be real, so rAF is vsynced: only cap displays faster than 60 Hz.
const GL_FRAME_MS = 14

const viewBox = (extent: number) => `${-extent} ${-extent} ${extent * 2} ${extent * 2}`
const ALL_COILS = coilPath(COILS)
const CHARGE = [coilPath(1), coilPath(2), coilPath(3)]
const TRIANGLE = trianglePath(TRIANGLE_RADIUS)
const TRIANGLE_INNER = trianglePath(1.38, 0.06)
const BAND_TEXT = 'JUST A RATHER VERY INTELLIGENT SYSTEM  \u25C6  MARK VI ARC REACTOR  \u25C6  '

/** Everything that never moves: dark plates, engraved band and brackets. Its own layer, so it is painted once. */
const ReactorPlate = memo(function ReactorPlate({ variant }: { variant: VariantId }) {
  const { extent, tier } = HUD_VARIANTS[variant]
  return (
    <svg className={styles.hud} viewBox={viewBox(extent)} aria-hidden="true" focusable="false">
      <circle data-solid="" className={styles.plate} r={1.98} />
      <path data-solid="" d={ALL_COILS} strokeWidth={COIL_WIDTH} opacity={0.13} />
      <circle data-solid="" className={styles.line} r={1.76} strokeWidth={0.02} opacity={0.8} />
      <circle data-solid="" className={styles.line} r={1.14} strokeWidth={0.012} opacity={0.5} />
      {tier === 3 ? (
        <>
          <circle className={styles.band} r={2.45} strokeWidth={0.3} />
          <circle className={styles.line} r={2.3} strokeWidth={0.014} opacity={0.55} />
          <circle className={styles.line} r={2.6} strokeWidth={0.014} opacity={0.4} />
        </>
      ) : null}
    </svg>
  )
})

/** The engraved text. Drawing glyphs is the dearest part of a frame, so its layer is drawn once and advances in clockwork steps. */
const BandText = memo(function BandText() {
  const id = useId()
  const side = HUD_VARIANTS['command-center'].extent * 100
  return (
    <svg data-hud="band" className={cx(styles.hud, styles.bandText)} viewBox={viewBox(side)} aria-hidden="true" focusable="false">
      <path id={id} d={bandTextPath} stroke="none" />
      <text fontSize={13}><textPath href={`#${id}`} textLength={2 * Math.PI * BAND_TEXT_RADIUS - 6}>{BAND_TEXT.repeat(2)}</textPath></text>
    </svg>
  )
})

const SCALE_TICKS = Array.from({ length: 180 }, (_, i) => `M 0 ${i % 5 ? -297.5 : -296} V -300`)
// Alignment guides on the four axes and a registration cross on each diagonal.
const GUIDE = 'M 0 -263 V -289'
const REGISTRATION = 'M -3 -291 H 3 M 0 -294 V -288'

/** Fixed protractor around the projection: plain geometry, 0 at the top. The rings turn against it. */
const AngleScale = memo(function AngleScale() {
  const side = HUD_VARIANTS['command-center'].extent * 100
  return (
    <svg className={cx(styles.hud, styles.scale)} viewBox={viewBox(side)} aria-hidden="true" focusable="false">
      {SCALE_TICKS.map((d, i) => <path key={i} d={d} transform={`rotate(${i * 2})`} strokeWidth={i % 5 ? 0.5 : 0.9} />)}
      {[0, 90, 180, 270].map(deg => <path key={deg} d={GUIDE} transform={`rotate(${deg})`} strokeWidth={0.5} />)}
      {[45, 135, 225, 315].map(deg => <path key={deg} d={REGISTRATION} transform={`rotate(${deg})`} strokeWidth={0.6} />)}
      {/* No figure at 180: the state title sits right under it. */}
      {Array.from({ length: 12 }, (_, i) => i === 6 ? null : (
        <text key={i} transform={`rotate(${i * 30}) translate(0 -304)`} fontSize={6.5} textAnchor="middle">{String(i * 30).padStart(3, '0')}</text>
      ))}
    </svg>
  )
})

/** Moving parts. Markup is static: every moving attribute is written by paintHud, so React never fights the loop. */
const HudRings = memo(function HudRings({ variant }: { variant: VariantId }) {
  const { extent, tier } = HUD_VARIANTS[variant]
  const id = useId()
  return (
    <svg className={styles.hud} viewBox={viewBox(extent)} aria-hidden="true" focusable="false">
      <defs>
        <radialGradient id={`${id}glow`}>
          <stop offset="0.3" className={styles.deep} stopOpacity="0.75" />
          <stop offset="0.72" className={styles.deep} stopOpacity="0.6" />
          <stop offset="0.86" className={styles.deep} stopOpacity="0.28" />
          <stop offset="1" className={styles.deep} stopOpacity="0" />
        </radialGradient>
        {/* Hot glass: white at the ring, tinted towards the triangle. */}
        <radialGradient id={`${id}coil`} gradientUnits="userSpaceOnUse" cx={0} cy={0} r={1.7}>
          <stop offset="0.68" stopColor="currentColor" stopOpacity="0.5" />
          <stop offset="0.84" className={styles.hot} />
          <stop offset="1" stopColor="currentColor" stopOpacity="0.85" />
        </radialGradient>
        <radialGradient id={`${id}face`} gradientUnits="userSpaceOnUse" cx={0} cy={0} r={1.5}>
          <stop offset="0.35" className={styles.face} />
          <stop offset="1" className={styles.deepest} />
        </radialGradient>
      </defs>
      {tier > 1 ? <circle data-solid="" data-hud="glow" r={tier === 3 ? 2.3 : 2.1} fill={`url(#${id}glow)`} /> : null}
      <path data-solid="" data-hud="coils" stroke={`url(#${id}coil)`} strokeWidth={COIL_WIDTH} />
      {tier > 1 ? (
        <g data-solid="" data-hud="charge" className={styles.hotStroke}>
          {CHARGE.map((d, i) => <path key={i} d={d} strokeWidth={COIL_WIDTH * 0.8} opacity={0.3} />)}
        </g>
      ) : null}
      <g data-solid="" data-hud="triangle">
        <path className={styles.triangleBed} d={TRIANGLE} strokeWidth={0.36} fill={`url(#${id}face)`} />
        <path className={styles.deepStroke} d={TRIANGLE} strokeWidth={0.25} />
        {tier > 1 ? <path d={TRIANGLE_INNER} strokeWidth={0.02} opacity={0.8} /> : null}
        <path className={styles.hotStroke} d={TRIANGLE} strokeWidth={0.05} />
        {tier > 1 ? <path data-hud="spark" className={styles.hotStroke} d={TRIANGLE} pathLength={1} strokeWidth={0.13} strokeLinecap="round" strokeDasharray="0.07 0.2633" /> : null}
      </g>
      {ringsFor(variant).map(ring => (
        <g key={ring.id} data-hud="ring" data-ring={ring.id} className={ring.warm ? styles.warm : undefined}>
          {ring.halo ? <path d={ring.d} strokeWidth={ring.width * 3} opacity={0.14} /> : null}
          {/* Each comet arc is its own stroke: their overlap is what brightens the head. */}
          {ring.id === 'comet'
            ? ring.d.split(/(?= M )/).map((d, i) => <path key={i} d={d} strokeWidth={ring.width} opacity={0.3} />)
            : <path d={ring.d} strokeWidth={ring.width} />}
        </g>
      ))}
      {tier === 3 ? <circle data-hud="shock" className={styles.line} r={0.98} strokeWidth={0.03} /> : null}
      <path data-hud="wave" strokeWidth={tier === 1 ? 0.06 : 0.03} />
    </svg>
  )
})

function write(el: Element | null, name: string, value: string) {
  if (el && el.getAttribute(name) !== value) el.setAttribute(name, value)
}

function paintHud(projector: HTMLElement | null, m: HudMotion, variant: VariantId) {
  if (!projector) return
  const rings = ringsFor(variant)
  const part = (name: string) => projector.querySelector<SVGElement>(`[data-hud="${name}"]`)
  projector.querySelectorAll('[data-hud="ring"]').forEach((el, i) => {
    const pose = ringPose(m, rings[i]!, i, rings.length)
    write(el, 'transform', `rotate(${pose.rotate.toFixed(2)}) scale(${pose.scale.toFixed(4)})`)
    write(el, 'opacity', pose.opacity.toFixed(2))
  })
  const reactor = reactorPose(m)
  write(part('glow'), 'opacity', reactor.energy.toFixed(2))
  write(part('coils'), 'd', coilPath(reactor.coils))
  write(part('coils'), 'opacity', reactor.coilOpacity.toFixed(2))
  write(part('charge'), 'transform', `rotate(${reactor.charge})`)
  write(part('charge'), 'opacity', (reactor.coils === COILS ? reactor.energy : 0).toFixed(2))
  write(part('triangle'), 'opacity', Math.min(1, reactor.energy + 0.2 * m.assembled).toFixed(2))
  write(part('spark'), 'stroke-dashoffset', (-reactor.spark).toFixed(4))
  const band = part('band')
  if (band) {
    band.style.transform = `rotate(${Math.floor(m.turn) * 6}deg)`
    band.style.opacity = (m.assembled * m.brightness).toFixed(2)
  }
  write(part('shock'), 'transform', `scale(${reactor.shockScale.toFixed(3)})`)
  write(part('shock'), 'opacity', reactor.shockOpacity.toFixed(2))
  write(part('wave'), 'd', wavePath(m.history, HUD_VARIANTS[variant].bars))
  write(part('wave'), 'opacity', (m.brightness * m.assembled).toFixed(2))
}

const projectorStyle = (state: VisualState, variant: VariantId): CSSProperties => {
  const side = VARIANT_SPECS[variant].corePx * HUD_VARIANTS[variant].extent
  // Offline the reactor keeps its own colour, dimmed; the glyph, label and header carry the state.
  return { width: `var(--reactor-size, ${side}px)`, color: `var(${state === 'DISCONNECTED' ? '--accent-primary' : STATE_SPECS[state].token})` }
}

interface CoreSvgProps { startup: StartupPhase; state: VisualState; variant: VariantId; mode: MotionMode; source?: VisualCoreSource }

function CoreSvg({ startup, state, variant, mode, source }: CoreSvgProps) {
  const spec = STATE_SPECS[state]
  const v = VARIANT_SPECS[variant]
  const arcGroup = useRef<SVGGElement>(null)
  const glyphGroup = useRef<SVGGElement>(null)
  const ringRefs = useRef<(SVGCircleElement | null)[]>([])
  const hud = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const color = useRef<readonly [number, number, number]>([0, 0, 0])
  const [motion] = useState(createHudMotion)
  const [reactorFrame] = useState(createReactorFrame)
  // Every size gets the engine; the SVG reactor is the fallback where there is no real GPU.
  const [wantGl, setWantGl] = useState(true)
  const [engine, setEngine] = useState<ReactorEngine | null>(null)

  const base: Frame = frameFor({ state, variant, mode, t: 0, level: 0 })
  const extraRings = spec.levelScaleMax > 0 ? Math.max(0, v.levelRings - 1) : 0

  const profile = HUD_PROFILES[state]
  // ERROR, STOPPING and reduced motion: no loop, the settled frame is the final one. Offline only the large core turns.
  const animated = mode === 'full' && !!source && spinFor(state, variant) > 0

  // The engine and three.js load on demand. Until they are ready, and wherever there is no real GPU, the SVG reactor shows.
  useEffect(() => {
    if (!wantGl || !canvas.current) return
    let cancelled = false
    let created: ReactorEngine | null = null
    import('./engine/reactorEngine.ts').then(module => {
      if (cancelled || !canvas.current) return
      created = module.createReactorEngine(canvas.current, HUD_VARIANTS[variant].extent)
      if (created) setEngine(created); else setWantGl(false)
    }, () => { if (!cancelled) setWantGl(false) })
    return () => { cancelled = true; created?.dispose(); setEngine(null) }
  }, [wantGl, variant])

  useLayoutEffect(() => {
    if (!animated || profile.spin === 0) settleHud(motion, state) // levels never outlive the connection
    if (animated) advanceHud(motion, { state, variant, startup: 'idle', level: 0, dtMs: 0 }) // the first frame starts unassembled
    const rgb = hud.current ? getComputedStyle(hud.current).color.match(/[\d.]+/g) : null
    if (rgb) color.current = [Number(rgb[0]) / 255, Number(rgb[1]) / 255, Number(rgb[2]) / 255]
    advanceReactor(reactorFrame, { state, assembled: motion.assembled, brightness: motion.brightness, signals: SILENT, dtMs: 0, settle: !animated }, look)
    paintHud(hud.current, motion, variant)
    engine?.draw(reactorFrame, color.current)
  }, [animated, engine, motion, profile, reactorFrame, state, variant])

  useEffect(() => {
    if (!animated || !source) return
    const resting = state === 'IDLE' || state === 'DISCONNECTED' // slow motion: display rate would only cost CPU
    const minFrameMs = resting ? (HUD_VARIANTS[variant].tier < 3 ? STANDBY_SMALL_FRAME_MS : STANDBY_LARGE_FRAME_MS)
      : engine ? GL_FRAME_MS : ACTIVE_FRAME_MS
    let last = 0
    let raf = 0
    let timer = 0
    const apply = (f: Frame) => {
      const k = f.scale * (f.ringScales[0] ?? 1)
      arcGroup.current?.setAttribute('transform', `rotate(${f.rotationDeg}) scale(${k})`)
      glyphGroup.current?.setAttribute('transform', `scale(${f.scale})`)
      ringRefs.current.forEach((el, i) => {
        if (!el) return
        const live = f.ringScales.length > i + 1
        el.setAttribute('opacity', live ? String(0.35 / (i + 1)) : '0')
        el.setAttribute('transform', `scale(${f.scale * (f.ringScales[i + 1] ?? 1)})`)
      })
    }
    const step = (now: number, dtMs: number) => {
      const sig = source.readSignals(now)
      apply(frameFor({ state, variant, mode, t: now, level: sig.output }))
      advanceHud(motion, { state, variant, startup, level: profile.input ? sig[profile.input] : 0, dtMs })
      advanceReactor(reactorFrame, { state, assembled: motion.assembled, brightness: motion.brightness, signals: sig, dtMs }, look)
    }
    const paint = () => {
      paintHud(hud.current, motion, variant)
      engine?.draw(reactorFrame, color.current)
    }
    if (lab.freezeAt !== null) {
      // Capture: replay the motion from zero on a fixed 60 Hz clock up to the requested second, and draw that one frame.
      Object.assign(motion, createHudMotion())
      Object.assign(reactorFrame, createReactorFrame())
      const dtMs = 1000 / 60
      for (let t = 0; t <= lab.freezeAt * 1000; t += dtMs) step(t, t ? dtMs : 0)
      paint()
      return
    }
    const loop = (now: number) => {
      raf = 0
      step(now, last ? now - last : 0)
      last = now
      paint()
      timer = window.setTimeout(() => { timer = 0; raf = requestAnimationFrame(loop) }, Math.max(0, minFrameMs - (performance.now() - now)))
    }
    const start = () => { if (!raf && !timer && document.visibilityState === 'visible') raf = requestAnimationFrame(loop) }
    const stop = () => { if (raf) cancelAnimationFrame(raf); if (timer) clearTimeout(timer); raf = timer = last = 0 }
    const onVisibility = () => (document.visibilityState === 'visible' ? start() : stop())
    document.addEventListener('visibilitychange', onVisibility)
    start()
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      stop()
      apply(frameFor({ state, variant, mode: 'reduced', t: 0, level: 0 }))
    }
  }, [animated, engine, mode, motion, profile, reactorFrame, source, spec, startup, state, variant])

  const glowToken = base.glow
  return (
    <div ref={hud} className={styles.projector} data-reactor={engine ? 'gl' : 'svg'} style={projectorStyle(state, variant)}>
      {wantGl ? <canvas ref={canvas} className={styles.reactorGl} aria-hidden="true" /> : null}
      <ReactorPlate variant={variant} />
      {HUD_VARIANTS[variant].tier === 3 ? <><AngleScale /><BandText /></> : null}
      <HudRings variant={variant} />
      <div
        className={styles.stage}
        style={{
          width: `${100 / HUD_VARIANTS[variant].extent}%`,
          boxShadow: glowToken ? `var(${glowToken})` : undefined,
          transition: base.transitionMs ? `box-shadow ${base.transitionMs}ms ease` : undefined,
        }}
      >
      <svg className={styles.svg} viewBox="-1 -1 2 2" aria-hidden="true" focusable="false">
        {Array.from({ length: extraRings }, (_, i) => (
          <circle
            key={i}
            ref={el => { ringRefs.current[i] = el }}
            r={GEOMETRY.ringRadius + GEOMETRY.levelRingStep * (i + 1)}
            fill="none"
            stroke={`var(${spec.token})`}
            strokeWidth={base.strokeWidth}
            opacity={0}
          />
        ))}
        <g ref={arcGroup}>
          <path
            d={base.arcPath}
            fill="none"
            stroke={`var(${spec.token})`}
            strokeWidth={base.strokeWidth}
            strokeLinecap={GEOMETRY.strokeCap}
            strokeDasharray={dashAttr(base.dash)}
          />
        </g>
        <g ref={glyphGroup} strokeWidth={base.strokeWidth}>
          <Glyph items={base.glyph} startup={startup} />
        </g>
      </svg>
      </div>
    </div>
  )
}

/** A failed renderer is retried on the next state. Not a React key: remounting would restart the rings on every state change. */
class CoreBoundary extends Component<{ resetKey: string; fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidUpdate(prev: { resetKey: string }) {
    if (this.state.failed && prev.resetKey !== this.props.resetKey) this.setState({ failed: false })
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('VisualCore renderer failed; using static fallback', error, info.componentStack)
  }
  render() { return this.state.failed ? this.props.fallback : this.props.children }
}

function StaticCore({ state, variant, startup }: { state: VisualState; variant: VariantId; startup: StartupPhase }) {
  const f = frameFor({ state, variant, mode: 'disabled', t: 0, level: 0 })
  const side = `${100 / HUD_VARIANTS[variant].extent}%`
  return (
    <div className={styles.projector} style={projectorStyle(state, variant)}>
      <svg className={styles.svg} style={{ width: side, height: side }} viewBox="-1 -1 2 2" aria-hidden="true" focusable="false">
        <path d={f.arcPath} fill="none" stroke={`var(${STATE_SPECS[state].token})`} strokeWidth={f.strokeWidth} strokeLinecap="round" strokeDasharray={dashAttr(f.dash)} />
        <g strokeWidth={f.strokeWidth}><Glyph items={f.glyph} startup={startup} /></g>
      </svg>
    </div>
  )
}

export function VisualCore({ source, variant, motion = 'full', className }: VisualCoreProps) {
  const snap = useSyncExternalStore(source ? source.subscribe : noopSubscribe, source ? source.getSnapshot : offlineSnapshot)
  const osReduced = useSyncExternalStore(subscribeReduced, reducedSnapshot, () => false)
  const mode = source ? resolveMotionMode({ setting: motion, osReduced }) : 'disabled'
  const announced = useAnnouncement(announcementText(snap), source)
  const classes = [styles.root, variant === 'compact-overlay' ? styles.compact : '', className ?? ''].filter(Boolean).join(' ')

  const staticView = (
    <div className={classes} data-state={snap.state} data-startup-phase={snap.startup} data-variant={variant} data-motion="disabled" data-renderer="static">
      <StaticCore state={snap.state} variant={variant} startup={snap.startup} />
      <Label snap={snap} announced={announced} />
    </div>
  )
  if (!source) return staticView

  return (
    <CoreBoundary
      resetKey={`${snap.state}:${variant}`}
      fallback={staticView}
    >
      <div className={classes} data-state={snap.state} data-startup-phase={snap.startup} data-variant={variant} data-motion={mode} data-renderer="svg">
        <CoreSvg key={variant} startup={snap.startup} state={snap.state} variant={variant} mode={mode} source={source} />
        <Label snap={snap} announced={announced} />
      </div>
    </CoreBoundary>
  )
}

export default VisualCore
