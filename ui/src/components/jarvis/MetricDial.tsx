import styles from './MetricDial.module.css'

interface MetricDialProps {
  label: string
  value: string
  percent: number
}

const ARC = 'M -28.3 28.3 A 40 40 0 1 1 28.3 28.3' // 270 degrees, open at the bottom

/** Live percentage as an instrument dial. The text carries the value; the arc is decorative. */
export function MetricDial({ label, value, percent }: MetricDialProps) {
  const filled = Math.min(100, Math.max(0, percent))
  return (
    <div className={styles.dial} data-high={filled >= 85 || undefined}>
      <svg viewBox="-50 -50 100 100" aria-hidden="true" focusable="false">
        <circle className={styles.scale} r={47} pathLength={120} />
        <path className={styles.track} d={ARC} />
        <path className={styles.fill} d={ARC} pathLength={100} strokeDasharray={`${filled} 200`} />
      </svg>
      <span className={styles.value}>{value}</span>
      <span className={styles.label}>{label}</span>
    </div>
  )
}
