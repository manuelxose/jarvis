/** Command Center records the Core keeps on disk: remembered facts, cloud spend, tool audit and busy processes. */
import { useEffect, useRef } from 'react'
import type { CommandRun } from '../app/useJarvisEvents'
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Panel } from '../components/layout/Panel'
import { Button } from '../components/foundations/Button'
import type { ApprovalPending, GitStatus, ProcessRow, RecordsSnapshot, TasksSnapshot } from '../protocol/events'
import { notices, type NoticeLevel } from './notices'
import styles from './desk.module.css'

type Props = { records: RecordsSnapshot | null }

const WAITING = 'Aparecen cuando Jarvis Core está en marcha y esta ventana lo escucha (cada 10 s).'
const TIER: Record<string, string> = { long_term: 'Hecho', preference: 'Preferencia', operational: 'Operativo', conversation: 'Turnos de conversación', working: 'Memoria de trabajo' }
const DECISION: Record<string, { label: string; tone: 'success' | 'info' | 'danger' | 'neutral' }> = {
  auto: { label: 'automático', tone: 'neutral' }, confirmed: { label: 'confirmado', tone: 'info' },
  declined: { label: 'rechazado', tone: 'danger' }, denied: { label: 'denegado', tone: 'danger' },
}

const usd = (value: number) => `${value.toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: value < 1 ? 4 : 2 })} $`
const tokens = (count: number) => count >= 1e6 ? `${(count / 1e6).toLocaleString('es-ES', { maximumFractionDigits: 1 })} M`
  : count >= 1e3 ? `${Math.round(count / 1e3)} k` : String(count)
const megabytes = (bytes: number) => bytes >= 1 << 30 ? `${(bytes / (1 << 30)).toFixed(1)} GB` : `${Math.round(bytes / (1 << 20))} MB`
const when = (seconds: number | null) => seconds == null ? '—'
  : new Date(seconds * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })

export function MemoryModule({ records }: Props) {
  if (!records) return <Panel title="Memoria"><EmptyState title="Sin datos de memoria" description={WAITING} /></Panel>
  const { memory } = records
  if (!memory.available) return <Panel title="Memoria"><EmptyState title="Memoria no disponible" description="El Core no pudo leer su base de datos de memoria." /></Panel>
  const counts = Object.entries(memory.counts)
  return (
    <Panel title="Memoria">
      <div className={styles.stack}>
        <p className={styles.note} aria-label="Registros por tipo">
          {counts.length ? counts.map(([tier, n]) => `${TIER[tier] ?? tier}: ${n}`).join(' · ') : 'La memoria está vacía.'}
        </p>
        {memory.facts.length ? (
          <ul className={styles.list} aria-label="Lo que Jarvis recuerda">
            {memory.facts.map(fact => (
              <li key={fact.id}>
                <span className={styles.grow}>{fact.content}</span>
                <Badge tone={fact.tier === 'preference' ? 'info' : 'neutral'}>{TIER[fact.tier] ?? fact.tier}</Badge>
                <span className={styles.mono}>{when(fact.created_at)}</span>
              </li>
            ))}
          </ul>
        ) : <EmptyState title="Sin hechos guardados" description="Di «recuerda que…» y Jarvis lo guardará aquí." />}
      </div>
    </Panel>
  )
}

export function UsageModule({ records }: Props) {
  if (!records) return <Panel title="Gasto"><EmptyState title="Sin datos de gasto" description={WAITING} /></Panel>
  const { usage } = records
  const cap = usage.max_daily_usd
  const share = cap > 0 ? Math.min(1, usage.spent_usd / cap) : 0
  const providers = Object.keys({ ...usage.rates, ...usage.by_provider })
  return (
    <Panel title="Gasto">
      <div className={styles.stack}>
        <p className={styles.note} aria-label="Gasto de hoy">
          Hoy ({usage.date}): <strong>{usd(usage.spent_usd)}</strong>
          {cap > 0 ? ` de ${usd(cap)} de límite diario` : ' · sin límite diario configurado'}
        </p>
        {cap > 0 && (
          <div className={styles.meter} role="meter" aria-label="Límite diario usado" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)}>
            <i style={{ width: `${share * 100}%` }} />
          </div>
        )}
        <ul className={styles.list} aria-label="Gasto por proveedor">
          {providers.map(name => {
            const rate = usage.rates[name]
            return (
              <li key={name}>
                <span className={`${styles.name} ${styles.grow}`}>{name}</span>
                <span className={styles.mono}>
                  {rate ? (rate.character ? `${rate.character * 1e6} $/M caracteres` : `${rate.input} / ${rate.output} $/M tokens`) : 'sin precio'}
                </span>
                <span className={styles.mono}>{usd(usage.by_provider[name] ?? 0)}</span>
              </li>
            )
          })}
        </ul>
        <p className={styles.note}>Estimación a partir de los tokens de cada respuesta y los precios configurados. Los modelos locales no cuestan.</p>
      </div>
    </Panel>
  )
}

