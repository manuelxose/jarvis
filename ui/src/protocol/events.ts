/**
 * Jarvis UI Bridge — typed event contract.
 *
 * Mirrors `src/jarvis/observability/event_hub.py::SCHEMAS` field-for-field.
 * This file is the frontend half of that contract; it must be updated
 * whenever SCHEMAS changes. The live transport is SSE, implemented in
 * services/sse-transport.ts (see docs/architecture/frontend-architecture.md,
 * "Jarvis UI Bridge").
 */

export interface JarvisEventEnvelope {
  readonly v: 1
  readonly ts: number
  readonly mono_ms: number
}

export interface ActivationStarted extends JarvisEventEnvelope {
  readonly name: 'activation.started'
  readonly source: string
}

export interface ActivationCancelled extends JarvisEventEnvelope {
  readonly name: 'activation.cancelled'
  readonly reason: string
}

export interface ActivationConfirmed extends JarvisEventEnvelope {
  readonly name: 'activation.confirmed'
  readonly source: string
  readonly confidence?: number | null
}

export interface StartupProgress extends JarvisEventEnvelope {
  readonly name: 'startup.progress'
  readonly phase: string
}

export interface StartupCompleted extends JarvisEventEnvelope {
  readonly name: 'startup.completed'
  readonly welcome_source: string
  readonly timings_ms: Record<string, number>
}

export interface StartupDegraded extends JarvisEventEnvelope {
  readonly name: 'startup.degraded'
  readonly issues: readonly string[]
  readonly phase: string
}

export interface VoiceState extends JarvisEventEnvelope {
  readonly name: 'voice.state'
  readonly state: string
  readonly reason: string
}

export interface VoiceLoading extends JarvisEventEnvelope {
  readonly name: 'voice.loading'
  readonly reason: string
}

export interface VoiceReady extends JarvisEventEnvelope {
  readonly name: 'voice.ready'
  readonly load_ms?: number | null
}

export interface VoiceEvicted extends JarvisEventEnvelope {
  readonly name: 'voice.evicted'
  readonly reason: string
}

export interface SpeechStarted extends JarvisEventEnvelope {
  readonly name: 'speech.started'
  readonly trace_id: string
  readonly source: 'live' | 'cache'
}

export interface SpeechCompleted extends JarvisEventEnvelope {
  readonly name: 'speech.completed'
  readonly trace_id: string
  readonly cancelled: boolean
}

export interface AgentStarted extends JarvisEventEnvelope {
  readonly name: 'agent.started'
  readonly trace_id: string
  readonly route: string
}

export interface AgentProgress extends JarvisEventEnvelope {
  readonly name: 'agent.progress'
  readonly trace_id: string
  readonly detail: string
}

export interface AgentCompleted extends JarvisEventEnvelope {
  readonly name: 'agent.completed'
  readonly trace_id: string
  readonly route: string
  readonly ok: boolean
  readonly elapsed_ms: number
}

export interface CommandExecuted extends JarvisEventEnvelope {
  readonly name: 'command.executed'
  readonly trace_id: string
  readonly tool: string
  readonly ok: boolean
  readonly elapsed_ms: number
}

export interface TurnCost extends JarvisEventEnvelope {
  readonly name: 'turn.cost'
  readonly trace_id: string
  readonly route: string
  readonly entries: readonly Record<string, unknown>[]
  readonly total_usd: number
}

/** One finished exchange, as said and as answered; `provider` is the model that answered, or the route. */
export interface ConversationTurn extends JarvisEventEnvelope {
  readonly name: 'conversation.turn'
  readonly trace_id: string
  readonly route: string
  readonly said: string
  readonly reply: string
  readonly provider: string
}

/** What one specialist agent can really do on this PC, probed by the Core. */
export interface AgentCapability {
  readonly name: string
  readonly label: string
  readonly available: boolean
  readonly reason: string
  readonly billing: 'subscription_cli' | 'api' | 'local' | 'unavailable'
  readonly cloud: boolean
  readonly writes: boolean
  readonly can_pause: boolean
  readonly can_resume: boolean
}

export type TaskState = 'queued' | 'preparing' | 'running' | 'waiting_approval' | 'paused' | 'completed' | 'failed' | 'cancelled' | 'recovering'

