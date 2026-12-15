/** Modules that show what Jarvis Core really did. Read-only: none of them starts, stops or invents a run. */
import { useEffect, useMemo, useState } from 'react'
import type { JarvisEventsState } from '../app/useJarvisEvents'
import { sendApproval } from '../services/command-client'
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Button } from '../components/foundations/Button'
import { ClockPanel, GraphicsPanel, HostPanels } from '../components/jarvis/hud/HostPanels'
import { Panel } from '../components/layout/Panel'
import type { HostSample } from '../services/host-metrics'
import { foldRuns, type ActivityEvent, type Run } from './activity'
import { LoadChart } from './LoadChart'
import styles from './desk.module.css'

const clock = (epochSeconds: number) => new Date(epochSeconds * 1000).toLocaleTimeString([], { hour12: false })
const seconds = (ms: number | null) => (ms === null ? '--' : `${(ms / 1000).toFixed(1)} s`)
const TONE = { running: 'warning', done: 'success', failed: 'danger' } as const
const LABEL = { running: 'En curso', done: 'Completada', failed: 'Fallida' } as const

function RunRow({ run }: { run: Run }) {
  return (
    <li className={styles.run} data-status={run.status}>
      <Badge tone={TONE[run.status]}>{LABEL[run.status]}</Badge>
      <span className={styles.name}>{run.route || 'sin ruta'}</span>
      <span className={styles.mono}>{clock(run.startedAt)} · {seconds(run.elapsedMs)}{run.costUsd ? ` · $${run.costUsd.toFixed(4)}` : ''}</span>
      <span className={styles.grow} />
      <span className={styles.mono} title={run.traceId}>{run.traceId.slice(0, 8)}</span>
      {(run.detail || run.tools.length > 0) && (
        <span className={styles.note} style={{ flexBasis: '100%' }}>
          {run.detail}{run.detail && run.tools.length ? ' · ' : ''}{run.tools.map(tool => `${tool.tool}${tool.ok ? '' : ' (falló)'}`).join(', ')}
        </span>
      )}
    </li>
  )
}

/** Turns handled by the Core, by route. With `route` the list is fixed to one of them (the Hermes module). */
export function AgentsModule({ activity, route }: { activity: readonly ActivityEvent[]; route?: string }) {
  const runs = useMemo(() => foldRuns(activity), [activity])
  const routes = useMemo(() => [...new Set(runs.map(run => run.route).filter(Boolean))].sort(), [runs])
  const [picked, setPicked] = useState('')
  const filter = route ?? picked
  const shown = filter ? runs.filter(run => run.route === filter) : runs
  const count = (status: Run['status']) => shown.filter(run => run.status === status).length
  const cost = shown.reduce((sum, run) => sum + (run.costUsd ?? 0), 0)
  return (
    <div className={styles.stack}>
      <Panel title={route === 'hermes' ? 'Ejecuciones de Hermes' : 'Ejecuciones de agentes'} action={<span className={styles.mono}>{count('running')} en curso · {count('done')} completadas · {count('failed')} fallidas{cost ? ` · $${cost.toFixed(4)}` : ''}</span>}>
        {!route && routes.length > 1 && (
          <div className={styles.row} role="group" aria-label="Ruta">
            {['', ...routes].map(option => <Button key={option} variant={picked === option ? 'primary' : 'default'} aria-pressed={picked === option} onClick={() => setPicked(option)}>{option || 'Todas las rutas'}</Button>)}
          </div>
        )}
        {shown.length
          ? <ul className={styles.list}>{shown.map(run => <RunRow key={run.traceId} run={run} />)}</ul>
          : <EmptyState title={route === 'hermes' ? 'Ninguna ejecución de Hermes en esta sesión' : 'Ningún turno en esta sesión'} description="Aquí aparece una ejecución cuando Jarvis Core enruta una petición. No se simula nada: sin el Core esta lista queda vacía." />}
      </Panel>
      <p className={styles.note}>
        {route === 'hermes'
          ? 'Hermes se ejecuta como proceso hijo de Jarvis Core. Esta vista lista los turnos que el Core le enrutó, su duración, las herramientas que ejecutó el Core y el coste comunicado. El Core aún no publica las sesiones, la memoria ni las habilidades de Hermes, así que no se muestran.'
          : 'Solo lectura. Los turnos empiezan por voz o desde el Core; este panel aún no puede iniciar, pausar ni cancelar ninguno. El historial cubre esta sesión de escritorio (los últimos 100 eventos).'}
      </p>
    </div>
  )
}

const VIA = { voice: 'de viva voz', window: 'desde el Centro de mando', timeout: 'sin respuesta a tiempo', cancelled: 'turno cancelado' } as const
type Approval = JarvisEventsState['approval']