export function AuditModule({ records }: Props) {
  if (!records) return <Panel title="Auditoría"><EmptyState title="Sin registro de auditoría" description={WAITING} /></Panel>
  const { entries } = records.audit
  return (
    <Panel title="Auditoría">
      {entries.length ? (
        <ul className={styles.list} aria-label="Decisiones de herramientas">
          {entries.map((entry, index) => {
            const decision = DECISION[entry.decision] ?? { label: entry.decision || '—', tone: 'neutral' as const }
            const failed = entry.outcome !== '' && entry.outcome !== 'ok'
            return (
              <li key={`${entry.ts}-${index}`} className={styles.run} data-status={decision.tone === 'danger' || failed ? 'failed' : 'done'}>
                <span className={styles.name}>{entry.tool}</span>
                <Badge tone={decision.tone}>{decision.label}</Badge>
                <span className={styles.mono}>riesgo {entry.risk || '—'} · {entry.origin || '—'}{entry.outcome ? ` · ${entry.outcome}` : ''}{entry.ms != null ? ` · ${entry.ms} ms` : ''}</span>
                <span className={`${styles.mono} ${styles.grow}`} style={{ textAlign: 'right' }}>{when(entry.ts)}</span>
                <span className={styles.mono} style={{ flexBasis: '100%', overflowWrap: 'anywhere', opacity: 0.75 }}>{entry.args}</span>
              </li>
            )
          })}
        </ul>
      ) : <EmptyState title="Sin decisiones registradas" description="Cada herramienta que Jarvis usa, aprueba o rechaza queda aquí." />}
    </Panel>
  )
}

function ProcessList({ label, rows, value }: { label: string; rows: readonly ProcessRow[]; value: (row: ProcessRow) => string }) {
  return (
    <>
    <p className={styles.name} style={{ margin: 0 }}>{label}</p>
    <ul className={styles.list} aria-label={label}>
      {rows.map(row => (
        <li key={row.pid}>
          <span className={styles.grow}>{row.name}</span>
          <span className={styles.mono}>{row.pid}</span>
          <span className={styles.mono} style={{ minWidth: '7ch', textAlign: 'right' }}>{value(row)}</span>
        </li>
      ))}
    </ul>
    </>
  )
}

export function ProcessesModule({ records }: Props) {
  if (!records) return <Panel title="Procesos"><EmptyState title="Sin datos de procesos" description={WAITING} /></Panel>
  const { processes } = records
  return (
    <Panel title="Procesos">
      <div className={styles.stack}>
        <p className={styles.note}>{processes.count} procesos · % de toda la máquina ({processes.cores} núcleos lógicos) en los últimos 10 s</p>
        {processes.warming
          ? <p className={styles.note}>Midiendo: el consumo de CPU aparece en la siguiente muestra.</p>
          : <ProcessList label="Más CPU" rows={processes.by_cpu} value={row => `${(row.cpu_percent ?? 0).toFixed(1)} %`} />}
        <ProcessList label="Más memoria" rows={processes.by_memory} value={row => megabytes(row.rss)} />
      </div>
    </Panel>
  )
}

const ago = (seconds: number) => {
  const minutes = Math.max(0, Math.round((Date.now() / 1000 - seconds) / 60))
  return minutes < 60 ? `hace ${minutes} min` : minutes < 48 * 60 ? `hace ${Math.round(minutes / 60)} h` : `hace ${Math.round(minutes / 1440)} días`
}

