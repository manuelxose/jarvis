/**
 * The module registry. Navigation, the command palette, the right rail, detached windows, workspaces and the
 * roadmap status table are all generated from this list: a new module is one entry here.
 * See docs/architecture/holographic-desktop.md ("Adding a module").
 */
import { useMemo, type ReactNode } from 'react'
import { useJarvisEvents, type ConnectionStatus, type JarvisEventsState } from '../app/useJarvisEvents'
import { EmptyState } from '../components/data/EmptyState'
import { CoreLog } from '../components/jarvis/CoreLog'
import { ClockPanel, GraphicsPanel } from '../components/jarvis/hud/HostPanels'
import type { HudIconName } from '../components/jarvis/hud/HudIcon'
import { VoicePanel } from '../components/jarvis/hud/VoicePanel'
import { Panel } from '../components/layout/Panel'
import { ConversationWorkspace } from '../features/command-center/workspaces/ConversationWorkspace'
import { OverviewWorkspace } from '../features/command-center/workspaces/OverviewWorkspace'
import { SettingsWorkspace } from '../features/command-center/workspaces/SettingsWorkspace'
import type { HostSample } from '../services/host-metrics'
import type { ConversationTurn, RecordsSnapshot, RoutingState, TasksSnapshot } from '../protocol/events'
import type { VisualCoreSource } from '../services/visual-core-service'
import { isActivity, mergeActivity, type ActivityEvent } from './activity'
import { AgentsModule, ControlModule, SystemModule } from './ActivityModules'
import { AppearanceModule } from './AppearanceModule'
import { present, useDesk, type PanelHints } from './desk-store'
import { DesktopModule } from './DesktopModule'
import { AuditModule, CodingAgentsModule, DevelopmentModule, MemoryModule, NoticesModule, ProcessesModule, TerminalsModule, UsageModule, WindowsModule } from './RecordsModules'
import { RoutingModule } from './RoutingModule'
import { SetupModule } from './setup/SetupModule'
import { TasksModule } from './TasksModule'
import { AutomationsModule, ComputerControlModule } from './ControlPlaneModules'

export type ImplementationStatus = 'FUNCTIONAL' | 'PARTIALLY_FUNCTIONAL' | 'PLANNED' | 'BLOCKED' | 'UNSUPPORTED'
export type PresentationMode = 'embedded' | 'native' | 'widget'

export interface ModuleContext {
  core: VisualCoreSource
  host: readonly HostSample[]
  status: ConnectionStatus
  /** Turn events of this desktop session, oldest first. */
  activity: readonly ActivityEvent[]
  /** Exchanges this window heard (conversation.turn), oldest first. */
  turns: readonly ConversationTurn[]
  /** Latest task scheduler snapshot (tasks.snapshot), or null before the Core sends one. */
  tasks: TasksSnapshot | null
  /** Routing mode and last model decision (routing.state, model.route), or null before the Core sends one. */
  routing: RoutingState | null
  /** Spend, tool audit, remembered facts and busy processes (records.snapshot), or null before the Core sends one. */
  records: RecordsSnapshot | null
  /** The confirmation the Core is waiting for (approval.pending) and the last answer. */
  approval: JarvisEventsState['approval']
  /** Commands Jarvis ran while this window listened, with their output as it came (command.output). */
  commands: JarvisEventsState['commands']
  /** Emergency stop, tool registry, remote devices, procedures and live tool calls (control.snapshot, tool.*, emergency.*). */
  control: JarvisEventsState['control']
  /** Scheduled automations (automations.snapshot), or null before the Core sends one. */
  automations: JarvisEventsState['automations']
}

export interface ModuleDefinition {
  id: string
  name: string
  description: string
  icon: HudIconName
  category: 'Core' | 'Operations' | 'Environment' | 'Instrument'
  /** embedded: the centre of the Command Center. native: its own window. widget: the right rail. */
  presentationModes: readonly PresentationMode[]
  minimumWindowSize: readonly [number, number]
  preferredWindowSize: readonly [number, number]
  /** What the module can do beyond drawing. Empty for every module today: the interface is read-only towards the system. */
  permissions: readonly string[]
  /** Core events or shell services it needs to show anything. */
  serviceDependencies: readonly string[]
  implementationStatus: ImplementationStatus
  /** What is real today and what is missing, in one or two sentences. Shown to the user. */
  statusNote: string
  /** Where docs/roadmap.md covers it, or why it is outside. */
  roadmap: string
  /** Listed in the Command Center navigation. */
  nav: boolean
  render: (context: ModuleContext) => ReactNode
}

