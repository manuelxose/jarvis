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
  category: 'Core' | 'Operaciones' | 'Entorno' | 'Instrumento'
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
  FUNCTIONAL: 'Funcional', PARTIALLY_FUNCTIONAL: 'Parcial', PLANNED: 'Previsto', BLOCKED: 'Bloqueado', UNSUPPORTED: 'No compatible',
}

export const MODULES: readonly ModuleDefinition[] = [
  {
    id: 'overview', name: 'Resumen', description: 'The reactor, the state of Jarvis Core and this computer.', icon: 'overview', category: 'Core',
    presentationModes: ['embedded'], minimumWindowSize: [900, 560], preferredWindowSize: [1280, 800], permissions: [],
    serviceDependencies: ['core.snapshot', 'core.signal', 'system.metrics'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo: el estado del reactor, la secuencia de arranque, las métricas del equipo y los niveles de voz vienen de Jarvis Core.', roadmap: '§1 Interface (done)', nav: true,
    render: ({ core, host }) => <OverviewWorkspace core={core} host={host} />,
  },
  {
    id: 'conversation', name: 'Conversación', description: 'What was said in each turn.', icon: 'conversation', category: 'Core',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 640], permissions: [],
    serviceDependencies: ['conversation.turn'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Los intercambios que esta ventana ha oído desde que se abrió, con el modelo que respondió. Las conversaciones anteriores están en la memoria del Core, que aún no tiene API de lectura.', roadmap: '§2 Live data: transcript event', nav: true,
    render: ({ turns }) => <ConversationWorkspace turns={turns} />,
  },
  {
    id: 'memory', name: 'Memoria', description: 'What Jarvis remembers.', icon: 'memory', category: 'Core',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 640], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'En vivo desde la memoria del Core (SQLite): los hechos y preferencias que guarda (diga «recuerda que…») y cuántos turnos conserva. Solo lectura: corregir u olvidar desde esta ventana no está hecho.', roadmap: '§2 Live data: memory read API', nav: true,
    render: ({ records }) => <MemoryModule records={records} />,
  },
  {
    id: 'usage', name: 'Gasto', description: 'Cloud model spend today, by provider, against the daily cap.', icon: 'system', category: 'Core',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 420], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo desde el registro de gasto del Core, el que corta las llamadas a la nube al llegar al límite diario. Los costes son estimaciones a partir de los tokens y los precios configurados; no hay historial anterior a hoy.', roadmap: '§8.4 Provider usage and costs', nav: true,
    render: ({ records }) => <UsageModule records={records} />,
  },
  {
    id: 'audit', name: 'Auditoría', description: 'Every tool decision the Core gateway made, newest first.', icon: 'control', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 640], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo desde el registro de auditoría del Core (audit.jsonl), entre sesiones: las últimas 40 decisiones con su riesgo, quién las pidió y el resultado. Solo lectura.', roadmap: '§8.4 Activity and audit history', nav: true,
    render: ({ records }) => <AuditModule records={records} />,
  },
  {
    id: 'processes', name: 'Procesos', description: 'The busiest and largest processes of this computer.', icon: 'system', category: 'Operaciones',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 560], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo: lo mide el Core cada 10 s. Solo lectura: terminar un proceso desde aquí no está hecho.', roadmap: '§8.4 Running processes', nav: true,
    render: ({ records }) => <ProcessesModule records={records} />,
  },
  {
    id: 'system', name: 'Sistema', description: 'Processor, memory, network, storage and graphics of this computer.', icon: 'system', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [300, 420], preferredWindowSize: [420, 860], permissions: [],
    serviceDependencies: ['system.metrics'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo: cada cifra la mide Jarvis Core en este equipo. Solo lectura.', roadmap: '§2 Live data: system.metrics history', nav: true,
    render: ({ host }) => <SystemModule host={host} />,
  },
  {
    id: 'agents', name: 'Agentes', description: 'Turns handled by the Core, by route, with duration, tools and cost.', icon: 'agents', category: 'Operaciones',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 620], permissions: [],
    serviceDependencies: ['agent.started', 'agent.progress', 'agent.completed', 'turn.cost'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Ejecuciones en vivo a partir de los eventos del Core en esta sesión. Falta: iniciar, pausar o cancelar una ejecución, y el historial entre sesiones.', roadmap: '§2 Live data: agent activity', nav: true,
    render: ({ activity }) => <AgentsModule activity={activity} />,
  },
  {
    id: 'hermes', name: 'Hermes', description: 'Turns the Core routed to the Hermes agent.', icon: 'hermes', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 620], permissions: [],
    serviceDependencies: ['agent.* with route hermes'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Ejecuciones de Hermes en vivo, solo lectura. Falta: las sesiones, la memoria, las habilidades y los conjuntos de herramientas de Hermes, que el Core no publica.', roadmap: 'Not in the roadmap; uses §2 agent activity', nav: true,
    render: ({ activity }) => <AgentsModule activity={activity} route="hermes" />,
  },
  {
    id: 'intelligence', name: 'Inteligencia', description: 'Routing mode, who answers each tier and the last model decision.', icon: 'agents', category: 'Core',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [440, 420], permissions: ['change the model routing mode'],
    serviceDependencies: ['routing.state', 'model.route', '/control routing.mode'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo desde el Core: cambiar de modo se aplica desde el siguiente turno sin reiniciar y se conserva entre reinicios; también por voz («modo máxima inteligencia»).', roadmap: 'R09 Tiered model routing', nav: true,
    render: ({ routing }) => <RoutingModule routing={routing} />,
  },
  {
    id: 'control', name: 'Control', description: 'Tools Jarvis executed on this computer and how they are authorised.', icon: 'control', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 620], permissions: [],
    serviceDependencies: ['command.executed', 'approval.pending', 'approval.resolved', '/control approval.*'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Lista en vivo de las herramientas ejecutadas y la confirmación que el Core espera: se responde aquí o por voz, antes de que caduque. La autorización, la confirmación y la auditoría están en la pasarela de herramientas del Core; esta ventana solo puede responder a la pregunta que hizo el Core, con su identificador de un solo uso.', roadmap: '§8.4 Permissions and approvals; docs/desktop-control.md', nav: true,
    render: ({ activity, approval }) => <ControlModule activity={activity} approval={approval} />,
  },
  {
    id: 'development', name: 'Desarrollo', description: 'Repositories, builds and tests.', icon: 'development', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 640], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'En vivo desde el Core: los repositorios del espacio de trabajo y de las carpetas de VS Code (rama y última actividad cada minuto, git status de los cinco más activos cada cinco minutos) y qué herramientas de desarrollo están en marcha. Solo lectura. Falta: compilaciones, pruebas y carpetas dentro de WSL; la salida de los comandos está en Terminales.', roadmap: '§8.4 Development projects, Git repositories, VS Code', nav: true,
    render: ({ records }) => <DevelopmentModule records={records} />,
  },
  {
    id: 'terminals', name: 'Terminales', description: 'Commands Jarvis ran with their output, and the terminal windows open now.', icon: 'development', category: 'Operaciones',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 620], permissions: [],
    serviceDependencies: ['command.output', 'records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo desde el Core: el comando que Jarvis está ejecutando, con su salida según llega (cada medio segundo); los diez últimos que ejecutó, con su código de salida y las últimas 40 líneas; y las ventanas de terminal abiertas, cada 10 s. Las líneas que parecen una credencial se ocultan. De las terminales que no abrió Jarvis solo se ve el título: su salida no se puede leer desde fuera.', roadmap: '§8.4 Terminals', nav: true,
    render: ({ records, commands }) => <TerminalsModule records={records} runs={commands} />,
  },
  {
    id: 'remote', name: 'Remoto', description: 'The remote execution node (the VPS).', icon: 'system', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 360], permissions: [],
    serviceDependencies: ['none: no remote node is configured'], implementationStatus: 'PLANNED',
    statusNote: 'No hay ningún nodo remoto conectado. Su contrato (trabajos, cancelación, una auditoría que guarda hashes y nunca la petición) está implementado y probado solo en este equipo, en remote_contract.py; nada abre una conexión con el VPS. Conectarlo, o desplegar algo allí, espera su autorización.', roadmap: '§8.4 Remote infrastructure', nav: true,
    render: () => <Unavailable id="remote" />,
  },
  {
    id: 'coding', name: 'Agentes de código', description: 'Claude Code and Codex sessions on this computer.', icon: 'development', category: 'Operaciones',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [480, 600], permissions: [],
    serviceDependencies: ['records.snapshot', 'tasks.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'En vivo desde los archivos de sesión que Claude Code y Codex guardan en este equipo (últimos 7 días), cada 20 s: proyecto, rama, versión, si está trabajando ahora, su modelo y los tokens que ha usado (y en Codex cuánto se ha llenado su contexto), nunca lo que se dijo. Jarvis les delega trabajo en Tareas. No se muestra: el dinero, porque con una suscripción los tokens no se facturan uno a uno, ni lo que hace una sesión.', roadmap: '§8.4 Codex, Claude Code', nav: true,
    render: ({ records }) => <CodingAgentsModule records={records} />,
  },
  {
    id: 'notices', name: 'Avisos', description: 'What needs your attention: approvals, failures, limits, conflicts.', icon: 'control', category: 'Core',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [440, 520], permissions: [],
    serviceDependencies: ['tasks.snapshot', 'records.snapshot'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Se calcula en vivo con lo que envía el Core: tareas que esperan aprobación, fallidas o terminadas en el último día, el límite de gasto, conflictos de Git y un Core perdido. No se guarda: un aviso desaparece cuando lo hace su causa. Sin ventanas emergentes en el escritorio.', roadmap: '§8.4 Notifications', nav: true,
    render: ({ status, tasks, records, approval, control }) => <NoticesModule connected={status === 'connected'} tasks={tasks} records={records} pending={approval.pending} halted={control.halted} onOpen={id => show(id)} />,
  },
  {
    id: 'windows', name: 'Ventanas', description: 'Applications and windows open on this desktop.', icon: 'desktop', category: 'Entorno',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 560], permissions: [],
    serviceDependencies: ['records.snapshot'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo: las ventanas visibles de este escritorio y la que está delante, cada 10 s. Aquí es solo lectura; Jarvis trae una ventana al frente o cierra una aplicación por voz.', roadmap: '§8.4 Applications and windows', nav: true,
    render: ({ records }) => <WindowsModule records={records} />,
  },
  {
    id: 'media', name: 'Multimedia', description: 'Playback and audio devices.', icon: 'media', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 420], permissions: [],
    serviceDependencies: ['none defined'], implementationStatus: 'PLANNED',
    statusNote: 'Nada lo alimenta todavía; las teclas multimedia funcionan por voz. No se muestra ninguna pista de ejemplo.', roadmap: '§2 Live data: decide Development and Media', nav: true,
    render: () => <Unavailable id="media" />,
  },
  {
    id: 'automation', name: 'Tareas', description: 'Work delegated to Codex, Claude Code, Hermes and OpenClaw, and what each agent can do.', icon: 'agents', category: 'Operaciones',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [480, 680], permissions: ['approve, cancel, pause and resume Core tasks'],
    serviceDependencies: ['tasks.snapshot', '/control task.*'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'En vivo desde el planificador de tareas del Core (SQLite, sobrevive a los reinicios). Los agentes en la nube esperan aprobación aquí; las tareas que escriben reciben su propio worktree de Git. Las automatizaciones programadas o por evento están en el módulo Automatizaciones.', roadmap: 'R07 Agents and automation', nav: true,
    render: ({ tasks }) => <TasksModule snapshot={tasks} />,
  },
  {
    id: 'computer', name: 'Control del ordenador', description: 'Emergency stop, what Jarvis is doing on this computer, its tools, remote devices and learned procedures.', icon: 'control', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [520, 760], permissions: ['emergency stop and its release'],
    serviceDependencies: ['control.snapshot', 'tool.*', 'computer.control_*', 'emergency.*', '/control emergency.*'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo desde el plano de control del Core. La parada cancela herramientas, automatizaciones y tareas de agentes y bloquea acciones nuevas hasta que se libera; también responde a la voz, a Ctrl+Alt+F12, a la bandeja y a `jarvis stop`. Los dispositivos remotos solo se emparejan desde el terminal.', roadmap: 'JARVIS-C03, C08, C11', nav: true,
    render: ({ control }) => <ComputerControlModule control={control} />,
  },
  {
    id: 'schedules', name: 'Automatizaciones', description: 'Scheduled and event-triggered automations: what fires them, their last run and their controls.', icon: 'agents', category: 'Operaciones',
    presentationModes: ['embedded', 'native', 'widget'], minimumWindowSize: WINDOW, preferredWindowSize: [500, 640], permissions: ['pause, resume, run and delete automations'],
    serviceDependencies: ['automations.snapshot', 'automation.*', '/control automation.*'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'En vivo desde el planificador del Core (SQLite, sobrevive a los reinicios, una ejecución por cada hora programada). Se crean por voz; cada paso pasa por la pasarela de herramientas sin nadie delante, así que lo que necesita una confirmación se rechaza al crear la automatización.', roadmap: 'JARVIS-C07', nav: true,
    render: ({ automations }) => <AutomationsModule snapshot={automations} />,
  },
  {
    id: 'openclaw', name: 'OpenClaw', description: 'OpenClaw integration.', icon: 'agents', category: 'Operaciones',
    presentationModes: ['embedded', 'native'], minimumWindowSize: WINDOW, preferredWindowSize: [420, 360], permissions: [],
    serviceDependencies: ['tasks.snapshot (agent openclaw)'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Un turno de agente a través del OpenClaw Gateway local, nunca entregado a un canal. Su formato de respuesta aún no está verificado; los canales y el cron de OpenClaw no se muestran.', roadmap: 'R07 Agents and automation', nav: false,
    render: ({ tasks }) => <TasksModule snapshot={tasks} agent="openclaw" />,
  },
  {
    id: 'desktop', name: 'Escritorio', description: 'Modes, windows, workspaces, the ambient HUD and what each module really does.', icon: 'desktop', category: 'Entorno',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [340, 320], preferredWindowSize: [480, 720], permissions: ['window management of Jarvis windows'],
    serviceDependencies: ['desktop shell'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Controla las ventanas reales de la aplicación de escritorio. En un navegador solo funciona la tabla de módulos.', roadmap: 'Milestone JARVIS-HDE-01', nav: true,
    render: () => <DesktopModule />,
  },
  {
    id: 'appearance', name: 'Aspecto', description: 'Transparency, optics, motion and reactor settings, with presets.', icon: 'settings', category: 'Entorno',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [300, 320], preferredWindowSize: [400, 760], permissions: [],
    serviceDependencies: [], implementationStatus: 'FUNCTIONAL',
    statusNote: 'Cada control cambia la interfaz en marcha al instante y se conserva entre arranques.', roadmap: 'Milestone JARVIS-HDE-01', nav: false,
    render: () => <AppearanceModule />,
  },
  {
    id: 'setup', name: 'Configuración', description: 'Guided setup, then the Configuration Center: hardware, models, voice, permissions, installation and repair.', icon: 'settings', category: 'Entorno',
    presentationModes: ['embedded', 'native'], minimumWindowSize: [520, 420], preferredWindowSize: [960, 760], permissions: ['setup service'],
    serviceDependencies: ['setup service'], implementationStatus: 'PARTIALLY_FUNCTIONAL',
    statusNote: 'Cada control ejecuta el servicio de configuración (src/jarvis/setup). Las pruebas de palmadas y de palabra de activación se dejan al propietario, y la vista previa de la personalidad no está hecha.', roadmap: 'Setup and onboarding', nav: true,
    render: () => <SetupModule />,
  },
  {
    id: 'settings', name: 'Ajustes', description: 'Start at sign-in, shortcuts and appearance.', icon: 'settings', category: 'Entorno',
    presentationModes: ['embedded'], minimumWindowSize: WINDOW, preferredWindowSize: [460, 640], permissions: ['start at sign-in'],
    serviceDependencies: ['desktop shell'], implementationStatus: 'FUNCTIONAL',
    statusNote: 'La preferencia de inicio de sesión y los atajos registrados se leen del shell de escritorio.', roadmap: '§1 Interface', nav: true,
    render: () => <><SettingsWorkspace /><AppearanceModule /></>,
  },
  {
    id: 'clock', name: 'Hora local', description: 'Time, uptime and power.', icon: 'system', category: 'Instrumento',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 150], preferredWindowSize: [300, 190], permissions: [],
    serviceDependencies: ['system.metrics'], implementationStatus: 'FUNCTIONAL', statusNote: 'En vivo.', roadmap: '§1 Interface', nav: false,
    render: ({ host }) => <ClockPanel sample={host.at(-1)} />,
  },
  {
    id: 'graphics', name: 'Gráfica', description: 'Graphics processor load, memory and temperature.', icon: 'system', category: 'Instrumento',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 170], preferredWindowSize: [300, 220], permissions: [],
    serviceDependencies: ['system.metrics'], implementationStatus: 'FUNCTIONAL', statusNote: 'En vivo. No se lee con batería.', roadmap: '§1 Interface', nav: false,
    render: ({ host }) => <GraphicsPanel history={host} />,
  },
  {
    id: 'voice', name: 'Voz', description: 'Measured output and microphone levels.', icon: 'conversation', category: 'Instrumento',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 170], preferredWindowSize: [300, 220], permissions: [],
    serviceDependencies: ['core.signal'], implementationStatus: 'FUNCTIONAL', statusNote: 'En vivo.', roadmap: '§1 Interface', nav: false,
    render: ({ core }) => <VoicePanel core={core} />,
  },
  {
    id: 'activity', name: 'Actividad', description: 'State changes of the Core in this session.', icon: 'agents', category: 'Instrumento',
    presentationModes: ['widget', 'native'], minimumWindowSize: [240, 200], preferredWindowSize: [320, 420], permissions: [],
    serviceDependencies: ['core.snapshot'], implementationStatus: 'FUNCTIONAL', statusNote: 'En vivo.', roadmap: '§1 Interface', nav: false,
    render: ({ core }) => <Panel title="Actividad"><CoreLog core={core} /></Panel>,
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
