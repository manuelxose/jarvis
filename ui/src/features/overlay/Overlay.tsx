import { useEffect, useMemo, useRef, useState } from 'react'
import { initOverlayInterop } from '../../shell/overlay-interop'
import { FloatingContainer } from '../../components/layout/FloatingContainer'
import { VisualCore } from '../../components/jarvis/visual-core/VisualCore'
import { fakeSource } from '../../components/jarvis/visual-core/fixtureSource'
import type { VisualState } from '../../components/jarvis/visual-core/visualCoreMachine'
import type { VisualCoreSource } from '../../services/visual-core-service'
import { useJarvisEvents } from '../../app/useJarvisEvents'
import { StatusIndicator } from '../../components/foundations/StatusIndicator'
import { ConversationMessage } from '../../components/jarvis/ConversationMessage'
import { Button } from '../../components/foundations/Button'
import { EmptyState } from '../../components/data/EmptyState'
import { mockConversation } from '../../mocks/fixtures'
import type { ConversationTurn } from '../../protocol/events'
import { useAssemble } from '../../desk/motion'
import styles from './Overlay.module.css'

export type OverlayMode = 'compact-idle' | 'listening' | 'speaking' | 'expanded' | 'notification' | 'processing' | 'error' | 'disconnected'

const MODES: OverlayMode[] = ['compact-idle', 'listening', 'speaking', 'processing', 'expanded', 'notification', 'error', 'disconnected']

const FIXTURE_STATE: Record<OverlayMode, VisualState | null> = {
  'compact-idle': 'IDLE',
  listening: 'LISTENING',
  speaking: 'SPEAKING',
  processing: 'THINKING',
  expanded: 'LISTENING',
  notification: null,
  error: 'ERROR',
  disconnected: 'DISCONNECTED',
}

function OverlayCard({ mode, source }: { mode: OverlayMode; source?: VisualCoreSource }) {
  const bridge = window.jarvisDesktop
  switch (mode) {
    case 'compact-idle':
    case 'listening':
    case 'processing':
      return (
        <FloatingContainer className={styles.compact}>
          <VisualCore source={source} variant="compact-overlay" />
        </FloatingContainer>
      )
    case 'speaking':
      return (
        <FloatingContainer style={{ width: 320 }}>
          <VisualCore source={source} variant="compact-overlay" />
          <p className={styles.caption}>Oxlint is clean — zero warnings. Starting the visual regression run now.</p>
        </FloatingContainer>
      )
    case 'expanded':
      return (
        <FloatingContainer className={styles.expanded}>
          <div style={{ marginBottom: 'var(--space-3)', textAlign: 'center' }}>
            <VisualCore source={source} variant="expanded-overlay" />
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', maxHeight: bridge ? 150 : 260, overflowY: 'auto' }} tabIndex={0}>
            {mockConversation.map((m) => (
              <ConversationMessage key={m.id} message={m} />
            ))}
          </div>
        </FloatingContainer>
      )
    case 'notification':
      return (
        <FloatingContainer style={{ width: 320 }}>
          <StatusIndicator state="notification" label="Task finished" />
          <p className={styles.caption}>task-exec completed T04 replan-slice on milestone/M008.</p>
        </FloatingContainer>
      )
    case 'error':
      return (
        <FloatingContainer style={{ width: 320 }}>
          <VisualCore source={source} variant="compact-overlay" />
          <p className={styles.caption}>hermes-child lost the Ollama connection. Retrying in 8s — say "cancel" to stop.</p>
        </FloatingContainer>
      )
    case 'disconnected':
      return (
        <FloatingContainer style={{ width: 320 }}>
          <VisualCore source={source} variant="compact-overlay" />
          <EmptyState title="Jarvis is offline" description="No transport connected. Check the daemon and try again." />
        </FloatingContainer>
      )
  }
}

const MENU_RADIUS = 58

/** Live exchanges from the Core, newest last; nothing here is sample data. */
function LiveConversation({ turns }: { turns: readonly ConversationTurn[] }) {
  if (!turns.length) return <p className={styles.caption}>Sin conversación en esta sesión todavía.</p>
  const time = (ts: number) => new Date(ts * 1000).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' })
  return (
    <div className={styles.transcript} tabIndex={0} aria-label="Conversación reciente">
      {turns.slice(-6).flatMap((turn) => [
        <ConversationMessage key={`${turn.trace_id}-u`} message={{ id: `${turn.trace_id}-u`, role: 'you', author: 'Usted', timestamp: time(turn.ts), text: turn.said }} />,
        <ConversationMessage key={`${turn.trace_id}-j`} message={{ id: `${turn.trace_id}-j`, role: 'jarvis', author: `Jarvis · ${turn.provider}`, timestamp: time(turn.ts), text: turn.reply }} />,
      ])}
    </div>
  )
}