function gitSummary(status: GitStatus): { text: string; tone: 'success' | 'warning' | 'danger' | 'neutral' } {
  if ('error' in status) return { text: `git: ${status.error}`, tone: 'danger' }
  const parts = [
    status.conflicts ? `${status.conflicts} en conflicto` : '',
    status.changed ? `${status.changed} cambiados` : '',
    status.untracked ? `${status.untracked} sin seguimiento` : '',
    status.ahead ? `${status.ahead} por subir` : '',
    status.behind ? `${status.behind} por bajar` : '',
    status.upstream ? '' : 'sin rama remota',
  ].filter(Boolean)
  return { text: parts.length ? parts.join(' · ') : 'limpio y al día', tone: status.conflicts ? 'danger' : status.changed || status.untracked || status.ahead || status.behind ? 'warning' : 'success' }
}

export function DevelopmentModule({ records }: Props) {
  if (!records) return <Panel title="Desarrollo"><EmptyState title="Sin datos de desarrollo" description={WAITING} /></Panel>
  const { development } = records
  const running = development.tools.filter(tool => tool.processes > 0)
  return (
    <Panel title="Desarrollo">
      <div className={styles.stack}>
        <p className={styles.note} aria-label="Herramientas en marcha">
          {running.length ? `En marcha: ${running.map(tool => tool.name).join(', ')}` : 'Ninguna herramienta de desarrollo en marcha.'}
          {' · '}Sin abrir: {development.tools.filter(tool => !tool.processes).map(tool => tool.name).join(', ') || 'ninguna'}
        </p>
        <p className={styles.note}>
          Carpetas de VS Code: <span className={styles.mono}>{development.vscode_folders.join(' · ') || 'ninguna'}</span>
        </p>
        {development.repositories.length ? (
          <ul className={styles.list} aria-label="Repositorios">
            {development.repositories.map(repo => {
              const git = repo.status && gitSummary(repo.status)
              return (
                <li key={repo.path} title={repo.path}>
                  <span className={`${styles.name} ${styles.grow}`}>{repo.name}</span>
                  <span className={styles.mono}>{repo.detached ? `sin rama (${repo.branch})` : repo.branch}</span>
                  <span className={styles.mono}>{ago(repo.last_activity)}</span>
                  {git && <span style={{ flexBasis: '100%' }}><Badge tone={git.tone}>{git.text}</Badge></span>}
                </li>
              )
            })}
          </ul>
        ) : <EmptyState title="Sin repositorios" description={`No hay repositorios Git en ${development.root} ni en las carpetas de VS Code.`} />}
        <p className={styles.note}>
          {development.status_at ? `git status de los 5 repositorios más activos: ${when(development.status_at)}; se repite cada 5 min.` : 'git status aún no ha corrido.'}
        </p>
      </div>
    </Panel>
  )
}

export function WindowsModule({ records }: Props) {
  if (!records) return <Panel title="Ventanas"><EmptyState title="Sin datos de ventanas" description={WAITING} /></Panel>
  const { windows } = records
  if (!windows.available) return <Panel title="Ventanas"><EmptyState title="No disponible" description="El Core no puede leer las ventanas en este sistema." /></Panel>
  return (
    <Panel title="Ventanas">
      <div className={styles.stack}>
        <p className={styles.note} aria-label="Ventana en primer plano">En primer plano: <strong>{windows.foreground || 'ninguna'}</strong></p>
        <ul className={styles.list} aria-label="Aplicaciones abiertas">
          {windows.apps.map(app => (
            <li key={app.process}>
              <span className={`${styles.name} ${styles.grow}`}>{app.process.replace(/\.exe$/i, '')}</span>
              <span className={styles.mono}>{app.titles.length} {app.titles.length === 1 ? 'ventana' : 'ventanas'}</span>
              <span className={styles.mono} style={{ flexBasis: '100%', overflowWrap: 'anywhere', opacity: 0.75 }}>{app.titles.join(' · ')}</span>
            </li>
          ))}
        </ul>
      </div>
    </Panel>
  )
}

const VIA: Record<string, string> = { 'claude-desktop': 'app de escritorio', cli: 'terminal', 'sdk-ts': 'SDK', codex_exec: 'codex exec (sin interacción)', 'Codex Desktop': 'app de escritorio', codex_cli_rs: 'terminal' }

