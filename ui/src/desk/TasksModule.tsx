/** The Core's task scheduler: what each agent can really do, and the tasks it holds, with the controls the agent supports. */
import { useState } from 'react'
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Button } from '../components/foundations/Button'
import { Panel } from '../components/layout/Panel'
import type { AgentCapability, TaskRecord, TaskState, TasksSnapshot } from '../protocol/events'
import { sendTaskControl } from '../services/command-client'
import type { TaskAction } from '../shell/jarvis-desktop'
import styles from './desk.module.css'

const STATE: Record<TaskState, [string, 'neutral' | 'success' | 'warning' | 'danger' | 'info']> = {
  waiting_approval: ['Espera aprobación', 'warning'], queued: ['En cola', 'neutral'], preparing: ['Preparando', 'info'],
  running: ['En curso', 'info'], paused: ['En pausa', 'neutral'], completed: ['Terminada', 'success'],
  failed: ['Fallida', 'danger'], cancelled: ['Cancelada', 'neutral'], recovering: ['Recuperando', 'warning'],
}
const BILLING: Record<AgentCapability['billing'], string> = {
  subscription_cli: 'CLI oficial, su suscripción', api: 'API, facturada por uso', local: 'Local, sin coste', unavailable: 'Sin acceso',
}
const LABEL: Record<TaskAction, string> = { approve: 'Aprobar', cancel: 'Cancelar', pause: 'Pausar', resume: 'Reanudar' }
const time = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }) : '--')

/** Only what the task's state and its agent allow; the Core checks again. */
function actionsFor(task: TaskRecord, agent: AgentCapability | undefined): TaskAction[] {
  const actions: TaskAction[] = []
  if (task.state === 'waiting_approval') actions.push('approve')
  if (task.state === 'running' && agent?.can_pause) actions.push('pause')
  if (task.state === 'paused') actions.push('resume')
  if (!['completed', 'failed', 'cancelled'].includes(task.state)) actions.push('cancel')
  return actions
}

function TaskRow({ task, agent }: { task: TaskRecord; agent: AgentCapability | undefined }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [label, tone] = STATE[task.state]
  const act = (action: TaskAction) => {
    setBusy(true)
    setError('')
    sendTaskControl(action, task.task_id).catch((reason: Error) => setError(reason.message)).finally(() => setBusy(false))
  }
  return (
    <li className={styles.run} data-status={task.state === 'failed' ? 'failed' : task.state === 'running' ? 'running' : 'done'}>
      <Badge tone={tone}>{label}</Badge>
      <span className={styles.name}>{agent?.label ?? task.agent}</span>
      <span className={styles.mono}>{task.scope === 'workspace_write' ? 'escribe en un worktree' : 'solo lectura'} · {time(task.created_at)}</span>
      <span className={styles.grow} />
      {actionsFor(task, agent).map(action => (
        <Button key={action} variant={action === 'approve' ? 'primary' : action === 'cancel' ? 'danger' : 'default'} disabled={busy}
          onClick={() => act(action)}>{LABEL[action]}</Button>
      ))}
      <span className={styles.note} style={{ flexBasis: '100%' }}>{task.request}</span>
      {task.project && <span className={styles.mono} style={{ flexBasis: '100%' }}>{task.location.startsWith('worktree:') ? task.location.slice(9) : task.project}</span>}
      {(task.result || task.error || task.progress) && (
        <span className={styles.note} style={{ flexBasis: '100%', whiteSpace: 'pre-wrap' }}>{task.error || task.result || task.progress}</span>
      )}
      {error && <span className={styles.note} role="alert" style={{ flexBasis: '100%' }}>{error}</span>}
    </li>
  )
}

/** With `agent`, the view is fixed to one agent (the OpenClaw module). */
export function TasksModule({ snapshot, agent }: { snapshot: TasksSnapshot | null; agent?: string }) {
  if (!snapshot) {
    return <Panel title="Tareas"><EmptyState title="Sin datos del Core" description="El planificador de tareas publica su estado cada pocos segundos cuando Jarvis Core está en marcha. No se muestra nada simulado." /></Panel>
  }
  const agents = agent ? snapshot.agents.filter(a => a.name === agent) : snapshot.agents
  const tasks = agent ? snapshot.tasks.filter(t => t.agent === agent) : snapshot.tasks
  return (
    <div className={styles.stack}>
      <Panel title="Agentes">
        <ul className={styles.list}>
          {agents.map(a => (
            <li key={a.name} className={styles.run} data-status={a.available ? 'done' : 'failed'}>
              <Badge tone={a.available ? 'success' : 'neutral'}>{a.available ? 'Disponible' : 'No disponible'}</Badge>
              <span className={styles.name}>{a.label}</span>
              <span className={styles.mono}>{BILLING[a.billing]}{a.cloud ? ' · nube' : ''}{a.can_pause ? ' · pausa y reanuda' : ''}</span>
              <span className={styles.note} style={{ flexBasis: '100%' }}>{a.reason}</span>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel title="Tareas" action={<span className={styles.mono}>{tasks.length} recientes</span>}>
        {tasks.length
          ? <ul className={styles.list}>{tasks.map(t => <TaskRow key={t.task_id} task={t} agent={snapshot.agents.find(a => a.name === t.agent)} />)}</ul>
          : <EmptyState title="Ninguna tarea" description="Diga, por ejemplo, «encarga a Codex que revise los tests en el proyecto jarvis». Las de agentes en la nube esperan su aprobación aquí." />}
      </Panel>
    </div>
  )
}
