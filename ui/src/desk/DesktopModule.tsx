import { useState } from 'react'
import { Badge } from '../components/foundations/Badge'
import { Button } from '../components/foundations/Button'
import { Panel } from '../components/layout/Panel'
import { Slider } from './AppearanceModule'
import { desk, nextDisplay, useDesk, type CompositorProfile, type DeskState, type Workspace } from './desk-store'
import { HUD_ELEMENTS } from './hud-elements'
import { canShow, MODULES, moduleById, show, STATUS_LABEL, type ImplementationStatus } from './modules'
import { builtInWorkspaces } from './workspaces'
import styles from './desk.module.css'

const PROFILE_LABEL: Record<CompositorProfile, string> = { 'true-alpha': 'True transparency', acrylic: 'Acrylic (native blur)', mica: 'Mica (wallpaper tint)', opaque: 'Opaque (compatibility)' }
const STATUS_TONE: Record<ImplementationStatus, 'success' | 'info' | 'warning' | 'danger' | 'neutral'> = {
  FUNCTIONAL: 'success', PARTIALLY_FUNCTIONAL: 'info', PLANNED: 'warning', BLOCKED: 'danger', UNSUPPORTED: 'neutral',
}
const MODE_LABEL: Record<string, string> = {
  HIDDEN: 'Hidden (tray)', OVERLAY_COMPACT: 'Companion', OVERLAY_EXPANDED: 'Companion, expanded', COMMAND_CENTER_WINDOWED: 'Command Center', COMMAND_CENTER_FULLSCREEN: 'Command Center, fullscreen',
}
const OPACITY = { label: 'Opacity', min: 0.3, max: 1, step: 0.01 }

function Workspaces({ state }: { state: DeskState }) {
  const [name, setName] = useState('')
  const [transfer, setTransfer] = useState('')
  const [message, setMessage] = useState('')

  function importWorkspace() {
    try {
      const workspace = JSON.parse(transfer) as Workspace
      if (!workspace || typeof workspace.id !== 'string' || typeof workspace.name !== 'string') throw new Error('shape')
      desk.act({ type: 'workspace.import', workspace }) // the shell validates every field again
      setMessage(`Imported ${workspace.name}.`)
    } catch {
      setMessage('Not a workspace: expected the JSON a workspace exports.')
    }
  }

  return (
    <Panel title="Saved workspaces" action={<span className={styles.mono}>{state.workspaces.length} of 24</span>}>
      <div className={styles.stack}>
        <div className={styles.row}>
          <input className={styles.input} aria-label="Workspace name" placeholder="Workspace name" maxLength={40} value={name} onChange={event => setName(event.target.value)} />
          <Button disabled={!desk.native || !name.trim()} onClick={() => { desk.act({ type: 'workspace.save', name }); setName('') }}>Save current layout</Button>
        </div>
        <p className={styles.note}>A workspace keeps the window mode, the open windows with their place, size, display and options, the HUD, the appearance and the Command Center layout.</p>
        {state.workspaces.length > 0 && (
          <ul className={styles.list}>
            {state.workspaces.map((workspace, index) => (
              <li key={workspace.id}>
                <span className={styles.name}>{workspace.name}</span>
                {state.activeWorkspace === workspace.id && <Badge tone="info">Active</Badge>}
                <span className={styles.grow} />
                <Button onClick={() => desk.act({ type: 'workspace.apply', id: workspace.id })}>Apply</Button>
                <Button disabled={!name.trim()} title="Type the new name above first" onClick={() => { desk.act({ type: 'workspace.rename', id: workspace.id, name }); setName('') }}>Rename</Button>
                <Button onClick={() => desk.act({ type: 'workspace.import', workspace: { ...workspace, id: `${workspace.id.slice(0, 26)}-copy`, name: `${workspace.name.slice(0, 35)} copy` } })}>Duplicate</Button>
                <Button onClick={() => setTransfer(JSON.stringify(workspace, null, 1))}>Export</Button>
                <button type="button" className={styles.chrome} aria-label={`Move ${workspace.name} up`} disabled={index === 0} onClick={() => desk.act({ type: 'workspace.move', id: workspace.id, delta: -1 })}>↑</button>
                <button type="button" className={styles.chrome} aria-label={`Move ${workspace.name} down`} disabled={index === state.workspaces.length - 1} onClick={() => desk.act({ type: 'workspace.move', id: workspace.id, delta: 1 })}>↓</button>
                <Button variant="danger" onClick={() => desk.act({ type: 'workspace.delete', id: workspace.id })}>Delete</Button>
              </li>
            ))}
          </ul>
        )}
        <textarea className={styles.textarea} aria-label="Workspace as JSON" spellCheck={false} value={transfer} onChange={event => setTransfer(event.target.value)} placeholder="Export a workspace, or paste one here to import it" />
        <div className={styles.row}>
          <Button disabled={!desk.native || !transfer.trim()} onClick={importWorkspace}>Import</Button>
          {message && <span className={styles.note} role="status">{message}</span>}
        </div>
      </div>
    </Panel>
  )
}

