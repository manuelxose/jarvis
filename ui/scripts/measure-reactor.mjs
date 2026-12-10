// Measured frame cost of the reactor engine on this machine's GPU, read through the development-only VFX lab.
// Usage: node scripts/measure-reactor.mjs <devServerUrl> <outDir>
// Numbers are from headless Edge; the Electron shell paces frames with its own timers, so only GPU and JS time carry over, not the interval.
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from '@playwright/test'

const [base = 'http://localhost:5173', out = 'reactor-performance'] = process.argv.slice(2)
mkdirSync(out, { recursive: true })
const browser = await chromium.launch({ channel: 'msedge', args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist'] })
const median = values => values.toSorted((a, b) => a - b)[values.length >> 1]
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))

async function open(width, height, deviceScaleFactor) {
  const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor })
  await page.goto(`${base}/vfx-lab.html`)
  await page.locator('[data-reactor="gl"]').waitFor({ timeout: 15_000 })
  return page
}
const stats = page => page.evaluate(() => [...window.reactorEngines][0]?.stats() ?? null)
const pick = (page, label, value) => page.locator('label', { hasText: label }).locator('select').selectOption(value)

async function sample(page, settleMs = 1500, seconds = 4) {
  await sleep(settleMs)   // let the smoothed timers settle on the new setting
  const rows = []
  for (let i = 0; i < seconds * 4; i += 1) { await sleep(250); rows.push(await stats(page)) }
  const last = rows.at(-1)
  return {
    quality: last.quality, steps: last.steps, pixels: last.pixels,
    gpuMs: last.gpuMs === null ? null : +median(rows.map(r => r.gpuMs)).toFixed(2),
    gpuMsMax: last.gpuMs === null ? null : +Math.max(...rows.map(r => r.gpuMs)).toFixed(2),
    jsMs: +median(rows.map(r => r.cpuMs)).toFixed(2),
    intervalMs: +median(rows.map(r => r.intervalMs)).toFixed(1),
  }
}

const report = { measuredAt: new Date().toISOString(), browser: browser.version(), runs: [] }
for (const [width, height, dpr] of [[1280, 720, 1], [1920, 1080, 1], [1920, 1080, 2]]) {
  const page = await open(width, height, dpr)
  report.renderer ??= (await stats(page)).renderer
  for (const quality of ['LOW', 'MEDIUM', 'HIGH', 'ULTRA', 'auto']) {
    await pick(page, 'Volumetric quality', quality)
    report.runs.push({ viewport: `${width}x${height}@${dpr}`, state: 'SPEAKING (speech fixture)', setting: quality, ...await sample(page, quality === 'auto' ? 12_000 : 1500) })   // the governor needs 240 calm frames to step up
  }
  await page.close()
}

const page = await open(1920, 1080, 1)

// Reduced motion: one still frame, no loop, and the engine of the replaced reactor is gone.
await pick(page, 'Motion', 'reduced')
await page.locator('[data-reactor="gl"]').waitFor()
await sleep(1500)
const still = await stats(page)
await sleep(2000)
report.reducedMotion = {
  framesDrawnIn2s: (await stats(page)).frames - still.frames,
  enginesAlive: await page.evaluate(() => window.reactorEngines.size),
}
await page.locator('[data-reactor]').screenshot({ path: join(out, 'reduced-motion.png') })

// Context loss: the browser takes the GPU away, then gives it back.
await pick(page, 'Motion', 'full')
await page.locator('[data-reactor="gl"]').waitFor()
await sleep(1500)
await page.locator('[data-reactor]').screenshot({ path: join(out, 'context-before.png') })
await page.evaluate(() => { window.loseExt = document.querySelector('[data-reactor] canvas').getContext('webgl2').getExtension('WEBGL_lose_context'); window.loseExt.loseContext() })
await sleep(1000)
const lost = await stats(page)
await page.locator('[data-reactor]').screenshot({ path: join(out, 'context-lost.png') })
await page.evaluate(() => window.loseExt.restoreContext())
await sleep(2500)
const back = await stats(page)
await sleep(1000)
report.contextLoss = { reportedLost: lost.contextLost, reportedRestored: !back.contextLost, framesDrawnAfterRestore: (await stats(page)).frames - back.frames }
await page.locator('[data-reactor]').screenshot({ path: join(out, 'context-restored.png') })

// The real dashboard at 1920x1080 beside the lab panel (no Core running, so it is offline).
const panel = await page.locator('aside').evaluate(el => el.getBoundingClientRect().width)
await page.setViewportSize({ width: 1920 + Math.ceil(panel), height: 1080 })
await pick(page, 'View', 'dashboard')
await page.locator('[data-reactor="gl"]').waitFor({ timeout: 15_000 })
report.runs.push({ viewport: 'dashboard 1920x1080@1', state: 'DISCONNECTED (no Core)', setting: 'auto', ...await sample(page, 12_000) })

await browser.close()
writeFileSync(join(out, 'performance.json'), JSON.stringify(report, null, 2))
console.log(JSON.stringify(report, null, 1))
