'use strict'

const test = require('node:test')
const assert = require('node:assert/strict')
const { sanitizeDesk, reduceDesk, snapBounds, compositorCapabilities, nativeLook, LIMITS, MIN_OPACITY } = require('./desk')

const base = () => sanitizeDesk(null)
const run = (state, ...actions) => actions.reduce((s, action) => {
  const result = reduceDesk(s, action, { mode: 'COMMAND_CENTER_WINDOWED' })
  assert.ok(result, `rejected ${JSON.stringify(action)}`)
  return result.state
}, state)

test('hostile persisted state collapses to safe defaults', () => {
  const desk = sanitizeDesk({
    compositor: 'undocumented-api', windowOpacity: 0, appearance: { preset: '<script>', values: { panelOpacity: 0.4, '__proto__x': 1, bad: () => 1, huge: 1e9, mode: 'ok-value', text: 'has spaces' } },
    panels: { system: { open: true, x: 1e9, width: 5, opacity: 0.01 }, 'Bad Id': { open: true }, hud: { open: true } },
    hud: { enabled: 'yes', hidden: ['clock', 7, '../x'] }, workspaces: [{ id: 'dev', name: 'Dev' }, { id: 'dev', name: 'Twice' }, { id: '!', name: 'x' }, null], layout: { rail: 'nope', module: 42 },
  })
  assert.equal(desk.compositor, 'true-alpha')
  assert.equal(desk.windowOpacity, MIN_OPACITY)
  assert.deepEqual(desk.appearance, { preset: 'CINEMATIC', values: { panelOpacity: 0.4, mode: 'ok-value' } })
  assert.deepEqual(Object.keys(desk.panels), ['system'])
  assert.deepEqual([desk.panels.system.x, desk.panels.system.width, desk.panels.system.opacity], [null, 240, MIN_OPACITY])
  assert.deepEqual(desk.hud, { enabled: false, interactive: false, x: null, y: null, displayId: null, hidden: ['clock'] })
  assert.deepEqual(desk.workspaces.map(w => w.id), ['dev'])
  assert.deepEqual(desk.layout, { rail: null, collapsed: [], module: 'overview' })
  assert.deepEqual(sanitizeDesk(JSON.parse(JSON.stringify(desk))), desk) // a round trip through disk changes nothing
})

test('unknown or malformed actions are rejected and leave the state untouched', () => {
  const state = base(), before = structuredClone(state)
  for (const action of [null, 'x', {}, { type: 'shell.exec', command: 'calc' }, { type: 'panel.open', module: '../etc' }, { type: 'panel.open', module: 'hud' }, { type: 'panel.close', module: 'system' },
    { type: 'windowOpacity', value: 'low' }, { type: 'compositor', profile: 'true-alpha' }, { type: 'compositor', profile: 'dwm-hack' }, { type: 'workspace.apply', id: 'missing' }, { type: 'present', moduleId: 'hud' }]) {
    assert.equal(reduceDesk(state, action), null, JSON.stringify(action))
  }
  assert.deepEqual(state, before)
})

test('a panel opens with hints, keeps the place the user gave it, and closes without losing it', () => {
  let state = run(base(), { type: 'panel.open', module: 'system', width: 600, height: 400, fx: 0, fy: 1 })
  assert.deepEqual([state.panels.system.open, state.panels.system.width, state.panels.system.fx], [true, 600, 0])
  state = run(state, { type: 'panel.bounds', module: 'system', x: 100, y: 50, displayId: 7 }, { type: 'panel.set', module: 'system', alwaysOnTop: true, clickThrough: true, opacity: 0.1 }, { type: 'panel.close', module: 'system' })
  assert.deepEqual([state.panels.system.open, state.panels.system.opacity, state.panels.system.clickThrough], [false, MIN_OPACITY, true])
  const reopened = reduceDesk(state, { type: 'panel.open', module: 'system', width: 999 })
  assert.deepEqual([reopened.state.panels.system.x, reopened.state.panels.system.width], [100, 600]) // hints do not move a placed window
  assert.deepEqual(reopened.effects, [{ type: 'panel', id: 'system', focus: true }])
  let full = base()
  for (let i = 0; i < LIMITS.panels; i++) full = run(full, { type: 'panel.open', module: `m${i}x` })
  assert.equal(reduceDesk(full, { type: 'panel.open', module: 'one-more' }), null)
})

test('appearance: overrides merge, a preset drops them, user presets are stored by name', () => {
  let state = run(base(), { type: 'appearance', values: { panelOpacity: 0.2 } }, { type: 'appearance', values: { glow: 0.5 } })
  assert.deepEqual(state.appearance, { preset: 'CINEMATIC', values: { panelOpacity: 0.2, glow: 0.5 } })
  state = run(state, { type: 'preset.save', name: 'Mine', values: state.appearance.values }, { type: 'appearance', preset: 'GHOST' })
  assert.deepEqual([state.appearance, state.presets.Mine], [{ preset: 'GHOST', values: {} }, { panelOpacity: 0.2, glow: 0.5 }])
  assert.deepEqual(run(state, { type: 'preset.delete', name: 'Mine' }).presets, {})
})

