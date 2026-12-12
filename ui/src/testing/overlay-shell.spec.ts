import { expect, test } from '@playwright/test'
import type { DesktopMode } from '../shell/jarvis-desktop'

declare global {
  interface Window {
    overlayTest: { interactions: boolean[]; requests: DesktopMode[]; drags: string[]; notify(mode: DesktopMode): void; listeners(): number; releaseMode(): void }
  }
}

// Test-only bridge. This suite proves DOM/bridge contracts, NOT Windows input receipt or drag.
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    let mode: DesktopMode = 'OVERLAY_COMPACT'
    const listeners = new Set<(value: DesktopMode) => void>()
    const interactions: boolean[] = [], requests: DesktopMode[] = [], drags: string[] = []
    const notify = (value: DesktopMode) => { mode = value; listeners.forEach(fn => fn(value)) }
    let releaseMode = () => {}
    window.overlayTest = { interactions, requests, drags, notify, listeners: () => listeners.size, releaseMode: () => releaseMode() }
    window.jarvisDesktop = {
      getMode: () => {
        if (location.search.includes('reject-mode')) return Promise.reject(new Error('test bridge unavailable'))
        if (location.search.includes('late-mode')) return new Promise(resolve => { releaseMode = () => resolve('OVERLAY_COMPACT') })
        return Promise.resolve(mode)
      },
      requestMode(value) { requests.push(value); notify(value) },
      onModeChanged(fn) { listeners.add(fn); return () => { listeners.delete(fn) } },
      setOverlayInteractive(value) { interactions.push(value) }, moveOverlayTo() {}, dragOverlay(phase) { drags.push(phase) },
    }
  })
})

