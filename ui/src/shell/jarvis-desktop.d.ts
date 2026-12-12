import type { JarvisEvent } from '../protocol/events'

export type DesktopMode = 'HIDDEN' | 'OVERLAY_COMPACT' | 'OVERLAY_EXPANDED' | 'COMMAND_CENTER_WINDOWED' | 'COMMAND_CENTER_FULLSCREEN'

export type CoreConnectionState = 'connecting' | 'connected' | 'reconnecting' | 'disconnected' | 'auth-failure' | 'incompatible-version'

export interface JarvisCoreBridge {
  getState(): Promise<CoreConnectionState | null>
  /** Retained core.snapshot plus contiguous core.signal events for late-mounting windows. Optional so older fakes type-check. */
  getReplay?(): Promise<JarvisEvent[]>
  onState(callback: (state: CoreConnectionState) => void): () => void
  onEvent(callback: (event: JarvisEvent) => void): () => void
  /** Resolves with ok:false and a short error code; never throws. The Core token never reaches the renderer. */
  control(action: 'activate' | 'sleep'): Promise<{ ok: true } | { ok: false; error: string }>
  /** Operator control of one Core task; the Core refuses what the agent cannot do. Optional so older fakes type-check. */
  task?(action: TaskAction, taskId: string): Promise<{ ok: true } | { ok: false; error: string }>
  /** Switch the model routing mode for the next turn. Optional so older fakes type-check. */
  routingMode?(mode: string): Promise<{ ok: true } | { ok: false; error: string }>
  approval?(action: 'approve' | 'decline', approvalId: string): Promise<{ ok: true } | { ok: false; error: string }>
  /** Emergency stop and automation control; the automation id only for the per-automation actions. Optional so older fakes type-check. */
  plane?(action: PlaneAction, automationId?: string): Promise<{ ok: true } | { ok: false; error: string }>
}

export type PlaneAction = 'emergency.stop' | 'emergency.resume' | 'automations.pause' | 'automations.resume'
  | 'automation.pause' | 'automation.resume' | 'automation.run' | 'automation.delete'

export type TaskAction = 'approve' | 'cancel' | 'pause' | 'resume'

export interface DesktopSettings {
  launchAtLogin: boolean
  shortcuts: { action: 'toggleOverlay' | 'toggleCommandCenter' | 'toggleHud' | 'commandPalette' | 'recover'; accelerator: string; registered: boolean }[]
}

export interface DesktopSettingsBridge {
  get(): Promise<DesktopSettings | null>
  setLaunchAtLogin(value: boolean): Promise<DesktopSettings | null>
  onChanged(callback: (settings: DesktopSettings) => void): () => void
  onOpenRequested(callback: () => void): () => void
}

/** The desktop environment: one shared state and one typed action channel (desktop/src/desk.js validates every action). */
export interface DeskBridge {
  get(): Promise<{ state: unknown; self: unknown; recent?: unknown } | null>
  /** Resolves false when the main process rejects the action. */
  act(action: { type: string; [key: string]: unknown }): Promise<boolean>
  onState(callback: (state: unknown) => void): () => void
  onPalette(callback: () => void): () => void
}

export interface JarvisDesktopBridge {
  /** Initial snapshot; a newer onModeChanged notification takes precedence. */
  getMode(): Promise<DesktopMode | null>
  /** Fire-and-forget request, not native transition confirmation. */
  requestMode(mode: DesktopMode): void
  /** Native mode notifications. Dispose the subscription on renderer unmount. */
  onModeChanged(callback: (mode: DesktopMode) => void): () => void
  setOverlayInteractive(interactive: boolean): void
  moveOverlayTo(x: number, y: number): void
  /** The shell moves the companion with the cursor between 'start' and 'end'. */
  dragOverlay?(phase: 'start' | 'end'): void
  /** Optional so older harness fakes without a Core bridge still type-check. */
  core?: JarvisCoreBridge
  /** Optional so older harness fakes still type-check. */
  desk?: DeskBridge
  /** Desktop preferences only; shortcut accelerators are read-only. */
  settings?: DesktopSettingsBridge
  /** Guided setup and Configuration Center: named operations of the setup service, and its progress events. */
  setup?: {
    call(op: string, args?: Record<string, unknown>): Promise<{ ok: boolean; result?: unknown; error?: string; errors?: Record<string, string> }>
    onEvent(callback: (event: { event: string; [key: string]: unknown }) => void): () => void
  }
}

declare global {
  interface Window {
    /** Present only inside the Electron shell (see desktop/src/preload.js). Absent in the browser design-review harness. */
    jarvisDesktop?: JarvisDesktopBridge
  }
}