export function CodingAgentsModule({ records }: Props) {
  if (!records) return <Panel title="Agentes de código"><EmptyState title="Sin datos de sesiones" description={WAITING} /></Panel>
  const { agent_sessions: sessions, tools } = records.development
  const running = (name: string) => tools.find(tool => tool.name.startsWith(name))?.processes ?? 0
  return (
    <Panel title="Agentes de código">
      <div className={styles.stack}>
        {Object.entries(sessions.tools ?? {}).map(([tool, data]) => (
          <section key={tool} className={styles.stack} aria-label={tool}>
            <p className={styles.name} style={{ margin: 0 }}>
              {tool}{' '}
              <Badge tone={running(tool === 'Codex' ? 'Codex' : 'Claude') ? 'success' : 'neutral'}>
                {running(tool === 'Codex' ? 'Codex' : 'Claude') ? 'en marcha' : 'sin abrir'}
              </Badge>
            </p>
            {!data.available ? <p className={styles.note}>No está instalado en este equipo (no hay carpeta de sesiones).</p>
              : data.sessions.length ? (
                <ul className={styles.list} aria-label={`Sesiones de ${tool}`}>
                  {data.sessions.map(session => (
                    <li key={`${session.cwd}-${session.started}`} title={session.cwd}>
                      <span className={`${styles.name} ${styles.grow}`}>{session.project}</span>
                      {session.active && <Badge tone="success">activa</Badge>}
                      <span className={styles.mono}>{session.branch ?? 'sin rama'}</span>
                      <span className={styles.mono}>{ago(session.last_activity)}</span>
                      <span className={styles.mono} style={{ flexBasis: '100%', opacity: 0.75 }}>
                        {VIA[session.via ?? ''] ?? session.via ?? '—'} · v{session.version ?? '?'} · {megabytes(session.bytes)}
                      </span>
                      {session.usage && (
                        <span className={styles.mono} style={{ flexBasis: '100%' }} aria-label={`Uso de ${session.project}`}>
                          {session.usage.model ?? 'modelo ?'} · {session.usage.replies} {session.usage.replies === 1 ? 'respuesta' : 'respuestas'}
                          {' · '}entrada {tokens(session.usage.input)}{session.usage.input ? ` (${Math.round(100 * session.usage.cached / session.usage.input)} % en caché)` : ''}
                          {' · '}salida {tokens(session.usage.output)}
                          {session.usage.context_percent != null && ` · contexto ${session.usage.context_percent} %`}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              ) : <p className={styles.note}>Ninguna sesión en los últimos {sessions.days ?? 7} días.</p>}
            {data.recent > data.sessions.length && <p className={styles.note}>{data.recent} sesiones en {sessions.days ?? 7} días; se muestran las {data.sessions.length} más recientes.</p>}
          </section>
        ))}
        <p className={styles.note}>
          De cada sesión solo se leen el proyecto, la rama, la versión y los tokens, nunca lo que se dijo en ella. Se
          actualiza cada 20 s; «activa» es que escribió en los últimos 2 minutos. Son tokens, no dinero: con una suscripción
          no se cobran por token, y con una clave de API el coste depende del contrato.
        </p>
      </div>
    </Panel>
  )
}

function runBadge(run: CommandRun) {
  if (!run.done) return <Badge tone="warning">en curso</Badge>
  if (run.exitCode === null) return <Badge tone="danger">interrumpido</Badge>
  return <Badge tone={run.exitCode === 0 ? 'success' : 'danger'}>{run.exitCode === 0 ? 'correcto' : `código ${run.exitCode}`}</Badge>
}

function LiveOutput({ lines }: { lines: readonly string[] }) {
  const ref = useRef<HTMLPreElement>(null)
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight }, [lines])
  return <pre ref={ref} className={styles.mono} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: 0, maxHeight: 240, overflow: 'auto' }}>{lines.join('\n') || '(sin salida todavía)'}</pre>
}

/** Commands this window saw run, with their output as it arrived: the running one first. */
function LiveRuns({ runs }: { runs: readonly CommandRun[] }) {
  if (!runs.length) return null
  return (
    <section className={styles.stack} aria-label="En directo">
      <p className={styles.name} style={{ margin: 0 }}>En directo</p>
      {runs.map(run => (
        <div key={run.runId} className={styles.stack}>
          <p style={{ margin: 0 }}>
            <span className={styles.mono}>{run.command}</span>{' '}{runBadge(run)}
            {' '}<span className={styles.note}>{when(run.startedAt)} · {run.cwd}</span>
          </p>
          <LiveOutput lines={run.lines} />
        </div>
      ))}
    </section>
  )
}

export function TerminalsModule({ records, runs }: Props & { runs: readonly CommandRun[] }) {
  if (!records) return <Panel title="Terminales"><div className={styles.stack}><LiveRuns runs={runs} /><EmptyState title="Sin datos de terminales" description={WAITING} /></div></Panel>
  const terminals = records.development.terminals
  if (!terminals) return <Panel title="Terminales"><EmptyState title="No disponible" description="Este Core es anterior al módulo de terminales; reinicia Jarvis." /></Panel>
  return (
    <Panel title="Terminales">
      <div className={styles.stack}>
        <LiveRuns runs={runs} />
        <section className={styles.stack} aria-label="Comandos de Jarvis">
          <p className={styles.name} style={{ margin: 0 }}>Comandos que ha ejecutado Jarvis</p>
          {terminals.commands.length ? terminals.commands.map(row => (
            <details key={`${row.at}-${row.command}`} className={styles.stack}>
              <summary>
                <span className={styles.mono}>{row.command}</span>{' '}
                <Badge tone={row.exit_code === 0 ? 'success' : 'danger'}>{row.exit_code === 0 ? 'correcto' : `código ${row.exit_code ?? '?'}`}</Badge>
                {' '}<span className={styles.note}>{row.at ? ago(row.at) : 'antes del historial'} · {row.cwd}</span>
              </summary>
              <pre className={styles.mono} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: 0, maxHeight: 240, overflow: 'auto' }}>{row.output || '(sin salida)'}</pre>
            </details>
          )) : <p className={styles.note}>Jarvis aún no ha ejecutado ningún comando. Pídeselo por voz («ejecuta git status en jarvis»).</p>}
        </section>
        <section className={styles.stack} aria-label="Terminales abiertas">
          <p className={styles.name} style={{ margin: 0 }}>Terminales abiertas</p>
          {terminals.windows.length ? (
            <ul className={styles.list}>
              {terminals.windows.map(win => (
                <li key={win.app}>
                  <span className={`${styles.name} ${styles.grow}`}>{win.app}</span>
                  <span className={styles.mono}>{win.titles.length} {win.titles.length === 1 ? 'ventana' : 'ventanas'}</span>
                  <span className={styles.mono} style={{ flexBasis: '100%', overflowWrap: 'anywhere', opacity: 0.75 }}>{win.titles.join(' · ')}</span>
                </li>
              ))}
            </ul>
          ) : <p className={styles.note}>Ninguna ventana de terminal abierta.</p>}
        </section>
        <p className={styles.note}>De las terminales que no abrió Jarvis solo se ve el título: su salida no se puede leer desde fuera. Las líneas que parecen una credencial se ocultan.</p>
      </div>
    </Panel>
  )
}