export interface TaskRecord {
  readonly task_id: string
  readonly request: string
  readonly agent: string
  readonly provider: string
  readonly project: string
  readonly scope: 'read_only' | 'workspace_write'
  readonly state: TaskState
  readonly location: string
  readonly depends_on: readonly string[]
  readonly created_at: number
  readonly started_at: number | null
  readonly finished_at: number | null
  readonly progress: string
  readonly cancel_requested: boolean
  readonly result: string
  readonly error: string
  readonly usage: Record<string, unknown>
}

/** The Core's task scheduler: every agent's capability and the 20 most recent tasks, newest first. */
export interface TasksSnapshot extends JarvisEventEnvelope {
  readonly name: 'tasks.snapshot'
  readonly agents: readonly AgentCapability[]
  readonly tasks: readonly TaskRecord[]
}

/** One conversational turn's model routing decision: mode, tier and provider order, never the words. */
export interface ModelRoute extends JarvisEventEnvelope {
  readonly name: 'model.route'
  readonly trace_id: string
  readonly mode: string
  readonly tier: string
  readonly order: readonly string[]
  readonly reason: string
}

/** The routing mode, every mode the Core offers, its providers by tier, and the last decision. */
export interface RoutingState extends JarvisEventEnvelope {
  readonly name: 'routing.state'
  readonly mode: string
  readonly modes: readonly { readonly id: string; readonly label: string }[]
  readonly roles: Record<string, readonly string[]>
  readonly last: { readonly mode: string; readonly tier: string; readonly order: readonly string[]; readonly reason: string } | null
}

export interface ProcessRow { readonly pid: number; readonly name: string; readonly cpu_percent: number | null; readonly rss: number }

/** A run_command's output while it runs, in batches; the first has no lines, the last has done and exit_code. */
export interface CommandOutput extends JarvisEventEnvelope {
  readonly name: 'command.output'
  readonly run_id: string
  readonly command: string
  readonly cwd: string
  readonly lines: readonly string[]
  readonly done: boolean
  /** Null while running, and when the command was killed (timeout or cancelled). */
  readonly exit_code: number | null
}

/** A risky tool waits for the owner's yes, by voice or from the Command Center, until expires_at (epoch seconds). */
export interface ApprovalPending extends JarvisEventEnvelope {
  readonly name: 'approval.pending'
  readonly approval_id: string
  readonly tool: string
  readonly description: string
  readonly expires_at: number
}

export interface ApprovalResolved extends JarvisEventEnvelope {
  readonly name: 'approval.resolved'
  readonly approval_id: string
  readonly approved: boolean
  readonly via: 'voice' | 'window' | 'timeout' | 'cancelled'
}

/** Command Center records the Core keeps on disk, sent every ~10 s while an interface listens. */
export interface RecordsSnapshot extends JarvisEventEnvelope {
  readonly name: 'records.snapshot'
  readonly usage: {
    readonly date: string
    readonly spent_usd: number
    readonly by_provider: Record<string, number>
    readonly max_daily_usd: number
    readonly rates: Record<string, { readonly input: number; readonly output: number; readonly character: number }>
  }
  readonly audit: {
    readonly total_bytes: number
    readonly entries: readonly {
      readonly ts: number | null; readonly tool: string; readonly risk: string; readonly origin: string
      readonly decision: string; readonly outcome: string; readonly ms: number | null; readonly args: string
    }[]
  }
  readonly memory: {
    readonly available: boolean
    readonly counts: Record<string, number>
    readonly facts: readonly { readonly id: number; readonly tier: string; readonly category: string; readonly content: string; readonly source: string; readonly created_at: number; readonly last_used: number }[]
  }
  readonly processes: { readonly warming: boolean; readonly count: number; readonly cores: number; readonly by_cpu: readonly ProcessRow[]; readonly by_memory: readonly ProcessRow[] }
  readonly windows: { readonly available: boolean; readonly foreground: string; readonly count: number; readonly apps: readonly { readonly process: string; readonly titles: readonly string[] }[] }
  readonly development: {
    readonly root: string
    readonly vscode_folders: readonly string[]
    readonly tools: readonly { readonly name: string; readonly processes: number }[]
    /** When `git status` last ran (it runs every five minutes on the five most active repositories); 0 before. */
    readonly status_at: number
    /** Claude Code and Codex sessions of the last days on this computer: where they ran, never what was said. */
    /** Absent from Cores older than the Terminals module. */
    readonly terminals?: {
      readonly commands: readonly { readonly command: string; readonly cwd: string; readonly exit_code: number | null; readonly at: number | null; readonly output: string }[]
      readonly windows: readonly { readonly app: string; readonly titles: readonly string[] }[]
    }
    readonly agent_sessions: { readonly days?: number; readonly tools?: Record<string, { readonly available: boolean; readonly recent: number; readonly sessions: readonly AgentSession[] }> }
    readonly repositories: readonly {
      readonly name: string; readonly path: string; readonly branch: string; readonly detached: boolean; readonly last_activity: number
      readonly status: GitStatus | null
    }[]
  }
}

