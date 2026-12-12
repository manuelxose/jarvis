import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { DesktopMode } from '../../shell/jarvis-desktop'
import { useAssemble } from '../../desk/motion'
import { ConfirmationCard } from '../../components/interaction/ConfirmationCard'
import controlStyles from '../../components/interaction/ConfirmationCard.module.css'
import type { ControlAction } from '../../protocol/commands'
import { sendControl } from '../../services/command-client'
import { AppFrame } from '../../components/layout/AppFrame'
import { Sidebar } from '../../components/layout/Sidebar'
import { TopBar } from '../../components/layout/TopBar'
import { IconButton } from '../../components/foundations/IconButton'
import { CommandPalette, type Command } from '../../components/interaction/CommandPalette'
import { StatusIndicator, type AssistantState } from '../../components/foundations/StatusIndicator'
import type { ConnectionStatus } from '../../app/useJarvisEvents'
import type { VisualState } from '../../components/jarvis/visual-core/visualCoreMachine'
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
      <button type="button" className={deskStyles.chrome} aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${module.name}`} aria-expanded={!collapsed} onClick={() => desk.act({ type: 'layout', collapsed: collapsed ? layout.collapsed.filter(other => other !== id) : [...layout.collapsed, id] })}>{collapsed ? '▸' : '▾'}</button>
      <button type="button" className={deskStyles.chrome} aria-label={`Move ${module.name} up`} disabled={index === 0} onClick={() => desk.act({ type: 'layout', rail: rail.map((other, at) => (at === index - 1 ? id : at === index ? rail[index - 1]! : other)) })}>↑</button>
      {desk.native && canShow(module, 'native') && <button type="button" className={deskStyles.chrome} aria-label={`Open ${module.name} in its own window`} onClick={() => show(id, 'native')}>⧉</button>}
      <button type="button" className={deskStyles.chrome} data-danger aria-label={`Remove ${module.name} from the rail`} onClick={() => desk.act({ type: 'layout', rail: rail.filter(other => other !== id) })}>✕</button>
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
  EMERGENCY_STOP: ['error', 'Emergency stop'], DEGRADED: ['error', 'Degraded'], RECOVERING: ['processing', 'Recovering'],
  PAUSED: ['idle', 'Automations paused'], SHUTTING_DOWN: ['idle', 'Shutting down'],
}

const CONNECTION_LABEL: Record<ConnectionStatus, string> = {
  connected: 'Connected',
  connecting: 'Connecting…',
  reconnecting: 'Reconnecting…',
  disconnected: 'Disconnected — Jarvis Core not running',
  'auth-failure': 'Authentication failed',
  'incompatible-version': 'Incompatible Jarvis Core version',
}

function ConnectionIndicator({ status }: { status: ConnectionStatus }) {
  return (
    <span
      data-testid="connection-status"
      role="status"
      aria-live="polite"
      style={{ display: 'inline-flex', alignItems: 'center', gap: 'var(--space-2)', fontSize: 'var(--text-sm)', color: status !== 'connected' && status !== 'connecting' && status !== 'reconnecting' ? 'var(--state-offline)' : 'var(--text-secondary)' }}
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
  const assistantState = override?.[0] ?? INDICATOR[snapshot.state]
  const stateLabel = override?.[1] ?? snapshot.label
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [desktopMode, setDesktopMode] = useState<DesktopMode | null>(null)
  const [desktopMessage, setDesktopMessage] = useState('')
  const fullscreen = desktopMode === 'COMMAND_CENTER_FULLSCREEN'
  const fullscreenLabel = fullscreen ? 'Exit fullscreen' : 'Enter fullscreen'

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
      if (active && !notified) setDesktopMessage('Desktop mode unavailable. Browser review remains usable.')
    }, 2000)
    let unsubscribe: (() => void) | undefined
    try {
      unsubscribe = bridge.onModeChanged((mode) => { if (accept(mode)) notified = true })
      void bridge.getMode().then((mode) => {
        if (active && !notified && !initialExpired && !accept(mode)) setDesktopMessage('Desktop mode unavailable. Browser review remains usable.')
      }).catch(() => {
        if (active && !notified && !initialExpired) setDesktopMessage('Desktop mode unavailable. Browser review remains usable.')
      }).finally(() => window.clearTimeout(timer))
    } catch {
      queueMicrotask(() => { if (active) setDesktopMessage('Desktop mode unavailable. Browser review remains usable.') })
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
      setDesktopMessage('Desktop controls are unavailable in browser review.')
      return
    }
    try {
      bridge.requestMode(mode)
      // Fire-and-forget IPC is not confirmation. Only host notifications change labels.
      setDesktopMessage('Desktop mode requested; waiting for native confirmation.')
    } catch {
      setDesktopMessage('Desktop mode request failed. Try again.')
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
      setControlMessage(`${selected === 'sleep' ? 'Sleep' : 'Activation'} request accepted by daemon. This does not confirm a completed voice turn.`)
      closeControlAfterRequest()
    } catch (error) {
      if (request.current === controller) setControlError(error instanceof Error ? error.message : 'Control request failed.')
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
    ...MODULES.filter(module => canShow(module, 'embedded')).map(module => ({ id: module.id, label: `Go to ${module.name}`, run: () => setActiveWorkspace(module.id) })),
    { id: 'overlay', label: 'Return to compact overlay', run: () => requestDesktopMode('OVERLAY_COMPACT') },
    { id: 'fullscreen', label: fullscreenLabel, run: () => requestDesktopMode(fullscreen ? 'COMMAND_CENTER_WINDOWED' : 'COMMAND_CENTER_FULLSCREEN') },
    ...(desk.native ? [
      ...MODULES.filter(module => canShow(module, 'native')).map(module => ({ id: `window:${module.id}`, label: `Open ${module.name} in its own window`, run: () => show(module.id, 'native') })),
      ...builtInWorkspaces().map(({ description: _description, ...workspace }) => ({ id: `mode:${workspace.id}`, label: `Mode: ${workspace.name}`, run: () => desk.act({ type: 'workspace.apply', workspace }) })),
      ...deskState.workspaces.map(workspace => ({ id: `workspace:${workspace.id}`, label: `Workspace: ${workspace.name}`, run: () => desk.act({ type: 'workspace.apply', id: workspace.id }) })),
      { id: 'hud', label: deskState.hud.enabled ? 'Hide ambient HUD' : 'Show ambient HUD', run: () => desk.act({ type: 'hud', enabled: !deskState.hud.enabled }) },
      { id: 'recover', label: 'Recover interface', run: () => desk.act({ type: 'recover' }) },
    ] : []),
    ...[...Object.keys(PRESETS), ...Object.keys(deskState.presets)].map(preset => ({ id: `preset:${preset}`, label: `Appearance: ${preset}`, run: () => desk.act({ type: 'appearance', preset }) })),
  ]

  const rail = (layout.rail ?? DEFAULT_RAIL).filter(id => moduleById(id))
  const addable = MODULES.filter(module => canShow(module, 'widget') && !rail.includes(module.id))
  const windowed = self.kind === 'center' && self.frameless

  return (
    <>
      <AppFrame
        topbar={
          <TopBar
            title="Jarvis Command Center"
            state={assistantState}
            stateLabel={stateLabel}
            actions={
              <>
                <ConnectionIndicator status={status} />
                {window.jarvisDesktop && <>
                  <IconButton aria-label="Return to compact overlay" title="Return to compact overlay" onClick={() => requestDesktopMode('OVERLAY_COMPACT')}>↙</IconButton>
                  <IconButton aria-label={fullscreenLabel} title={fullscreenLabel} onClick={() => requestDesktopMode(fullscreen ? 'COMMAND_CENTER_WINDOWED' : 'COMMAND_CENTER_FULLSCREEN')}>{fullscreen ? '⊡' : '⛶'}</IconButton>
                </>}
                <button type="button" className={controlStyles.toolbarControl} disabled={status !== 'connected' || pending} onClick={(e) => openControl('activate', e.currentTarget)}>Activate</button>
                <button type="button" className={controlStyles.toolbarControl} disabled={status !== 'connected' || pending} onClick={(e) => openControl('sleep', e.currentTarget)}>Sleep</button>
                <IconButton aria-label="Open command palette (Ctrl+K)" style={{ width: 56 }} onClick={() => setPaletteOpen(true)}>
                  <span style={{ fontSize: 'var(--text-sm)', whiteSpace: 'nowrap' }}>Ctrl K</span>
                </IconButton>
                {windowed && (
                  <span className={deskStyles.windowControls}>
                    <button type="button" className={deskStyles.chrome} aria-label="Minimize" title="Minimize" onClick={() => desk.act({ type: 'self.minimize' })}>−</button>
                    <button type="button" className={deskStyles.chrome} aria-label="Maximize or restore" title="Maximize or restore" disabled={fullscreen} onClick={() => desk.act({ type: 'self.maximize' })}>□</button>
                    <button type="button" className={deskStyles.chrome} data-danger aria-label="Close to the companion" title="Close to the companion" onClick={() => desk.act({ type: 'self.close' })}>✕</button>
                  </span>
                )}
              </>
            }
          />
        }
        liveMessage={`${CONNECTION_LABEL[status]}. ${controlMessage || controlError || (pending ? 'Sending control request.' : '')}`}
        sidebar={<Sidebar items={NAV} activeId={activeWorkspace} onSelect={setActiveWorkspace} />}
        right={
          <>
            {rail.map(id => <Dock key={id} id={id} layout={layout} context={context} />)}
            {addable.length > 0 && (
              <select className={deskStyles.select} aria-label="Add a module to the rail" value="" onChange={event => desk.act({ type: 'layout', rail: [...rail, event.target.value] })}>
                <option value="">Add to the rail…</option>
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
            <StatusIndicator state={assistantState} label={stateLabel} />
            {/* Anything that is not fully real says so where the user is looking. */}
            <span style={{ flex: 1 }}>{activeModule.implementationStatus !== 'FUNCTIONAL' && activeModule.statusNote}</span>
            {desk.native && canShow(activeModule, 'native') && (
              <button type="button" className={controlStyles.toolbarControl} onClick={() => { show(activeWorkspace, 'native'); setActiveWorkspace('overview') }}>Open in its own window</button>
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
