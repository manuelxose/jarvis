/** What needs the user's attention, derived from what the Core already sends: nothing here is stored or invented. */
import type { ApprovalPending, RecordsSnapshot, TasksSnapshot } from '../protocol/events'

export type NoticeLevel = 'action' | 'problem' | 'info'

export interface Notice {
  readonly id: string
  readonly level: NoticeLevel
  readonly title: string
  readonly detail: string
  /** Seconds since the epoch; null for a standing condition. */
  readonly at: number | null
  /** Module that resolves it. */
  readonly module: string
}

const DAY = 86400
const ORDER: Record<NoticeLevel, number> = { action: 0, problem: 1, info: 2 }

export function notices(connected: boolean, tasks: TasksSnapshot | null, records: RecordsSnapshot | null, now = Date.now() / 1000,
  pending: ApprovalPending | null = null, halted = false): Notice[] {
  const found: Notice[] = []
  if (halted) found.push({ id: 'halt', level: 'action', title: 'Parada de emergencia activa', detail: 'Jarvis no ejecutará nada hasta que reanude el control.', at: null, module: 'computer' })
  if (!connected) found.push({ id: 'core', level: 'problem', title: 'Jarvis Core desconectado', detail: 'Lo que se ve aquí puede estar desfasado.', at: null, module: 'overview' })
  if (pending && pending.expires_at > now) {
    found.push({ id: `approval-${pending.approval_id}`, level: 'action', title: 'Jarvis espera tu confirmación', detail: `Va a ${pending.description}.`, at: null, module: 'control' })
  }
  for (const task of tasks?.tasks ?? []) {
    const short = task.request.length > 90 ? `${task.request.slice(0, 89)}…` : task.request
    if (task.state === 'waiting_approval') {
      found.push({ id: `task-${task.task_id}`, level: 'action', title: `${task.agent} espera tu aprobación`, detail: short, at: task.created_at, module: 'automation' })
    } else if (task.state === 'failed' && task.finished_at && now - task.finished_at < DAY) {
      found.push({ id: `task-${task.task_id}`, level: 'problem', title: `Falló una tarea de ${task.agent}`, detail: task.error || short, at: task.finished_at, module: 'automation' })
    } else if (task.state === 'completed' && task.finished_at && now - task.finished_at < DAY) {
      found.push({ id: `task-${task.task_id}`, level: 'info', title: `${task.agent} terminó una tarea`, detail: short, at: task.finished_at, module: 'automation' })
    }
  }
  if (records) {
    const { usage, development, memory, windows } = records
    if (usage.max_daily_usd > 0 && usage.spent_usd >= usage.max_daily_usd) {
      found.push({ id: 'spend', level: 'problem', title: 'Límite diario de gasto alcanzado', detail: 'Jarvis responde solo con modelos locales hasta mañana.', at: null, module: 'usage' })
    } else if (usage.max_daily_usd > 0 && usage.spent_usd >= 0.8 * usage.max_daily_usd) {
      found.push({ id: 'spend', level: 'info', title: 'Gasto cerca del límite diario', detail: `${Math.round(100 * usage.spent_usd / usage.max_daily_usd)} % del límite usado hoy.`, at: null, module: 'usage' })
    }
    for (const repo of development.repositories) {
      if (repo.status && !('error' in repo.status) && repo.status.conflicts) {
        found.push({ id: `git-${repo.path}`, level: 'action', title: `${repo.name}: conflictos sin resolver`, detail: `${repo.status.conflicts} archivos en conflicto.`, at: null, module: 'development' })
      }
    }
    if (!memory.available) found.push({ id: 'memory', level: 'problem', title: 'Memoria no disponible', detail: 'El Core no pudo leer su base de datos de memoria.', at: null, module: 'memory' })
    if (!windows.available) found.push({ id: 'windows', level: 'info', title: 'Ventanas no disponibles', detail: 'El Core no puede leer las ventanas en este sistema.', at: null, module: 'windows' })
  }
  return found.sort((a, b) => ORDER[a.level] - ORDER[b.level] || (b.at ?? Infinity) - (a.at ?? Infinity))
}
