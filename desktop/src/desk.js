'use strict'

// Desktop environment state: appearance, native panel windows, ambient HUD, workspaces and the
// Command Center composition. Pure: no Electron, no fs. main.js owns the windows and applies the
// effects this reducer returns; every renderer sees the same state. See docs/architecture/holographic-desktop.md.
//
// Module ids, appearance keys and presets are defined once, in the interface (ui/src/desk). This file
// only checks their shape, so a new module or setting needs no change here.

const MODULE_ID = /^[a-z][a-z0-9-]{1,31}$/
const VALUE_KEY = /^[a-z][A-Za-z]{1,31}$/
const NAME = /^[\w .-]{1,40}$/
const PROFILES = Object.freeze(['true-alpha', 'acrylic', 'mica', 'opaque'])
const WORKSPACE_MODES = Object.freeze(['HIDDEN', 'OVERLAY_COMPACT', 'COMMAND_CENTER_WINDOWED', 'COMMAND_CENTER_FULLSCREEN'])
const AUTO_PRESENT = Object.freeze(['off', 'suggest', 'auto'])
const LIMITS = Object.freeze({ panels: 24, workspaces: 24, presets: 32, values: 48, list: 24 })
const MIN_OPACITY = 0.3 // a window below this is easy to lose; the recovery shortcut still restores it

const obj = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {})
const is = (re, v) => typeof v === 'string' && re.test(v)
const clamp = (v, min, max, fallback) => (Number.isFinite(v) ? Math.min(max, Math.max(min, v)) : fallback)
const pos = v => (Number.isFinite(v) && Math.abs(v) <= 100000 ? Math.round(v) : null)
const unit = v => (Number.isFinite(v) ? clamp(v, 0, 1, null) : null)
const ids = v => (Array.isArray(v) ? [...new Set(v.filter(id => is(MODULE_ID, id)))].slice(0, LIMITS.list) : [])
const name = v => (typeof v === 'string' ? v.replace(/[^\w .-]/g, '').trim().slice(0, 40) : '')

function sanitizeValues(raw) {
  const out = {}
  for (const [key, value] of Object.entries(obj(raw)).slice(0, LIMITS.values)) {
    if (!VALUE_KEY.test(key)) continue
    if (typeof value === 'boolean' || (Number.isFinite(value) && Math.abs(value) <= 1000) || is(/^[\w-]{1,24}$/, value)) out[key] = value
  }
  return out
}

const sanitizeAppearance = raw => ({ preset: is(NAME, obj(raw).preset) ? obj(raw).preset : 'CINEMATIC', values: sanitizeValues(obj(raw).values) })

function sanitizePanel(raw) {
  const r = obj(raw)
  const minWidth = Math.round(clamp(r.minWidth, 160, 2000, 240)), minHeight = Math.round(clamp(r.minHeight, 96, 2000, 140))
  return {
    open: r.open === true,
    x: pos(r.x), y: pos(r.y),
    // Where a window without a position opens, as a fraction of the free work area.
    fx: unit(r.fx), fy: unit(r.fy),
    width: Math.round(clamp(r.width, minWidth, 8192, Math.max(420, minWidth))), height: Math.round(clamp(r.height, minHeight, 8192, Math.max(520, minHeight))),
    minWidth, minHeight,
    displayId: Number.isFinite(r.displayId) ? r.displayId : null,
    alwaysOnTop: r.alwaysOnTop === true,
    clickThrough: r.clickThrough === true,
    opacity: Number.isFinite(r.opacity) ? clamp(r.opacity, MIN_OPACITY, 1, 1) : null, // null follows the global value
    values: sanitizeValues(r.values), // appearance overrides of this window
  }
}

function sanitizePanels(raw) {
  const out = {}
  for (const [id, panel] of Object.entries(obj(raw))) {
    if (!MODULE_ID.test(id) || id === 'hud' || Object.keys(out).length >= LIMITS.panels) continue
    out[id] = sanitizePanel(panel)
  }
  return out
}

function sanitizeHud(raw) {
  const r = obj(raw)
  return { enabled: r.enabled === true, interactive: r.interactive === true, x: pos(r.x), y: pos(r.y), displayId: Number.isFinite(r.displayId) ? r.displayId : null, hidden: ids(r.hidden) }
}

function sanitizeLayout(raw) {
  const r = obj(raw)
  return { rail: Array.isArray(r.rail) ? ids(r.rail) : null, collapsed: ids(r.collapsed), module: is(MODULE_ID, r.module) ? r.module : 'overview' }
}

