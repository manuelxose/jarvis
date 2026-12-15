import type { ControlAction } from '../protocol/commands.ts'
import type { PlaneAction, TaskAction } from '../shell/jarvis-desktop'
import { getLaunchEndpoint, type EventEndpoint } from './endpoint.ts'
import { sendDesktopControl } from './desktop-transport.ts'

/** A 202 means the daemon accepted dispatch, not that a voice turn finished. */
export async function sendControl(
  action: ControlAction,
  options: ControlOptions = {},
): Promise<void> {
  const core = typeof window === 'undefined' ? undefined : window.jarvisDesktop?.core
  if (core && options.endpoint === undefined) return sendDesktopControl(core, action)
  if (!['activate', 'sleep'].includes(action)) throw new Error('El control no está disponible.')
  return post({ action }, options)
}

const TASK_ID = /^[0-9a-f]{12}$/

/** Approve, cancel, pause or resume one Core task. The Core still refuses what the task's agent cannot do. */
export async function sendTaskControl(action: TaskAction, taskId: string, options: ControlOptions = {}): Promise<void> {
  if (!['approve', 'cancel', 'pause', 'resume'].includes(action) || !TASK_ID.test(taskId)) throw new Error('El control no está disponible.')
  const core = typeof window === 'undefined' ? undefined : window.jarvisDesktop?.core
  if (core?.task && options.endpoint === undefined) {
    const result = await core.task(action, taskId).catch(() => null)
    if (!result || result.ok !== true) throw new Error(`Orden rechazada (${result && result.ok === false ? result.error : 'fallo'}).`)
    return
  }
  return post({ action: `task.${action}`, task_id: taskId }, options)
}

/** Answer the confirmation the Core is waiting for; the Core refuses an id that is no longer pending. */
export async function sendApproval(action: 'approve' | 'decline', approvalId: string, options: ControlOptions = {}): Promise<void> {
  if (!['approve', 'decline'].includes(action) || !TASK_ID.test(approvalId)) throw new Error('El control no está disponible.')
  const core = typeof window === 'undefined' ? undefined : window.jarvisDesktop?.core
  if (core?.approval && options.endpoint === undefined) {
    const result = await core.approval(action, approvalId).catch(() => null)
    if (!result || result.ok !== true) throw new Error(`Orden rechazada (${result && result.ok === false ? result.error : 'fallo'}).`)
    return
  }
  return post({ action: `approval.${action}`, approval_id: approvalId }, options)
}

/** The control plane: the emergency stop and its release, and pausing, resuming, running or deleting automations. */
export async function sendPlane(action: PlaneAction, automationId?: string, options: ControlOptions = {}): Promise<void> {
  const single = ['emergency.stop', 'emergency.resume', 'automations.pause', 'automations.resume'].includes(action)
  const targeted = ['automation.pause', 'automation.resume', 'automation.run', 'automation.delete'].includes(action)
  if (!(single && automationId === undefined) && !(targeted && automationId !== undefined && TASK_ID.test(automationId))) throw new Error('El control no está disponible.')
  const core = typeof window === 'undefined' ? undefined : window.jarvisDesktop?.core
  if (core?.plane && options.endpoint === undefined) {
    const result = await core.plane(action, automationId).catch(() => null)
    if (!result || result.ok !== true) throw new Error(`Orden rechazada (${result && result.ok === false ? result.error : 'fallo'}).`)
    return
  }
  return post(automationId === undefined ? { action } : { action, automation_id: automationId }, options)
}

/** Switch the Core's model routing mode; it applies from the next turn and the Core checks the mode again. */
export async function sendRoutingMode(mode: string, options: ControlOptions = {}): Promise<void> {
  if (!/^[a-z_]{1,24}$/.test(mode)) throw new Error('El control no está disponible.')
  const core = typeof window === 'undefined' ? undefined : window.jarvisDesktop?.core
  if (core?.routingMode && options.endpoint === undefined) {
    const result = await core.routingMode(mode).catch(() => null)
    if (!result || result.ok !== true) throw new Error(`Orden rechazada (${result && result.ok === false ? result.error : 'fallo'}).`)
    return
  }
  return post({ action: 'routing.mode', mode }, options)
}

type ControlOptions = { endpoint?: EventEndpoint | null; signal?: AbortSignal; fetchImpl?: typeof fetch; timeoutMs?: number }

async function post(payload: Record<string, string>, options: ControlOptions): Promise<void> {
  const endpoint = options.endpoint === undefined ? getLaunchEndpoint() : options.endpoint
  if (!endpoint) throw new Error('El control no está disponible.')
  const events = new URL(endpoint.url)
  if (events.origin !== window.location.origin || events.pathname !== '/events' || events.search || events.hash) {
    throw new Error('El punto de control no pertenece a esta página.')
  }
  const controller = new AbortController()
  const abort = () => controller.abort()
  options.signal?.addEventListener('abort', abort, { once: true })
  if (options.signal?.aborted) abort()
  const timeout = setTimeout(abort, options.timeoutMs ?? 7000)
  try {
    const response = await (options.fetchImpl ?? fetch)(new URL('/control', events).href, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jarvis-Token': endpoint.token },
      body: JSON.stringify(payload),
      signal: controller.signal,
      credentials: 'same-origin',
    })
    if (!response.ok) throw new Error(`Orden rechazada (${response.status}).`)
    if (response.status !== 202 || (await response.json() as { status?: unknown }).status !== 'accepted') {
      throw new Error('Respuesta de control inesperada.')
    }
  } catch (error) {
    if (controller.signal.aborted) throw new Error(options.signal?.aborted ? 'Orden cancelada.' : 'La orden agotó el tiempo de espera.')
    if (error instanceof TypeError) throw new Error('Falló la conexión de control.')
    if (error instanceof SyntaxError) throw new Error('Respuesta de control inesperada.')
    throw error
  } finally {
    clearTimeout(timeout)
    options.signal?.removeEventListener('abort', abort)
  }
}
