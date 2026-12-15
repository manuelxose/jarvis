/** What a detached window renders: one module inside the holographic window chrome, or the ambient HUD. */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { EmptyState } from '../components/data/EmptyState'
import { Button } from '../components/foundations/Button'
import { foldRuns } from './activity'
import { Slider } from './AppearanceModule'
import { effective } from './appearance'
import { desk, nextDisplay, useDesk } from './desk-store'
import { canShow, DEFAULT_RAIL, moduleById, show, useModuleContext } from './modules'
import { useAssemble } from './motion'
import styles from './desk.module.css'

const OPACITY = { label: 'Opacidad de la ventana', min: 0.3, max: 1, step: 0.01, hint: 'La aplica Windows a toda la ventana, texto incluido.' }
const OVERRIDES = [
  { key: 'panelOpacity', label: 'Superficie de los paneles (esta ventana)', min: 0, max: 1, step: 0.01 },
  { key: 'backgroundOpacity', label: 'Fondo (esta ventana)', min: 0, max: 1, step: 0.01 },
] as const

/** Transparent windows have no native resize border on Windows; this corner sends the new size to the shell, which clamps it. */
export function ResizeGrip() {
  const start = useRef<{ x: number; y: number; width: number; height: number } | null>(null)
  const frame = useRef(0)
  return (
    <button
      type="button" className={styles.grip} aria-label="Cambiar el tamaño de la ventana" tabIndex={-1}
      onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); start.current = { x: event.screenX, y: event.screenY, width: window.innerWidth, height: window.innerHeight } }}
      onPointerMove={event => {
        const from = start.current
        if (!from) return
        const width = from.width + event.screenX - from.x, height = from.height + event.screenY - from.y
        cancelAnimationFrame(frame.current) // one resize per painted frame
        frame.current = requestAnimationFrame(() => desk.act({ type: 'self.resize', width, height }))
      }}
      onPointerUp={() => { start.current = null }}
      onPointerCancel={() => { start.current = null }}
    />
  )
}

function HoloWindow({ id }: { id: string }) {
  const context = useModuleContext()
  const { state } = useDesk()
  const module = moduleById(id)
  const panel = state.panels[id]
  const [focused, setFocused] = useState(() => document.hasFocus())
  const [options, setOptions] = useState(false)
  const [closing, setClosing] = useState(false)

  useEffect(() => {
    const on = () => setFocused(true), off = () => setFocused(false)
    window.addEventListener('focus', on)
    window.addEventListener('blur', off)
    document.title = `${module?.name ?? id} · J.A.R.V.I.S.`
    return () => { window.removeEventListener('focus', on); window.removeEventListener('blur', off) }
  }, [id, module])

  // The closing animation is drawn first; the shell closes the window when it has played.
  const close = () => { setClosing(true); window.setTimeout(() => desk.act({ type: 'self.close' }), 170) }
  function reattach() {
    if (module && canShow(module, 'embedded')) show(id)
    else {
      const rail = state.layout.rail ?? DEFAULT_RAIL
      if (!rail.includes(id)) desk.act({ type: 'layout', rail: [...rail, id] })
      desk.act({ type: 'present', moduleId: state.layout.module })
    }
    close()
  }
  const set = (patch: Record<string, unknown>) => desk.act({ type: 'panel.set', module: id, ...patch })
  const next = nextDisplay(state, panel?.displayId ?? null)
  const values = effective(state.appearance, state.presets, panel?.values)
  const body = useRef<HTMLElement>(null)
  useAssemble(body, ':scope > * > *', id)

  return (
    <div className={styles.window} data-focused={focused || undefined} data-closing={closing || undefined}>
      <header className={styles.titlebar} data-drag>
        <span>{module?.name ?? id}</span>
        <button type="button" className={styles.chrome} aria-label="Opciones de la ventana" aria-pressed={options} title="Opciones de la ventana" onClick={() => setOptions(open => !open)}>☰</button>
        <button type="button" className={styles.chrome} aria-label="Mantener siempre visible" aria-pressed={panel?.alwaysOnTop ?? false} title="Mantener siempre visible" onClick={() => set({ alwaysOnTop: !panel?.alwaysOnTop })}>⇧</button>
        {next !== undefined && <button type="button" className={styles.chrome} aria-label="Mover a la pantalla siguiente" title="Mover a la pantalla siguiente" onClick={() => desk.act({ type: 'self.display', displayId: next })}>⇄</button>}
        <button type="button" className={styles.chrome} aria-label="Volver al Centro de mando" title="Volver al Centro de mando" onClick={reattach}>⤓</button>
        <button type="button" className={styles.chrome} aria-label="Minimizar" title="Minimizar" onClick={() => desk.act({ type: 'self.minimize' })}>−</button>
        <button type="button" className={styles.chrome} data-danger aria-label="Cerrar la ventana" title="Cerrar" onClick={close}>✕</button>
      </header>
      {options && panel && (
        <div className={styles.options}>
          <Slider control={OPACITY} value={panel.opacity ?? state.windowOpacity} onChange={value => set({ opacity: value })} />
          {OVERRIDES.map(control => (
            <Slider key={control.key} control={control} value={values[control.key] as number} onChange={value => set({ values: { ...panel.values, [control.key]: value } })} />
          ))}
          <Button disabled={panel.opacity === null && !Object.keys(panel.values).length} onClick={() => set({ opacity: null, values: {} })}>Seguir los ajustes globales</Button>
          <label className={styles.check} title="El ratón atraviesa esta ventana hasta lo que hay detrás. Se restablece desde Escritorio en el Centro de mando, el menú de la bandeja o Ctrl+Alt+Shift+R.">
            <input type="checkbox" checked={panel.clickThrough} onChange={event => set({ clickThrough: event.target.checked })} />
            Dejar pasar el ratón
          </label>
        </div>
      )}
      <main ref={body} className={styles.body}>
        {module ? module.render(context) : <EmptyState title="Módulo desconocido" description={`No hay ningún módulo registrado como «${id}».`} />}
      </main>
      <ResizeGrip />
    </div>
  )
}

