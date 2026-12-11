// Builds the application icons from the real reactor render (not a drawing of it).
// Needs the UI dev server: npm --prefix ui run dev -- --port 5173
// Usage: node desktop/scripts/build-icons.mjs [http://localhost:5173]
import { createRequire } from 'node:module'
import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const require = createRequire(path.join(here, '..', '..', 'ui', 'package.json'))
const { chromium } = require('@playwright/test')
const base = process.argv[2] || 'http://localhost:5173'
const out = path.join(here, '..', 'assets')
// Large sizes show the whole reactor; small ones crop to the core so the triangle still reads at 16 px.
const SIZES = [256, 128, 64, 48, 32, 24, 16]
const crop = size => (size >= 64 ? 0.96 : 0.66)

// The installed Chrome, so building icons downloads nothing.
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const page = await browser.newPage({ viewport: { width: 800, height: 820 }, deviceScaleFactor: 1 })
  await page.goto(`${base}/visual-core-fixtures.html?state=IDLE&variant=command-center&at=3`)
  const canvas = page.locator('canvas').first()
  await canvas.waitFor()
  await page.waitForTimeout(2500)
  const shot = (await canvas.screenshot()).toString('base64')
  const pngs = await page.evaluate(async ({ shot, sizes, crops }) => {
    const img = new Image()
    img.src = `data:image/png;base64,${shot}`
    await img.decode()
    return sizes.map((size, i) => {
      const c = document.createElement('canvas')
      c.width = c.height = size
      const g = c.getContext('2d')
      const span = img.width * crops[i]
      g.imageSmoothingQuality = 'high'
      g.beginPath()
      g.arc(size / 2, size / 2, size / 2, 0, Math.PI * 2)
      g.clip()
      g.drawImage(img, (img.width - span) / 2, (img.height - span) / 2, span, span, 0, 0, size, size)
      return c.toDataURL('image/png').split(',')[1]
    })
  }, { shot, sizes: SIZES, crops: SIZES.map(crop) })
  mkdirSync(out, { recursive: true })
  const buffers = pngs.map(b => Buffer.from(b, 'base64'))
  SIZES.forEach((size, i) => { if ([256, 32, 16].includes(size)) writeFileSync(path.join(out, `reactor-${size}.png`), buffers[i]) })
  writeFileSync(path.join(out, 'tray.png'), buffers[SIZES.indexOf(32)])
  writeFileSync(path.join(out, 'jarvis.ico'), ico(SIZES, buffers))
  console.log(`icons written to ${out}`)
} finally {
  await browser.close()
}

// ICO with PNG entries (Windows Vista and later read them at every size).
function ico(sizes, buffers) {
  const head = Buffer.alloc(6 + 16 * sizes.length)
  head.writeUInt16LE(1, 2)
  head.writeUInt16LE(sizes.length, 4)
  let offset = head.length
  sizes.forEach((size, i) => {
    const at = 6 + 16 * i
    head.writeUInt8(size >= 256 ? 0 : size, at)
    head.writeUInt8(size >= 256 ? 0 : size, at + 1)
    head.writeUInt16LE(1, at + 4)
    head.writeUInt16LE(32, at + 6)
    head.writeUInt32LE(buffers[i].length, at + 8)
    head.writeUInt32LE(offset, at + 12)
    offset += buffers[i].length
  })
  return Buffer.concat([head, ...buffers])
}
