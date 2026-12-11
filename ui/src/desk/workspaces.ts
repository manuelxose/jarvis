/**
 * Built-in workspaces: the operating modes of the environment. Each one is plain data (a window mode, the
 * modules that open as windows, the HUD, an appearance preset), applied through the same action as a saved
 * one. A workspace the user saves or imports lives in the shell state, not here.
 */
import type { Workspace } from './desk-store'
import { moduleById, windowHints } from './modules'

const at = (id: string, fx: number, fy: number) => ({ [id]: { ...windowHints(moduleById(id)!), fx, fy } })
const preset = (name: string) => ({ preset: name, values: {} })

// Built on first use: this file and the module registry import each other.
let cache: readonly (Workspace & { description: string })[] | undefined
export const builtInWorkspaces = (): readonly (Workspace & { description: string })[] => cache ??= [
  {
    id: 'command-center', name: 'Command Center', description: 'The immersive main view: the reactor, monitoring, agents and tools in one window.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: {}, hud: false, appearance: preset('CINEMATIC'), layout: { module: 'overview' },
  },
  {
    id: 'holographic', name: 'Holographic Workspace', description: 'Independent translucent windows over your real desktop, with the core floating beside them.',
    mode: 'OVERLAY_COMPACT', panels: { ...at('system', 0, 0.1), ...at('agents', 1, 0.1), ...at('activity', 1, 1) }, hud: false, appearance: preset('PURE HOLOGRAM'), layout: { module: 'overview' },
  },
  {
    id: 'companion', name: 'Companion', description: 'Only the floating core, to talk to J.A.R.V.I.S. while you work in another application.',
    mode: 'OVERLAY_COMPACT', panels: {}, hud: false, appearance: preset('PURE HOLOGRAM'), layout: { module: 'overview' },
  },
  {
    id: 'operations', name: 'Operations', description: 'Agents in the centre, executed tools and this computer in their own windows.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: { ...at('control', 1, 0), ...at('system', 0, 0) }, hud: false, appearance: preset('COMMAND'), layout: { module: 'agents' },
  },
  {
    id: 'ambient', name: 'Ambient HUD', description: 'Discreet readouts over the desktop. The mouse goes through them to the applications underneath.',
    mode: 'HIDDEN', panels: {}, hud: true, appearance: preset('GHOST'), layout: { module: 'overview' },
  },
  {
    id: 'ai-agents', name: 'AI Agents', description: 'Agent and Hermes runs side by side.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: { ...at('hermes', 1, 0.2) }, hud: false, appearance: preset('CINEMATIC'), layout: { module: 'agents' },
  },
  {
    id: 'system-operations', name: 'System Operations', description: 'This computer in the centre, with voice and activity alongside.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: { ...at('voice', 1, 0), ...at('activity', 1, 1) }, hud: false, appearance: preset('COMMAND'), layout: { module: 'system' },
  },
]