function sanitizeWorkspace(raw) {
  const r = obj(raw)
  if (!is(MODULE_ID, r.id) || !name(r.name)) return null
  return {
    id: r.id, name: name(r.name),
    mode: WORKSPACE_MODES.includes(r.mode) ? r.mode : 'COMMAND_CENTER_WINDOWED',
    panels: sanitizePanels(r.panels), hud: r.hud === true,
    appearance: sanitizeAppearance(r.appearance), layout: sanitizeLayout(r.layout),
  }
}

function sanitizeDesk(raw) {
  const r = obj(raw)
  const presets = {}
  for (const [key, values] of Object.entries(obj(r.presets)).slice(0, LIMITS.presets)) if (NAME.test(key)) presets[key] = sanitizeValues(values)
  const workspaces = (Array.isArray(r.workspaces) ? r.workspaces : []).map(sanitizeWorkspace).filter(Boolean)
  return {
    compositor: PROFILES.includes(r.compositor) ? r.compositor : 'true-alpha',
    windowOpacity: clamp(r.windowOpacity, MIN_OPACITY, 1, 1),
    appearance: sanitizeAppearance(r.appearance),
    presets,
    panels: sanitizePanels(r.panels),
    hud: sanitizeHud(r.hud),
    workspaces: workspaces.filter((w, i) => workspaces.findIndex(o => o.id === w.id) === i).slice(0, LIMITS.workspaces),
    activeWorkspace: is(MODULE_ID, r.activeWorkspace) ? r.activeWorkspace : null,
    layout: sanitizeLayout(r.layout),
    autoPresent: AUTO_PRESENT.includes(r.autoPresent) ? r.autoPresent : 'suggest',
  }
}

/**
 * Applies one validated action. Returns null for anything malformed or not allowed, else the next
 * state and the native effects main.js must run. `context.mode` is the current window mode.
 */