export interface AgentSession {
  readonly project: string; readonly cwd: string; readonly branch: string | null; readonly version: string | null
  readonly via: string | null; readonly started: string | null; readonly last_activity: number; readonly bytes: number
  /** Written to in the last two minutes. Absent from older Cores. */
  readonly active?: boolean
  /** Tokens so far (input includes cached), model, and for Codex how full its context is; null before the first reply. */
  readonly usage?: {
    readonly input: number; readonly cached: number; readonly cache_write: number; readonly output: number
    readonly replies: number; readonly model: string | null; readonly context_percent: number | null
  } | null
}

export type GitStatus =
  | { readonly changed: number; readonly untracked: number; readonly conflicts: number; readonly ahead: number | null; readonly behind: number | null; readonly upstream: string | null }
  | { readonly error: string }

export interface SystemMetrics extends JarvisEventEnvelope {
  readonly name: 'system.metrics'
  readonly cpu_percent: number
  readonly ram_percent: number
  readonly gpu: Record<string, unknown> | null
  /** Per-core load, memory, disk and network; parsed defensively by services/host-metrics. */
  readonly host?: Record<string, unknown>
}

export interface CoreLevelSample {
  readonly level: number
  readonly peak: number
  readonly age_ms: number
}

/** Session-sequenced visual-core signal; kind-specific fields are optional here and validated by the visual-core normalizer. */
export interface CoreSignal extends JarvisEventEnvelope {
  readonly name: 'core.signal'
  readonly session: string
  readonly generation: number
  readonly seq: number
  readonly age_ms: number
  readonly kind: string
  readonly turn?: string
  readonly ok?: boolean
  readonly playback?: string
  readonly confirmed?: boolean
  readonly latency_ms?: number | null
  readonly outcome?: string
  readonly active?: boolean
  readonly level?: number
  readonly peak?: number
}

export interface CoreSnapshot extends JarvisEventEnvelope {
  readonly name: 'core.snapshot'
  readonly session: string
  readonly generation: number
  readonly watermark: number
  readonly age_ms: number
  readonly facts: Record<string, unknown>
  readonly fences: Record<string, unknown>
  readonly replaces_session?: string | null
  readonly output?: CoreLevelSample | null
  readonly microphone?: CoreLevelSample | null
  readonly candidate?: { readonly id: string; readonly remaining_ms: number } | null
  readonly success_remaining_ms?: number
  readonly error_remaining_ms?: number
}

/** One gateway tool call began. Arguments never travel: only what ran, at which risk level (1-4) and for whom. */
export interface ToolStarted extends JarvisEventEnvelope {
  readonly name: 'tool.started'
  readonly execution_id: string
  readonly tool: string
  readonly risk_level: number
  readonly origin: string
  readonly provider?: string
  readonly category?: string
  readonly foreground?: boolean
}

export interface ToolCompleted extends JarvisEventEnvelope {
  readonly name: 'tool.completed'
  readonly execution_id: string
  readonly tool: string
  readonly status: string
  readonly ms: number
  readonly origin?: string
  readonly risk_level?: number
  readonly verified?: boolean
}

export interface ToolFailed extends JarvisEventEnvelope {
  readonly name: 'tool.failed'
  readonly execution_id: string
  readonly tool: string
  readonly status: string
  readonly ms: number
  readonly origin?: string
  readonly risk_level?: number
  readonly error?: string
}

