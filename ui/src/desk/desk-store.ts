/**
 * Renderer side of the desktop environment. The main process owns the state (desktop/src/desk.js) and every window
 * (Command Center, companion, detached panels, HUD) renders the same snapshot. In a plain browser there is no main
 * process: appearance and layout still work locally so the interface can be reviewed, window actions do nothing.
 */
import { useSyncExternalStore } from 'react'
import type { JarvisEvent } from '../protocol/events'
import type { DesktopMode } from '../shell/jarvis-desktop'
import { applyAppearance, effective, type Appearance, type AppearanceValues } from './appearance'

export interface Rect { x: number; y: number; width: number; height: number }
export interface PanelRecord {
  open: boolean
  x: number | null
  y: number | null
  width: number
  height: number
  displayId: number | null
  alwaysOnTop: boolean
  clickThrough: boolean
  /** Native opacity of this window; null follows the global value. */
  opacity: number | null
  values: AppearanceValues
}
export interface DeskDisplay { id: number; label: string; primary: boolean; scaleFactor: number; bounds: Rect; workArea: Rect }
export interface DeskLayout { rail: string[] | null; collapsed: string[]; module: string }
export type PanelHints = Partial<PanelRecord> & { fx?: number; fy?: number; minWidth?: number; minHeight?: number }
export interface Workspace {
  id: string
  name: string
  mode: Exclude<DesktopMode, 'OVERLAY_EXPANDED'>
  panels: Record<string, PanelHints>
  hud: boolean
  appearance: Appearance
  layout: Partial<DeskLayout>
}
export type CompositorProfile = 'true-alpha' | 'acrylic' | 'mica' | 'opaque'
export interface DeskState {
  compositor: CompositorProfile
  windowOpacity: number
  appearance: Appearance
  presets: Record<string, AppearanceValues>
  panels: Record<string, PanelRecord>
  hud: { enabled: boolean; interactive: boolean; hidden: string[] }
  workspaces: Workspace[]
  activeWorkspace: string | null
  layout: DeskLayout
  mode: DesktopMode | null
  displays: DeskDisplay[]
  capabilities: Partial<Record<CompositorProfile, { supported: boolean; note: string }>>
}
export interface DeskSelf { kind: 'center' | 'overlay' | 'panel' | 'hud' | 'browser'; module: string | null; frameless: boolean }
export interface DeskSnapshot { state: DeskState; self: DeskSelf; recent: readonly JarvisEvent[]; ready: boolean }
export type DeskAction = { type: string; [key: string]: unknown }

const bridge = typeof window === 'undefined' ? undefined : window.jarvisDesktop?.desk

let snapshot: DeskSnapshot = {
  state: {
    compositor: 'opaque', windowOpacity: 1, appearance: { preset: 'CINEMATIC', values: {} }, presets: {}, panels: {},
    hud: { enabled: false, interactive: false, hidden: [] }, workspaces: [], activeWorkspace: null,
    layout: { rail: null, collapsed: [], module: 'overview' }, mode: null, displays: [], capabilities: {},
  },
  self: { kind: 'browser', module: null, frameless: false },
  recent: [],
  ready: !bridge,
}
const listeners = new Set<() => void>()

function publish(next: DeskSnapshot) {
  snapshot = next
  const { state, self } = next
  if (typeof document !== 'undefined') {
    applyAppearance(effective(state.appearance, state.presets, self.module ? state.panels[self.module]?.values : undefined))
    document.documentElement.toggleAttribute('data-frameless', self.frameless)
  }
  for (const listener of listeners) listener()
}

/** What the main process will do with the two actions that must feel instant; everything else waits for its answer. */
function optimistic(state: DeskState, action: DeskAction): DeskState | null {
  if (action.type === 'appearance') {
    return { ...state, appearance: typeof action.preset === 'string' ? { preset: action.preset, values: (action.values as AppearanceValues) ?? {} } : { ...state.appearance, values: { ...state.appearance.values, ...(action.values as AppearanceValues) } } }
  }
  if (action.type === 'layout') {
    const { type: _type, ...patch } = action
    return { ...state, layout: { ...state.layout, ...(patch as Partial<DeskLayout>) } }
  }
  if (action.type === 'present' && !bridge && (action.presentationMode ?? 'embedded') !== 'native') return { ...state, layout: { ...state.layout, module: String(action.moduleId) } }
  return null
}

export const desk = {
  /** False in a plain browser: window, HUD and workspace actions need the Electron shell. */
  native: Boolean(bridge),
  subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener) } },
  getSnapshot: () => snapshot,
  act(action: DeskAction): void {
    const next = optimistic(snapshot.state, action)
    if (next) publish({ ...snapshot, state: next })
    if (bridge) void bridge.act(action).catch(() => false)
  },
}

if (bridge) {
  document.documentElement.dataset.desktopShell = 'electron'
  bridge.onState(state => publish({ ...snapshot, state: state as DeskState, ready: true }))
  void bridge.get().then(value => {
    if (value) publish({ state: value.state as DeskState, self: value.self as DeskSelf, recent: Array.isArray(value.recent) ? value.recent as JarvisEvent[] : [], ready: true })
  }).catch(() => { /* the next desk:state notification carries the state */ })
} else if (typeof document !== 'undefined') publish(snapshot)

export const useDesk = (): DeskSnapshot => useSyncExternalStore(desk.subscribe, desk.getSnapshot)

/** The display after this one, so one button walks a window across every monitor. Undefined with a single display. */
export function nextDisplay(state: DeskState, current: number | null): number | undefined {
  const { displays } = state
  if (displays.length < 2) return undefined
  return displays[(displays.findIndex(display => display.id === current) + 1) % displays.length]?.id
}

/** The typed presentation intent every entry point uses: navigation, command palette and, once the Core emits it, the assistant. */
export interface PresentationIntent {
  moduleId: string
  action?: 'open' | 'focus' | 'close'
  presentationMode?: 'embedded' | 'expanded' | 'native' | 'widget'
  preferredDisplay?: number
  focusPolicy?: 'focus' | 'background'
  /** Size and placement hints for a window that does not exist yet. */
  context?: PanelHints
}
export const present = (intent: PresentationIntent): void => desk.act({ type: 'present', ...intent })