/** The desktop companion: the reactor alone until hovered; drag anywhere, double-click to expand, right-click for the radial menu. */
export function Overlay() {
  const bridge = window.jarvisDesktop
  const { core, turns, status } = useJarvisEvents()
  const [mode, setMode] = useState<OverlayMode>(bridge ? 'compact-idle' : 'listening')
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null)
  const press = useRef<{ x: number; y: number; dragging: boolean } | null>(null)
  // Each time the shell shows or changes the companion, the core and its readout assemble from both sides.
  const [shown, setShown] = useState(0)
  const card = useRef<HTMLElement>(null)
  useAssemble(card, '[data-variant] > *, [data-part]', shown)
  useEffect(() => {
    if (!bridge) return
    let active = true
    let notified = false
    const apply = (nativeMode: string | null) => {
      if (active) setMode(nativeMode === 'OVERLAY_EXPANDED' ? 'expanded' : 'compact-idle')
    }
    const unsubscribe = bridge.onModeChanged((value) => { notified = true; apply(value); setShown(n => n + 1); setMenu(null) })
    void bridge.getMode().then((value) => { if (!notified) apply(value) }).catch(() => {
      if (active) bridge.setOverlayInteractive(false)
    })
    const cleanup = initOverlayInterop()
    return () => { active = false; unsubscribe(); cleanup() }
  }, [bridge])
  useEffect(() => {
    if (!menu) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setMenu(null) }
    document.addEventListener('keydown', close)
    return () => document.removeEventListener('keydown', close)
  }, [menu])
  const fixtureState = FIXTURE_STATE[mode]
  const fixture = useMemo(() => (fixtureState ? fakeSource(fixtureState) : undefined), [fixtureState])
  const source = bridge ? core : fixture
  if (!bridge) {
    return (
      <div className={styles.desktop} data-overlay-root>
        <OverlayCard mode={mode} source={source} />
        <div className={styles.controls} role="group" aria-label="Simulate overlay state">
          {MODES.map((m) => (
            <Button key={m} variant={mode === m ? 'primary' : 'default'} aria-pressed={mode === m} onClick={() => setMode(m)}>
              {m}
            </Button>
          ))}
        </div>
      </div>
    )
  }
  const expanded = mode === 'expanded'
  const toggle = () => bridge.requestMode(expanded ? 'OVERLAY_COMPACT' : 'OVERLAY_EXPANDED')
  const endDrag = () => {
    if (press.current?.dragging) bridge.dragOverlay?.('end')
    press.current = null
  }
  const run = (action: () => void) => () => { setMenu(null); action() }
  const actions = [
    { label: expanded ? 'Collapse' : 'Expand', title: expanded ? 'Contraer' : 'Expandir', glyph: expanded ? '−' : '+', act: toggle },
    { label: 'Open center', title: 'Centro de mando', glyph: '▣', act: () => bridge.requestMode('COMMAND_CENTER_WINDOWED') },
    { label: 'Sleep', title: 'Dormir', glyph: '◐', act: () => { void bridge.core?.control('sleep') } },
    { label: 'Hide', title: 'Ocultar (bandeja para volver)', glyph: '×', act: () => bridge.requestMode('HIDDEN') },
  ]
  return (
    <div className={styles.desktop} data-overlay-root>
      <section ref={card} className={styles.nativeCard} data-mode={mode} data-overlay-interactive aria-label="Jarvis overlay">
        <div
          className={styles.dragHandle}
          data-overlay-drag
          title="Arrastrar · doble clic: expandir · clic derecho: menú"
          onPointerDown={(event) => {
            if (event.button !== 0) return
            press.current = { x: event.screenX, y: event.screenY, dragging: false }
            event.currentTarget.setPointerCapture(event.pointerId)
          }}
          onPointerMove={(event) => {
            const at = press.current
            // A few pixels of slack keep a click and a double-click from becoming a drag.
            if (!at || at.dragging || Math.hypot(event.screenX - at.x, event.screenY - at.y) < 4) return
            at.dragging = true
            setMenu(null)
            bridge.dragOverlay?.('start')
          }}
          onPointerUp={endDrag}
          onLostPointerCapture={endDrag}
          onDoubleClick={toggle}
          onContextMenu={(event) => { event.preventDefault(); setMenu({ x: event.clientX, y: event.clientY }) }}
        >
          <span data-part>J.A.R.V.I.S.{status !== 'connected' && ' · sin conexión'}</span>
        </div>
        {expanded
          ? <FloatingContainer className={styles.expanded}><VisualCore source={source} variant="expanded-overlay" /><LiveConversation turns={turns} /></FloatingContainer>
          : <OverlayCard mode={mode} source={source} />}
        <div className={styles.nativeControls} data-part>
          {actions.slice(0, 2).map((item) => (
            <button key={item.label} type="button" className={styles.hoverControl} aria-label={item.label} title={item.title} onClick={item.act}>{item.glyph}</button>
          ))}
        </div>
        {menu && (
          <div className={styles.radial} role="menu" aria-label="Acciones de Jarvis" style={{ left: menu.x, top: menu.y }} onPointerDown={(event) => { if (event.target === event.currentTarget) setMenu(null) }}>
            {actions.map((item, index) => {
              const angle = -Math.PI / 2 + (index * 2 * Math.PI) / actions.length
              return (
                <button key={item.label} type="button" role="menuitem" autoFocus={index === 0} className={styles.radialItem} aria-label={item.label} title={item.title}
                  style={{ transform: `translate(${Math.round(Math.cos(angle) * MENU_RADIUS)}px, ${Math.round(Math.sin(angle) * MENU_RADIUS)}px)` }} onClick={run(item.act)}>
                  {item.glyph}
                </button>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}