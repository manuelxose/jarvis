import { useEffect, useState, type CSSProperties } from 'react'
import { formatBytes, formatUptime, tracePoints, type HostSample } from '../../../services/host-metrics'
import { Panel } from '../../layout/Panel'
import styles from './HostPanels.module.css'

/** Measured values over time. A new sample slides the whole trace one step to the left until the next one arrives. */
function Trace({ values, max, at, flip }: { values: readonly number[]; max: number; at: number; flip?: boolean }) {
  const points = tracePoints(values, max)
  const first = points.slice(0, points.indexOf(','))
  return (
    <div className={styles.trace} data-flip={flip || undefined} data-empty={values.length ? undefined : ''} aria-hidden="true">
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

/** Left column of the Overview. Every number is measured on this computer; without data the panels say so. */
export function HostPanels({ history }: { history: readonly HostSample[] }) {
  const now = history.at(-1)
  const at = now?.at ?? 0
  const cpu = history.map(h => h.cpu)
  const down = history.map(h => h.netDown ?? 0)
  const up = history.map(h => h.netUp ?? 0)
  const peak = Math.max(10_240, ...down, ...up) // an idle link stays flat instead of magnifying noise
  const diskUsed = now?.diskTotal && now.diskFree !== null ? 1 - now.diskFree / now.diskTotal : null
  const waiting = now ? null : <span className={styles.waiting}>Awaiting data</span>
  return (
    <div className={styles.column}>
      <Panel title="Processor" className={styles.tall} action={waiting ?? <strong className={styles.big}>{now!.cpu.toFixed(0)}%</strong>}>
        <Trace values={cpu} max={100} at={at} />
        <div className={styles.cores} aria-hidden="true">
          {(now?.cores.length ? now.cores : Array<number>(16).fill(0)).map((load, i) => (
            <span key={i} data-high={load >= 85 || undefined}><i style={{ transform: `scaleY(${Math.max(0.04, load / 100).toFixed(2)})` }} /></span>
          ))}
        </div>
      </Panel>
      <Panel title="Memory" action={waiting ?? <strong className={styles.big}>{now!.ram.toFixed(0)}%</strong>}>
        <div className={styles.segments} data-high={(now?.ram ?? 0) >= 90 || undefined} aria-hidden="true"><i style={bar((now?.ram ?? 0) / 100)} /></div>
        <dl className={styles.facts}>
          <Fact name="In use" value={formatBytes(now?.ramUsed ?? null)} />
          <Fact name="Installed" value={formatBytes(now?.ramTotal ?? null)} />
        </dl>
      </Panel>
      <Panel title="Network" className={styles.tall} action={waiting}>
        <Trace values={down} max={peak} at={at} />
        <Trace values={up} max={peak} at={at} flip />
        <dl className={styles.facts}>
          <Fact name="Down" value={now && now.netDown !== null ? `${formatBytes(now.netDown)}/s` : '--'} />
          <Fact name="Up" value={now && now.netUp !== null ? `${formatBytes(now.netUp)}/s` : '--'} />
        </dl>
      </Panel>
      <Panel title="Storage" action={waiting ?? <strong className={styles.big}>{diskUsed === null ? '--' : `${Math.floor(diskUsed * 100)}%`}</strong>}>
        <div className={styles.segments} data-high={(diskUsed ?? 0) >= 0.9 || undefined} aria-hidden="true"><i style={bar(diskUsed ?? 0)} /></div>
        <dl className={styles.facts}>
          <Fact name="Free" value={formatBytes(now?.diskFree ?? null)} />
          <Fact name="Read" value={now && now.diskRead !== null ? `${formatBytes(now.diskRead)}/s` : '--'} />
          <Fact name="Write" value={now && now.diskWrite !== null ? `${formatBytes(now.diskWrite)}/s` : '--'} />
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
    <Panel title="Local time">
      <div className={styles.clock}>
        {two(now.getHours())}:{two(now.getMinutes())}<span>{two(now.getSeconds())}</span>
      </div>
      <div className={styles.seconds} aria-hidden="true"><i style={bar((now.getSeconds() + 1) / 60)} /></div>
      <dl className={styles.facts}>
        <Fact name="Date" value={now.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })} />
        <Fact name="Uptime" value={formatUptime(sample?.uptimeS ?? null)} />
        <Fact name="GPU temp" value={sample && sample.gpuTemperature !== null ? `${sample.gpuTemperature.toFixed(0)} °C` : '--'} />
      </dl>
    </Panel>
  )
}
