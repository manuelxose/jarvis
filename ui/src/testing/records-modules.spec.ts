import { expect, test } from '@playwright/test'

// Test-only bridge: a stub Core publishes one records.snapshot, the shape the daemon sends every ~10 s.
const SNAPSHOT = {
  v: 1, name: 'records.snapshot', ts: 1765450000, mono_ms: 1,
  usage: {
    date: '2026-12-11', spent_usd: 0.0123, by_provider: { 'deepseek-flash': 0.0023, 'deepseek-pro': 0.01 }, max_daily_usd: 1,
    rates: { 'deepseek-flash': { input: 0.14, output: 0.28, character: 0 }, 'deepseek-pro': { input: 1.32, output: 3.96, character: 0 } },
  },
  audit: {
    total_bytes: 900,
    entries: [
      { ts: 1765449990, tool: 'run_command', risk: 'high', origin: 'voice', decision: 'declined', outcome: 'declined', ms: null, args: '{"command": "git push"}' },
      { ts: 1765449980, tool: 'set_volume', risk: 'low', origin: 'voice', decision: 'auto', outcome: 'ok', ms: 12, args: '{"level": 30}' },
    ],
  },
  memory: {
    available: true, counts: { conversation: 42, long_term: 1, preference: 1 },
    facts: [
      { id: 2, tier: 'preference', category: 'general', content: 'café sin azúcar', source: 'user', created_at: 1765449000, last_used: 1765449000 },
      { id: 1, tier: 'long_term', category: 'fact', content: 'el coche está en la plaza 14', source: 'user', created_at: 1765440000, last_used: 1765440000 },
    ],
  },
  processes: {
    warming: false, count: 331, cores: 16,
    by_cpu: [{ pid: 4242, name: 'chrome.exe', cpu_percent: 3.2, rss: 536870912 }],
    by_memory: [{ pid: 7, name: 'Memory Compression', cpu_percent: 0, rss: 864026624 }],
  },
  windows: {
    available: true, foreground: 'notas.txt - Bloc de notas', count: 3,
    apps: [{ process: 'notepad.exe', titles: ['notas.txt - Bloc de notas', 'b.txt - Bloc de notas'] }, { process: 'chrome.exe', titles: ['Correo'] }],
  },
  development: {
    root: 'C:\\work', vscode_folders: ['c:\\work'], status_at: 1765449000,
    agent_sessions: { days: 7, tools: {
      'Claude Code': { available: true, recent: 30, sessions: [{ project: 'jarvis', cwd: 'C:\\work\\jarvis', branch: 'main', version: '2.1.345', via: 'claude-desktop', started: '2026-12-11T11:48:14Z', last_activity: 1765449000, bytes: 5242880,
        active: true, usage: { input: 219206929, cached: 217087036, cache_write: 1000, output: 700458, replies: 915, model: 'claude-opus-5-5', context_percent: null } }] },
      Codex: { available: true, recent: 0, sessions: [] },
    } },
    terminals: {
      commands: [{ command: 'npm test', cwd: 'C:\\work\\web', exit_code: 1, at: 1765449990, output: 'FAIL src/a.test.ts\n[oculto: parece una credencial]' }],
      windows: [{ app: 'Windows Terminal', titles: ['C:\\work\\jarvis'] }],
    },
    tools: [{ name: 'VS Code', processes: 4 }, { name: 'Claude (app o Claude Code)', processes: 3 }, { name: 'Codex', processes: 0 }],
    repositories: [
      { name: 'jarvis', path: 'C:\\work\\jarvis', branch: 'main', detached: false, last_activity: 1765449000,
        status: { changed: 3, untracked: 1, conflicts: 0, ahead: 2, behind: 0, upstream: 'origin/main' } },
      { name: 'web', path: 'C:\\work\\web', branch: 'abc1234', detached: true, last_activity: 1765400000, status: null },
    ],
  },
}
const TASKS = { v: 1, name: 'tasks.snapshot', ts: 1765450000, mono_ms: 2, agents: [], tasks: [{ task_id: 'aaaaaaaaaaaa', request: 'actualiza las dependencias', agent: 'codex', provider: 'openai', project: 'jarvis', scope: 'workspace_write', state: 'waiting_approval', location: '', depends_on: [], created_at: 1765449900, started_at: null, finished_at: null, progress: '', cancel_requested: false, result: '', error: '' }] }