const WINDOW = [320, 240] as const

function Unavailable({ id }: { id: string }) {
  const module = moduleById(id)!
  return <Panel title={module.name}><EmptyState title={STATUS_LABEL[module.implementationStatus]} description={module.statusNote} /></Panel>
}

export const STATUS_LABEL: Record<ImplementationStatus, string> = {
  FUNCTIONAL: 'Functional', PARTIALLY_FUNCTIONAL: 'Partly functional', PLANNED: 'Planned', BLOCKED: 'Blocked', UNSUPPORTED: 'Not supported',
}

export const MODULES: readonly ModuleDefinition[] = [
  {
    id: 'overview', name: 'Overview', description: 'The reactor, the state of Jarvis Core and this computer.', icon: 'overview', category: 'Core',
    presentationModes: ['embedded'], minimumWindowSize: [900, 560], preferredWindowSize: [1280, 800], permissions: [],
    serviceDependencies: ['core.snapshot', 'core.signal', 'system.metrics'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live: reactor state, startup sequence, host metrics and voice levels come from Jarvis Core.', roadmap: '§1 Interface (done)', nav: true,
    render: ({ core, host }) => <OverviewWorkspace core={core} host={host} />,
  },
  {
    id: 'conversation', name: 'Conversation', description: 'What was said in each turn.', icon: 'conversation', category: 'Core',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 640], permissions: [],
    serviceDependencies: ['conversation.turn'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live exchanges heard by this window since it opened, with the model that answered. Older conversations live in the Core memory, which has no read API yet.', roadmap: '§2 Live data: transcript event', nav: true,
    render: ({ turns }) => <ConversationWorkspace turns={turns} />,
  },
  {
    id: 'memory', name: 'Memory', description: 'What Jarvis remembers.', icon: 'memory', category: 'Core',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 640], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live from the Core memory (SQLite): the facts and preferences it keeps (say «recuerda que…») and how many turns it holds. Read-only: correcting or forgetting from this window is not built.', roadmap: '§2 Live data: memory read API', nav: true,
    render: ({ records }) => <MemoryModule records={records} />,
  },
  {
    id: 'usage', name: 'Usage', description: 'Cloud model spend today, by provider, against the daily cap.', icon: 'system', category: 'Core',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 420], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live from the Core spend ledger, the one that stops cloud calls at the daily cap. Costs are estimates from token counts and the configured prices; there is no history before today.', roadmap: '§8.4 Provider usage and costs', nav: true,
    render: ({ records }) => <UsageModule records={records} />,
  },
  {
    id: 'audit', name: 'Audit', description: 'Every tool decision the Core gateway made, newest first.', icon: 'control', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 640], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live from the Core audit log (audit.jsonl), across sessions: the last 40 decisions with their risk, who asked and the result. Read-only.', roadmap: '§8.4 Activity and audit history', nav: true,
    render: ({ records }) => <AuditModule records={records} />,
  },
  {
    id: 'processes', name: 'Processes', description: 'The busiest and largest processes of this computer.', icon: 'system', category: 'Operations',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 560], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live: measured by the Core every 10 s. Read-only: ending a process from here is not built.', roadmap: '§8.4 Running processes', nav: true,
    render: ({ records }) => <ProcessesModule records={records} />,
  },
  {
    id: 'system', name: 'System', description: 'Processor, memory, network, storage and graphics of this computer.', icon: 'system', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [300, 420], preferredWindowSize: [420, 860], permissions: [],
    serviceDependencies: ['system.metrics'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live: every number is measured by Jarvis Core on this computer. Read-only.', roadmap: '§2 Live data: system.metrics history', nav: true,
    render: ({ host }) => <SystemModule host={host} />,
  },
  {
    id: 'agents', name: 'Agents', description: 'Turns handled by the Core, by route, with duration, tools and cost.', icon: 'agents', category: 'Operations',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 620], permissions: [],
    serviceDependencies: ['agent.started', 'agent.progress', 'agent.completed', 'turn.cost'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live runs from the Core events of this session. Missing: starting, pausing or cancelling a run, and history across sessions.', roadmap: '§2 Live data: agent activity', nav: true,
    render: ({ activity }) => <AgentsModule activity={activity} />,
  },
  {
    id: 'hermes', name: 'Hermes', description: 'Turns the Core routed to the Hermes agent.', icon: 'hermes', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 620], permissions: [],
    serviceDependencies: ['agent.* with route hermes'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live Hermes runs, read-only. Missing: Hermes sessions, memory, skills and toolsets, which the Core does not publish.', roadmap: 'Not in the roadmap; uses §2 agent activity', nav: true,
    render: ({ activity }) => <AgentsModule activity={activity} route="hermes" />,
  },
  {
    id: 'intelligence', name: 'Intelligence', description: 'Routing mode, who answers each tier and the last model decision.', icon: 'agents', category: 'Core',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [440, 420], permissions: ['change the model routing mode'],
    serviceDependencies: ['routing.state', 'model.route', '/control routing.mode'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live from the Core: switching a mode applies from the next turn without a restart and is kept across restarts; also by voice («modo máxima inteligencia»).', roadmap: 'R09 Tiered model routing', nav: true,
    render: ({ routing }) => <RoutingModule routing={routing} />,
  },
  {
    id: 'control', name: 'Control', description: 'Tools Jarvis executed on this computer and how they are authorised.', icon: 'control', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 620], permissions: [],
    serviceDependencies: ['command.executed', 'approval.pending', 'approval.resolved', '/control approval.*'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live list of executed tools, and the confirmation the Core is waiting for: answer it here or by voice, before it expires. Authorisation, confirmation and audit live in the Core tool gateway; this window can only answer the question the Core asked, by its one-use id.', roadmap: '§8.4 Permissions and approvals; docs/desktop-control.md', nav: true,
    render: ({ activity, approval }) => <ControlModule activity={activity} approval={approval} />,
  },
  {
    id: 'development', name: 'Development', description: 'Repositories, builds and tests.', icon: 'development', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 640], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live from the Core: repositories in the workspace and VS Code folders (branch and last activity every minute, git status of the five most active every five minutes) and which development tools are running. Read-only. Missing: builds, tests and folders inside WSL; command output is in Terminals.', roadmap: '§8.4 Development projects, Git repositories, VS Code', nav: true,
    render: ({ records }) => <DevelopmentModule records={records} />,
  },
  {
    id: 'terminals', name: 'Terminals', description: 'Commands Jarvis ran with their output, and the terminal windows open now.', icon: 'development', category: 'Operations',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 620], permissions: [],
    serviceDependencies: ['command.output', 'records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live from the Core: a command Jarvis is running, with its output as it comes (every half second); the last ten it ran, with exit code and the last 40 lines; and the terminal windows open, every 10 s. Lines that look like a credential are hidden. Terminals Jarvis did not start show only their title: their output cannot be read from outside.', roadmap: '§8.4 Terminals', nav: true,
    render: ({ records, commands }) => <TerminalsModule records={records} runs={commands} />,
  },
  {
    id: 'remote', name: 'Remote', description: 'The remote execution node (the VPS).', icon: 'system', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 360], permissions: [],
    serviceDependencies: ['none: no remote node is configured'], implementationStatus: 'PLANNED',
    statusNote: 'No remote node is connected. The contract for one (jobs, cancellation, an audit that keeps hashes and never the prompt) is implemented and tested on this computer only, in remote_contract.py; nothing opens a connection to the VPS. Connecting it, or deploying anything there, waits for your authorisation.', roadmap: '§8.4 Remote infrastructure', nav: true,
    render: () => <Unavailable id="remote" />,
  },
  {
    id: 'coding', name: 'Coding agents', description: 'Claude Code and Codex sessions on this computer.', icon: 'development', category: 'Operations',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [480, 600], permissions: [],
    serviceDependencies: ['records.snapshot', 'tasks.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live from the session files Claude Code and Codex keep on this computer (last 7 days), every 20 s: project, branch, version, whether it is working now, its model and the tokens it used (and for Codex how full its context is), never what was said. Jarvis delegates work to them in Tasks. Not shown: money, since tokens are not billed per token on a subscription, and what a session is doing.', roadmap: '§8.4 Codex, Claude Code', nav: true,
    render: ({ records }) => <CodingAgentsModule records={records} />,
  },
  {
    id: 'notices', name: 'Notices', description: 'What needs your attention: approvals, failures, limits, conflicts.', icon: 'control', category: 'Core',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [440, 520], permissions: [],
    serviceDependencies: ['tasks.snapshot', 'records.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Worked out live from what the Core sends: tasks waiting for approval, failed or finished in the last day, the spend limit, Git conflicts and a lost Core. Not kept: a notice goes once its cause does. No desktop pop-ups.', roadmap: '§8.4 Notifications', nav: true,
    render: ({ status, tasks, records, approval, control }) => <NoticesModule connected={status === 'connected'} tasks={tasks} records={records} pending={approval.pending} halted={control.halted} onOpen={id => show(id)} />,
  },
  {
    id: 'windows', name: 'Windows', description: 'Applications and windows open on this desktop.', icon: 'desktop', category: 'Environment',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 560], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live: the visible windows of this desktop and the one in front, every 10 s. Read-only here; Jarvis brings a window forward or closes an app by voice.', roadmap: '§8.4 Applications and windows', nav: true,
    render: ({ records }) => <WindowsModule records={records} />,
  },
  {
    id: 'media', name: 'Media', description: 'Playback and audio devices.', icon: 'media', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 420], permissions: [],
    serviceDependencies: ['none defined'], implementationStatus: 'PLANNED',
    statusNote: 'Nothing feeds it yet; media keys work by voice. No sample track is shown.', roadmap: '§2 Live data: decide Development and Media', nav: true,
    render: () => <Unavailable id="media" />,
  },
  {
    id: 'automation', name: 'Tasks', description: 'Work delegated to Codex, Claude Code, Hermes and OpenClaw, and what each agent can do.', icon: 'agents', category: 'Operations',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [480, 680], permissions: ['approve, cancel, pause and resume Core tasks'],
    serviceDependencies: ['tasks.snapshot', '/control task.*'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Live from the Core task scheduler (SQLite, survives restarts). Cloud agents wait for approval here; writing tasks get their own Git worktree. Timed and triggered automations live in the Automations module.', roadmap: 'R07 Agents and automation', nav: true,
    render: ({ tasks }) => <TasksModule snapshot={tasks} />,
  },
  {
    id: 'computer', name: 'Computer control', description: 'Emergency stop, what Jarvis is doing on this computer, its tools, remote devices and learned procedures.', icon: 'control', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 760], permissions: ['emergency stop and its release'],
    serviceDependencies: ['control.snapshot', 'tool.*', 'computer.control_*', 'emergency.*', '/control emergency.*'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live from the Core control plane. The stop cancels tools, automations and agent tasks and blocks new actions until released; it also answers to voice, Ctrl+Alt+F12, the tray and `jarvis stop`. Remote devices are paired from the terminal only.', roadmap: 'JARVIS-C03, C08, C11', nav: true,
    render: ({ control }) => <ComputerControlModule control={control} />,
  },
  {
    id: 'schedules', name: 'Automations', description: 'Scheduled and event-triggered automations: what fires them, their last run and their controls.', icon: 'agents', category: 'Operations',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [500, 640], permissions: ['pause, resume, run and delete automations'],
    serviceDependencies: ['automations.snapshot', 'automation.*', '/control automation.*'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Live from the Core scheduler (SQLite, survives restarts, one run per slot). Created by voice; every step goes through the tool gateway unattended, so anything that needs a confirmation is refused when the automation is created.', roadmap: 'JARVIS-C07', nav: true,
    render: ({ automations }) => <AutomationsModule snapshot={automations} />,
  },
  {
    id: 'openclaw', name: 'OpenClaw', description: 'OpenClaw integration.', icon: 'agents', category: 'Operations',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 360], permissions: [],
    serviceDependencies: ['tasks.snapshot (agent openclaw)'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'One agent turn through the local OpenClaw Gateway, never delivered to a channel. Its reply format is not verified yet; channels and OpenClaw cron are not shown.', roadmap: 'R07 Agents and automation', nav: false,
    render: ({ tasks }) => <TasksModule snapshot={tasks} agent="openclaw" />,
  },
  {
    id: 'desktop', name: 'Desktop', description: 'Modes, windows, workspaces, the ambient HUD and what each module really does.', icon: 'desktop', category: 'Environment',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [340, 320], preferredWindowSize: [480, 720], permissions: ['window management of Jarvis windows'],
    serviceDependencies: ['desktop shell'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Controls the real windows of the desktop application. In a browser only the module table works.', roadmap: 'Milestone JARVIS-HDE-01', nav: true,
    render: () => <DesktopModule />,
  },
  {
    id: 'appearance', name: 'Appearance', description: 'Transparency, optics, motion and reactor settings, with presets.', icon: 'settings', category: 'Environment',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [300, 320], preferredWindowSize: [400, 760], permissions: [],
    serviceDependencies: [], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Every control changes the running interface at once and is kept between launches.', roadmap: 'Milestone JARVIS-HDE-01', nav: false,
    render: () => <AppearanceModule />,
  },
  {
    id: 'setup', name: 'Setup', description: 'Guided setup, then the Configuration Center: hardware, models, voice, permissions, installation and repair.', icon: 'settings', category: 'Environment',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [520, 420], preferredWindowSize: [960, 760], permissions: ['setup service'],
    serviceDependencies: ['setup service'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Every control runs the setup service (src/jarvis/setup). Clap and wake-word tests are left to the owner, and the persona preview is not built.', roadmap: 'Setup and onboarding', nav: true,
    render: () => <SetupModule />,
  },
  {
    id: 'settings', name: 'Settings', description: 'Start at sign-in, shortcuts and appearance.', icon: 'settings', category: 'Environment',
    presentationModes: ['embedded'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 640], permissions: ['start at sign-in'],
    serviceDependencies: ['desktop shell'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Sign-in preference and registered shortcuts are read from the desktop shell.', roadmap: '§1 Interface', nav: true,
    render: () => <><SettingsWorkspace /><AppearanceModule /></>,
  },
  {
    id: 'clock', name: 'Local time', description: 'Time, uptime and power.', icon: 'system', category: 'Instrument',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 150], preferredWindowSize: [300, 190], permissions: [],
    serviceDependencies: ['system.metrics'], implementationStatus: 'FUNCTIONAL', statusNote: 'Live.', roadmap: '§1 Interface', nav: false,
    render: ({ host }) => <ClockPanel sample={host.at(-1)} />,
  },
  {
    id: 'graphics', name: 'Graphics', description: 'Graphics processor load, memory and temperature.', icon: 'system', category: 'Instrument',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 170], preferredWindowSize: [300, 220], permissions: [],
    serviceDependencies: ['system.metrics'], implementationStatus: 'FUNCTIONAL', statusNote: 'Live. Not read on battery.', roadmap: '§1 Interface', nav: false,
    render: ({ host }) => <GraphicsPanel history={host} />,
  },
  {
    id: 'voice', name: 'Voice', description: 'Measured output and microphone levels.', icon: 'conversation', category: 'Instrument',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 170], preferredWindowSize: [300, 220], permissions: [],
    serviceDependencies: ['core.signal'], implementationStatus: 'FUNCTIONAL', statusNote: 'Live.', roadmap: '§1 Interface', nav: false,
    render: ({ core }) => <VoicePanel core={core} />,
  },
  {
    id: 'activity', name: 'Activity', description: 'State changes of the Core in this session.', icon: 'agents', category: 'Instrument',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 200], preferredWindowSize: [320, 420], permissions: [],
    serviceDependencies: ['core.snapshot'], implementationStatus: 'FUNCTIONAL', statusNote: 'Live.', roadmap: '§1 Interface', nav: false,
    render: ({ core }) => <Panel title="Activity"><CoreLog core={core} /></Panel>,
  },
]

