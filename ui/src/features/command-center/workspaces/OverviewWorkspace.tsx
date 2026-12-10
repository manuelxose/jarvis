import { useSyncExternalStore } from 'react'
import { HostPanels } from '../../../components/jarvis/hud/HostPanels'
import { Wordmark } from '../../../components/jarvis/hud/Wordmark'
import { VisualCore } from '../../../components/jarvis/visual-core/VisualCore'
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
  return (
    <div className={styles.readout} data-alert={alert || undefined}>
      <dt>{name}</dt>
      {/* Re-keyed so a changed value flashes once. */}
      <dd key={value}>{value}</dd>
    </div>
  )
}

/** The projection stage: the reactor in the middle, its real facts in the corners, this computer on the left. */
export function OverviewWorkspace({ core, host }: WorkspaceProps) {
  const { connection, startup, apps, reason } = useSyncExternalStore(core.subscribe, core.getSnapshot)
  return (
    <div className={styles.stage}>
      <HostPanels history={host} />
      <div className={styles.projection}>
        <div className={styles.bus} aria-hidden="true">{Array.from({ length: 6 }, (_, i) => <i key={i} />)}</div>
        <dl className={styles.facts}>
          <Readout name="Core link" value={LINK[connection]} alert={connection !== 'connected'} />
          <Readout name="Applications" value={apps ? `${apps.ready} of ${apps.total} ready` : 'No report'} alert={!!apps?.failed} />
          <Readout name="Startup sequence" value={STARTUP[startup]} alert={startup === 'failed' || startup === 'degraded'} />
          <Readout name="Diagnostic" value={reason ? reason.replaceAll(/[-/]/g, ' ') : 'Nominal'} alert={!!reason} />
        </dl>
        <VisualCore source={core} variant="command-center" className={styles.core} />
        <Wordmark />
      </div>
    </div>
  )
}
