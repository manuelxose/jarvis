import type { ReactNode } from 'react'
import { StatusIndicator, type AssistantState } from '../foundations/StatusIndicator'
import { HudIcon } from '../jarvis/hud/HudIcon'
import styles from './TopBar.module.css'

interface TopBarProps {
  title: string
  subtitle: string
  /** What the session is: resting, open, or a fault that outranks both. */
  headline: string
  tone: 'rest' | 'live' | 'alert'
  /** What Jarvis is doing inside it. */
  state: AssistantState
  detail: string
  actions?: ReactNode
}

export function TopBar({ title, subtitle, headline, tone, state, detail, actions }: TopBarProps) {
  return (
    <>
      <div className={styles.brand}>
        <span className={styles.mark} aria-hidden="true"><HudIcon name="helmet" size={28} /></span>
        <span className={styles.name}>
          <span className={styles.title}>{title}</span>
          <span className={styles.subtitle}>{subtitle}</span>
        </span>
      </div>
      <div className={styles.status} data-tone={tone} data-testid="session-status">
        <span className={styles.headline}>{headline}</span>
        <StatusIndicator state={state} label={detail} className={styles.detail} />
      </div>
      <div className={styles.actions}>{actions}</div>
    </>
  )
}
