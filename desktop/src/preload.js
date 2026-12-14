'use strict'

const { contextBridge, ipcRenderer } = require('electron')

// The entire native surface exposed to the renderer. No `require`, no
// arbitrary IPC channel, no shell/filesystem access — section 4 and 14's
// "frontend must never obtain unrestricted access to the operating system"
// enforced here, not by convention.
const modes = ['HIDDEN', 'OVERLAY_COMPACT', 'OVERLAY_EXPANDED', 'COMMAND_CENTER_WINDOWED', 'COMMAND_CENTER_FULLSCREEN']
const coreStates = ['connecting', 'connected', 'reconnecting', 'disconnected', 'auth-failure', 'incompatible-version']
const isPlainEvent = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value) && value.v === 1 && typeof value.name === 'string'
const settingsActions = ['toggleOverlay', 'toggleCommandCenter', 'toggleHud', 'commandPalette', 'recover']
const isPlainObject = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value)
const isSettings = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value) &&
  typeof value.launchAtLogin === 'boolean' && Array.isArray(value.shortcuts) && value.shortcuts.length === settingsActions.length &&
  settingsActions.every(action => value.shortcuts.filter(item => item && item.action === action &&
    typeof item.accelerator === 'string' && item.accelerator.length > 0 && item.accelerator.length <= 64 && typeof item.registered === 'boolean').length === 1)
