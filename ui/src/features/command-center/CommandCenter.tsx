import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { DesktopMode } from '../../shell/jarvis-desktop'
import { useAssemble } from '../../desk/motion'
import { ConfirmationCard } from '../../components/interaction/ConfirmationCard'
import controlStyles from '../../components/interaction/ConfirmationCard.module.css'
import { CONTROL_LABELS, type ControlAction } from '../../protocol/commands'
import { sendControl } from '../../services/command-client'
import { AppFrame } from '../../components/layout/AppFrame'
import { Sidebar } from '../../components/layout/Sidebar'
import { TopBar } from '../../components/layout/TopBar'
import { IconButton } from '../../components/foundations/IconButton'
import { CommandPalette, type Command } from '../../components/interaction/CommandPalette'
import { StatusIndicator, type AssistantState } from '../../components/foundations/StatusIndicator'
import type { ConnectionStatus } from '../../app/useJarvisEvents'
import type { StartupPhase, VisualState } from '../../components/jarvis/visual-core/visualCoreMachine'
import { PRESETS } from '../../desk/appearance'
import { desk, useDesk, type DeskLayout } from '../../desk/desk-store'
import { canShow, DEFAULT_RAIL, MODULES, moduleById, show, useModuleContext, type ModuleContext } from '../../desk/modules'
import { ResizeGrip } from '../../desk/PanelApp'
import { builtInWorkspaces } from '../../desk/workspaces'
import deskStyles from '../../desk/desk.module.css'
import styles from './CommandCenter.module.css'

/** One module of the right rail with its tools: collapse, move up, open in its own window, remove. */
function Dock({ id, layout, context }: { id: string; layout: DeskLayout; context: ModuleContext }) {
  const module = moduleById(id)
  if (!module) return null
  const rail = layout.rail ?? DEFAULT_RAIL
  const index = rail.indexOf(id)
  const collapsed = layout.collapsed.includes(id)
  const tools = (
    <div className={deskStyles.dockTools}>
      <button type="button" className={deskStyles.chrome} aria-label={`${collapsed ? 'Expandir' : 'Contraer'} ${module.name}`} aria-expanded={!collapsed} onClick={() => desk.act({ type: 'layout', collapsed: collapsed ? layout.collapsed.filter(other => other !== id) : [...layout.collapsed, id] })}>{collapsed ? '▸' : '▾'}</button>
      <button type="button" className={deskStyles.chrome} aria-label={`Subir ${module.name}`} disabled={index === 0} onClick={() => desk.act({ type: 'layout', rail: rail.map((other, at) => (at === index - 1 ? id : at === index ? rail[index - 1]! : other)) })}>↑</button>
      {desk.native && canShow(module, 'native') && <button type="button" className={deskStyles.chrome} aria-label={`Abrir ${module.name} en su propia ventana`} onClick={() => show(id, 'native')}>⧉</button>}
      <button type="button" className={deskStyles.chrome} data-danger aria-label={`Quitar ${module.name} del carril`} onClick={() => desk.act({ type: 'layout', rail: rail.filter(other => other !== id) })}>✕</button>
    </div>
  )
  return collapsed
    ? <div className={deskStyles.dockCollapsed}><span>{module.name}</span>{tools}</div>
    : <div className={deskStyles.dock}>{tools}{module.render(context)}</div>
}

// The same source as the core itself. voice.state reports whether the voice model is loaded, not what Jarvis is doing.
const INDICATOR: Record<VisualState, AssistantState> = {
  IDLE: 'idle', LISTENING: 'listening', THINKING: 'processing', SPEAKING: 'speaking', EXECUTING: 'executing',
  SUCCESS: 'idle', ERROR: 'error', DISCONNECTED: 'offline', STARTING: 'processing', STOPPING: 'idle',
}

const RUNTIME_OVERRIDE: Record<string, [AssistantState, string]> = {
  EMERGENCY_STOP: ['error', 'Parada de emergencia'], DEGRADED: ['error', 'Degradado'], RECOVERING: ['processing', 'Recuperando'],
  PAUSED: ['idle', 'Automatizaciones en pausa'], SHUTTING_DOWN: ['idle', 'Apagando'],
}

