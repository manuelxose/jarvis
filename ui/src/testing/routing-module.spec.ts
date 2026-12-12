import { expect, test } from '@playwright/test'

// Test-only bridge: a stub Core publishes routing.state then one model.route, and records mode changes.
declare global { interface Window { modeCalls: string[] } }

const MODES = [['automatic', 'automático'], ['offline', 'sin conexión'], ['max_intelligence', 'máxima inteligencia']]
const STATE = {
  v: 1, name: 'routing.state', ts: 1765450000, mono_ms: 1, mode: 'automatic', last: null,
  modes: MODES.map(([id, label]) => ({ id, label })),
  roles: { conversation: ['deepseek-flash'], reasoning: ['deepseek-pro'], local: ['ollama'] },
}
const ROUTE = {
  v: 1, name: 'model.route', ts: 1765450001, mono_ms: 2, trace_id: 't1', mode: 'automatic', tier: 'reasoning',
  order: ['deepseek-pro', 'deepseek-flash', 'ollama'], reason: 'cálculo con datos de la conversación',
}

test('the Intelligence module shows the tiers and the last decision, and switches the mode', async ({ page }) => {
  await page.addInitScript(([state, route]) => {
    window.modeCalls = []
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      requestMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      onModeChanged: () => () => {},
      core: {
        getState: () => Promise.resolve('connected'),
        getReplay: () => Promise.resolve([]),
        onState: () => () => {},
        onEvent: (cb: (event: unknown) => void) => { setTimeout(() => { cb(state); cb(route) }, 50); return () => {} },
        control: () => Promise.resolve({ ok: true }),
        routingMode: (mode: string) => { window.modeCalls.push(mode); return Promise.resolve({ ok: true }) },
      },
    } })
  }, [STATE, ROUTE])
  await page.goto('/')
  await page.getByRole('button', { name: 'Intelligence', exact: true }).click()
  const modes = page.getByRole('radiogroup', { name: 'Modo de enrutado' })
  await expect(modes.getByRole('radio', { name: 'automático' })).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByText('deepseek-pro', { exact: true })).toBeVisible()
  await expect(page.getByLabel('Última decisión')).toContainText('cálculo con datos de la conversación · deepseek-pro → deepseek-flash → ollama')
  await modes.getByRole('radio', { name: 'sin conexión' }).click()
  await expect.poll(() => page.evaluate(() => window.modeCalls)).toEqual(['offline'])
  await page.screenshot({ path: test.info().outputPath('routing-module.png') })
})