test('Memory, Usage, Audit, Processes, Development and Windows show what the Core keeps', async ({ page }) => {
  await page.addInitScript(([snapshot, tasks]) => {
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      requestMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      onModeChanged: () => () => {},
      core: {
        getState: () => Promise.resolve('connected'),
        getReplay: () => Promise.resolve([]),
        onState: () => () => {},
        onEvent: (cb: (event: unknown) => void) => {
          setTimeout(() => { cb(snapshot); cb(tasks) }, 50)
          const pending = { v: 1, name: 'approval.pending', ts: 1, mono_ms: 3, approval_id: '0123456789ab', tool: 'run_command', description: 'ejecutar «git push» en C:\\work\\jarvis', expires_at: Date.now() / 1000 + 600 }
          ;(window as unknown as { answers: unknown[] }).answers = []
          ;(window as unknown as { emitPending: () => void }).emitPending = () => cb(pending)
          const output = (lines: string[], done: boolean, exit_code: number | null) => ({ v: 1, name: 'command.output', ts: 1765449995, mono_ms: 5, run_id: 'aaaaaaaaaaaa', command: 'npm run build', cwd: 'C:\\work\\web', lines, done, exit_code })
          ;(window as unknown as { emitOutput: (step: number) => void }).emitOutput = step =>
            cb(step === 0 ? output([], false, null) : step === 1 ? output(['vite building…', '✓ 12 modules'], false, null) : output(['built in 1.2s'], true, 0))
          ;(window as unknown as { emitResolved: () => void }).emitResolved = () => cb({ v: 1, name: 'approval.resolved', ts: 2, mono_ms: 4, approval_id: '0123456789ab', approved: true, via: 'window' })
          return () => {}
        },
        approval: (action: string, id: string) => { (window as unknown as { answers: unknown[] }).answers.push([action, id]); return Promise.resolve({ ok: true }) },
        control: () => Promise.resolve({ ok: true }),
      },
    } })
  }, [SNAPSHOT, TASKS])
  await page.goto('/')
  const nav = (name: string) => page.getByRole('button', { name, exact: true }).click()

  await nav('Memoria')
  await expect(page.getByLabel('Registros por tipo')).toContainText('Turnos de conversación: 42')
  const facts = page.getByRole('list', { name: 'Lo que Jarvis recuerda' })
  await expect(facts.getByRole('listitem')).toHaveCount(2)
  await expect(facts).toContainText('el coche está en la plaza 14')

  await nav('Gasto')
  await expect(page.getByLabel('Gasto de hoy')).toContainText('0,0123 $')
  await expect(page.getByRole('meter', { name: 'Límite diario usado' })).toHaveAttribute('aria-valuenow', '1')
  await expect(page.getByRole('list', { name: 'Gasto por proveedor' })).toContainText('1.32 / 3.96 $/M tokens')

  await nav('Auditoría')
  const audit = page.getByRole('list', { name: 'Decisiones de herramientas' })
  await expect(audit.getByRole('listitem').first()).toContainText('rechazado')
  await expect(audit.getByRole('listitem').first()).toContainText('{"command": "git push"}')

  await nav('Procesos')
  await expect(page.getByRole('list', { name: 'Más CPU' })).toContainText('chrome.exe')
  await expect(page.getByRole('list', { name: 'Más memoria' })).toContainText('824 MB')

  await nav('Desarrollo')
  await expect(page.getByLabel('Herramientas en marcha')).toContainText('En marcha: VS Code, Claude (app o Claude Code) · Sin abrir: Codex')
  const repos = page.getByRole('list', { name: 'Repositorios' })
  await expect(repos.getByRole('listitem').first()).toContainText('3 cambiados · 1 sin seguimiento · 2 por subir')
  await expect(repos.getByRole('listitem').nth(1)).toContainText('sin rama (abc1234)')
  await expect(repos.getByRole('listitem').nth(1)).not.toContainText('cambiados')

  await nav('Ventanas')
  await expect(page.getByLabel('Ventana en primer plano')).toContainText('notas.txt - Bloc de notas')
  await expect(page.getByRole('list', { name: 'Aplicaciones abiertas' }).getByRole('listitem').first()).toContainText('2 ventanas')

  await nav('Agentes de código')
  await expect(page.getByRole('region', { name: 'Claude Code' })).toContainText('en marcha')
  await expect(page.getByRole('list', { name: 'Sesiones de Claude Code' })).toContainText('app de escritorio · v2.1.345 · 5 MB')
  await expect(page.getByRole('list', { name: 'Sesiones de Claude Code' })).toContainText('activa')
  await expect(page.getByLabel('Uso de jarvis')).toHaveText('claude-opus-5-5 · 915 respuestas · entrada 219,2 M (99 % en caché) · salida 700 k')
  await expect(page.getByRole('region', { name: 'Codex' })).toContainText('Ninguna sesión en los últimos 7 días')

  await nav('Terminales')
  const commands = page.getByRole('region', { name: 'Comandos de Jarvis' })
  await expect(commands).toContainText('npm test')
  await expect(commands).toContainText('código 1')
  await commands.getByText('npm test').click()
  await expect(commands).toContainText('FAIL src/a.test.ts')
  await expect(page.getByRole('region', { name: 'Terminales abiertas' })).toContainText('Windows Terminal')
  await expect(page.getByRole('region', { name: 'En directo' })).toHaveCount(0)
  const emit = (step: number) => page.evaluate(s => (window as unknown as { emitOutput: (step: number) => void }).emitOutput(s), step)
  await emit(0)
  await emit(1)
  const live = page.getByRole('region', { name: 'En directo' })
  await expect(live).toContainText('npm run build')
  await expect(live).toContainText('en curso')
  await expect(live).toContainText('✓ 12 modules')
  await emit(2)
  await expect(live).toContainText('correcto')
  await expect(live.locator('pre')).toHaveText('vite building…\n✓ 12 modules\nbuilt in 1.2s')

  await nav('Remoto')
  await expect(page.getByRole('region', { name: 'Remoto' })).toContainText('Previsto')
  await expect(page.getByRole('region', { name: 'Remoto' })).toContainText('nada abre una conexión con el VPS')

  await nav('Control')
  await expect(page.getByRole('region', { name: 'Confirmación pendiente' })).toHaveCount(0)
  await page.evaluate(() => (window as unknown as { emitPending: () => void }).emitPending())
  const question = page.getByRole('region', { name: 'Confirmación pendiente' })
  await expect(question).toContainText('Jarvis va a ejecutar «git push» en C:\\work\\jarvis.')
  await question.getByRole('button', { name: 'Confirmar' }).click()
  await expect.poll(() => page.evaluate(() => (window as unknown as { answers: unknown[] }).answers)).toEqual([['approve', '0123456789ab']])
  await page.evaluate(() => (window as unknown as { emitResolved: () => void }).emitResolved())
  await expect(question).toHaveCount(0)
  await expect(page.getByText('Última confirmación: aprobada, desde el Centro de mando.')).toBeVisible()

  await nav('Avisos')
  const notices = page.getByRole('list', { name: 'Avisos' })
  await expect(notices.getByRole('listitem')).toHaveCount(1)
  await expect(notices).toContainText('codex espera tu aprobación')
  await notices.getByRole('button', { name: 'Abrir' }).click()
  await expect(page.getByRole('button', { name: 'Tareas', exact: true })).toHaveAttribute('aria-current', 'page')
})
