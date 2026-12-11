import { useLayoutEffect, useRef, useSyncExternalStore } from 'react'
import { HostPanels } from '../../../components/jarvis/hud/HostPanels'
import { Wordmark } from '../../../components/jarvis/hud/Wordmark'
import { VisualCore } from '../../../components/jarvis/visual-core/VisualCore'
import { LoadChart } from '../../../desk/LoadChart'
import { decode, sweep, useAssemble } from '../../../desk/motion'
import type { HostSample } from '../../../services/host-metrics'
import type { VisualCoreSemantic, VisualCoreSource } from '../../../services/visual-core-service'
import styles from './OverviewWorkspace.module.css'

export interface WorkspaceProps {
  core: VisualCoreSource
  host: readonly HostSample[]
}

const LINK: Record<VisualCoreSemantic['connection'], string> = {
  connected: 'Online', connecting: 'Connecting', disconnected: 'Offline', 'auth-error': 'Access denied', incompatible: 'Version mismatch',
}
const STARTUP: Record<VisualCoreSemantic['startup'], string> = {
  idle: 'Standing by', acknowledged: 'Acknowledged', initializing: 'Initializing', announcing: 'Announcing',
  ready: 'Complete', degraded: 'Limited', failed: 'Failed', cancelled: 'Cancelled',
}

function Readout({ name, value, alert }: { name: string; value: string; alert?: boolean }) {
  const text = useRef<HTMLElement>(null)
  // A changed value is decoded in place; the text node is written by the animation, never by React.
  useLayoutEffect(() => decode(text.current, value), [value])
  return (
    <div className={styles.readout} data-alert={alert || undefined} data-assemble>
      <dt>{name}</dt>
      <dd ref={text} />
    </div>
  )
}

// Load arcs concentric with the reactor, in units of a hundredth of its radius. Each fills from the bottom up.
const SPAN = 50 // degrees either side of the horizontal
const ARCS = [
  { name: 'CPU', side: -1, r: 117, read: (s: HostSample) => s.cpu },
  { name: 'MEM', side: -1, r: 108, read: (s: HostSample) => s.ram },
  { name: 'GPU', side: 1, r: 117, read: (s: HostSample) => s.gpu?.util ?? null },
  { name: 'DISK', side: 1, r: 108, read: (s: HostSample) => (s.diskTotal && s.diskFree != null ? 100 * (1 - s.diskFree / s.diskTotal) : null) },
] as const
const polar = (side: number, r: number, degrees: number) => [side * r * Math.cos(degrees * Math.PI / 180), r * Math.sin(degrees * Math.PI / 180)] as const

function Gauge({ arc, sample }: { arc: (typeof ARCS)[number]; sample: HostSample | undefined }) {
  const value = sample ? arc.read(sample) : null
  const fill = useRef<SVGPathElement>(null)
  useLayoutEffect(() => sweep(fill.current, 'stroke-dashoffset', 1 - Math.min(100, Math.max(0, value ?? 0)) / 100), [value])
  const [x, y] = polar(arc.side, arc.r, SPAN)
  const d = `M ${x} ${y} A ${arc.r} ${arc.r} 0 0 ${arc.side < 0 ? 1 : 0} ${x} ${-y}`
  // Labels run from the arc ends towards the middle, above and below the reactor, clear of the corner readouts:
  // outer arcs at their top end, inner ones at the bottom end.
  const outer = arc.r > 110
  const [tx, ty] = polar(arc.side, arc.r, SPAN + 3)
  return (
    <g data-alert={(value != null && value >= 90) || undefined}>
      <path className={styles.track} d={d} pathLength={1} />
      <path ref={fill} className={styles.fill} d={d} pathLength={1} strokeDasharray="1 1" strokeDashoffset={1} />
      <text x={outer ? tx : tx + arc.side * 4} y={outer ? -ty - 2 : ty + 9.5} textAnchor={arc.side < 0 ? 'start' : 'end'}>
        {arc.name} <tspan className={styles.gaugeValue}>{value == null ? '--' : `${Math.round(value)}%`}</tspan>
      </text>
    </g>
  )
}

/** The projection stage: the reactor in the middle with this computer's load around it, its real facts in the corners. */
export function OverviewWorkspace({ core, host }: WorkspaceProps) {
  const { connection, startup, apps, reason } = useSyncExternalStore(core.subscribe, core.getSnapshot)
  const stage = useRef<HTMLDivElement>(null)
  useAssemble(stage, ':scope > :first-child > *, [data-assemble]')
  const sample = host.at(-1)
  return (
    <div ref={stage} className={styles.stage}>
      <HostPanels history={host} />
      <div className={styles.center}>
        <div className={styles.projection}>
          <div className={styles.bus} aria-hidden="true">{Array.from({ length: 6 }, (_, i) => <i key={i} />)}</div>
          <dl className={styles.facts}>
            <Readout name="Core link" value={LINK[connection]} alert={connection !== 'connected'} />
            <Readout name="Applications" value={apps ? `${apps.ready} of ${apps.total} ready` : 'No report'} alert={!!apps?.failed} />
            <Readout name="Startup sequence" value={STARTUP[startup]} alert={startup === 'failed' || startup === 'degraded'} />
            <Readout name="Diagnostic" value={reason ? reason.replaceAll(/[-/]/g, ' ') : 'Nominal'} alert={!!reason} />
          </dl>
          <div className={styles.coreWrap} data-assemble>
            {/* The same numbers as the panels on the left, so the drawing is decoration for assistive technology. */}
            <svg className={styles.gauges} viewBox="-140 -100 280 200" aria-hidden="true" focusable="false">
              {ARCS.map(arc => <Gauge key={arc.name} arc={arc} sample={sample} />)}
            </svg>
            <VisualCore source={core} variant="command-center" className={styles.core} />
          </div>
          <Wordmark />
        </div>
        <section className={styles.deck} data-assemble aria-label="Load history">
          <h3>Load history</h3>
          <LoadChart history={host} className={styles.deckChart} />
        </section>
      </div>
    </div>
  )
}