/** Jarvis took the interactive mouse or keyboard for one action on `app`. */
export interface ComputerControlStarted extends JarvisEventEnvelope {
  readonly name: 'computer.control_started'
  readonly app: string
  readonly action: string
}

export interface ComputerControlReleased extends JarvisEventEnvelope {
  readonly name: 'computer.control_released'
  readonly app: string
  readonly action: string
}

/** One look at a window by the visual tier: a thumbnail, the text boxes found and the box it aimed at (window pixels). */
export interface VisionObservation extends JarvisEventEnvelope {
  readonly name: 'vision.observation'
  readonly observation_id: string
  readonly window: string
  readonly action: string
  readonly mechanism: string
  readonly outcome: string
  readonly size: readonly number[]
  readonly target: readonly number[] | null
  readonly elements: readonly (readonly number[])[]
  readonly image: string
}

export interface AutomationTriggered extends JarvisEventEnvelope {
  readonly name: 'automation.triggered'
  readonly automation_id: string
  readonly automation: string
  readonly run_id: string
}

export interface AutomationCompleted extends JarvisEventEnvelope {
  readonly name: 'automation.completed'
  readonly automation_id: string
  readonly automation: string
  readonly run_id: string
  readonly detail: string
}

export interface AutomationFailed extends JarvisEventEnvelope {
  readonly name: 'automation.failed'
  readonly automation_id: string
  readonly automation: string
  readonly run_id: string
  readonly detail: string
}

export interface AutomationRun {
  readonly run_id: string
  readonly started_at: number | null
  readonly finished_at: number | null
  readonly status: string
  readonly detail: string
}

export interface AutomationRecord {
  readonly automation_id: string
  readonly name: string
  readonly description: string
  readonly enabled: boolean
  readonly trigger_text: string
  readonly tools: readonly string[]
  readonly last_run_at: number | null
  readonly last_status: string
  readonly last_detail: string
  readonly next_run_at: number | null
  readonly run_count: number
  readonly running: boolean
  readonly history: readonly AutomationRun[]
}

/** Every scheduled automation of the Core (SQLite, survives restarts) and whether dispatch is paused. */
export interface AutomationsSnapshot extends JarvisEventEnvelope {
  readonly name: 'automations.snapshot'
  readonly automations: readonly AutomationRecord[]
  readonly paused: boolean
}

/** The emergency stop fired: what it cancelled, and what it could not stop. */
export interface EmergencyStop extends JarvisEventEnvelope {
  readonly name: 'emergency.stop'
  readonly reason: string
  readonly source: string
  readonly cancelled: { readonly operations: number; readonly automations: number; readonly tasks: number }
  readonly uninterruptible: readonly string[]
}

export interface EmergencyReleased extends JarvisEventEnvelope {
  readonly name: 'emergency.released'
  readonly source: string
}

export interface ToolDefinition {
  readonly id: string
  readonly description: string
  readonly provider: string
  readonly category: string
  readonly riskLevel: number
  readonly foreground: boolean
  readonly availability: boolean
}

export interface RemoteDevice {
  readonly device_id: string
  readonly name: string
  readonly scopes: readonly string[]
  readonly expires_at: number
  readonly revoked: boolean
  readonly last_seen: number | null
}

/** The control plane every few seconds: emergency stop, the tool registry, computer-use providers, remote devices, procedures. */
export interface ControlSnapshot extends JarvisEventEnvelope {
  readonly name: 'control.snapshot'
  readonly halt: { readonly engaged: boolean; readonly reason: string; readonly since: number }
  readonly tools: readonly ToolDefinition[]
  readonly computer: { readonly provider: string; readonly available: boolean; readonly detail: string; readonly browser_running: boolean }
  readonly remote: { readonly enabled: boolean; readonly devices: readonly RemoteDevice[] }
  readonly procedures: readonly { readonly name: string; readonly steps: number; readonly runs: number }[]
}

/** A paired device asked for a tool; `decision` is `executed`, `refused` or the reason it was turned away. */
export interface RemoteRequest extends JarvisEventEnvelope {
  readonly name: 'remote.request'
  readonly device: string
  readonly tool: string
  readonly decision: string
}

/** Something Jarvis told the owner (a reminder, an alert, a failed automation). */
export interface NoticePosted extends JarvisEventEnvelope {
  readonly name: 'notice.posted'
  readonly message: string
}