/** What Jarvis is doing, under the line that says whether a session is open. IDLE at rest is worded below. */
const ACTIVITY: Record<VisualState, string> = {
  IDLE: 'A la espera de órdenes', LISTENING: 'Escuchando', THINKING: 'Pensando', SPEAKING: 'Hablando', EXECUTING: 'Ejecutando',
  SUCCESS: 'Hecho', ERROR: 'Error', DISCONNECTED: 'Esperando el estado del Core', STARTING: 'Confirmando la activación', STOPPING: 'Deteniendo servicios',
}
const STARTUP: Partial<Record<StartupPhase, string>> = { acknowledged: 'Activación recibida', initializing: 'Preparando servicios y música', announcing: 'Bienvenida' }

const CONNECTION_LABEL: Record<ConnectionStatus, string> = {
  connected: 'Conectado',
  connecting: 'Conectando…',
  reconnecting: 'Reconectando…',
  disconnected: 'Sin conexión',
  'auth-failure': 'Autenticación rechazada',
  'incompatible-version': 'Versión incompatible',
}

function ConnectionIndicator({ status }: { status: ConnectionStatus }) {
  return (
    <span
      data-testid="connection-status"
      role="status"
      aria-live="polite"
      style={{ display: 'inline-flex', alignItems: 'center', gap: 'var(--space-2)', fontSize: 'var(--text-sm)', whiteSpace: 'nowrap', color: status !== 'connected' && status !== 'connecting' && status !== 'reconnecting' ? 'var(--state-offline)' : 'var(--text-secondary)' }}
    >
      <span
        aria-hidden="true"
        style={{ width: 8, height: 8, borderRadius: status === 'connected' ? '50%' : 2, background: status === 'connected' ? 'var(--accent-primary)' : 'transparent', border: '1px solid currentColor' }}
      />
      {CONNECTION_LABEL[status]}
    </span>
  )
}

const NAV = MODULES.filter(module => module.nav).map(module => ({ id: module.id, label: module.name, icon: module.icon }))

