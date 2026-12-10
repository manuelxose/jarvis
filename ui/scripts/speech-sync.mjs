// Speech synchronisation evidence: a speech WAV goes through the real playback loop (silent stand-in device), its measured
// levels reach the built UI over the real event stream, and the reactor is photographed while it plays.
// Usage: node scripts/speech-sync.mjs <speech.wav> <outDir>     (needs ui/dist: npm run build)
// Then: python scripts/speech_sync_report.py <outDir>
import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { delimiter, join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { chromium } from '@playwright/test'

const [wav, out = 'speech-sync'] = process.argv.slice(2)
if (!wav) throw new Error('usage: node scripts/speech-sync.mjs <speech.wav> <outDir>')
mkdirSync(out, { recursive: true })
const root = resolve(import.meta.dirname, '..', '..')
const token = 'speech-sync-evidence'

const server = spawn('python', ['ui/src/testing/fixtures/speech_playback_server.py'], {
  cwd: root, env: { ...process.env, PYTHONPATH: [resolve(root, 'src'), process.env.PYTHONPATH].filter(Boolean).join(delimiter), CORE_TEST_TOKEN: token, SPEECH_WAV: resolve(wav) }, stdio: ['ignore', 'pipe', 'inherit'],
})
const [port, probePort] = await new Promise((ready, reject) => {
  const timer = setTimeout(() => reject(new Error('speech fixture did not start')), 15_000)
  createInterface({ input: server.stdout }).on('line', line => {
    const match = /^READY (\d+) (\d+)$/.exec(line)
    if (match) { clearTimeout(timer); ready([match[1], match[2]]) }
  })
})
const probe = `http://127.0.0.1:${probePort}`

const browser = await chromium.launch({ channel: 'msedge', args: ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist'] })
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 })
  await page.goto(`http://127.0.0.1:${port}/#token=${token}`)
  const core = page.locator('[data-variant="command-center"]')
  await core.locator('[data-reactor="gl"]').waitFor({ timeout: 15_000 })
  await page.locator('[data-variant="command-center"]:not([data-state="DISCONNECTED"])').waitFor({ timeout: 15_000 })
  await page.waitForTimeout(4000)   // assembly and idle before the voice
  const clip = await core.locator('[data-reactor]').boundingBox()

  // The browser's own screencast: every frame carries the wall-clock time it was presented at.
  const frames = []
  const cdp = await page.context().newCDPSession(page)
  cdp.on('Page.screencastFrame', event => {
    const name = `frame-${String(frames.length).padStart(3, '0')}.jpg`
    writeFileSync(join(out, name), Buffer.from(event.data, 'base64'))
    frames.push({ name, t: event.metadata.timestamp })
    void cdp.send('Page.screencastFrameAck', { sessionId: event.sessionId }).catch(() => {})
  })
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 85, everyNthFrame: 3 })
  const states = []
  const watch = async ms => {
    for (const until = Date.now() + ms; Date.now() < until;) {
      states.push({ t: Date.now() / 1000, state: await core.getAttribute('data-state') })
      await page.waitForTimeout(40)
    }
  }
  await watch(700)   // silence before
  await fetch(`${probe}/speak`, { method: 'POST' })
  let log
  const deadline = Date.now() + 60_000   // a device that never plays must not record frames for ever
  do {
    if (Date.now() > deadline) throw new Error('no playback within 60 s: did the audio device fail? See the fixture output above.')
    await watch(200)
    log = await (await fetch(`${probe}/log`)).json()
  } while (log.playing || !log.samples.length)
  await watch(2500)   // silence after
  await cdp.send('Page.stopScreencast')
  writeFileSync(join(out, 'states.json'), JSON.stringify({ clip, viewport: page.viewportSize(), states }))
  writeFileSync(join(out, 'playback-log.json'), JSON.stringify((await (await fetch(`${probe}/log`)).json()).samples))
  writeFileSync(join(out, 'frames.json'), JSON.stringify(frames))
  console.log(`${frames.length} frames, ${log.samples.length} samples -> ${out}`)
} finally {
  await browser.close()
  server.kill()
}