test('a workspace captures the open windows and restores them, closing the others', () => {
  let state = run(base(), { type: 'panel.open', module: 'system' }, { type: 'panel.bounds', module: 'system', x: 10, y: 20 }, { type: 'hud', enabled: true }, { type: 'appearance', preset: 'COMMAND' },
    { type: 'layout', module: 'agents' }, { type: 'workspace.save', name: 'Ops Room' })
  assert.deepEqual([state.workspaces[0].id, state.workspaces[0].mode, state.activeWorkspace], ['ops-room', 'COMMAND_CENTER_WINDOWED', 'ops-room'])
  state = run(state, { type: 'panel.close', module: 'system' }, { type: 'panel.open', module: 'voice' }, { type: 'hud', enabled: false }, { type: 'appearance', preset: 'GHOST' })
  const applied = reduceDesk(state, { type: 'workspace.apply', id: 'ops-room' })
  assert.deepEqual([applied.state.panels.system.open, applied.state.panels.system.x, applied.state.panels.voice.open, applied.state.hud.enabled, applied.state.appearance.preset, applied.state.layout.module],
    [true, 10, false, true, 'COMMAND', 'agents'])
  assert.deepEqual(applied.effects, [{ type: 'sync' }, { type: 'mode', target: 'COMMAND_CENTER_WINDOWED' }])
  // A built-in workspace has no coordinates: the user's placement survives it.
  const builtin = reduceDesk(applied.state, { type: 'workspace.apply', workspace: { id: 'holo', name: 'Holographic', mode: 'HIDDEN', panels: { system: { fx: 0, fy: 0 } } } })
  assert.deepEqual([builtin.state.panels.system.x, builtin.state.panels.system.open, builtin.effects[1].target], [10, true, 'HIDDEN'])
  state = run(applied.state, { type: 'workspace.rename', id: 'ops-room', name: 'Operations' }, { type: 'workspace.save', name: 'Second' }, { type: 'workspace.move', id: 'second', delta: -1 })
  assert.deepEqual(state.workspaces.map(w => w.name), ['Second', 'Operations'])
  assert.deepEqual(run(state, { type: 'workspace.delete', id: 'second' }).activeWorkspace, null)
})

test('recover undoes everything that can hide or lock the interface', () => {
  const state = run(base(), { type: 'panel.open', module: 'system' }, { type: 'panel.set', module: 'system', clickThrough: true, opacity: 0.3 }, { type: 'panel.bounds', module: 'system', x: 90000, y: 90000 },
    { type: 'windowOpacity', value: 0.3 }, { type: 'appearance', values: { textOpacity: 0 } }, { type: 'hud', enabled: true, interactive: true })
  const result = reduceDesk(state, { type: 'recover' })
  const panel = result.state.panels.system
  assert.deepEqual([panel.open, panel.clickThrough, panel.opacity, panel.x, result.state.windowOpacity, result.state.appearance.values, result.state.hud.interactive], [true, false, null, null, 1, {}, false])
  assert.deepEqual(result.effects, [{ type: 'sync', replace: true }, { type: 'mode', target: 'COMMAND_CENTER_WINDOWED', recenter: true }])
})

test('presentation intents resolve to a panel window or a Command Center view, and the assistant obeys the setting', () => {
  const native = reduceDesk(base(), { type: 'present', moduleId: 'agents', presentationMode: 'native', focusPolicy: 'background', preferredDisplay: 3 })
  assert.deepEqual([native.state.panels.agents.open, native.state.panels.agents.displayId, native.effects], [true, 3, [{ type: 'panel', id: 'agents', focus: false }]])
  const embedded = reduceDesk(base(), { type: 'present', moduleId: 'system' })
  assert.deepEqual([embedded.state.layout.module, embedded.effects], ['system', [{ type: 'mode', target: 'COMMAND_CENTER_WINDOWED' }]])
  const suggest = reduceDesk(base(), { type: 'present', moduleId: 'system', origin: 'assistant' })
  assert.deepEqual([suggest.state.layout.module, suggest.effects[0].type], ['overview', 'suggest']) // default: suggest first, change nothing
  assert.equal(reduceDesk(run(base(), { type: 'autoPresent', value: 'off' }), { type: 'present', moduleId: 'system', origin: 'assistant' }), null)
  assert.equal(reduceDesk(run(base(), { type: 'autoPresent', value: 'auto' }), { type: 'present', moduleId: 'system', origin: 'assistant' }).state.layout.module, 'system')
})

test('snapping, compositor capabilities and native looks', () => {
  const area = { x: 0, y: 0, width: 1920, height: 1040 }
  assert.deepEqual(snapBounds({ x: 9, y: 500, width: 400, height: 300 }, area), { x: 0, y: 500, width: 400, height: 300 })
  assert.deepEqual(snapBounds({ x: 1510, y: 735, width: 400, height: 300 }, area), { x: 1520, y: 740, width: 400, height: 300 })
  assert.deepEqual(snapBounds({ x: 300, y: 300, width: 400, height: 300 }, area), { x: 300, y: 300, width: 400, height: 300 })
  const win11 = compositorCapabilities('win32', '10.0.26300'), win10 = compositorCapabilities('win32', '10.0.19045')
  assert.deepEqual(Object.entries(win11).map(([k, v]) => [k, v.supported]), [['true-alpha', true], ['acrylic', true], ['mica', true], ['opaque', true]])
  assert.deepEqual([win10.acrylic.supported, win10.mica.supported, win10['true-alpha'].supported], [false, false, true])
  assert.deepEqual(nativeLook('true-alpha'), { transparent: true, backgroundColor: '#00000000', hasShadow: false })
  assert.equal(nativeLook('acrylic').transparent, undefined) // a material window is never also a per-pixel alpha window
  assert.equal(nativeLook('opaque').backgroundColor, '#02070b')
})
