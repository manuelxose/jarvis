import assert from 'node:assert/strict'
import test from 'node:test'
import { foldRuns, isActivity, mergeActivity, type ActivityEvent } from '../src/desk/activity.ts'

const env = (ts: number) => ({ v: 1 as const, ts, mono_ms: ts * 1000 })
const events: ActivityEvent[] = [
  { ...env(10), name: 'agent.started', trace_id: 'a', route: 'hermes' },
  { ...env(11), name: 'command.executed', trace_id: 'a', tool: 'open_app', ok: true, elapsed_ms: 40 },
  { ...env(12), name: 'turn.cost', trace_id: 'a', route: 'hermes', entries: [], total_usd: 0.002 },
  { ...env(13), name: 'agent.completed', trace_id: 'a', route: 'hermes', ok: false, elapsed_ms: 3000 },
  { ...env(20), name: 'agent.started', trace_id: 'b', route: 'fast_model' },
]

test('runs fold from Core events only: newest first, an unfinished turn stays running', () => {
  const [b, a] = foldRuns(events)
  assert.deepEqual({ id: b!.traceId, status: b!.status, elapsed: b!.elapsedMs }, { id: 'b', status: 'running', elapsed: null })
  assert.deepEqual(a, { traceId: 'a', route: 'hermes', status: 'failed', startedAt: 10, elapsedMs: 3000, detail: '', tools: [{ tool: 'open_app', ok: true, elapsedMs: 40, at: 11 }], costUsd: 0.002 })
})

test('history and live events merge without duplicates, oldest first', () => {
  const merged = mergeActivity(events.slice(0, 3), [...events.slice(2)].reverse())
  assert.deepEqual(merged, events)
})

test('only turn events count as activity', () => {
  assert.equal(isActivity(events[0]!), true)
  assert.equal(isActivity({ ...env(1), name: 'system.metrics', cpu_percent: 1, ram_percent: 1, gpu: null }), false)
})
