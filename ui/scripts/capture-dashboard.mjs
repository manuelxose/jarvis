// Screenshots of the built Command Center fed by the test Core fixture: this computer's real metrics from the daemon's own
// sampler, and a speech WAV through the real playback loop (silent stand-in device).
// Usage: node scripts/capture-dashboard.mjs <speech.wav> <outDir>     (needs ui/dist: npm run build)
import { spawn } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { delimiter, join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { chromium } from '@playwright/test'

const [wav, out = 'dashboard-shots'] = process.argv.slice(2)
if (!wav) throw new Error('usage: node scripts/capture-dashboard.mjs <speech.wav> <outDir>')
mkdirSync(out, { recursive: true })
const root = resolve(import.meta.dirname, '..', '..')
const token = 'dashboard-capture'

const server = spawn('python', ['ui/src/testing/fixtures/speech_playback_server.py'], {
  cwd: root, env: { ...process.env, PYTHONPATH: [resolve(root, 'src'), process.env.PYTHONPATH].filter(Boolean).join(delimiter), CORE_TEST_TOKEN: token, SPEECH_WAV: resolve(wav) }, stdio: ['ignore', 'pipe', 'inherit'],
})
const [port, probePort] = await new Promise((ready, reject) => {
  const timer = setTimeout(() => reject(new Error('fixture did not start')), 15_000)
  createInterface({ input: server.stdout }).on('line', line => {
    const match = /^READY (\d+) (\d+)$/.exec(line)
    if (match) { clearTimeout(timer); ready([match[1], match[2]]) }
  })
})

const browser = await chromium.launch({ channel: 'msedge', args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist'] })
try {
  for (const [width, height] of [[1920, 1080], [1366, 768]]) {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 })
    await page.goto(`http://127.0.0.1:${port}/#token=${token}`)
    await page.locator('[data-reactor="gl"]').waitFor({ timeout: 15_000 })
    await page.waitForTimeout(width === 1920 ? 24_000 : 6000)   // a dozen metric samples, so the traces have a shape
    await page.screenshot({ path: join(out, `dashboard-${width}x${height}.png`) })
    if (width === 1920) {
      await fetch(`http://127.0.0.1:${probePort}/speak`, { method: 'POST' })
      await page.locator('[data-variant="command-center"][data-state="SPEAKING"]').waitFor({ timeout: 10_000 })
      await page.waitForTimeout(1800)
      await page.screenshot({ path: join(out, 'dashboard-1920x1080-speaking.png') })
    }
    await page.close()
  }
} finally {
  await browser.close()
  server.kill()
}
console.log(`dashboard shots -> ${out}`)
