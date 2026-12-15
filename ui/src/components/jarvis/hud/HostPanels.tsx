import { useEffect, useState, type CSSProperties } from 'react'
import { formatBytes, formatUptime, tracePoints, type HostSample } from '../../../services/host-metrics'
import { Panel } from '../../layout/Panel'
import styles from './HostPanels.module.css'

/** Measured values over time. A new sample slides the whole trace one step to the left until the next one arrives. */
function Trace({ values, max, at, flip, mini }: { values: readonly number[]; max: number; at: number; flip?: boolean; mini?: boolean }) {
  const points = tracePoints(values, max)
  const first = points.slice(0, points.indexOf(','))
  return (
    <div className={styles.trace} data-flip={flip || undefined} data-mini={mini || undefined} data-empty={values.length ? undefined : ''} aria-hidden="true">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" focusable="false">
        {values.length > 1 ? (
          <g key={at} className={styles.slide}>
            <polygon points={`${first},100 ${points} 102.7,100`} />
            <polyline points={points} vectorEffect="non-scaling-stroke" />
          </g>
        ) : null}
      </svg>
    </div>
  )
}

function Fact({ name, value }: { name: string; value: string }) {
  return <div className={styles.fact}><dt>{name}</dt><dd>{value}</dd></div>
}

const bar = (share: number): CSSProperties => ({ transform: `scaleX(${Math.min(1, Math.max(0, share)).toFixed(3)})` })
const rate = (bytes: number | null | undefined) => (bytes === null || bytes === undefined ? '--' : `${formatBytes(bytes)}/s`)
const count = (value: number | null | undefined, unit = '') => (value === null || value === undefined ? '--' : `${value.toFixed(0)}${unit}`)

/** Left column of the Overview. Every number is measured on this computer; without data the panels say so. */
export function HostPanels({ history }: { history: readonly HostSample[] }) {
  const now = history.at(-1)
  const at = now?.at ?? 0
  const cpu = history.map(h => h.cpu)
  const down = history.map(h => h.netDown ?? 0)
  const up = history.map(h => h.netUp ?? 0)
  const peak = Math.max(10_240, ...down, ...up) // an idle link stays flat instead of magnifying noise
  const diskUsed = now?.diskTotal && now.diskFree !== null ? 1 - now.diskFree / now.diskTotal : null
  const activity = history.map(h => (h.diskRead ?? 0) + (h.diskWrite ?? 0))
  // An older daemon names no volumes: the system disk it does report is the one row.
  const volumes = now?.volumes.length ? now.volumes : now?.diskTotal && now.diskFree !== null ? [{ mount: 'Disco', free: now.diskFree, total: now.diskTotal }] : []
  const waiting = now ? null : <span className={styles.waiting}>Esperando datos</span>
  return (
    <div className={styles.column}>
      <Panel title="Procesador" className={styles.tall} action={waiting ?? <strong className={styles.big}>{now!.cpu.toFixed(0)}%</strong>}>
        <Trace values={cpu} max={100} at={at} />
        <div className={styles.cores} aria-hidden="true">
          {(now?.cores.length ? now.cores : Array<number>(16).fill(0)).map((load, i) => (
            <span key={i} data-high={load >= 85 || undefined}><i style={{ transform: `scaleY(${Math.max(0.04, load / 100).toFixed(2)})` }} /></span>
          ))}
        </div>
        <dl className={styles.facts}>
          <Fact name="Frecuencia" value={now?.cpuMhz ? `${(now.cpuMhz / 1000).toFixed(2)} GHz` : '--'} />
          <Fact name="Procesos" value={count(now?.processes)} />
          <Fact name="Pico" value={cpu.length ? `${Math.max(...cpu).toFixed(0)}%` : '--'} />
        </dl>
      </Panel>
      <Panel title="Memoria" action={waiting ?? <strong className={styles.big}>{now!.ram.toFixed(0)}%</strong>}>
        <Trace values={history.map(h => h.ram)} max={100} at={at} mini />
        <div className={styles.segments} data-high={(now?.ram ?? 0) >= 90 || undefined} aria-hidden="true"><i style={bar((now?.ram ?? 0) / 100)} /></div>
        <dl className={styles.facts}>
          <Fact name="En uso" value={formatBytes(now?.ramUsed ?? null)} />
          <Fact name="Instalada" value={formatBytes(now?.ramTotal ?? null)} />
          <Fact name="Paginación" value={formatBytes(now?.swapUsed ?? null)} />
        </dl>
      </Panel>
      <Panel title="Red" className={styles.tall} action={waiting}>
        <Trace values={down} max={peak} at={at} />
        <Trace values={up} max={peak} at={at} flip />
        <dl className={styles.facts}>
          <Fact name="Bajada" value={rate(now?.netDown)} />
          <Fact name="Subida" value={rate(now?.netUp)} />
        </dl>
        <dl className={styles.facts}>
          <Fact name="Recibido" value={formatBytes(now?.netDownTotal ?? null)} />
          <Fact name="Enviado" value={formatBytes(now?.netUpTotal ?? null)} />
        </dl>
      </Panel>
      <Panel title="Almacenamiento" action={waiting ?? <strong className={styles.big}>{diskUsed === null ? '--' : `${Math.floor(diskUsed * 100)}%`}</strong>}>
        <Trace values={activity} max={Math.max(1_048_576, ...activity)} at={at} mini />
        {volumes.length ? volumes.map(v => (
          <div key={v.mount} className={styles.volume}>
            <span>{v.mount.replace(/\\$/, '')}</span>
            <div className={styles.segments} data-high={1 - v.free / v.total >= 0.9 || undefined} aria-hidden="true"><i style={bar(1 - v.free / v.total)} /></div>
            <span>{formatBytes(v.free)} libres</span>
          </div>
        )) : <div className={styles.segments} aria-hidden="true"><i style={bar(0)} /></div>}
        <dl className={styles.facts}>
          <Fact name="Lectura" value={rate(now?.diskRead)} />
          <Fact name="Escritura" value={rate(now?.diskWrite)} />
        </dl>
      </Panel>
    </div>
  )
}