/** The question the Core is waiting for. Answering sends only its one-use id: the Core refuses any other. */
function PendingApproval({ approval }: { approval: Approval }) {
  const { pending, last } = approval
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    if (!pending) return
    setNow(Date.now() / 1000)
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(timer)
  }, [pending])
  useEffect(() => setError(''), [pending])
  if (!pending) {
    return last ? <p className={styles.note}>Última confirmación: {last.approved ? 'aprobada' : 'no aprobada'}, {VIA[last.via] ?? last.via}.</p> : null
  }
  const left = Math.max(0, Math.round(pending.expires_at - now))
  const answer = (action: 'approve' | 'decline') => {
    setBusy(true)
    setError('')
    sendApproval(action, pending.approval_id).catch((reason: Error) => setError(reason.message)).finally(() => setBusy(false))
  }
  return (
    <Panel title="Jarvis espera confirmación" action={<span className={styles.mono}>{left} s</span>}>
      <section className={styles.stack} aria-label="Confirmación pendiente">
        <p style={{ margin: 0 }}><strong>Jarvis va a {pending.description}.</strong></p>
        <p className={styles.note}>
          Herramienta <span className={styles.mono}>{pending.tool}</span>. Responde aquí o de viva voz («confirmo» o «no»).
          {left ? ` Sin respuesta en ${left} s, no se hace.` : ' Ha caducado: no se hace.'}
        </p>
        <div className={styles.row}>
          <Button variant="primary" disabled={busy || !left} onClick={() => answer('approve')}>Confirmar</Button>
          <Button disabled={busy || !left} onClick={() => answer('decline')}>Rechazar</Button>
        </div>
        {error && <p className={styles.note} role="alert">No se pudo responder: {error}</p>}
      </section>
    </Panel>
  )
}

/** The tools the Core executed on this computer, as the Core reported them: name, result, duration. Never arguments. */
export function ControlModule({ activity, approval }: { activity: readonly ActivityEvent[]; approval: Approval }) {
  const calls = useMemo(() => foldRuns(activity).flatMap(run => run.tools.map(tool => ({ ...tool, route: run.route, traceId: run.traceId }))).sort((a, b) => b.at - a.at), [activity])
  return (
    <div className={styles.groups}>
      <PendingApproval approval={approval} />
      <Panel title="Herramientas ejecutadas" action={<span className={styles.mono}>{calls.length} en esta sesión</span>}>
        {calls.length
          ? <ul className={styles.list}>{calls.map(call => (
              <li key={`${call.traceId}${call.at}${call.tool}`}>
                <Badge tone={call.ok ? 'success' : 'danger'}>{call.ok ? 'OK' : 'Falló'}</Badge>
                <span className={styles.name}>{call.tool}</span>
                <span className={styles.grow} />
                <span className={styles.mono}>{clock(call.at)} · {call.elapsedMs.toFixed(0)} ms · {call.route || 'sin ruta'}</span>
              </li>
            ))}</ul>
          : <EmptyState title="Ninguna herramienta se ha ejecutado en esta sesión" description="Cada herramienta que Jarvis Core ejecuta en este equipo aparece aquí con su resultado." />}
      </Panel>
      <Panel title="Cómo se autoriza el control">
        <ul className={styles.list}>
          <li><Badge tone="success">Bajo</Badge><span className={styles.grow}>Las acciones de solo lectura o reversibles se ejecutan al momento: enfocar una ventana, abrir una aplicación, leer un archivo, tomar una medida.</span></li>
          <li><Badge tone="warning">Medio</Badge><span className={styles.grow}>Se ejecuta por sí solo únicamente dentro de las carpetas autorizadas; en cualquier otro sitio Jarvis pregunta antes.</span></li>
          <li><Badge tone="danger">Alto</Badge><span className={styles.grow}>Necesita confirmación, de viva voz o desde esta ventana, justo antes de cada ejecución. Nunca se recuerda.</span></li>
        </ul>
        <p className={styles.note}>
          Las decisiones las toma y las audita Jarvis Core (la pasarela de herramientas), no esta ventana. La interfaz no
          tiene ningún canal para ejecutar un comando, un script o una operación de archivos: muestra lo que el Core
          comunica y solo puede responder a la confirmación que el Core espera, con su identificador de un solo uso.
        </p>
      </Panel>
    </div>
  )
}

/** This computer, measured by the Core every two seconds. Without data the panels say so. */
export function SystemModule({ host }: { host: readonly HostSample[] }) {
  return (
    <div className={styles.groups}>
      <Panel title="Historial de carga"><LoadChart history={host} /></Panel>
      <div style={{ display: 'grid', minHeight: 660 }}><HostPanels history={host} /></div>
      <div className={styles.stack}>
        <ClockPanel sample={host.at(-1)} />
        <GraphicsPanel history={host} />
      </div>
    </div>
  )
}
