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
    id: 'command-center', name: 'Centro de mando', description: 'La vista principal inmersiva: el reactor, la monitorización, los agentes y las herramientas en una sola ventana.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: {}, hud: false, appearance: preset('CINEMATIC'), layout: { module: 'overview' },
  },
  {
    id: 'holographic', name: 'Ventanas flotantes', description: 'Ventanas translúcidas independientes sobre el escritorio real, con el reactor flotando a su lado.',
    mode: 'OVERLAY_COMPACT', panels: { ...at('system', 0, 0.1), ...at('agents', 1, 0.1), ...at('activity', 1, 1) }, hud: false, appearance: preset('PURE HOLOGRAM'), layout: { module: 'overview' },
  },
  {
    id: 'companion', name: 'Modo compacto', description: 'Solo el reactor flotante, para hablar con J.A.R.V.I.S. mientras se trabaja en otra aplicación.',
    mode: 'OVERLAY_COMPACT', panels: {}, hud: false, appearance: preset('PURE HOLOGRAM'), layout: { module: 'overview' },
  },
  {
    id: 'operations', name: 'Operaciones', description: 'Los agentes en el centro; las herramientas ejecutadas y este equipo en sus propias ventanas.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: { ...at('control', 1, 0), ...at('system', 0, 0) }, hud: false, appearance: preset('COMMAND'), layout: { module: 'agents' },
  },
  {
    id: 'ambient', name: 'HUD ambiental', description: 'Indicadores discretos sobre el escritorio. El ratón los atraviesa hasta las aplicaciones de debajo.',
    mode: 'HIDDEN', panels: {}, hud: true, appearance: preset('GHOST'), layout: { module: 'overview' },
  },
  {
    id: 'ai-agents', name: 'Agentes de IA', description: 'Las ejecuciones de agentes y de Hermes, una junto a otra.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: { ...at('hermes', 1, 0.2) }, hud: false, appearance: preset('CINEMATIC'), layout: { module: 'agents' },
  },
  {
    id: 'system-operations', name: 'Sistema', description: 'Este equipo en el centro, con la voz y la actividad al lado.',
    mode: 'COMMAND_CENTER_WINDOWED', panels: { ...at('voice', 1, 0), ...at('activity', 1, 1) }, hud: false, appearance: preset('COMMAND'), layout: { module: 'system' },
  },
]
