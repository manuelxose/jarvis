// Screenshots of the reactor on a real GPU (the shader refuses software rendering, so the default headless shell shows the SVG fallback).
// Usage: node scripts/capture-reactor.mjs <baseUrl> <outDir> [baseline]
// "baseline" shoots the plain state fixtures only; without it the frozen-clock frames of the engine are shot too.
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from '@playwright/test'

const [base = 'http://localhost:5173', out = 'reactor-shots', mode = ''] = process.argv.slice(2)
mkdirSync(out, { recursive: true })

const STATES = ['disconnected', 'starting', 'idle', 'listening', 'thinking', 'speaking', 'error']
// name -> query of the fixtures page. `at` freezes the engine clock; `audio` is a labelled synthetic level fixture.
const FROZEN = {
  offline: 'state=disconnected&at=6',
  booting: 'state=starting&at=1.2',
  idle: 'state=idle&at=6',
  listening: 'state=listening&at=6&audio=mic',
  thinking: 'state=thinking&at=6',
  'speaking-low': 'state=speaking&at=6&audio=speech&amp=0.15',
  'speaking-medium': 'state=speaking&at=6&audio=speech&amp=0.5',
  'speaking-high': 'state=speaking&at=6&audio=speech&amp=1',
  'post-speech-silence': 'state=idle&at=9&audio=silence',
  error: 'state=error&at=6',
}

const browser = await chromium.launch({ channel: 'msedge', args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist'] })
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 })
const problems = []
page.on('pageerror', e => problems.push(e.message))
page.on('console', m => { if (m.type() === 'error') problems.push(m.text()) })

const gpu = await page.evaluate(() => {
  const gl = document.createElement('canvas').getContext('webgl2')
  const info = gl?.getExtension('WEBGL_debug_renderer_info')
  return info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : 'no webgl2'
})

const shot = async (name, query, settleMs) => {
  await page.goto(`${base}/visual-core-fixtures.html?variant=command-center&${query}`)
  const core = page.locator('[data-variant="command-center"]')
  await core.waitFor()
  await page.locator('[data-reactor="gl"]').waitFor({ timeout: 15_000 }).catch(() => {})   // the engine loads on demand; without a GPU the SVG stays
  await page.waitForTimeout(settleMs)
  const renderer = await page.locator('[data-reactor]').getAttribute('data-reactor')
  await core.screenshot({ path: join(out, `${name}.png`) })
  return renderer
}

const renderers = {}
if (mode === 'baseline') {
  for (const state of STATES) renderers[state] = await shot(state, `state=${state}`, 3500)
} else {
  for (const [name, query] of Object.entries(FROZEN)) renderers[name] = await shot(name, query, 1200)
}

await page.goto(base)
await page.waitForTimeout(3500)
await page.screenshot({ path: join(out, 'dashboard-1920x1080.png') })
await page.setViewportSize({ width: 900, height: 922 })
await page.waitForTimeout(1200)
await page.screenshot({ path: join(out, 'dashboard-900x922.png') })

writeFileSync(join(out, 'capture.json'), JSON.stringify({ base, gpu, renderers, problems }, null, 2))
console.log(JSON.stringify({ gpu, renderers, problems }, null, 2))
await browser.close()