const two = (value: number) => String(value).padStart(2, '0')
const percent = (value: number | null | undefined) => (value === null || value === undefined ? '--' : `${value.toFixed(0)}%`)

function Meter({ share }: { share: number }) {
  return <div className={styles.meter} aria-hidden="true"><i style={{ transform: `scaleX(${Math.min(1, Math.max(0, share)).toFixed(3)})` }} /></div>
}

/** Discreet readouts over the desktop. Locked (the default) the window ignores the mouse and cannot take focus. */
function AmbientHud() {
  const { core, host, activity } = useModuleContext()
  const { state } = useDesk()
  const snapshot = useSyncExternalStore(core.subscribe, core.getSnapshot)
  const [now, setNow] = useState(() => new Date())
  const [level, setLevel] = useState(0)
  useEffect(() => {
    const clock = setInterval(() => setNow(new Date()), 1000)
    // Rounded so a silent room does not re-render the HUD four times a second.
    const voice = setInterval(() => { const signals = core.readSignals(); setLevel(Math.round(Math.max(signals.output, signals.microphone) * 50) / 50) }, 250)
    return () => { clearInterval(clock); clearInterval(voice) }
  }, [core])

  const shown = (id: string) => !state.hud.hidden.includes(id)
  const sample = host.at(-1)
  const runs = foldRuns(activity)
  const running = runs.filter(run => run.status === 'running')
  const last = runs.find(run => run.status !== 'running')
  return (
    <div className={styles.hud} data-interactive={state.hud.interactive || undefined} data-drag>
      {state.hud.interactive && (
        <div className={styles.row}>
          <span className={styles.note}>Arrastre para colocarlo</span>
          <span className={styles.grow} />
          <Button onClick={() => desk.act({ type: 'hud', interactive: false })}>Bloquear</Button>
        </div>
      )}
      {shown('clock') && <div className={styles.hudClock}>{two(now.getHours())}:{two(now.getMinutes())}</div>}
      {shown('state') && <div className={styles.hudLine}><span>J.A.R.V.I.S.</span><strong>{snapshot.label}</strong></div>}
      {shown('host') && <>
        <div className={styles.hudLine}><span>Procesador</span><strong>{percent(sample?.cpu)}</strong></div>
        <Meter share={(sample?.cpu ?? 0) / 100} />
        <div className={styles.hudLine}><span>Memoria</span><strong>{percent(sample?.ram)}</strong></div>
        <Meter share={(sample?.ram ?? 0) / 100} />
        <div className={styles.hudLine}><span>Gráfica</span><strong>{percent(sample?.gpu?.util)}</strong></div>
      </>}
      {shown('voice') && <Meter share={Math.sqrt(level)} />}
      {shown('runs') && <div className={styles.hudLine}><span>Ejecuciones en curso</span><strong>{running.length ? `${running.length} · ${running[0]!.route || 'sin ruta'}` : 'Ninguna'}</strong></div>}
      {shown('last') && last && <div className={styles.hudLine}><span>Última</span><strong>{last.route || 'sin ruta'} {last.status === 'failed' ? 'falló' : 'hecho'}{last.elapsedMs === null ? '' : ` · ${(last.elapsedMs / 1000).toFixed(1)} s`}</strong></div>}
    </div>
  )
}

export function PanelApp() {
  const id = new URLSearchParams(window.location.search).get('module') ?? ''
  return id === 'hud' ? <AmbientHud /> : <HoloWindow id={id} />
}
