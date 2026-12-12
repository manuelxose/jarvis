import { useEffect, useState } from 'react'
import type { AssistantState } from '../components/foundations/StatusIndicator'
import type { ApprovalPending, ApprovalResolved, AutomationsSnapshot, CommandOutput, ComputerControlStarted, ControlSnapshot, ConversationTurn, JarvisEvent, RecordsSnapshot, RoutingState, RuntimeStateEvent, TasksSnapshot, ToolCompleted, ToolFailed, ToolStarted, VisionObservation } from '../protocol/events'
import { foldOrbSignal, INITIAL_SIGNAL } from '../components/jarvis/orb/orbModel'
import { getLaunchEndpoint } from '../services/endpoint'
import { createSseTransport } from '../services/sse-transport'
import { createDesktopTransport } from '../services/desktop-transport'
import { createVisualCoreService, type VisualCoreService, type VisualCoreSource } from '../services/visual-core-service'
import { createVisualCoreFeed } from '../services/visual-core-feed'
import { HOST_HISTORY, hostSample, type HostSample } from '../services/host-metrics'
import { isActivity, type ActivityEvent } from '../desk/activity'

export type ConnectionStatus = 'connected' | 'connecting' | 'reconnecting' | 'disconnected' | 'auth-failure' | 'incompatible-version'

const STATUSES: readonly string[] = ['connected', 'connecting', 'reconnecting', 'disconnected', 'auth-failure', 'incompatible-version']
export interface JarvisEventsState {
  status: ConnectionStatus
  voiceState: AssistantState
  speaking: boolean
  /** Recent host samples, oldest first. */
  host: readonly HostSample[]
  /** Turn events heard by this window, oldest first. Real history: it survives a reconnect. */
  activity: readonly ActivityEvent[]
  /** Finished exchanges heard by this window, oldest first. */
  turns: readonly ConversationTurn[]
  /** Latest task scheduler snapshot from the Core; null until the first one arrives. */
  tasks: TasksSnapshot | null
  /** Routing mode and the last model decision; null until the Core publishes routing.state. */
  routing: RoutingState | null
  /** Spend, tool audit, remembered facts and busy processes; null until the Core publishes records.snapshot. */
  records: RecordsSnapshot | null
  /** The confirmation the Core is waiting for, or null; the last answer stays until the next question. */
  approval: { pending: ApprovalPending | null; last: ApprovalResolved | null }
  /** Commands Jarvis ran while this window listened, newest first, with their output so far (command.output). */
  commands: readonly CommandRun[]
  /** Emergency stop, tool registry, remote devices and procedures (control.snapshot); `halted` follows emergency.* at once. */
  control: {
    snapshot: ControlSnapshot | null; halted: boolean; holding: ComputerControlStarted | null; tools: readonly ToolRun[]; notices: readonly string[]
    /** The supervisor's own state and component health (runtime.state); null while disconnected: an old state never passes for live. */
    runtime: RuntimeStateEvent | null
    /** The last look of the visual tier (vision.observation): thumbnail, boxes read and the box it aimed at. Memory only. */
    vision: VisionObservation | null
  }
  /** Scheduled automations (automations.snapshot); null until the Core publishes one. */
  automations: AutomationsSnapshot | null
}
/** One gateway tool call this window saw, newest first. */
export interface ToolRun {
  readonly id: string
  readonly tool: string
  readonly origin: string
  readonly riskLevel: number
  readonly startedAt: number
  readonly status: string
  readonly ms: number | null
}
const TOOL_RUNS = 30

function foldTool(runs: readonly ToolRun[], event: ToolStarted | ToolCompleted | ToolFailed): readonly ToolRun[] {
  if (event.name === 'tool.started') {
    return [{ id: event.execution_id, tool: event.tool, origin: event.origin, riskLevel: event.risk_level, startedAt: event.ts, status: 'running', ms: null }, ...runs].slice(0, TOOL_RUNS)
  }
  return runs.map(run => (run.id === event.execution_id ? { ...run, status: event.status, ms: event.ms } : run))
}
export interface CommandRun {
  readonly runId: string
  readonly command: string
  readonly cwd: string
  readonly startedAt: number
  readonly lines: readonly string[]
  readonly done: boolean
  readonly exitCode: number | null
}
const COMMAND_RUNS = 5
const RUN_LINES = 200

