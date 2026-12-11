/** Modules that show what Jarvis Core really did. Read-only: none of them starts, stops or invents a run. */
import { useMemo, useState } from 'react'
import { EmptyState } from '../components/data/EmptyState'
import { Badge } from '../components/foundations/Badge'
import { Button } from '../components/foundations/Button'
import { ClockPanel, GraphicsPanel, HostPanels } from '../components/jarvis/hud/HostPanels'
import { Panel } from '../components/layout/Panel'
import type { HostSample } from '../services/host-metrics'
import { foldRuns, type ActivityEvent, type Run } from './activity'
import { LoadChart } from './LoadChart'
import styles from './desk.module.css'

const clock = (epochSeconds: number) => new Date(epochSeconds * 1000).toLocaleTimeString([], { hour12: false })
const seconds = (ms: number | null) => (ms === null ? '--' : `${(ms / 1000).toFixed(1)} s`)
const TONE = { running: 'warning', done: 'success', failed: 'danger' } as const
const LABEL = { running: 'Running', done: 'Completed', failed: 'Failed' } as const

function RunRow({ run }: { run: Run }) {
  return (
    <li className={styles.run} data-status={run.status}>
      <Badge tone={TONE[run.status]}>{LABEL[run.status]}</Badge>
      <span className={styles.name}>{run.route || 'unrouted'}</span>
      <span className={styles.mono}>{clock(run.startedAt)} · {seconds(run.elapsedMs)}{run.costUsd ? ` · $${run.costUsd.toFixed(4)}` : ''}</span>
      <span className={styles.grow} />
      <span className={styles.mono} title={run.traceId}>{run.traceId.slice(0, 8)}</span>
      {(run.detail || run.tools.length > 0) && (
        <span className={styles.note} style={{ flexBasis: '100%' }}>
          {run.detail}{run.detail && run.tools.length ? ' · ' : ''}{run.tools.map(tool => `${tool.tool}${tool.ok ? '' : ' (failed)'}`).join(', ')}
        </span>
      )}
    </li>
  )
}

/** Turns handled by the Core, by route. With `route` the list is fixed to one of them (the Hermes module). */
export function AgentsModule({ activity, route }: { activity: readonly ActivityEvent[]; route?: string }) {
  const runs = useMemo(() => foldRuns(activity), [activity])
  const routes = useMemo(() => [...new Set(runs.map(run => run.route).filter(Boolean))].sort(), [runs])
  const [picked, setPicked] = useState('')
  const filter = route ?? picked
  const shown = filter ? runs.filter(run => run.route === filter) : runs
  const count = (status: Run['status']) => shown.filter(run => run.status === status).length
  const cost = shown.reduce((sum, run) => sum + (run.costUsd ?? 0), 0)
  return (
    <div className={styles.stack}>
      <Panel title={route === 'hermes' ? 'Hermes runs' : 'Agent runs'} action={<span className={styles.mono}>{count('running')} running · {count('done')} completed · {count('failed')} failed{cost ? ` · $${cost.toFixed(4)}` : ''}</span>}>
        {!route && routes.length > 1 && (
          <div className={styles.row} role="group" aria-label="Route">
            {['', ...routes].map(option => <Button key={option} variant={picked === option ? 'primary' : 'default'} aria-pressed={picked === option} onClick={() => setPicked(option)}>{option || 'All routes'}</Button>)}
          </div>
        )}
        {shown.length
          ? <ul className={styles.list}>{shown.map(run => <RunRow key={run.traceId} run={run} />)}</ul>
          : <EmptyState title={route === 'hermes' ? 'No Hermes run in this session' : 'No turn in this session'} description="A run appears here when Jarvis Core routes a request. Nothing is simulated: without the Core this list stays empty." />}
      </Panel>
      <p className={styles.note}>
        {route === 'hermes'
          ? 'Hermes runs as a child process of Jarvis Core. This view lists the turns the Core routed to it, their duration, the tools the Core executed and the reported cost. Hermes sessions, memory and skills are not published by the Core yet, so they are not shown.'
          : 'Read-only. Turns start by voice or from the Core; this panel cannot start, pause or cancel one yet. History covers this desktop session (the last 100 events).'}
      </p>
    </div>
  )
}

/** The tools the Core executed on this computer, as the Core reported them: name, result, duration. Never arguments. */
export function ControlModule({ activity }: { activity: readonly ActivityEvent[] }) {
  const calls = useMemo(() => foldRuns(activity).flatMap(run => run.tools.map(tool => ({ ...tool, route: run.route, traceId: run.traceId }))).sort((a, b) => b.at - a.at), [activity])
  return (
    <div className={styles.groups}>
      <Panel title="Executed tools" action={<span className={styles.mono}>{calls.length} this session</span>}>
        {calls.length
          ? <ul className={styles.list}>{calls.map(call => (
              <li key={`${call.traceId}${call.at}${call.tool}`}>
                <Badge tone={call.ok ? 'success' : 'danger'}>{call.ok ? 'OK' : 'Failed'}</Badge>
                <span className={styles.name}>{call.tool}</span>
                <span className={styles.grow} />
                <span className={styles.mono}>{clock(call.at)} · {call.elapsedMs.toFixed(0)} ms · {call.route || 'unrouted'}</span>
              </li>
            ))}</ul>
          : <EmptyState title="No tool has run in this session" description="Each tool Jarvis Core executes on this computer is listed here with its result." />}
      </Panel>
      <Panel title="How control is authorised">
        <ul className={styles.list}>
          <li><Badge tone="success">Low</Badge><span className={styles.grow}>Read-only or reversible actions run at once: focus a window, open an application, read a file, take a measurement.</span></li>
          <li><Badge tone="warning">Medium</Badge><span className={styles.grow}>Runs on its own only inside the folders you authorised; anywhere else Jarvis asks first.</span></li>
          <li><Badge tone="danger">High</Badge><span className={styles.grow}>Needs your spoken confirmation immediately before every execution. It is never remembered.</span></li>
        </ul>
        <p className={styles.note}>
          The decisions are made and audited by Jarvis Core (the tool gateway), not by this window. The interface has no
          channel to run a command, a script or a file operation: it only shows what the Core reports.
        </p>
      </Panel>
    </div>
  )
}

/** This computer, measured by the Core every two seconds. Without data the panels say so. */
export function SystemModule({ host }: { host: readonly HostSample[] }) {
  return (
    <div className={styles.groups}>
      <Panel title="Load history"><LoadChart history={host} /></Panel>
      <div style={{ display: 'grid', minHeight: 660 }}><HostPanels history={host} /></div>
      <div className={styles.stack}>
        <ClockPanel sample={host.at(-1)} />
        <GraphicsPanel history={host} />
      </div>
    </div>
  )
}