function reduceDesk(state, action, context = {}) {
  const a = obj(action)
  const next = structuredClone(state)
  const effects = []
  const id = is(MODULE_ID, a.module) && a.module !== 'hud' ? a.module : null
  const openPanel = (module, hints, focus) => {
    if (!next.panels[module] && Object.keys(next.panels).length >= LIMITS.panels) return false
    // A window the user already placed keeps its place; hints only shape a new one.
    next.panels[module] = sanitizePanel({ ...obj(hints), ...next.panels[module], open: true })
    effects.push({ type: 'panel', id: module, focus })
    return true
  }
  switch (a.type) {
    case 'appearance':
      // Choosing a preset drops the overrides made on top of the previous one.
      next.appearance = typeof a.preset === 'string' ? sanitizeAppearance(a) : { ...next.appearance, values: sanitizeValues({ ...next.appearance.values, ...obj(a.values) }) }
      break
    case 'preset.save': {
      const key = name(a.name)
      if (!key || (!next.presets[key] && Object.keys(next.presets).length >= LIMITS.presets)) return null
      next.presets[key] = sanitizeValues(a.values)
      break
    }
    case 'preset.delete':
      if (!Object.hasOwn(next.presets, a.name)) return null
      delete next.presets[a.name]
      break
    case 'windowOpacity':
      if (!Number.isFinite(a.value)) return null
      next.windowOpacity = clamp(a.value, MIN_OPACITY, 1, 1)
      effects.push({ type: 'sync' })
      break
    case 'compositor':
      if (!PROFILES.includes(a.profile) || a.profile === next.compositor) return null
      next.compositor = a.profile
      effects.push({ type: 'recreate' })
      break
    case 'panel.open':
      if (!id || !openPanel(id, a, a.focus !== false)) return null
      break
    case 'panel.close':
      if (!id || !next.panels[id]?.open) return null
      next.panels[id].open = false
      effects.push({ type: 'panel', id })
      break
    case 'panel.set': {
      if (!id || !next.panels[id]) return null
      const patch = {}
      for (const key of ['alwaysOnTop', 'clickThrough']) if (typeof a[key] === 'boolean') patch[key] = a[key]
      if (a.opacity === null || Number.isFinite(a.opacity)) patch.opacity = a.opacity
      if (a.values) patch.values = a.values
      next.panels[id] = sanitizePanel({ ...next.panels[id], ...patch })
      effects.push({ type: 'panel', id })
      break
    }
    case 'panel.bounds': {
      if (!id || !next.panels[id]) return null
      const patch = {}
      for (const key of ['x', 'y', 'width', 'height', 'displayId']) if (Number.isFinite(a[key])) patch[key] = a[key]
      next.panels[id] = sanitizePanel({ ...next.panels[id], ...patch })
      break
    }
    case 'panel.focus':
      if (!id || !next.panels[id]?.open) return null
      effects.push({ type: 'panel', id, focus: true })
      break
    case 'hud': {
      const patch = {}
      for (const key of ['enabled', 'interactive']) if (typeof a[key] === 'boolean') patch[key] = a[key]
      for (const key of ['x', 'y', 'displayId']) if (Number.isFinite(a[key])) patch[key] = a[key]
      if (Array.isArray(a.hidden)) patch.hidden = a.hidden
      next.hud = sanitizeHud({ ...next.hud, ...patch })
      if (!next.hud.enabled) next.hud.interactive = false // a hidden HUD never keeps taking the mouse
      effects.push({ type: 'panel', id: 'hud' })
      break
    }
    case 'workspace.save': {
      const label = name(a.name)
      if (!label) return null
      let wid = is(MODULE_ID, a.id) ? a.id : label.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 24)
      if (!MODULE_ID.test(wid)) wid = `workspace-${next.workspaces.length + 1}`
      const mode = context.mode === 'OVERLAY_EXPANDED' ? 'OVERLAY_COMPACT' : context.mode
      const saved = sanitizeWorkspace({
        id: wid, name: label, mode,
        panels: Object.fromEntries(Object.entries(next.panels).filter(([, panel]) => panel.open)),
        hud: next.hud.enabled, appearance: next.appearance, layout: next.layout,
      })
      const at = next.workspaces.findIndex(w => w.id === wid)
      if (at < 0 && next.workspaces.length >= LIMITS.workspaces) return null
      if (at < 0) next.workspaces.push(saved); else next.workspaces[at] = saved
      next.activeWorkspace = wid
      break
    }
    case 'workspace.apply': {
      // A built-in or imported workspace arrives whole; a saved one by id.
      const workspace = a.workspace ? sanitizeWorkspace(a.workspace) : next.workspaces.find(w => w.id === a.id)
      if (!workspace) return null
      for (const panel of Object.values(next.panels)) panel.open = false // closed windows keep their place for the next time
      for (const [module, panel] of Object.entries(workspace.panels)) {
        // A built-in workspace carries no coordinates: a window the user already placed stays where it was.
        const kept = panel.x == null && next.panels[module]
        next.panels[module] = sanitizePanel({ ...panel, ...(kept ? { x: kept.x, y: kept.y, displayId: kept.displayId, width: kept.width, height: kept.height } : {}), open: true })
      }
      next.hud = sanitizeHud({ ...next.hud, enabled: workspace.hud, interactive: false })
      next.appearance = workspace.appearance
      next.layout = workspace.layout
      next.activeWorkspace = workspace.id
      effects.push({ type: 'sync' }, { type: 'mode', target: workspace.mode })
      break
    }
    case 'workspace.import': {
      const workspace = sanitizeWorkspace(a.workspace)
      if (!workspace) return null
      const at = next.workspaces.findIndex(w => w.id === workspace.id)
      if (at < 0 && next.workspaces.length >= LIMITS.workspaces) return null
      if (at < 0) next.workspaces.push(workspace); else next.workspaces[at] = workspace
      break
    }
    case 'workspace.delete':
    case 'workspace.rename':
    case 'workspace.move': {
      const at = next.workspaces.findIndex(w => w.id === a.id)
      if (at < 0) return null
      if (a.type === 'workspace.delete') {
        next.workspaces.splice(at, 1)
        if (next.activeWorkspace === a.id) next.activeWorkspace = null
      } else if (a.type === 'workspace.rename') {
        if (!name(a.name)) return null
        next.workspaces[at].name = name(a.name)
      } else {
        const to = at + (a.delta < 0 ? -1 : 1)
        if (to < 0 || to >= next.workspaces.length) return null
        next.workspaces.splice(to, 0, ...next.workspaces.splice(at, 1))
      }
      break
    }
    case 'layout':
      next.layout = sanitizeLayout({ ...next.layout, ...Object.fromEntries(['rail', 'collapsed', 'module'].filter(key => key in a).map(key => [key, a[key]])) })
      break
    case 'autoPresent':
      if (!AUTO_PRESENT.includes(a.value)) return null
      next.autoPresent = a.value
      break
    case 'reset.layout':
      next.panels = {}
      next.hud = sanitizeHud({ enabled: next.hud.enabled })
      next.layout = sanitizeLayout(null)
      next.activeWorkspace = null
      effects.push({ type: 'sync' })
      break
    case 'recover':
      // Whatever made the interface invisible or untouchable is undone; nothing running is stopped.
      next.appearance = sanitizeAppearance(null)
      next.windowOpacity = 1
      for (const [module, panel] of Object.entries(next.panels)) next.panels[module] = sanitizePanel({ ...panel, x: null, y: null, displayId: null, clickThrough: false, opacity: null, values: {} })
      next.hud = sanitizeHud({ ...next.hud, interactive: false, x: null, y: null, displayId: null })
      effects.push({ type: 'sync', replace: true }, { type: 'mode', target: 'COMMAND_CENTER_WINDOWED', recenter: true })
      break
    case 'present': {
      // The typed presentation intent: the navigation, the command palette and, later, the assistant all end here.
      const module = is(MODULE_ID, a.moduleId) ? a.moduleId : null
      const how = ['embedded', 'expanded', 'native', 'widget'].includes(a.presentationMode) ? a.presentationMode : 'embedded'
      const background = a.focusPolicy === 'background'
      if (!module || module === 'hud') return null
      if (a.origin === 'assistant') {
        if (next.autoPresent === 'off') return null
        if (next.autoPresent === 'suggest') return { state, effects: [{ type: 'suggest', intent: { moduleId: module, presentationMode: how } }] }
      }
      if (a.action === 'close') {
        if (!next.panels[module]?.open) return null
        next.panels[module].open = false
        effects.push({ type: 'panel', id: module })
      } else if (how === 'native' || how === 'widget') {
        const hints = { ...obj(a.context), ...(Number.isFinite(a.preferredDisplay) ? { displayId: a.preferredDisplay } : {}) }
        if (!openPanel(module, hints, !background)) return null
      } else {
        next.layout.module = module
        if (!background) effects.push({ type: 'mode', target: 'COMMAND_CENTER_WINDOWED' })
      }
      break
    }
    default:
      return null
  }
  return { state: next, effects }
}

