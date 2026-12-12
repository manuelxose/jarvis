/** The control plane of the Core: emergency stop, computer control, tool registry, remote devices and automations. Nothing here is simulated. */
import { useState } from 'react'
import type { JarvisEventsState } from '../app/useJarvisEvents'
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Button } from '../components/foundations/Button'
import { Panel } from '../components/layout/Panel'
import type { AutomationRecord, AutomationsSnapshot, RuntimeComponent, RuntimeStateEvent, RuntimeStateName, ToolDefinition, VisionObservation } from '../protocol/events'
import { sendPlane } from '../services/command-client'
import type { PlaneAction } from '../shell/jarvis-desktop'
import styles from './desk.module.css'

const RISK: Record<number, [string, 'neutral' | 'success' | 'warning' | 'danger' | 'info']> = {
  1: ['Observa', 'neutral'], 2: ['Reversible', 'info'], 3: ['Significativa', 'warning'], 4: ['Crítica', 'danger'],
}
const CATEGORY: Record<string, string> = {
  computer_use: 'Control de aplicaciones', browser: 'Navegador', windows: 'Ventanas', applications: 'Aplicaciones', files: 'Archivos',
  system: 'Sistema', hardware: 'Hardware', automation: 'Automatización', safety: 'Seguridad', memory: 'Procedimientos',
  development: 'Desarrollo', remote: 'Acceso remoto', general: 'General',
}
const clock = (ts: number | null) => (ts ? new Date(ts * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '--')

/** Runs one control-plane action and keeps its failure visible; the Core decides and audits. */
function usePlane(): [(action: PlaneAction, id?: string) => void, boolean, string] {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const act = (action: PlaneAction, id?: string) => {
    setBusy(true)
    setError('')
    sendPlane(action, id).catch((reason: Error) => setError(reason.message)).finally(() => setBusy(false))
  }
  return [act, busy, error]
}

function Registry({ tools }: { tools: readonly ToolDefinition[] }) {
  const groups = new Map<string, ToolDefinition[]>()
  for (const tool of tools) groups.set(tool.category, [...(groups.get(tool.category) ?? []), tool])
  return (
    <ul className={styles.list}>
      {[...groups].sort(([a], [b]) => a.localeCompare(b)).map(([category, items]) => (
        <li key={category} className={styles.run} data-status={items.every(tool => tool.availability) ? 'done' : 'failed'}>
          <span className={styles.name}>{CATEGORY[category] ?? category}</span>
          <span className={styles.mono}>{items.length} · {[...new Set(items.map(tool => tool.provider))].join(', ')}</span>
          <span className={styles.grow} />
          <Badge tone={RISK[Math.max(...items.map(tool => tool.riskLevel))]![1]}>hasta {RISK[Math.max(...items.map(tool => tool.riskLevel))]![0].toLowerCase()}</Badge>
          <span className={styles.note} style={{ flexBasis: '100%' }}>
            {items.map(tool => `${tool.id}${tool.foreground ? ' (ratón/teclado)' : ''}${tool.availability ? '' : ' (no disponible)'}`).join(', ')}
          </span>
        </li>
      ))}
    </ul>
  )
}

const STATE: Record<RuntimeStateName, [string, 'neutral' | 'success' | 'warning' | 'danger' | 'info']> = {
  OFFLINE: ['Sin conexión', 'neutral'], STARTING: ['Arrancando', 'info'], READY: ['Listo', 'success'], DEGRADED: ['Degradado', 'warning'],
  EXECUTING: ['Ejecutando', 'info'], PAUSED: ['En pausa', 'warning'], EMERGENCY_STOP: ['Parada de emergencia', 'danger'],
  RECOVERING: ['Recuperando', 'warning'], SHUTTING_DOWN: ['Apagando', 'neutral'],
}
const COMPONENT: Record<string, string> = {
  core: 'Núcleo', control_plane: 'Plano de control', automations: 'Automatizaciones', remote: 'Acceso remoto', voice: 'Voz', claps: 'Palmadas',
  audio_output: 'Salida de audio', agents: 'Agentes', interface: 'Interfaz',
}
const HEALTH: Record<RuntimeComponent['status'], 'done' | 'failed' | 'running'> = { ok: 'done', off: 'done', paused: 'running', degraded: 'running', down: 'failed' }

/** The supervisor's own word on what Jarvis is: one state derived in the daemon, and each subsystem behind it. */
function RuntimePanel({ runtime }: { runtime: RuntimeStateEvent | null }) {
  const [label, tone] = STATE[runtime?.state ?? 'OFFLINE']
  const doing = runtime?.activity.tool ? `${runtime.activity.tool.tool} (${runtime.activity.tool.origin})` : runtime?.activity.automation?.name
  return (
    <Panel title="Estado de Jarvis" action={<Badge tone={tone}>{label}</Badge>}>
      {runtime
        ? (
          <ul className={styles.list} data-testid="runtime-components">
            {doing && <li className={styles.note} role="status">Ahora: {doing}.</li>}
            {runtime.faults.map(fault => <li key={fault} className={styles.note} role="alert">{fault}</li>)}
            {Object.entries(runtime.components).map(([id, component]) => (
              <li key={id} className={styles.run} data-status={HEALTH[component.status] ?? 'running'}>
                <span className={styles.name}>{COMPONENT[id] ?? id.replace('agent:', 'Agente ')}</span>
                <span className={styles.mono}>{component.status}{component.detail ? ` · ${component.detail}` : ''}</span>
              </li>
            ))}
          </ul>
        )
        : <EmptyState title="Sin conexión con el Core" description="El estado lo publica el propio supervisor de Jarvis; sin conexión no se muestra el último conocido como si fuera el actual." />}
    </Panel>
  )
}

/** Inspection mode: what the visual tier saw the last time it looked, every text box it read and the one it aimed at. */
function VisionPanel({ vision }: { vision: VisionObservation | null }) {
  const [width = 1, height = 1] = vision?.size ?? []
  return (
    <Panel title="Visión: última observación" action={vision ? <Badge tone={vision.outcome === 'verified' ? 'success' : vision.outcome ? 'warning' : 'neutral'}>{vision.outcome || vision.action}</Badge> : undefined}>
      {vision
        ? (
          <>
            <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Captura de ${vision.window}`} style={{ width: '100%', maxHeight: 360, display: 'block' }}>
              <image href={vision.image} width={width} height={height} />
              {vision.elements.map(([x, y, w, h], index) => <rect key={index} x={x} y={y} width={w} height={h} fill="none" stroke="var(--accent, #4fd1ff)" strokeWidth={1} opacity={0.55} />)}
              {vision.target && <rect x={vision.target[0]} y={vision.target[1]} width={Math.max(vision.target[2] ?? 1, 6)} height={Math.max(vision.target[3] ?? 1, 6)} fill="none" stroke="var(--danger, #ff5a5a)" strokeWidth={3} />}
            </svg>
            <span className={styles.mono} style={{ display: 'block' }}>
              {vision.window} · {vision.action}{vision.mechanism ? ` · ${vision.mechanism}` : ''} · {vision.elements.length} textos leídos · {clock(vision.ts)}
            </span>
            <span className={styles.note}>Solo en memoria: la captura no se guarda en disco ni en el registro de eventos. Los campos de contraseña llegan tachados.</span>
          </>
        )
        : <EmptyState title="Jarvis no ha mirado ninguna ventana" description="Cuando usa la vista (screen_observe, screen_click…) aquí aparece lo que vio, los textos que leyó y el punto exacto al que apuntó." />}
    </Panel>
  )
}

export function ComputerControlModule({ control }: { control: JarvisEventsState['control'] }) {
  const [act, busy, error] = usePlane()
  const { snapshot, halted, holding, tools, notices } = control
  if (!snapshot) {
    return (
      <div className={styles.stack}>
        <RuntimePanel runtime={control.runtime} />
        <Panel title="Control del ordenador"><EmptyState title="Sin datos del Core" description="El plano de control publica su estado cada pocos segundos cuando Jarvis Core está en marcha. No se muestra nada simulado." /></Panel>
      </div>
    )
  }
  const devices = snapshot.remote.devices.filter(device => !device.revoked)
  return (
    <div className={styles.stack}>
      <RuntimePanel runtime={control.runtime} />
      <VisionPanel vision={control.vision} />
      <Panel title="Parada de emergencia" action={<Badge tone={halted ? 'danger' : 'success'}>{halted ? 'Activa' : 'Operativo'}</Badge>}>
        <ul className={styles.list}>
          <li className={styles.run} data-status={halted ? 'failed' : 'done'}>
            <span className={styles.note}>
              {halted ? `Jarvis no ejecuta nada: ${snapshot.halt.reason || 'parada de emergencia'}.` : 'Cancela herramientas, automatizaciones y tareas de agentes, y bloquea cualquier acción nueva.'}
            </span>
            <span className={styles.grow} />
            {halted
              ? <Button variant="primary" disabled={busy} onClick={() => act('emergency.resume')}>Reanudar el control</Button>
              : <Button variant="danger" disabled={busy} onClick={() => act('emergency.stop')}>Parar todo</Button>}
            <span className={styles.mono} style={{ flexBasis: '100%' }}>Voz: «para todo» · Teclado: Ctrl+Alt+F12 · Terminal: jarvis stop</span>
            {error && <span className={styles.note} role="alert" style={{ flexBasis: '100%' }}>{error}</span>}
          </li>
        </ul>
      </Panel>
      <Panel title="Ratón y teclado" action={<Badge tone={holding ? 'warning' : 'neutral'}>{holding ? 'Jarvis los está usando' : 'Libres'}</Badge>}>
        <span className={styles.note}>
          {holding ? `${holding.action} en ${holding.app}.` : 'Jarvis actúa por accesibilidad en segundo plano siempre que la aplicación lo permite; aquí se avisa cuando toma el ratón o el teclado.'}
        </span>
        <span className={styles.mono} style={{ display: 'block' }}>
          Accesibilidad (UI Automation): {snapshot.computer.available ? 'disponible' : `no disponible (${snapshot.computer.detail})`} · Navegador automatizado: {snapshot.computer.browser_running ? 'abierto' : 'cerrado'}
        </span>
      </Panel>
      <Panel title="Herramientas en curso y recientes" action={<span className={styles.mono}>{tools.length}</span>}>
        {tools.length
          ? (
            <ul className={styles.list}>
              {tools.slice(0, 12).map(run => (
                <li key={run.id} className={styles.run} data-status={run.status === 'running' ? 'running' : run.status === 'ok' ? 'done' : 'failed'}>
                  <Badge tone={RISK[run.riskLevel]?.[1] ?? 'neutral'}>{RISK[run.riskLevel]?.[0] ?? 'Nivel ?'}</Badge>
                  <span className={styles.name}>{run.tool}</span>
                  <span className={styles.mono}>{run.origin} · {clock(run.startedAt)}{run.ms === null ? '' : ` · ${Math.round(run.ms)} ms`} · {run.status}</span>
                </li>
              ))}
            </ul>
          )
          : <EmptyState title="Ninguna desde que se abrió esta ventana" description="Cada herramienta que el Core ejecuta aparece aquí con su nivel de riesgo, su origen y lo que tardó." />}
      </Panel>
      <Panel title="Registro de capacidades" action={<span className={styles.mono}>{snapshot.tools.length} herramientas</span>}>
        <Registry tools={snapshot.tools} />
      </Panel>
      <Panel title="Acceso remoto" action={<Badge tone={snapshot.remote.enabled ? 'warning' : 'neutral'}>{snapshot.remote.enabled ? 'Activado' : 'Desactivado'}</Badge>}>
        {devices.length
          ? (
            <ul className={styles.list}>
              {devices.map(device => (
                <li key={device.device_id} className={styles.run} data-status="done">
                  <span className={styles.name}>{device.name}</span>
                  <span className={styles.mono}>{device.scopes.join(', ')} · caduca {clock(device.expires_at)} · visto {clock(device.last_seen)}</span>
                </li>
              ))}
            </ul>
          )
          : <EmptyState title="Ningún dispositivo emparejado" description="Se empareja desde el terminal (jarvis remote pair NOMBRE read). Voz: «desactiva el acceso remoto» lo corta al instante." />}
      </Panel>
      <Panel title="Procedimientos aprendidos" action={<span className={styles.mono}>{snapshot.procedures.length}</span>}>
        {snapshot.procedures.length
          ? <ul className={styles.list}>{snapshot.procedures.map(p => <li key={p.name} className={styles.run} data-status="done"><span className={styles.name}>{p.name}</span><span className={styles.mono}>{p.steps} pasos · {p.runs} ejecuciones</span></li>)}</ul>
          : <EmptyState title="Ninguno" description="Diga «aprende un procedimiento llamado…», dé las órdenes y termine con «fin del procedimiento»." />}
      </Panel>
      {notices.length > 0 && (
        <Panel title="Avisos de Jarvis"><ul className={styles.list}>{notices.map((text, index) => <li key={index} className={styles.note}>{text}</li>)}</ul></Panel>
      )}
    </div>
  )
}

function AutomationRow({ automation }: { automation: AutomationRecord }) {
  const [act, busy, error] = usePlane()
  const failed = automation.last_status === 'failed' || automation.last_status === 'missed'
  return (
    <li className={styles.run} data-status={automation.running ? 'running' : failed ? 'failed' : 'done'}>
      <Badge tone={automation.running ? 'info' : !automation.enabled ? 'neutral' : failed ? 'danger' : 'success'}>
        {automation.running ? 'En curso' : !automation.enabled ? 'En pausa' : failed ? 'Falló' : 'Activa'}
      </Badge>
      <span className={styles.name}>{automation.name}</span>
      <span className={styles.grow} />
      <Button disabled={busy} onClick={() => act('automation.run', automation.automation_id)}>Ejecutar</Button>
      <Button disabled={busy} onClick={() => act(automation.enabled ? 'automation.pause' : 'automation.resume', automation.automation_id)}>{automation.enabled ? 'Pausar' : 'Reanudar'}</Button>
      <Button variant="danger" disabled={busy} onClick={() => act('automation.delete', automation.automation_id)}>Eliminar</Button>
      <span className={styles.mono} style={{ flexBasis: '100%' }}>
        {automation.trigger_text} · {automation.tools.join(', ') || 'solo aviso'} · próxima {clock(automation.next_run_at)} · {automation.run_count} ejecuciones
      </span>
      {automation.last_run_at && (
        <span className={styles.note} style={{ flexBasis: '100%' }}>Última: {clock(automation.last_run_at)} · {automation.last_status}{automation.last_detail ? ` · ${automation.last_detail}` : ''}</span>
      )}
      {error && <span className={styles.note} role="alert" style={{ flexBasis: '100%' }}>{error}</span>}
    </li>
  )
}

export function AutomationsModule({ snapshot }: { snapshot: AutomationsSnapshot | null }) {
  const [act, busy, error] = usePlane()
  if (!snapshot) {
    return <Panel title="Automatizaciones"><EmptyState title="Sin datos del Core" description="El planificador publica sus automatizaciones cuando Jarvis Core está en marcha. No se muestra nada simulado." /></Panel>
  }
  return (
    <Panel title="Automatizaciones" action={(
      <Button disabled={busy} onClick={() => act(snapshot.paused ? 'automations.resume' : 'automations.pause')}>{snapshot.paused ? 'Reanudar todas' : 'Pausar todas'}</Button>
    )}>
      {snapshot.paused && <span className={styles.note} role="status">Todas en pausa: ninguna se dispara hasta reanudarlas.</span>}
      {error && <span className={styles.note} role="alert">{error}</span>}
      {snapshot.automations.length
        ? <ul className={styles.list}>{snapshot.automations.map(a => <AutomationRow key={a.automation_id} automation={a} />)}</ul>
        : <EmptyState title="Ninguna automatización" description="Diga, por ejemplo, «cada día a las nueve abre Spotify», «dentro de diez minutos avísame de sacar la pizza» o «avísame si la temperatura de la GPU supera los 80»." />}
    </Panel>
  )
}
