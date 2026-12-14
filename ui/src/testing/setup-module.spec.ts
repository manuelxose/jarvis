import { expect, test } from '@playwright/test'

// Test-only bridge: a stub setup service with two stages that records every operation it is asked for.
declare global { interface Window { setupCalls: [string, Record<string, unknown>][] } }

test('the Setup module walks the guide through the service and never decides by itself', async ({ page }) => {
  await page.addInitScript(() => {
    window.setupCalls = []
    const stage = (id: string, extra: object) => ({ id, title: id === 'first' ? 'Primer contacto' : 'Final', panel: id, say: `Texto de ${id}.`, facts: {}, recommendation: '', widgets: [], optional: id === 'first', fields: [], ...extra })
    const first = (mode: string) => stage('first', { recommendation: 'Empiece en manual.', fields: [
      { id: 'mode', type: 'choice', label: '¿Cómo prefiere que le guíe?', value: mode, why: 'Aún no he comprobado su micrófono.', visible: true,
        options: [{ value: 'voice', label: 'Hablando' }, { value: 'manual', label: 'Con teclado y ratón' }] },
      { id: 'owner_name', type: 'text', label: '¿Cómo quiere que le llame?', value: 'señor', why: null, options: null, visible: true, max: 40 }] })
    const state = (current: object, finished = false) => ({ finished, mode: 'manual', recovered: '', current, progress: finished ? 1 : 0, runtime_installed: false,
      preferences: { text_only: true }, order: [{ id: 'first', title: 'Primer contacto', status: 'current' }, { id: 'last', title: 'Final', status: 'pending' }],
      panels: [{ id: 'repair', panel: 'Reparación', title: 'Final' }] })
    let mode = 'manual'
    const reply = (op: string, args: Record<string, unknown>): unknown => {
      if (op === 'state') return state(first(mode))
      if (op === 'ask') return { answer: 'Significa cómo hablamos.' }
      if (op === 'stage.answer') {
        const values = args.values as Record<string, string>
        if (values.owner_name === '') return null
        mode = values.mode ?? mode
        return state(args.advance ? stage('last', {}) : first(mode))
      }
      if (op === 'finish') return state(stage('repair', {}), true)
      if (op === 'stage.get') return stage(String(args.stage), {})
      return {}
    }
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      requestMode: () => {},
      onModeChanged: () => () => {},
      setup: {
        onEvent: () => () => {},
        call: (op: string, args: Record<string, unknown> = {}) => {
          window.setupCalls.push([op, args])
          const result = reply(op, args)
          return Promise.resolve(result === null ? { ok: false, error: 'Revise los campos.', errors: { owner_name: 'Escriba un nombre.' } } : { ok: true, result })
        },
      },
    } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Setup', exact: true }).click()
  const panel = page.getByRole('region', { name: 'Puesta en marcha de Jarvis' })
  await expect(panel.getByText('Texto de first.')).toBeVisible()
  await expect(panel.getByText('Empiece en manual.')).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Final', exact: true })).toBeDisabled()

  // A choice is stored at once, without advancing.
  await panel.getByRole('radio', { name: 'Hablando' }).check()
  await expect.poll(() => page.evaluate(() => window.setupCalls.at(-1))).toEqual(['stage.answer', { stage: 'first', values: { mode: 'voice', owner_name: 'señor' }, advance: false }])
  await expect(panel.getByRole('radio', { name: 'Hablando' })).toBeChecked()

  // A question is answered by the service, in text.
  await panel.getByRole('button', { name: '¿Qué significa esto?' }).click()
  await expect(panel.getByRole('status')).toHaveText('Significa cómo hablamos.')

  // The service's validation error is shown on its field and the guide stays put.
  const name = panel.getByLabel('¿Cómo quiere que le llame?')
  await name.fill('')
  await panel.getByRole('button', { name: 'Continuar' }).click()
  await expect(panel.getByRole('alert')).toHaveText('Escriba un nombre.')
  await expect(name).toHaveAttribute('aria-invalid', 'true')

  await name.fill('Ana')
  await panel.getByRole('button', { name: 'Continuar' }).click()
  await expect(panel.getByText('Texto de last.')).toBeVisible()
  await panel.getByRole('button', { name: 'Terminar' }).click()
  await expect(page.getByRole('region', { name: 'Centro de configuración' }).getByText('Texto de repair.')).toBeVisible()
  expect(await page.evaluate(() => window.setupCalls.map(call => call[0]))).toContain('finish')
})