export const DEFAULT_RAIL: readonly string[] = ['clock', 'graphics', 'voice', 'activity']
export const moduleById = (id: string): ModuleDefinition | undefined => MODULES.find(module => module.id === id)
export const canShow = (module: ModuleDefinition, mode: PresentationMode) => module.presentationModes.includes(mode)

/** Size of a module's window the first time it opens; afterwards the window keeps what the user gave it. */
export const windowHints = (module: ModuleDefinition): PanelHints => ({
  width: module.preferredWindowSize[0], height: module.preferredWindowSize[1], minWidth: module.minimumWindowSize[0], minHeight: module.minimumWindowSize[1],
})

/** Opens a module in the place asked for, through the one presentation intent. */
export function show(id: string, mode: PresentationMode = 'embedded'): void {
  const module = moduleById(id)
  if (!module) return
  const how = canShow(module, mode) ? mode : module.presentationModes[0]!
  present({ moduleId: id, presentationMode: how === 'embedded' ? 'embedded' : 'native', context: windowHints(module) })
}

/** Live data for whichever window renders modules: its own Core subscription plus the history the shell kept. */
export function useModuleContext(): ModuleContext {
  const { status, host, core, activity: live, turns, tasks, routing, records, approval, commands, control, automations } = useJarvisEvents()
  const { recent } = useDesk()
  const activity = useMemo(() => mergeActivity(recent.filter(isActivity), live), [recent, live])
  return { core, host, status, activity, turns, tasks, routing, records, approval, commands, control, automations }
}
