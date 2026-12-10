import type { ReactNode } from 'react'
import { StatusIndicator, type AssistantState } from '../foundations/StatusIndicator'
import { HudIcon } from '../jarvis/hud/HudIcon'

interface TopBarProps {
  title: string
  state: AssistantState
  stateLabel?: string
  actions?: ReactNode
}

export function TopBar({ title, state, stateLabel, actions }: TopBarProps) {
  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', fontFamily: 'var(--font-display)', fontSize: 'var(--text-lg)', letterSpacing: 'var(--tracking-widest)', textTransform: 'uppercase' }}>
        <span aria-hidden="true" style={{ display: 'grid', color: 'var(--accent-primary)', filter: 'drop-shadow(0 0 5px var(--accent-primary))' }}><HudIcon name="helmet" size={34} /></span>
        {title}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)' }}>
        <StatusIndicator state={state} label={stateLabel} />
        {actions}
      </div>
    </>
  )
}