function foldCommand(runs: readonly CommandRun[], event: CommandOutput): readonly CommandRun[] {
  const known = runs.find(run => run.runId === event.run_id)
  const run: CommandRun = known
    ? { ...known, lines: [...known.lines, ...event.lines].slice(-RUN_LINES), done: event.done, exitCode: event.exit_code }
    : { runId: event.run_id, command: event.command, cwd: event.cwd, startedAt: event.ts, lines: event.lines.slice(-RUN_LINES), done: event.done, exitCode: event.exit_code }
  return [run, ...runs.filter(other => other.runId !== event.run_id)].slice(0, COMMAND_RUNS)
}
export type JarvisEventsResult = JarvisEventsState & { core: VisualCoreSource }


function foldEvent(prev: JarvisEventsState, event: JarvisEvent): JarvisEventsState {
  if (isActivity(event)) return { ...prev, activity: [...prev.activity, event].slice(-200) }
  if (event.name === 'conversation.turn') return { ...prev, turns: [...prev.turns, event].slice(-20) }
  if (event.name === 'tasks.snapshot') return { ...prev, tasks: event }
  if (event.name === 'routing.state') return { ...prev, routing: event }
  if (event.name === 'records.snapshot') return { ...prev, records: event }
  if (event.name === 'automations.snapshot') return { ...prev, automations: event }
  if (event.name === 'control.snapshot') return { ...prev, control: { ...prev.control, snapshot: event, halted: event.halt.engaged } }
  if (event.name === 'emergency.stop' || event.name === 'emergency.released') {
    return { ...prev, control: { ...prev.control, halted: event.name === 'emergency.stop', holding: null } }
  }
  if (event.name === 'runtime.state') return { ...prev, control: { ...prev.control, runtime: event } }
  if (event.name === 'vision.observation') return { ...prev, control: { ...prev.control, vision: event } }
  if (event.name === 'computer.control_started') return { ...prev, control: { ...prev.control, holding: event } }
  if (event.name === 'computer.control_released') return { ...prev, control: { ...prev.control, holding: null } }
  if (event.name === 'tool.started' || event.name === 'tool.completed' || event.name === 'tool.failed') {
    return { ...prev, control: { ...prev.control, tools: foldTool(prev.control.tools, event) } }
  }
  if (event.name === 'notice.posted') return { ...prev, control: { ...prev.control, notices: [event.message, ...prev.control.notices].slice(0, 5) } }
  if (event.name === 'command.output') return { ...prev, commands: foldCommand(prev.commands, event) }
  if (event.name === 'approval.pending') return { ...prev, approval: { pending: event, last: null } }
  if (event.name === 'approval.resolved') {
    return { ...prev, approval: { pending: prev.approval.pending?.approval_id === event.approval_id ? null : prev.approval.pending, last: event } }
  }
  if (event.name === 'model.route') {
    const { mode, tier, order, reason } = event
    return prev.routing ? { ...prev, routing: { ...prev.routing, mode, last: { mode, tier, order, reason } } } : prev
  }
  const signal = foldOrbSignal({ state: prev.voiceState, speaking: prev.speaking }, event)
  // core.signal level telemetry arrives at 20-50 Hz: keep the same object so React skips the re-render.
  if (event.name !== 'system.metrics' && signal.state === prev.voiceState && signal.speaking === prev.speaking) return prev
  return {
    ...prev,
    voiceState: signal.state,
    speaking: signal.speaking,
    ...(event.name === 'system.metrics' && { host: [...prev.host, hostSample(event)].slice(-HOST_HISTORY) }),
  }
}