/** Pulls a window that ended a move within `threshold` px of a work-area edge onto that edge. */
function snapBounds(bounds, area, threshold = 16) {
  const snap = (value, size, start, length) => {
    if (Math.abs(value - start) <= threshold) return start
    if (Math.abs(value + size - (start + length)) <= threshold) return start + length - size
    return value
  }
  return { ...bounds, x: snap(bounds.x, bounds.width, area.x, area.width), y: snap(bounds.y, bounds.height, area.y, area.height) }
}

/**
 * Which compositor profiles this system can run. Per-pixel alpha and the native materials are separate
 * capabilities: a material window is not see-through, and an alpha window gets no blur from Windows.
 */
function compositorCapabilities(platform, release) {
  const build = platform === 'win32' ? Number(String(release).split('.')[2]) || 0 : 0
  const row = (supported, note) => ({ supported, note })
  return {
    'true-alpha': row(platform === 'win32' || platform === 'darwin', 'Per-pixel alpha: the desktop shows through. No native blur. Fullscreen is emulated with the display bounds.'),
    acrylic: row(build >= 22621, build >= 22621 ? 'Windows blurs what is behind the window. Not per-pixel transparent.' : 'Needs Windows 11 22H2 (build 22621).'),
    mica: row(build >= 22000, build >= 22000 ? 'Windows tints the window with the wallpaper. Other applications do not show through.' : 'Needs Windows 11 (build 22000).'),
    opaque: row(true, 'Solid background and the native frame. The compatibility profile, and the one the acceptance probes run on.'),
  }
}

/** BrowserWindow options of a profile. Frame and bounds are the caller's. */
function nativeLook(profile) {
  if (profile === 'true-alpha') return { transparent: true, backgroundColor: '#00000000', hasShadow: false }
  if (profile === 'acrylic' || profile === 'mica') return { backgroundMaterial: profile, backgroundColor: '#00000000' }
  return { backgroundColor: '#02070b' }
}

module.exports = { MODULE_ID, PROFILES, WORKSPACE_MODES, LIMITS, MIN_OPACITY, sanitizeDesk, sanitizeWorkspace, sanitizeValues, reduceDesk, snapBounds, compositorCapabilities, nativeLook }