const two = (n: number) => String(n).padStart(2, '0')

export function ClockPanel({ sample }: { sample?: HostSample }) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])
  return (
    <Panel title="Hora local">
      <div className={styles.clock}>
        {two(now.getHours())}:{two(now.getMinutes())}<span>{two(now.getSeconds())}</span>
      </div>
      <div className={styles.seconds} aria-hidden="true"><i style={bar((now.getSeconds() + 1) / 60)} /></div>
      <dl className={styles.facts}>
        <Fact name="Fecha" value={now.toLocaleDateString('es-ES', { weekday: 'short', day: 'numeric', month: 'short' })} />
        <Fact name="Encendido" value={formatUptime(sample?.uptimeS ?? null)} />
        <Fact name="Energía" value={sample && sample.batteryPercent !== null ? `${sample.batteryPercent}% ${sample.batteryPlugged ? 'enchufado' : 'batería'}` : '--'} />
      </dl>
    </Panel>
  )
}

/** The graphics processor as the daemon reads it every ten seconds. On battery it is not asked, so the laptop GPU can sleep. */
export function GraphicsPanel({ history }: { history: readonly HostSample[] }) {
  const now = history.at(-1)
  const gpu = now?.gpu ?? null
  const memory = gpu?.memoryUsed !== null && gpu?.memoryUsed !== undefined && gpu.memoryTotal ? gpu.memoryUsed / gpu.memoryTotal : null
  const status = !now ? 'Esperando datos' : gpu ? null : now.batteryPlugged === false ? 'No se lee con batería' : 'Sin lectura'
  return (
    <Panel title="Gráfica" action={status ? <span className={styles.waiting}>{status}</span> : <strong className={styles.big}>{count(gpu?.util, '%')}</strong>}>
      {gpu?.name ? <p className={styles.device}>{gpu.name.replace(/^NVIDIA (GeForce )?/, '')}</p> : null}
      <Trace values={gpu ? history.map(h => h.gpu?.util ?? 0) : []} max={100} at={now?.at ?? 0} mini />
      <div className={styles.segments} data-high={(memory ?? 0) >= 0.9 || undefined} aria-hidden="true"><i style={bar(memory ?? 0)} /></div>
      <dl className={styles.facts}>
        <Fact name="Memoria de vídeo" value={gpu ? `${formatBytes(gpu.memoryUsed)} de ${formatBytes(gpu.memoryTotal)}` : '--'} />
        <Fact name="Temp." value={now && now.gpuTemperature !== null ? `${now.gpuTemperature.toFixed(0)} °C` : '--'} />
        <Fact name="Frecuencia" value={count(gpu?.clockMhz, ' MHz')} />
      </dl>
    </Panel>
  )
}
