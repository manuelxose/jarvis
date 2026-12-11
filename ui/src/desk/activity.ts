/** Turns the Core's turn events into runs. Only what the Core published: no run is invented, none is kept "running" by a timer. */
import type { JarvisEvent } from '../protocol/events'

const NAMES = ['agent.started', 'agent.progress', 'agent.completed', 'command.executed', 'turn.cost'] as const
export type ActivityEvent = Extract<JarvisEvent, { name: (typeof NAMES)[number] }>
export const isActivity = (event: JarvisEvent): event is ActivityEvent => (NAMES as readonly string[]).includes(event.name)

export interface ToolCall { tool: string; ok: boolean; elapsedMs: number; at: number }
export interface Run {
  traceId: string
  route: string
  status: 'running' | 'done' | 'failed'
  /** Epoch seconds of the first event seen for this turn. */
  startedAt: number
  elapsedMs: number | null
  detail: string
  tools: ToolCall[]
  costUsd: number | null
}

/** What the shell kept before this window opened plus what the window heard itself: oldest first, each event once. */
export function mergeActivity(...lists: readonly (readonly ActivityEvent[])[]): ActivityEvent[] {
  const seen = new Map<string, ActivityEvent>()
  for (const event of lists.flat()) seen.set(`${event.name}|${event.trace_id}|${event.ts}`, event)
  return [...seen.values()].sort((a, b) => a.ts - b.ts).slice(-200)
}

/** One run per trace id, newest first. */
export function foldRuns(events: readonly ActivityEvent[]): Run[] {
  const runs = new Map<string, Run>()
  for (const event of events) {
    let run = runs.get(event.trace_id)
    if (!run) runs.set(event.trace_id, run = { traceId: event.trace_id, route: '', status: 'running', startedAt: event.ts, elapsedMs: null, detail: '', tools: [], costUsd: null })
    if (event.name === 'agent.started') run.route = event.route
    else if (event.name === 'agent.progress') run.detail = event.detail
    else if (event.name === 'command.executed') run.tools.push({ tool: event.tool, ok: event.ok, elapsedMs: event.elapsed_ms, at: event.ts })
    else if (event.name === 'turn.cost') { run.route ||= event.route; run.costUsd = event.total_usd }
    else { run.route ||= event.route; run.status = event.ok ? 'done' : 'failed'; run.elapsedMs = event.elapsed_ms }
  }
  return [...runs.values()].sort((a, b) => b.startedAt - a.startedAt)
}
