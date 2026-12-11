import { expect, test, type Page } from '@playwright/test'

// Standby profile: decorative motion holds still while Jarvis rests and runs again when it listens. A stub bridge
// stands in for the Core; window.emit hands it events.
declare global { interface Window { emit: (event: unknown) => void } }

const voice = (state: string) => ({ v: 1, name: 'voice.state', ts: 1765450000, mono_ms: 1, state })
const reticle = (page: Page) => page.evaluate(() => {
  const animation = document.getAnimations().find(a => (a as CSSAnimation).animationName?.includes('aim'))
  return { standby: document.documentElement.hasAttribute('data-standby'), aim: animation?.playState ?? 'none' }
})

test.use({ reducedMotion: 'no-preference' })  // the suite default (reduce) has no decorative motion at all

test('decoration pauses on standby and moves again when Jarvis listens', async ({ page }) => {
  await page.addInitScript(() => {
    const listeners = new Set<(event: unknown) => void>()
    window.emit = event => listeners.forEach(cb => cb(event))
    Object.defineProperty(window, 'jarvisDesktop', { value: {
      getMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      requestMode: () => Promise.resolve('COMMAND_CENTER_WINDOWED'),
      onModeChanged: () => () => {},
      core: {
        getState: () => Promise.resolve('connected'),
        getReplay: () => Promise.resolve([]),
        onState: () => () => {},
        onEvent: (cb: (event: unknown) => void) => { listeners.add(cb); return () => listeners.delete(cb) },
        control: () => Promise.resolve({ ok: true }),
      },
    } })
  })
  await page.goto('/')
  await expect.poll(() => reticle(page)).toEqual({ standby: true, aim: 'paused' })
  await page.evaluate(event => window.emit(event), voice('listening'))
  await expect.poll(() => reticle(page)).toEqual({ standby: false, aim: 'running' })
  await page.evaluate(event => window.emit(event), voice('idle'))
  await expect.poll(() => reticle(page)).toEqual({ standby: true, aim: 'paused' })
})
