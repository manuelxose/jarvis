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
}

test('Memory, Usage, Audit and Processes show what the Core keeps', async ({ page }) => {
  await page.addInitScript(snapshot => {
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      requestMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      onModeChanged: () => () => {},
      core: {
        getState: () => Promise.resolve('connected'),
        getReplay: () => Promise.resolve([]),
        onState: () => () => {},
        onEvent: (cb: (event: unknown) => void) => { setTimeout(() => cb(snapshot), 50); return () => {} },
        control: () => Promise.resolve({ ok: true }),
      },
    } })
  }, SNAPSHOT)
  await page.goto('/')
  const nav = (name: string) => page.getByRole('button', { name, exact: true }).click()

  await nav('Memory')
  await expect(page.getByLabel('Registros por tipo')).toContainText('Turnos de conversación: 42')
  const facts = page.getByRole('list', { name: 'Lo que Jarvis recuerda' })
  await expect(facts.getByRole('listitem')).toHaveCount(2)
  await expect(facts).toContainText('el coche está en la plaza 14')

  await nav('Usage')
  await expect(page.getByLabel('Gasto de hoy')).toContainText('0,0123 $')
  await expect(page.getByRole('meter', { name: 'Límite diario usado' })).toHaveAttribute('aria-valuenow', '1')
  await expect(page.getByRole('list', { name: 'Gasto por proveedor' })).toContainText('1.32 / 3.96 $/M tokens')

  await nav('Audit')
  const audit = page.getByRole('list', { name: 'Decisiones de herramientas' })
  await expect(audit.getByRole('listitem').first()).toContainText('rechazado')
  await expect(audit.getByRole('listitem').first()).toContainText('{"command": "git push"}')

  await nav('Processes')
  await expect(page.getByRole('list', { name: 'Más CPU' })).toContainText('chrome.exe')
  await expect(page.getByRole('list', { name: 'Más memoria' })).toContainText('824 MB')
})