export function CommandCenter() {
  const context = useModuleContext()
  const { status, core } = context
  const { state: deskState, self } = useDesk()
  const { layout } = deskState
  const activeModule = moduleById(layout.module) ?? MODULES[0]!
  const workspace = useRef<HTMLDivElement>(null)
  // The Overview assembles itself, part by part.
  useAssemble(workspace, layout.module === 'overview' ? '[data-assemble-none]' : ':scope > * > *', layout.module)
  const activeWorkspace = activeModule.id
  // The section in view is shared state: a detached window, the tray or a workspace can change it too.
  const setActiveWorkspace = (id: string) => desk.act({ type: 'layout', module: id })
  const snapshot = useSyncExternalStore(core.subscribe, core.getSnapshot)
  // The supervisor outranks the voice session: «idle» must never be what the header says during an emergency stop.
  const override = RUNTIME_OVERRIDE[context.control.runtime?.state ?? '']
  const connected = status === 'connected'
  // Whether a session is open is the Core's word (its snapshot), never a guess: until it arrives the header says so.
  const known = connected && !snapshot.awaitingSnapshot
  const starting = known && snapshot.state === 'STARTING'
  const session = !connected ? CONNECTION_LABEL[status] : !known ? 'Estado desconocido' : starting ? 'Activando' : snapshot.state === 'STOPPING' ? 'Cerrando sesión' : snapshot.session ? 'Sesión activa' : 'En reposo'
  const activity = !connected ? (status === 'disconnected' ? 'Jarvis Core no está en marcha' : 'Jarvis Core')
    : starting ? STARTUP[snapshot.startup] ?? ACTIVITY.STARTING
    : snapshot.state === 'IDLE' && !snapshot.session ? (context.control.runtime?.components.claps?.status === 'ok' ? 'Esperando dos palmadas' : 'Esperando activación')
    : snapshot.state === 'IDLE' && snapshot.partial ? 'A la espera, con limitaciones'
    : ACTIVITY[snapshot.state]
  const assistantState = override?.[0] ?? (connected ? INDICATOR[snapshot.state] : 'offline')
  const headline = override?.[1] ?? session
  const tone = override?.[0] === 'error' ? 'alert' : known && snapshot.session ? 'live' : 'rest'
  // Only the action that makes sense is offered: sleep ends a session or cancels a startup under way (a lone first
  // clap has nothing to cancel yet); at rest there is only activate. With no word from the Core, both.
  const stoppable = snapshot.session || (starting && snapshot.startup !== 'idle')
  const offered: readonly ControlAction[] = !known ? ['activate', 'sleep'] : stoppable ? ['sleep'] : ['activate']
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [desktopMode, setDesktopMode] = useState<DesktopMode | null>(null)
  const [desktopMessage, setDesktopMessage] = useState('')
  const fullscreen = desktopMode === 'COMMAND_CENTER_FULLSCREEN'
  const fullscreenTitle = fullscreen ? 'Salir de pantalla completa' : 'Pantalla completa'

  useEffect(() => {
    const bridge = window.jarvisDesktop
    if (!bridge) return
    let active = true
    let notified = false
    let initialExpired = false
    const accept = (mode: DesktopMode | null) => {
      if (active && (mode === 'COMMAND_CENTER_WINDOWED' || mode === 'COMMAND_CENTER_FULLSCREEN' || mode === 'OVERLAY_COMPACT' || mode === 'OVERLAY_EXPANDED' || mode === 'HIDDEN')) {
        setDesktopMode(mode)
        setDesktopMessage('')
        return true
      }
      return false
    }
    const timer = window.setTimeout(() => {
      initialExpired = true
      if (active && !notified) setDesktopMessage('Modo de escritorio no disponible. La revisión en el navegador sigue funcionando.')
    }, 2000)
    let unsubscribe: (() => void) | undefined
    try {
      unsubscribe = bridge.onModeChanged((mode) => { if (accept(mode)) notified = true })
      void bridge.getMode().then((mode) => {
        if (active && !notified && !initialExpired && !accept(mode)) setDesktopMessage('Modo de escritorio no disponible. La revisión en el navegador sigue funcionando.')
      }).catch(() => {
        if (active && !notified && !initialExpired) setDesktopMessage('Modo de escritorio no disponible. La revisión en el navegador sigue funcionando.')
      }).finally(() => window.clearTimeout(timer))
    } catch {
      queueMicrotask(() => { if (active) setDesktopMessage('Modo de escritorio no disponible. La revisión en el navegador sigue funcionando.') })
      window.clearTimeout(timer)
    }
    return () => { active = false; window.clearTimeout(timer); unsubscribe?.() }
  }, [])

  useEffect(() => {
    const settings = window.jarvisDesktop?.settings
    if (!settings) return
    return settings.onOpenRequested(() => setActiveWorkspace('settings'))
  }, [])

  function requestDesktopMode(mode: DesktopMode) {
    const bridge = window.jarvisDesktop
    if (!bridge) {
      setDesktopMessage('Los controles de escritorio no están disponibles en el navegador.')
      return
    }
    try {
      bridge.requestMode(mode)
      // Fire-and-forget IPC is not confirmation. Only host notifications change labels.
      setDesktopMessage('Modo de escritorio solicitado; a la espera de la confirmación del sistema.')
    } catch {
      setDesktopMessage('No se pudo solicitar el modo de escritorio. Inténtelo de nuevo.')
    }
  }
  const [action, setAction] = useState<ControlAction | null>(null)
  const [pending, setPending] = useState(false)
  const [controlError, setControlError] = useState<string | null>(null)
  const [controlMessage, setControlMessage] = useState('')
  const request = useRef<AbortController | null>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)

  useEffect(() => () => { request.current?.abort(); request.current = null }, [])

  function openControl(next: ControlAction, button: HTMLButtonElement) {
    if (status !== 'connected' || request.current) return
    trigger.current = button
    setControlError(null)
    setAction(next)
  }

  function closeControl() {
    if (request.current) return
    setAction(null)
    setControlError(null)
    requestAnimationFrame(() => trigger.current?.focus())
  }

  async function confirmControl() {
    if (!action || status !== 'connected' || request.current) return
    const selected = action
    const controller = new AbortController()
    request.current = controller // synchronous lock against repeated clicks
    setPending(true)
    setControlError(null)
    setControlMessage('')
    try {
      await sendControl(selected, { signal: controller.signal })
      if (request.current !== controller) return
      setControlMessage(`Orden de ${selected === 'sleep' ? 'dormir' : 'activación'} aceptada por Jarvis. El estado cambia cuando la completa.`)
      closeControlAfterRequest()
    } catch (error) {
      if (request.current === controller) setControlError(error instanceof Error ? error.message : 'La orden no se pudo enviar.')
    } finally {
      if (request.current === controller) {
        request.current = null
        setPending(false)
      }
    }
  }

  function closeControlAfterRequest() {
    setAction(null)
    requestAnimationFrame(() => trigger.current?.focus())
  }

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((open) => !open)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    // The global shortcut and the tray open the palette through the shell.
    const offPalette = window.jarvisDesktop?.desk?.onPalette(() => setPaletteOpen(true))
    return () => { window.removeEventListener('keydown', onKeyDown); offPalette?.() }
  }, [])

  // Generated from the registry, the workspaces and the presets: a new module or workspace is in the palette without a line here.
  const commands: Command[] = [
    ...MODULES.filter(module => canShow(module, 'embedded')).map(module => ({ id: module.id, label: `Ir a ${module.name}`, run: () => setActiveWorkspace(module.id) })),
    { id: 'overlay', label: 'Volver al modo compacto', run: () => requestDesktopMode('OVERLAY_COMPACT') },
    { id: 'fullscreen', label: fullscreenTitle, run: () => requestDesktopMode(fullscreen ? 'COMMAND_CENTER_WINDOWED' : 'COMMAND_CENTER_FULLSCREEN') },
    ...(desk.native ? [
      ...MODULES.filter(module => canShow(module, 'native')).map(module => ({ id: `window:${module.id}`, label: `Abrir ${module.name} en su propia ventana`, run: () => show(module.id, 'native') })),
      ...builtInWorkspaces().map(({ description: _description, ...workspace }) => ({ id: `mode:${workspace.id}`, label: `Modo: ${workspace.name}`, run: () => desk.act({ type: 'workspace.apply', workspace }) })),
      ...deskState.workspaces.map(workspace => ({ id: `workspace:${workspace.id}`, label: `Espacio de trabajo: ${workspace.name}`, run: () => desk.act({ type: 'workspace.apply', id: workspace.id }) })),
      { id: 'hud', label: deskState.hud.enabled ? 'Ocultar el HUD ambiental' : 'Mostrar el HUD ambiental', run: () => desk.act({ type: 'hud', enabled: !deskState.hud.enabled }) },
      { id: 'recover', label: 'Recuperar la interfaz', run: () => desk.act({ type: 'recover' }) },
    ] : []),
    ...[...Object.keys(PRESETS), ...Object.keys(deskState.presets)].map(preset => ({ id: `preset:${preset}`, label: `Aspecto: ${preset}`, run: () => desk.act({ type: 'appearance', preset }) })),
  ]

  const rail = (layout.rail ?? DEFAULT_RAIL).filter(id => moduleById(id))
  const addable = MODULES.filter(module => canShow(module, 'widget') && !rail.includes(module.id))
  const windowed = self.kind === 'center' && self.frameless

  return (
    <>
      <AppFrame
        topbar={
          <TopBar
            title="Jarvis"
            subtitle="Centro de mando"
            headline={headline}
            tone={tone}
            state={assistantState}
            detail={override ? session : activity}
            actions={
              <>
                <ConnectionIndicator status={status} />
                {/* Keyed by place, so the one button keeps the focus when its action changes under it. */}
                {offered.map((name, at) => (
                  <button key={at} type="button" className={controlStyles.toolbarControl} data-primary={name === 'activate' || undefined} disabled={!connected || pending || snapshot.state === 'STOPPING'} onClick={(e) => openControl(name, e.currentTarget)}>{name === 'sleep' && starting ? 'Cancelar' : CONTROL_LABELS[name].label}</button>
                ))}
                <IconButton aria-label="Abrir la paleta de órdenes (Ctrl+K)" title="Paleta de órdenes" style={{ width: 56 }} onClick={() => setPaletteOpen(true)}>
                  <span style={{ fontSize: 'var(--text-sm)', whiteSpace: 'nowrap' }}>Ctrl K</span>
                </IconButton>
                {window.jarvisDesktop && <>
                  <IconButton aria-label="Volver al modo compacto" title="Volver al modo compacto" onClick={() => requestDesktopMode('OVERLAY_COMPACT')}>↙</IconButton>
                  <IconButton aria-label={fullscreenTitle} title={fullscreenTitle} onClick={() => requestDesktopMode(fullscreen ? 'COMMAND_CENTER_WINDOWED' : 'COMMAND_CENTER_FULLSCREEN')}>{fullscreen ? '⊡' : '⛶'}</IconButton>
                </>}
                {windowed && (
                  <span className={deskStyles.windowControls}>
                    <button type="button" className={deskStyles.chrome} aria-label="Minimizar" title="Minimizar" onClick={() => desk.act({ type: 'self.minimize' })}>−</button>
                    <button type="button" className={deskStyles.chrome} aria-label="Maximizar o restaurar" title="Maximizar o restaurar" disabled={fullscreen} onClick={() => desk.act({ type: 'self.maximize' })}>□</button>
                    <button type="button" className={deskStyles.chrome} data-danger aria-label="Cerrar y volver al modo compacto" title="Cerrar y volver al modo compacto" onClick={() => desk.act({ type: 'self.close' })}>✕</button>
                  </span>
                )}
              </>
            }
          />
        }
        liveMessage={`${CONNECTION_LABEL[status]}. ${controlMessage || controlError || (pending ? 'Enviando la orden.' : '')}`}
        sidebar={<Sidebar items={NAV} activeId={activeWorkspace} onSelect={setActiveWorkspace} />}
        right={
          <>
            {rail.map(id => <Dock key={id} id={id} layout={layout} context={context} />)}
            {addable.length > 0 && (
              <select className={deskStyles.select} aria-label="Añadir un módulo al carril" value="" onChange={event => desk.act({ type: 'layout', rail: [...rail, event.target.value] })}>
                <option value="">Añadir al carril…</option>
                {addable.map(module => <option key={module.id} value={module.id}>{module.name}</option>)}
              </select>
            )}
          </>
        }
      >
        {desktopMessage && <p className={controlStyles.result} role="status">{desktopMessage}</p>}
        {controlMessage && <p className={controlStyles.result} role="status">{controlMessage}</p>}
        {activeWorkspace !== 'overview' && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)', marginBottom: 'var(--space-4)', fontSize: 'var(--text-sm)', color: 'var(--state-warning)' }}>
            <StatusIndicator state={assistantState} label={headline} />
            {/* Anything that is not fully real says so where the user is looking. */}
            <span style={{ flex: 1 }}>{activeModule.implementationStatus !== 'FUNCTIONAL' && activeModule.statusNote}</span>
            {desk.native && canShow(activeModule, 'native') && (
              <button type="button" className={controlStyles.toolbarControl} onClick={() => { show(activeWorkspace, 'native'); setActiveWorkspace('overview') }}>Abrir en su propia ventana</button>
            )}
          </div>
        )}
        <div key={activeWorkspace} ref={workspace} className={styles.workspace}>
          {activeModule.render(context)}
        </div>
        {windowed && !fullscreen && <ResizeGrip />}
      </AppFrame>
      <CommandPalette commands={commands} open={paletteOpen} onOpenChange={setPaletteOpen} />
      <ConfirmationCard action={action} pending={pending} available={status === 'connected'} error={controlError} onCancel={closeControl} onConfirm={confirmControl} />
    </>
  )
}
