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
  await page.getByRole('button', { name: 'Configuración', exact: true }).click()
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

for (const cloned of [true, false]) test(`the guide speaks with ${cloned ? "Jarvis's cloned voice when the service has it" : 'the Windows voice when there is no cloned one'}`, async ({ page }) => {
  await page.addInitScript(hasClone => {
    const w = window as unknown as { spoken: string[]; played: number; setupCalls: [string, Record<string, unknown>][] }
    w.spoken = []; w.played = 0; w.setupCalls = []
    window.speechSynthesis.speak = utterance => { w.spoken.push(utterance.text) }
    const Real = window.AudioContext
    window.AudioContext = class extends Real { constructor() { super(); w.played++ } }
    const view = { id: 'first', title: 'Primer contacto', panel: 'first', say: 'Bienvenido.', facts: {}, recommendation: '', widgets: [], optional: false, fields: [] }
    let listener: (event: Record<string, unknown>) => void = () => {}
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'), requestMode: () => {}, onModeChanged: () => () => {},
      setup: {
        onEvent: (handler: typeof listener) => { listener = handler; return () => {} },
        call: (op: string, args: Record<string, unknown> = {}) => {
          w.setupCalls.push([op, args])
          if (op === 'voice.say') { if (hasClone) setTimeout(() => listener({ event: 'voice.say.done', ok: true, id: args.id, chunks: [] }), 0); return Promise.resolve({ ok: true, result: { started: hasClone } }) }
          return Promise.resolve({ ok: true, result: op === 'state' ? { finished: false, mode: 'manual', recovered: '', current: view, progress: 0, runtime_installed: true, preferences: {},
            order: [{ id: 'first', title: 'Primer contacto', status: 'current' }], panels: [] } : {} })
        },
      },
    } })
  }, cloned)
  await page.goto('/')
  await page.getByRole('button', { name: 'Configuración', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Puesta en marcha de Jarvis' }).getByText('Bienvenido.')).toBeVisible()
  const heard = () => page.evaluate(() => { const w = window as unknown as { spoken: string[]; played: number; setupCalls: [string, { text?: string }][] }; return { asked: w.setupCalls.filter(c => c[0] === 'voice.say').map(c => c[1].text), spoken: w.spoken, played: w.played } })
  await expect.poll(heard).toEqual(cloned ? { asked: ['Bienvenido.'], spoken: [], played: 1 } : { asked: ['Bienvenido.'], spoken: ['Bienvenido.'], played: 0 })
})
