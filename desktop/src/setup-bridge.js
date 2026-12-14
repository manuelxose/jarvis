'use strict'

// The desktop side of the setup service (src/jarvis/setup/service.py): one child process, one JSON object per
// line each way. The renderer can only name an operation; the service owns the list of what exists and validates
// every argument. Nothing received here is ever placed on a command line.
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const OP = /^[a-z]+(?:\.[a-z_]+)?$/
const MAX_REQUEST = 256 * 1024
const BOOT = 'import sys; sys.path.insert(0, sys.argv[1]); from jarvis.setup.service import main; raise SystemExit(main())'
// Reading state must answer at once; these wait for the owner (speaking) or for Windows (first hardware scan).
const SLOW = { state: 60000, 'stage.get': 60000, 'plan.preview': 60000, 'speech.listen': 45000, 'hardware.get': 60000, 'apps.installed': 30000, 'startup.parse': 30000 }

/** The interpreter and tools shipped next to the application, or the developer's own when run from the repository. */
function resolveRuntime(root, exists = fs.existsSync) {
  const bundled = path.join(root, 'python', 'python.exe'), uv = path.join(root, 'python', 'uv.exe')
  return { command: exists(bundled) ? bundled : 'python', source: path.join(root, 'src'), uv: exists(uv) ? uv : null }
}

function createSetupBridge({ root, onEvent = () => {}, log = () => {}, spawnProcess = spawn, runtime = resolveRuntime(root), timers = { setTimeout, clearTimeout } }) {
  let child = null, nextId = 1, buffer = '', ops = null, stopped = false
  const pending = new Map()

  function settleAll(error) {
    for (const [, entry] of pending) { timers.clearTimeout(entry.timer); entry.resolve({ ok: false, error }) }
    pending.clear()
  }
  function onLine(line) {
    let message
    try { message = JSON.parse(line) } catch { return }
    if (!message || typeof message !== 'object' || Array.isArray(message)) return
    if (typeof message.event === 'string') {
      if (message.event === 'ready' && Array.isArray(message.ops)) ops = new Set(message.ops.filter(op => typeof op === 'string'))
      else onEvent(message)
      return
    }
    const entry = pending.get(message.id)
    if (!entry) return
    pending.delete(message.id)
    timers.clearTimeout(entry.timer)
    entry.resolve(message.ok === true ? { ok: true, result: message.result } : { ok: false, error: String(message.error || 'failed').slice(0, 400), ...(message.errors && typeof message.errors === 'object' ? { errors: message.errors } : {}) })
  }
  function start() {
    if (child || stopped) return
    const env = { ...process.env, JARVIS_HOME: root, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1', ...(runtime.uv ? { JARVIS_UV: runtime.uv } : {}) }
    try {
      child = spawnProcess(runtime.command, ['-c', BOOT, runtime.source], { cwd: root, env, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true })
    } catch { child = null; log({ stage: 'setup-spawn-failed' }); return }
    const mine = child
    buffer = ''
    mine.stdout.setEncoding('utf8')
    mine.stdout.on('data', chunk => {
      buffer += chunk
      let at
      while ((at = buffer.indexOf('\n')) >= 0) { const line = buffer.slice(0, at).trim(); buffer = buffer.slice(at + 1); if (line) onLine(line) }
      if (buffer.length > 8 * 1024 * 1024) buffer = '' // a line that never ends is not a message
    })
    const gone = reason => { if (child === mine) { child = null; ops = null; settleAll('setup-service-stopped'); log({ stage: 'setup-service-exit', reason }) } }
    mine.on('error', () => gone('error'))
    mine.on('exit', code => gone(`exit-${code}`))
    mine.stdin.on('error', () => {})
    log({ stage: 'setup-service-started' })
  }
  function call(op, args = {}) {
    if (stopped) return Promise.resolve({ ok: false, error: 'stopped' })
    if (typeof op !== 'string' || !OP.test(op) || (ops && !ops.has(op))) return Promise.resolve({ ok: false, error: 'operación no permitida' })
    if (!args || typeof args !== 'object' || Array.isArray(args)) return Promise.resolve({ ok: false, error: 'argumentos no válidos' })
    let line
    try { line = JSON.stringify({ id: nextId, op, args }) } catch { return Promise.resolve({ ok: false, error: 'argumentos no válidos' }) }
    if (line.length > MAX_REQUEST) return Promise.resolve({ ok: false, error: 'petición demasiado grande' })
    start()
    if (!child) return Promise.resolve({ ok: false, error: 'setup-service-unavailable' })
    const id = nextId++
    return new Promise(resolve => {
      const timer = timers.setTimeout(() => { pending.delete(id); resolve({ ok: false, error: 'timeout' }) }, SLOW[op] || 20000)
      pending.set(id, { resolve, timer })
      try { child.stdin.write(`${line}\n`) } catch { pending.delete(id); timers.clearTimeout(timer); resolve({ ok: false, error: 'setup-service-unavailable' }) }
    })
  }
  function stop() {
    stopped = true
    settleAll('stopped')
    const mine = child
    child = null
    // Closing stdin ends the service's loop, which cancels an installation in progress and kills its children.
    try { mine?.stdin.end() } catch { /* shutdown must not throw */ }
    try { mine?.kill() } catch { /* already gone */ }
  }
  return { call, stop, start }
}

module.exports = { createSetupBridge, resolveRuntime, OP }