test('native bridge stub synchronizes content and controls, transparent canvas and drag policy', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.setViewportSize({ width: 420, height: 200 }) // the shell's compact window (desktop/src/main.js)
  await page.goto('/overlay.html')
  await expect(page.getByRole('button', { name: 'Expand', exact: true })).toBeVisible()
  await expect(page.getByRole('group', { name: 'Simulate overlay state' })).toBeHidden()
  expect(await page.evaluate(() => ['html', 'body', '#root', '[data-overlay-root]'].map(s => getComputedStyle(document.querySelector(s)!).backgroundColor))).toEqual(Array(4).fill('rgba(0, 0, 0, 0)'))
  // The shell moves the window from pointer events; a native drag region would swallow them.
  expect(await page.locator('[data-overlay-drag]').evaluate(el => getComputedStyle(el).getPropertyValue('-webkit-app-region'))).not.toBe('drag')
  await page.mouse.move(2, 2)
  expect(await page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(false)
  await page.locator('[data-overlay-drag]').hover()
  await expect.poll(() => page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(true)
  expect(await page.locator('[data-overlay-interactive]').evaluate(el => el.getBoundingClientRect().bottom <= innerHeight)).toBe(true)
  const interactive = page.locator('[data-overlay-interactive]')
  await expect(interactive.locator('[data-variant="compact-overlay"]')).toHaveCount(1)
  await expect(interactive.locator('[data-variant="compact-overlay"]').locator('button, a, input, [tabindex]')).toHaveCount(0)
  await page.getByRole('button', { name: 'Expand', exact: true }).click()
  await page.setViewportSize({ width: 420, height: 520 })
  await expect(page.getByRole('button', { name: 'Collapse' })).toBeVisible()
  await expect(interactive.locator('[data-variant="expanded-overlay"]')).toHaveCount(1)
  await expect(interactive.locator('[data-variant="compact-overlay"]')).toHaveCount(0)
  await expect(interactive.locator('[data-variant="expanded-overlay"]').locator('button, a, input, [tabindex]')).toHaveCount(0)
  expect(await page.locator('[data-overlay-interactive]').evaluate(el => el.getBoundingClientRect().bottom <= innerHeight)).toBe(true)
  await expect(page.getByText('Sin conversación en esta sesión todavía.')).toBeVisible()
  await page.getByRole('button', { name: 'Collapse' }).click()
  await expect(page.getByRole('button', { name: 'Expand', exact: true })).toBeVisible()
  // A main-process notification, not optimistic local state, drives the card.
  await page.evaluate(() => window.overlayTest.notify('OVERLAY_EXPANDED'))
  await expect(page.getByRole('button', { name: 'Collapse' })).toBeVisible()
  await page.getByRole('button', { name: 'Open center' }).click()
  expect(await page.evaluate(() => window.overlayTest.requests)).toEqual(['OVERLAY_EXPANDED', 'OVERLAY_COMPACT', 'COMMAND_CENTER_WINDOWED'])
  expect(await page.evaluate(() => window.overlayTest.listeners())).toBe(2)
  expect(errors).toEqual([])
})

test('late getMode response cannot overwrite a newer native notification', async ({ page }) => {
  await page.goto('/overlay.html?late-mode')
  await expect(page.getByRole('button', { name: 'Expand', exact: true })).toBeVisible()
  await page.evaluate(() => window.overlayTest.notify('OVERLAY_EXPANDED'))
  await expect(page.getByRole('button', { name: 'Collapse' })).toBeVisible()
  await page.evaluate(() => window.overlayTest.releaseMode())
  await expect(page.getByRole('button', { name: 'Collapse' })).toBeVisible()
})

test('rejected bridge read defaults to compact pass-through', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto('/overlay.html?reject-mode')
  await expect(page.getByRole('button', { name: 'Expand', exact: true })).toBeVisible()
  expect(await page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(false)
  expect(errors).toEqual([])
})

test('bridge stub leaves margin and lifecycle events pass-through without duplicate movement IPC', async ({ page }) => {
  await page.goto('/overlay.html')
  const card = page.locator('[data-overlay-interactive]')
  await card.hover()
  await expect.poll(() => page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(true)
  const count = await page.evaluate(() => window.overlayTest.interactions.length)
  await card.hover()
  expect(await page.evaluate(() => window.overlayTest.interactions.length)).toBe(count)
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  expect(await page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(false)
  await page.mouse.move(2, 2)
  await card.hover()
  await page.evaluate(() => document.dispatchEvent(new Event('mouseleave')))
  expect(await page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(false)
  await page.evaluate(() => window.dispatchEvent(new Event('pagehide')))
  expect(await page.evaluate(() => window.overlayTest.interactions.at(-1))).toBe(false)
})

test('drag, double-click and the radial menu are told apart', async ({ page }) => {
  await page.goto('/overlay.html')
  const handle = page.locator('[data-overlay-drag]')
  const box = (await handle.boundingBox())!
  const x = box.x + 40, y = box.y + 40
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + 2, y + 1)
  expect(await page.evaluate(() => window.overlayTest.drags)).toEqual([]) // a twitch is still a click
  await page.mouse.move(x + 30, y + 20)
  await page.mouse.up()
  expect(await page.evaluate(() => window.overlayTest.drags)).toEqual(['start', 'end'])
  await handle.dblclick({ position: { x: 40, y: 40 } })
  expect(await page.evaluate(() => window.overlayTest.requests.at(-1))).toBe('OVERLAY_EXPANDED')
  await page.evaluate(() => window.overlayTest.notify('OVERLAY_COMPACT')) // expanded, only the header strip drags
  await handle.click({ button: 'right', position: { x: 40, y: 40 } })
  await expect(page.getByRole('menu', { name: 'Acciones de Jarvis' }).getByRole('menuitem')).toHaveCount(4)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
  await handle.click({ button: 'right', position: { x: 40, y: 40 } })
  await page.getByRole('menuitem', { name: 'Hide' }).click()
  expect(await page.evaluate(() => window.overlayTest.requests.at(-1))).toBe('HIDDEN')
})