function applyStatus(prev: JarvisEventsState, status: ConnectionStatus): JarvisEventsState {
  if (prev.status === status) return prev
  const next = { ...prev, status }
  if (status !== 'connected') {
    next.voiceState = INITIAL_SIGNAL.state
    next.speaking = INITIAL_SIGNAL.speaking
    next.host = [] // old numbers must not pass for live ones
    next.approval = { pending: null, last: prev.approval.last } // a question nobody can answer now is not shown
    next.commands = prev.commands.filter(run => run.done) // how a running one ends is unknown from here
    next.control = { ...prev.control, runtime: null, vision: null }
  }
  return next
}

/** Live connection state, assistant state and system metrics: Electron Core bridge when present, else the browser SSE stream. */
export function useJarvisEvents(): JarvisEventsResult {
  const [state, setState] = useState<JarvisEventsState>(() => ({
    status: window.jarvisDesktop?.core ? 'connecting' : getLaunchEndpoint() ? 'connecting' : 'disconnected',
    voiceState: INITIAL_SIGNAL.state,
    speaking: INITIAL_SIGNAL.speaking,
    host: [],
    activity: [],
    turns: [],
    tasks: null,
    routing: null,
    records: null,
    approval: { pending: null, last: null },
    commands: [],
    control: { snapshot: null, halted: false, holding: null, tools: [], notices: [], runtime: null, vision: null },
    automations: null,
  }))
  // Standby profile: decorative CSS motion pauses while Jarvis rests. Measured on a 1748x1090 Command Center at 1.5x:
  // those animations alone took ~30 % of a core (opaque) to ~70 % (true-alpha), since each step recomposes the window.
  useEffect(() => {
    document.documentElement.toggleAttribute('data-standby', state.voiceState === 'idle')
  }, [state.voiceState])

  const [visualCore, setVisualCore] = useState<VisualCoreService>(() => createVisualCoreService())

  useEffect(() => {
    // StrictMode re-runs effects after cleanup disposed the service; never reuse a disposed one.
    const service = visualCore.getDiagnostics().disposed ? createVisualCoreService() : visualCore
    if (service !== visualCore) setVisualCore(service)
    const feed = createVisualCoreFeed(service)
    const core = window.jarvisDesktop?.core
    if (core) {
      const transport = createDesktopTransport(core)
      let active = true
      let lastStatus = ''
      const accept = (status: unknown) => {
        if (active && typeof status === 'string' && STATUSES.includes(status)) {
          if (status !== lastStatus) {
            feed.setStatus(status)
            if (status === 'connected') void feed.resync(core.getReplay?.() ?? null)
            lastStatus = status
          }
          setState((prev) => applyStatus(prev, status as ConnectionStatus))
        }
      }
      const offState = transport.onState(accept)
      const offEvent = transport.subscribe((event) => {
        feed.accept(event)
        // Events are only trusted while the bridge reports connected.
        setState((prev) => (prev.status === 'connected' ? foldEvent(prev, event) : prev))
      })
      void transport.getState().then(accept).catch(() => accept('disconnected'))
      return () => {
        active = false
        offState()
        offEvent()
        feed.dispose()
      }
    }

    const target = getLaunchEndpoint()
    if (!target) {
      feed.dispose()
      return
    }
    const transport = createSseTransport(target.url, target.token)
    const started = Date.now()
    let hasConnected = false
    let lastFeedStatus = ''
    const setFeedStatus = (status: string) => {
      if (status === lastFeedStatus) return
      lastFeedStatus = status
      feed.setStatus(status)
    }

    const unsubscribe = transport.subscribe((event: JarvisEvent) => {
      setFeedStatus('connected')
      feed.accept(event)
      setState((prev) => foldEvent(applyStatus(prev, 'connected'), event))
    })
    const poll = setInterval(() => {
      if (transport.connected) hasConnected = true
      const status = transport.connected ? 'connected' : hasConnected || Date.now() - started >= 3000 ? 'disconnected' : 'connecting'
      setFeedStatus(status)
      setState((prev) => applyStatus(prev, status))
    }, 500)

    return () => {
      clearInterval(poll)
      unsubscribe()
      transport.close()
      feed.dispose()
    }
  }, [])

  return { ...state, core: visualCore }
}