function subscribe(channel, accept, callback) {
  if (typeof callback !== 'function') return () => {}
  let active = true
  const listener = (_event, value) => { if (active && accept(value)) callback(value) }
  ipcRenderer.on(channel, listener)
  return () => {
    if (!active) return
    active = false
    ipcRenderer.removeListener(channel, listener)
  }
}
contextBridge.exposeInMainWorld('jarvisDesktop', {
  getMode: async () => {
    const mode = await ipcRenderer.invoke('mode:get')
    return modes.includes(mode) ? mode : null
  },
  requestMode: (mode) => { if (modes.includes(mode)) ipcRenderer.send('mode:request', mode) },
  onModeChanged: (callback) => {
    if (typeof callback !== 'function') return () => {}
    let active = true
    const listener = (_event, mode) => { if (active && modes.includes(mode)) callback(mode) }
    ipcRenderer.on('mode:changed', listener)
    return () => {
      if (!active) return
      active = false
      ipcRenderer.removeListener('mode:changed', listener)
    }
  },
  settings: {
    get: async () => {
      const value = await ipcRenderer.invoke('desktop:get-settings')
      return isSettings(value) ? value : null
    },
    setLaunchAtLogin: async value => {
      if (typeof value !== 'boolean') return null
      const result = await ipcRenderer.invoke('desktop:set-launch-at-login', value)
      return isSettings(result) ? result : null
    },
    onChanged: callback => subscribe('desktop:settings', isSettings, callback),
    onOpenRequested: callback => subscribe('desktop:open-settings', value => value === undefined, callback),
  },
  // Guided setup and the Configuration Center: an operation name and plain arguments, answered by the setup service.
  setup: {
    call: async (op, args) => {
      if (typeof op !== 'string' || !/^[a-z]+(?:\.[a-z_]+)?$/.test(op)) return { ok: false, error: 'invalid operation' }
      const reply = await ipcRenderer.invoke('setup:call', op, isPlainObject(args) ? args : {})
      return isPlainObject(reply) && typeof reply.ok === 'boolean' ? reply : { ok: false, error: 'failed' }
    },
    onEvent: callback => subscribe('setup:event', value => isPlainObject(value) && typeof value.event === 'string', callback),
  },
  core: {
    getState: async () => {
      const state = await ipcRenderer.invoke('core:get-state')
      return coreStates.includes(state) ? state : null
    },
    getReplay: async () => {
      const replay = await ipcRenderer.invoke('core:get-replay')
      return Array.isArray(replay) ? replay.filter(isPlainEvent) : []
    },
    onState: (callback) => subscribe('core:state', value => coreStates.includes(value), callback),
    onEvent: (callback) => subscribe('core:event', value => isPlainEvent(value), callback),
    control: async (action) => {
      if (action !== 'activate' && action !== 'sleep') return { ok: false, error: 'unsupported action' }
      const result = await ipcRenderer.invoke('core:control', action)
      return result && result.ok === true ? { ok: true } : { ok: false, error: typeof result?.error === 'string' ? result.error.slice(0, 64) : 'failed' }
    },
    task: async (action, taskId) => {
      if (!['approve', 'cancel', 'pause', 'resume'].includes(action) || typeof taskId !== 'string' || !/^[0-9a-f]{12}$/.test(taskId)) return { ok: false, error: 'unsupported action' }
      const result = await ipcRenderer.invoke('core:task', action, taskId)
      return result && result.ok === true ? { ok: true } : { ok: false, error: typeof result?.error === 'string' ? result.error.slice(0, 64) : 'failed' }
    },
    approval: async (action, approvalId) => {
      if (!['approve', 'decline'].includes(action) || typeof approvalId !== 'string' || !/^[0-9a-f]{12}$/.test(approvalId)) return { ok: false, error: 'unsupported action' }
      const result = await ipcRenderer.invoke('core:approval', action, approvalId)
      return result && result.ok === true ? { ok: true } : { ok: false, error: typeof result?.error === 'string' ? result.error.slice(0, 64) : 'failed' }
    },
    plane: async (action, automationId) => {
      const single = ['emergency.stop', 'emergency.resume', 'automations.pause', 'automations.resume'].includes(action) && automationId === undefined
      const targeted = ['automation.pause', 'automation.resume', 'automation.run', 'automation.delete'].includes(action) && typeof automationId === 'string' && /^[0-9a-f]{12}$/.test(automationId)
      if (!single && !targeted) return { ok: false, error: 'unsupported action' }
      const result = await ipcRenderer.invoke('core:plane', action, automationId)
      return result && result.ok === true ? { ok: true } : { ok: false, error: typeof result?.error === 'string' ? result.error.slice(0, 64) : 'failed' }
    },
    routingMode: async (mode) => {
      if (typeof mode !== 'string' || !/^[a-z_]{1,24}$/.test(mode)) return { ok: false, error: 'unsupported mode' }
      const result = await ipcRenderer.invoke('core:routing-mode', mode)
      return result && result.ok === true ? { ok: true } : { ok: false, error: typeof result?.error === 'string' ? result.error.slice(0, 64) : 'failed' }
    },
  },
  // The desktop environment: one state snapshot, one typed action channel. Every action is validated
  // again in the main process (desktop/src/desk.js); nothing here reaches the OS directly.
  desk: {
    get: async () => {
      const value = await ipcRenderer.invoke('desk:get')
      return isPlainObject(value) && isPlainObject(value.state) && isPlainObject(value.self) ? value : null
    },
    act: async action => isPlainObject(action) && typeof action.type === 'string' && action.type.length <= 32 ? (await ipcRenderer.invoke('desk:act', action)) === true : false,
    onState: callback => subscribe('desk:state', isPlainObject, callback),
    onPalette: callback => subscribe('desk:palette', value => value === undefined, callback),
  },
  setOverlayInteractive: (interactive) => { if (typeof interactive === 'boolean') ipcRenderer.send('overlay:set-interactive', interactive) },
  dragOverlay: (phase) => { if (phase === 'start' || phase === 'end') ipcRenderer.send('overlay:drag', phase) },
  moveOverlayTo: (x, y) => {
    if (typeof x === 'number' && typeof y === 'number' && Number.isFinite(x) && Number.isFinite(y) && Math.abs(x) <= 100000 && Math.abs(y) <= 100000) ipcRenderer.send('overlay:move-to', { x, y })
  },
})
