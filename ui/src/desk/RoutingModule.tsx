/** Model routing: the mode the Core routes by, who serves each tier, and the last decision it really made. */
import { useState } from 'react'
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Button } from '../components/foundations/Button'
import { Panel } from '../components/layout/Panel'
import type { RoutingState } from '../protocol/events'
import { sendRoutingMode } from '../services/command-client'
import styles from './desk.module.css'

const TIER: Record<string, string> = { conversation: 'Conversación', reasoning: 'Razonamiento', local: 'Local', none: 'Sin proveedor' }

export function RoutingModule({ routing }: { routing: RoutingState | null }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  if (!routing) {
    return <Panel title="Intelligence"><EmptyState title="Sin datos de enrutado" description="Aparecen cuando Jarvis Core está en marcha y esta ventana lo escucha." /></Panel>
  }
  const choose = (mode: string) => {
    setBusy(true)
    setError('')
    sendRoutingMode(mode).catch((reason: Error) => setError(reason.message)).finally(() => setBusy(false))
  }
  const { last } = routing
  return (
    <Panel title="Intelligence">
      <div className={styles.stack}>
      <div role="radiogroup" aria-label="Modo de enrutado" style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
        {routing.modes.map(mode => (
          <Button key={mode.id} role="radio" aria-checked={mode.id === routing.mode} disabled={busy}
            variant={mode.id === routing.mode ? 'primary' : 'default'} onClick={() => choose(mode.id)}>{mode.label}</Button>
        ))}
      </div>
      {error && <p className={styles.note} role="alert">{error}</p>}
      <ul className={styles.list} aria-label="Proveedores por nivel">
        {Object.entries(routing.roles).map(([role, names]) => (
          <li key={role} className={styles.run} data-status="done">
            <span className={styles.name}>{TIER[role] ?? role}</span>
            <span className={styles.mono}>{names.length ? names.join(', ') : 'ninguno'}</span>
          </li>
        ))}
      </ul>
      {last ? (
        <p className={styles.note} aria-label="Última decisión">
          <Badge tone={last.tier === 'reasoning' ? 'info' : 'neutral'}>{TIER[last.tier] ?? last.tier}</Badge>{' '}
          {last.reason} · {last.order.join(' → ') || 'ningún proveedor'}
        </p>
      ) : <p className={styles.note}>Aún no ha habido turnos de conversación en esta sesión.</p>}
      </div>
    </Panel>
  )
}
