'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const path = require('node:path')
const { createSetupBridge, resolveRuntime } = require('./setup-bridge')

function fakeChild() {
  const child = new EventEmitter()
  child.stdout = Object.assign(new EventEmitter(), { setEncoding() {} })
  child.written = []
  child.stdin = Object.assign(new EventEmitter(), { write: line => { child.written.push(JSON.parse(line)) }, end() { child.ended = true } })
  child.kill = () => { child.killed = true }
  child.say = message => child.stdout.emit('data', `${JSON.stringify(message)}\n`)
  return child
}
function bridge(extra = {}) {
  const child = fakeChild(), events = [], spawned = []
  const made = createSetupBridge({ root: 'C:\\app', onEvent: event => events.push(event), runtime: { command: 'python', source: 'C:\\app\\src', uv: null },
    spawnProcess: (command, args, options) => { spawned.push({ command, args, options }); return child }, ...extra })
  return { made, child, events, spawned }
}

test('a request reaches the service and its reply resolves the call', async () => {
  const { made, child, spawned } = bridge()
  const reply = made.call('stage.get', { stage: 'voice' })
  assert.deepEqual(child.written, [{ id: 1, op: 'stage.get', args: { stage: 'voice' } }])
  assert.equal(spawned[0].args[0], '-c') // the program is fixed; the only variable argument is the source folder
  assert.equal(spawned[0].args[2], 'C:\\app\\src')
  child.say({ id: 1, ok: true, result: { id: 'voice' } })
  assert.deepEqual(await reply, { ok: true, result: { id: 'voice' } })
})

test('events are forwarded and replies split across chunks are reassembled', async () => {
  const { made, child, events } = bridge()
  const reply = made.call('state')
  child.say({ event: 'install.step', step: 'core', state: 'running' })
  const text = JSON.stringify({ id: 1, ok: false, error: 'campo desconocido', errors: { x: 'campo desconocido' } })
  child.stdout.emit('data', text.slice(0, 10))
  child.stdout.emit('data', `${text.slice(10)}\n`)
  assert.deepEqual(events, [{ event: 'install.step', step: 'core', state: 'running' }])
  assert.deepEqual(await reply, { ok: false, error: 'campo desconocido', errors: { x: 'campo desconocido' } })
})

test('anything that is not a listed operation with plain arguments never reaches the service', async () => {
  const { made, child } = bridge()
  made.start()
  child.say({ event: 'ready', ops: ['state', 'stage.get'] })
  for (const [op, args] of [['os.system', {}], ['state; rm -rf', {}], ['plan.run', {}], ['state', [1]], ['state', null], [42, {}]]) {
    assert.equal((await made.call(op, args)).ok, false)
  }
  assert.deepEqual(child.written, [])
  assert.equal((await made.call('state', { big: 'x'.repeat(300 * 1024) })).ok, false)
})

test('a service that dies fails the pending calls and is started again on the next one', async () => {
  const children = [fakeChild(), fakeChild()]
  let index = 0
  const made = createSetupBridge({ root: 'C:\\app', runtime: { command: 'python', source: 'src', uv: null }, spawnProcess: () => children[index++] })
  const lost = made.call('state')
  children[0].emit('exit', 1)
  assert.deepEqual(await lost, { ok: false, error: 'setup-service-stopped' })
  const again = made.call('state')
  children[1].say({ id: 2, ok: true, result: 1 })
  assert.deepEqual(await again, { ok: true, result: 1 })
})

test('a call that gets no answer times out, and stop ends the service', async () => {
  let fire
  const { made, child } = bridge({ timers: { setTimeout: fn => { fire = fn; return 1 }, clearTimeout() {} } })
  const reply = made.call('state')
  fire()
  assert.deepEqual(await reply, { ok: false, error: 'timeout' })
  made.stop()
  assert.ok(child.ended && child.killed)
  assert.equal((await made.call('state')).ok, false)
})

test('the bundled interpreter and uv are used when the installer shipped them', () => {
  const root = path.join('C:', 'Jarvis', 'resources')
  assert.equal(resolveRuntime(root, () => false).command, 'python')
  const bundled = resolveRuntime(root, () => true)
  assert.equal(bundled.command, path.join(root, 'python', 'python.exe'))
  assert.equal(bundled.uv, path.join(root, 'python', 'uv.exe'))
})

test('the installer ships every file the setup service reads from its home folder', () => {
  // Found by a real installation: without config.win.json the first "Continuar" of the guide failed.
  const shipped = require('../package.json').build.extraResources.map(entry => entry.to)
  for (const needed of ['config.win.json', 'requirements.txt', 'requirements-tts.txt', 'src/jarvis', 'scripts/jarvis_daemon.pyw', 'ui/dist', 'python']) assert.ok(shipped.includes(needed), needed)
})
