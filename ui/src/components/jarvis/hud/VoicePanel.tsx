import { useEffect, useState } from 'react'
import { HOST_HISTORY, tracePoints } from '../../../services/host-metrics'
import type { VisualCoreSignals, VisualCoreSource } from '../../../services/visual-core-service'
import { Panel } from '../../layout/Panel'
import styles from './HostPanels.module.css'

const BANDS = ['80', '250', '800', '2.5k'] as const   // lower edge of each measured band, in Hz
const SAMPLE_MS = 125
const SILENT: VisualCoreSignals = { output: 0, peak: 0, microphone: 0 }
const percent = (level: number) => `${Math.round(level * 100)}%`

/** What the Core measures on the voice path, as it arrives: the level and spectrum of the sound the device accepted and the
 * microphone level. Nothing is animated without a measurement, and a silent panel does not re-render. */
export function VoicePanel({ core }: { core: VisualCoreSource }) {
  const [view, setView] = useState<{ now: VisualCoreSignals; trace: readonly number[] }>({ now: SILENT, trace: [] })
  useEffect(() => {
    let trace: number[] = []
    const timer = setInterval(() => {
      const now = core.readSignals()
      const live = now.output > 0 || now.microphone > 0
      if (!live && trace.every(level => level === 0)) {
        if (trace.length) { trace = []; setView({ now: SILENT, trace }) }   // the last sound has left the trace: go still
        return
      }
      trace = [...trace, Math.max(now.output, now.microphone)].slice(-HOST_HISTORY)
      setView({ now, trace })
    }, SAMPLE_MS)
    return () => clearInterval(timer)
  }, [core])

  const { now, trace } = view
  const points = tracePoints(trace, Math.max(0.25, ...trace))
  return (
    <Panel title="Voz" action={<span className={styles.waiting}>{now.output > 0 ? 'Salida' : now.microphone > 0 ? 'Micrófono' : 'Silencio'}</span>}>
      <div className={styles.trace} data-mini="" data-empty={trace.length ? undefined : ''} aria-hidden="true">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" focusable="false">
          {trace.length > 1 ? <polyline points={points} vectorEffect="non-scaling-stroke" /> : null}
        </svg>
      </div>
      {/* Square root: speech sits low on the full-scale range, and the bars are for shape, not for reading values. */}
      <div className={styles.cores} aria-hidden="true">
        {BANDS.map((edge, i) => <span key={edge}><i style={{ transform: `scaleY(${Math.max(0.04, Math.sqrt(now.bands?.[i] ?? 0)).toFixed(2)})` }} /></span>)}
      </div>
      <dl className={styles.facts}>
        <div className={styles.fact}><dt>Salida</dt><dd>{percent(now.output)}</dd></div>
        <div className={styles.fact}><dt>Micrófono</dt><dd>{percent(now.microphone)}</dd></div>
        <div className={styles.fact}><dt>Retardo del dispositivo</dt><dd>{now.latencyMs === undefined ? '--' : `${now.latencyMs.toFixed(0)} ms`}</dd></div>
      </dl>
    </Panel>
  )
}
