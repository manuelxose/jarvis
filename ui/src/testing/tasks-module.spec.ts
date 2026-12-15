import { expect, test } from '@playwright/test'

// Test-only bridge: the Command Center gets one tasks.snapshot from a stub Core and records task controls.
declare global { interface Window { taskCalls: [string, string][] } }

const SNAPSHOT = {
  v: 1, name: 'tasks.snapshot', ts: 1765450000, mono_ms: 1,
  agents: [
    { name: 'codex', label: 'Codex', available: true, reason: 'CLI oficial con la sesión de ChatGPT del operador', billing: 'subscription_cli', cloud: true, writes: true, can_pause: true, can_resume: true },
    { name: 'claude', label: 'Claude Code', available: false, reason: 'Claude Code sin sesión iniciada', billing: 'unavailable', cloud: true, writes: true, can_pause: true, can_resume: true },
  ],
  tasks: [
    { task_id: '0123456789ab', request: 'revisa los tests', agent: 'codex', provider: 'subscription_cli', project: 'C:/w/jarvis', scope: 'read_only', state: 'waiting_approval',
      location: 'local', depends_on: [], created_at: 1765450000, started_at: null, finished_at: null, progress: '', cancel_requested: false, result: '', error: '', usage: {} },
    { task_id: 'ba9876543210', request: 'resume el README', agent: 'codex', provider: 'subscription_cli', project: 'C:/w/jarvis', scope: 'read_only', state: 'completed',
      location: 'local', depends_on: [], created_at: 1765449000, started_at: 1765449001, finished_at: 1765449030, progress: 'Terminada.', cancel_requested: false, result: 'El README explica cómo lanzar Jarvis.', error: '', usage: {} },
  ],
}

test('the Tasks module shows real agent capability and approves a waiting task', async ({ page }) => {
  await page.addInitScript(snapshot => {
    window.taskCalls = []
    const listeners = new Set<(event: unknown) => void>()
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      requestMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      onModeChanged: () => () => {},
      core: {
        getState: () => Promise.resolve('connected'),
        getReplay: () => Promise.resolve([]),
        onState: () => () => {},
        onEvent: (cb: (event: unknown) => void) => { listeners.add(cb); setTimeout(() => cb(snapshot), 50); return () => listeners.delete(cb) },
        control: () => Promise.resolve({ ok: true }),
        task: (action: string, id: string) => { window.taskCalls.push([action, id]); return Promise.resolve({ ok: true }) },
      },
    } })
  }, SNAPSHOT)
  await page.goto('/')
  await page.getByRole('button', { name: 'Tareas', exact: true }).click()
  const agents = page.getByRole('region', { name: 'Agentes' })
  await expect(agents.getByText('Claude Code sin sesión iniciada')).toBeVisible()
  await expect(agents.getByText('No disponible')).toBeVisible()
  const tasks = page.getByRole('region', { name: 'Tareas' })
  await expect(tasks.getByText('Espera aprobación')).toBeVisible()
  await expect(tasks.getByText('El README explica cómo lanzar Jarvis.')).toBeVisible()
  await expect(tasks.getByRole('button', { name: 'Pausar' })).toHaveCount(0)  // nothing is running
  await expect(tasks.getByRole('button', { name: 'Cancelar' })).toHaveCount(1)  // the finished task has no controls
  await tasks.getByRole('button', { name: 'Aprobar' }).click()
  await expect.poll(() => page.evaluate(() => window.taskCalls)).toEqual([['approve', '0123456789ab']])
  await page.screenshot({ path: test.info().outputPath('tasks-module.png') })
})
