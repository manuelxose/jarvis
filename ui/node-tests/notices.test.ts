import { test } from 'node:test'
import assert from 'node:assert/strict'
import { notices } from '../src/desk/notices.ts'
import type { RecordsSnapshot, TasksSnapshot } from '../src/protocol/events.ts'

const NOW = 1765450000
const task = (state: string, finished: number | null, extra = {}) => ({
  task_id: `${state}0000000`.slice(0, 12), request: 'revisa el repo', agent: 'codex', provider: 'openai', project: 'jarvis',
  scope: 'read_only', state, location: '', depends_on: [], created_at: NOW - 100, started_at: null, finished_at: finished,
  progress: '', cancel_requested: false, result: '', error: '', ...extra,
})
const tasks = (list: object[]) => ({ v: 1, name: 'tasks.snapshot', ts: NOW, mono_ms: 1, agents: [], tasks: list }) as unknown as TasksSnapshot
const records = (spent: number, conflicts = 0) => ({
  usage: { date: '', spent_usd: spent, by_provider: {}, max_daily_usd: 1, rates: {} },
  memory: { available: true, counts: {}, facts: [] },
  windows: { available: true, foreground: '', count: 0, apps: [] },
  development: { repositories: [{ name: 'web', path: 'C:\\web', branch: 'main', detached: false, last_activity: NOW,
    status: { changed: 0, untracked: 0, conflicts, ahead: 0, behind: 0, upstream: 'origin/main' } }] },
}) as unknown as RecordsSnapshot

test('actions come first, then problems, then news, standing conditions ahead of dated ones; old tasks drop out', () => {
  const list = notices(true, tasks([
    task('completed', NOW - 60), task('waiting_approval', null), task('failed', NOW - 30, { error: 'timeout' }),
    task('completed', NOW - 2 * 86400), task('running', null),
  ]), records(0.85, 2), NOW)
  assert.deepEqual(list.map(n => n.title), [
    'web: conflictos sin resolver', 'codex espera tu aprobación', 'Falló una tarea de codex',
    'Gasto cerca del límite diario', 'codex terminó una tarea',
  ])
  assert.equal(list.find(n => n.level === 'problem')?.detail, 'timeout')
})

test('a reached cap and a lost Core are problems; nothing at all is an empty list', () => {
  assert.deepEqual(notices(false, null, records(1), NOW).map(n => n.id), ['core', 'spend'])
  assert.equal(notices(false, null, records(1), NOW)[1]!.title, 'Límite diario de gasto alcanzado')
  assert.deepEqual(notices(true, null, null, NOW), [])
  assert.deepEqual(notices(true, tasks([]), records(0.1), NOW), [])
})

test('a pending confirmation is an action until it expires', () => {
  const pending = { v: 1, name: 'approval.pending', ts: NOW, mono_ms: 1, approval_id: '0123456789ab', tool: 'run_command', description: 'ejecutar «git push»', expires_at: NOW + 20 } as const
  const [first] = notices(true, null, null, NOW, pending)
  assert.deepEqual([first!.level, first!.module, first!.detail], ['action', 'control', 'Va a ejecutar «git push».'])
  assert.deepEqual(notices(true, null, null, NOW + 21, pending), [])
})
