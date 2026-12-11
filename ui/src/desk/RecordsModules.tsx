/** Command Center records the Core keeps on disk: remembered facts, cloud spend, tool audit and busy processes. */
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Panel } from '../components/layout/Panel'
import type { ProcessRow, RecordsSnapshot } from '../protocol/events'
import styles from './desk.module.css'

type Props = { records: RecordsSnapshot | null }

const WAITING = 'Aparecen cuando Jarvis Core está en marcha y esta ventana lo escucha (cada 10 s).'
const TIER: Record<string, string> = { long_term: 'Hecho', preference: 'Preferencia', operational: 'Operativo', conversation: 'Turnos de conversación', working: 'Memoria de trabajo' }
const DECISION: Record<string, { label: string; tone: 'success' | 'info' | 'danger' | 'neutral' }> = {
  auto: { label: 'automático', tone: 'neutral' }, confirmed: { label: 'confirmado', tone: 'info' },
  declined: { label: 'rechazado', tone: 'danger' }, denied: { label: 'denegado', tone: 'danger' },
}

const usd = (value: number) => `${value.toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: value < 1 ? 4 : 2 })} $`
const megabytes = (bytes: number) => bytes >= 1 << 30 ? `${(bytes / (1 << 30)).toFixed(1)} GB` : `${Math.round(bytes / (1 << 20))} MB`
const when = (seconds: number | null) => seconds == null ? '—'
  : new Date(seconds * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })

export function MemoryModule({ records }: Props) {
  if (!records) return <Panel title="Memory"><EmptyState title="Sin datos de memoria" description={WAITING} /></Panel>
  const { memory } = records
  if (!memory.available) return <Panel title="Memory"><EmptyState title="Memoria no disponible" description="El Core no pudo leer su base de datos de memoria." /></Panel>
  const counts = Object.entries(memory.counts)
  return (
    <Panel title="Memory">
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
  if (!records) return <Panel title="Usage"><EmptyState title="Sin datos de gasto" description={WAITING} /></Panel>
  const { usage } = records
  const cap = usage.max_daily_usd
  const share = cap > 0 ? Math.min(1, usage.spent_usd / cap) : 0
  const providers = Object.keys({ ...usage.rates, ...usage.by_provider })
  return (
    <Panel title="Usage">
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
  if (!records) return <Panel title="Audit"><EmptyState title="Sin registro de auditoría" description={WAITING} /></Panel>
  const { entries } = records.audit
  return (
    <Panel title="Audit">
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
  if (!records) return <Panel title="Processes"><EmptyState title="Sin datos de procesos" description={WAITING} /></Panel>
  const { processes } = records
  return (
    <Panel title="Processes">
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