function Windows({ state }: { state: DeskState }) {
  const open = Object.entries(state.panels).filter(([, panel]) => panel.open)
  const [pick, setPick] = useState('')
  return (
    <Panel title="Windows" action={<span className={styles.mono}>{open.length} open</span>}>
      <div className={styles.stack}>
        <div className={styles.row}>
          <select className={styles.select} aria-label="Module to open in a window" value={pick} onChange={event => setPick(event.target.value)}>
            <option value="">Open a module in its own window…</option>
            {MODULES.filter(module => canShow(module, 'native') && !state.panels[module.id]?.open).map(module => <option key={module.id} value={module.id}>{module.name}</option>)}
          </select>
          <Button disabled={!desk.native || !pick} onClick={() => { show(pick, 'native'); setPick('') }}>Open</Button>
        </div>
        {open.length > 0 && (
          <ul className={styles.list}>
            {open.map(([id, panel]) => {
              const next = nextDisplay(state, panel.displayId)
              return (
                <li key={id}>
                  <span className={styles.name}>{moduleById(id)?.name ?? id}</span>
                  <span className={styles.mono}>{panel.width}×{panel.height}{state.displays.length > 1 ? ` · ${state.displays.find(display => display.id === panel.displayId)?.label ?? 'display'}` : ''}</span>
                  <span className={styles.grow} />
                  <label className={styles.check}><input type="checkbox" checked={panel.alwaysOnTop} onChange={event => desk.act({ type: 'panel.set', module: id, alwaysOnTop: event.target.checked })} />On top</label>
                  <label className={styles.check}><input type="checkbox" checked={panel.clickThrough} onChange={event => desk.act({ type: 'panel.set', module: id, clickThrough: event.target.checked })} />Click-through</label>
                  <Button onClick={() => desk.act({ type: 'panel.focus', module: id })}>Focus</Button>
                  {next !== undefined && <Button onClick={() => desk.act({ type: 'panel.display', module: id, displayId: next })}>Next display</Button>}
                  <Button onClick={() => desk.act({ type: 'panel.close', module: id })}>Close</Button>
                  <div style={{ flexBasis: '100%' }}>
                    <Slider control={OPACITY} value={panel.opacity ?? state.windowOpacity} onChange={value => desk.act({ type: 'panel.set', module: id, opacity: value })} />
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        <p className={styles.note}>A click-through window cannot be clicked, so it is switched back from here, from the tray menu or with the recovery shortcut.</p>
      </div>
    </Panel>
  )
}

function Hud({ state }: { state: DeskState }) {
  const { hud } = state
  return (
    <Panel title="Ambient HUD">
      <div className={styles.stack}>
        <div className={styles.row}>
          <label className={styles.check}><input type="checkbox" disabled={!desk.native} checked={hud.enabled} onChange={event => desk.act({ type: 'hud', enabled: event.target.checked })} />Show on the desktop</label>
          <label className={styles.check}><input type="checkbox" disabled={!hud.enabled} checked={hud.interactive} onChange={event => desk.act({ type: 'hud', interactive: event.target.checked })} />Unlock to move it</label>
        </div>
        <div className={styles.row} role="group" aria-label="HUD readouts">
          {HUD_ELEMENTS.map(element => (
            <label key={element.id} className={styles.check}>
              <input type="checkbox" checked={!hud.hidden.includes(element.id)} onChange={event => desk.act({ type: 'hud', hidden: event.target.checked ? hud.hidden.filter(id => id !== element.id) : [...hud.hidden, element.id] })} />
              {element.name}
            </label>
          ))}
        </div>
        <p className={styles.note}>Locked, the HUD never takes the mouse or the keyboard: clicks reach the application underneath. It is a small window in one corner, not a layer over the whole screen.</p>
      </div>
    </Panel>
  )
}

/** Modes, windows, workspaces, the HUD, the native compositor and the honest status of every module. */
export function DesktopModule() {
  const { state, self } = useDesk()
  const profiles = Object.keys(PROFILE_LABEL) as CompositorProfile[]
  return (
    <div className={styles.stack}>
      <Panel title="Operating modes" action={<span className={styles.mono}>{state.mode ? MODE_LABEL[state.mode] : 'Browser review'}</span>}>
        <ul className={styles.list}>
          {builtInWorkspaces().map(({ description, ...workspace }) => (
            <li key={workspace.id}>
              <span className={styles.name}>{workspace.name}</span>
              {state.activeWorkspace === workspace.id && <Badge tone="info">Active</Badge>}
              <span className={styles.grow} />
              <Button disabled={!desk.native} onClick={() => desk.act({ type: 'workspace.apply', workspace })}>Activate</Button>
              <span className={styles.note} style={{ flexBasis: '100%' }}>{description}</span>
            </li>
          ))}
        </ul>
        {!desk.native && <p className={styles.note}>Modes, windows and the HUD are real operating-system windows: they need the desktop application.</p>}
      </Panel>
      <div className={styles.groups}>
        <Windows state={state} />
        <Hud state={state} />
        <Workspaces state={state} />
        <Panel title="Native compositor">
          <div className={styles.stack}>
            <div className={styles.row}>
              <select className={styles.select} aria-label="Compositor profile" disabled={self.kind !== 'center'} value={state.compositor} onChange={event => desk.act({ type: 'compositor', profile: event.target.value })}>
                {profiles.map(profile => <option key={profile} value={profile} disabled={state.capabilities[profile]?.supported === false}>{PROFILE_LABEL[profile]}</option>)}
              </select>
              <span className={styles.note}>Changing it rebuilds every Jarvis window.</span>
            </div>
            <ul className={styles.list}>
              {profiles.map(profile => (
                <li key={profile}>
                  <Badge tone={state.capabilities[profile]?.supported ? 'success' : 'neutral'}>{state.capabilities[profile]?.supported ? 'Available' : 'Unavailable'}</Badge>
                  <span className={styles.name}>{PROFILE_LABEL[profile]}</span>
                  <span className={styles.note} style={{ flexBasis: '100%' }}>{state.capabilities[profile]?.note ?? 'Reported by the desktop application.'}</span>
                </li>
              ))}
            </ul>
            <Slider control={{ ...OPACITY, label: 'Whole-window opacity', hint: 'Applied by Windows to every Jarvis window, text included. Panel and background opacity in Appearance leave text solid.' }} value={state.windowOpacity} onChange={value => desk.act({ type: 'windowOpacity', value })} />
            <p className={styles.note}>For low power: true transparency with the PERFORMANCE appearance preset (no blur, glow, grain or bloom).</p>
          </div>
        </Panel>
        <Panel title="Recovery">
          <div className={styles.stack}>
            <div className={styles.row}>
              <Button disabled={!desk.native} onClick={() => desk.act({ type: 'recover' })}>Recover interface</Button>
              <Button disabled={!desk.native} onClick={() => desk.act({ type: 'reset.layout' })}>Reset layout</Button>
            </div>
            <p className={styles.note}>Recover restores the default appearance, full opacity and clickable windows, and brings every window back onto a display. It is also in the tray menu and on Ctrl+Alt+Shift+R. Reset layout closes every window and forgets their places.</p>
          </div>
        </Panel>
        <Panel title="Displays" action={<span className={styles.mono}>{state.displays.length}</span>}>
          <ul className={styles.list}>
            {state.displays.map(display => (
              <li key={display.id}>
                <span className={styles.name}>{display.label || `Display ${display.id}`}</span>
                {display.primary && <Badge tone="info">Primary</Badge>}
                <span className={styles.grow} />
                <span className={styles.mono}>{display.bounds.width}×{display.bounds.height} at {display.bounds.x},{display.bounds.y} · {Math.round(display.scaleFactor * 100)}%</span>
              </li>
            ))}
            {!state.displays.length && <li><span className={styles.note}>Reported by the desktop application.</span></li>}
          </ul>
        </Panel>
      </div>
      <Panel title="Modules" action={<span className={styles.mono}>{MODULES.length} registered</span>}>
        <ul className={styles.list}>
          {MODULES.map(module => (
            <li key={module.id}>
              <Badge tone={STATUS_TONE[module.implementationStatus]}>{STATUS_LABEL[module.implementationStatus]}</Badge>
              <span className={styles.name}>{module.name}</span>
              <span className={styles.mono}>{module.category} · {module.roadmap}</span>
              <span className={styles.grow} />
              {canShow(module, 'embedded') && <Button onClick={() => show(module.id)}>Open</Button>}
              {canShow(module, 'native') && <Button disabled={!desk.native} onClick={() => show(module.id, 'native')}>Window</Button>}
              <span className={styles.note} style={{ flexBasis: '100%' }}>{module.statusNote}</span>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  )
}