export type RuntimeStateName = 'OFFLINE' | 'STARTING' | 'READY' | 'DEGRADED' | 'EXECUTING' | 'PAUSED' | 'EMERGENCY_STOP' | 'RECOVERING' | 'SHUTTING_DOWN'

export interface RuntimeComponent {
  readonly status: 'ok' | 'degraded' | 'down' | 'off' | 'paused'
  readonly detail: string
  readonly critical: boolean
}

/** What the gateway is executing right now, taken from its own tool.* and automation.* events. */
export interface RuntimeActivity {
  readonly session: string
  readonly agent_tasks: readonly string[]
  readonly tool?: { readonly execution_id: string; readonly tool: string; readonly provider: string; readonly category: string; readonly origin: string; readonly foreground: boolean }
  readonly automation?: { readonly id: string; readonly name: string }
  readonly last?: { readonly tool: string; readonly status: string; readonly ms: number; readonly verified: boolean }
}

/** The supervisor's explicit state, derived in the daemon from its subsystems; OFFLINE is only ever set client-side. */
export interface RuntimeStateEvent extends JarvisEventEnvelope {
  readonly name: 'runtime.state'
  readonly state: RuntimeStateName
  readonly since: number
  readonly faults: readonly string[]
  readonly components: Readonly<Record<string, RuntimeComponent>>
  readonly activity: RuntimeActivity
}

/** Discriminated union over every event `name` the Python EventHub can publish. */
export type JarvisEvent =
  | ActivationStarted
  | ActivationCancelled
  | ActivationConfirmed
  | StartupProgress
  | StartupCompleted
  | StartupDegraded
  | VoiceState
  | VoiceLoading
  | VoiceReady
  | VoiceEvicted
  | SpeechStarted
  | SpeechCompleted
  | AgentStarted
  | AgentProgress
  | AgentCompleted
  | CommandExecuted
  | TurnCost
  | ConversationTurn
  | TasksSnapshot
  | ModelRoute
  | RoutingState
  | RecordsSnapshot
  | ApprovalPending
  | ApprovalResolved
  | CommandOutput
  | ToolStarted
  | ToolCompleted
  | ToolFailed
  | ComputerControlStarted
  | ComputerControlReleased
  | VisionObservation
  | AutomationTriggered
  | AutomationCompleted
  | AutomationFailed
  | AutomationsSnapshot
  | EmergencyStop
  | EmergencyReleased
  | ControlSnapshot
  | RemoteRequest
  | NoticePosted
  | RuntimeStateEvent
  | CoreSignal
  | CoreSnapshot
  | SystemMetrics

/** Every event `name` exactly once; plain data so non-React code can validate incoming frames. */
export const JARVIS_EVENT_NAMES = [
  'activation.started',
  'activation.cancelled',
  'activation.confirmed',
  'startup.progress',
  'startup.completed',
  'startup.degraded',
  'voice.state',
  'voice.loading',
  'voice.ready',
  'voice.evicted',
  'speech.started',
  'speech.completed',
  'agent.started',
  'agent.progress',
  'agent.completed',
  'command.executed',
  'turn.cost',
  'conversation.turn',
  'tasks.snapshot',
  'model.route',
  'routing.state',
  'records.snapshot',
  'approval.pending',
  'approval.resolved',
  'command.output',
  'tool.started',
  'tool.completed',
  'tool.failed',
  'computer.control_started',
  'computer.control_released',
  'vision.observation',
  'automation.triggered',
  'automation.completed',
  'automation.failed',
  'automations.snapshot',
  'emergency.stop',
  'emergency.released',
  'control.snapshot',
  'remote.request',
  'notice.posted',
  'runtime.state',
  'core.signal',
  'core.snapshot',
  'system.metrics',
] as const satisfies readonly JarvisEvent['name'][]

/**
 * Transport boundary between Jarvis Core (Python) and Jarvis Frontend (React).
 * The live implementation is services/sse-transport.ts (token-protected SSE on
 * 127.0.0.1). Components must depend on this interface, never on a concrete
 * transport.
 */
export interface JarvisEventTransport {
  subscribe(listener: (event: JarvisEvent) => void): () => void
  readonly connected: boolean
}