const LEVEL: Record<NoticeLevel,{ label: string; tone: 'warning' | 'danger' | 'info' }> = {
  action: { label: 'acción', tone: 'warning' }, problem: { label: 'problema', tone: 'danger' }, info: { label: 'aviso', tone: 'info' },
}

export function NoticesModule({ connected, tasks, records, pending, halted = false, onOpen }: { connected: boolean; tasks: TasksSnapshot | null; records: RecordsSnapshot | null; pending: ApprovalPending | null; halted?: boolean; onOpen: (module: string) => void }) {
  const list = notices(connected, tasks, records, undefined, pending, halted)
  return (
    <Panel title="Avisos">
      {list.length ? (
        <ul className={styles.list} aria-label="Avisos">
          {list.map(notice => (
            <li key={notice.id} className={styles.run} data-status={notice.level === 'problem' ? 'failed' : notice.level === 'action' ? 'running' : 'done'}>
              <Badge tone={LEVEL[notice.level].tone}>{LEVEL[notice.level].label}</Badge>
              <span className={`${styles.name} ${styles.grow}`}>{notice.title}</span>
              {notice.at != null && <span className={styles.mono}>{when(notice.at)}</span>}
              <span className={styles.note} style={{ flexBasis: '100%' }}>{notice.detail}</span>
              <Button onClick={() => onOpen(notice.module)}>Abrir</Button>
            </li>
          ))}
        </ul>
      ) : <EmptyState title="Nada pendiente" description="Aquí aparecen las aprobaciones, los fallos, el límite de gasto y los conflictos de Git en cuanto el Core los comunica." />}
    </Panel>
  )
}
