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

const PROFILE_LABEL: Record<CompositorProfile, string> = { 'true-alpha': 'Transparencia real', acrylic: 'Acrílico (desenfoque nativo)', mica: 'Mica (tinte del fondo de pantalla)', opaque: 'Opaco (compatibilidad)' }
const STATUS_TONE: Record<ImplementationStatus, 'success' | 'info' | 'warning' | 'danger' | 'neutral'> = {
  FUNCTIONAL: 'success', PARTIALLY_FUNCTIONAL: 'info', PLANNED: 'warning', BLOCKED: 'danger', UNSUPPORTED: 'neutral',
}
const MODE_LABEL: Record<string, string> = {
  HIDDEN: 'Oculto (bandeja)', OVERLAY_COMPACT: 'Modo compacto', OVERLAY_EXPANDED: 'Modo compacto, expandido', COMMAND_CENTER_WINDOWED: 'Centro de mando', COMMAND_CENTER_FULLSCREEN: 'Centro de mando, pantalla completa',
}
const OPACITY = { label: 'Opacidad', min: 0.3, max: 1, step: 0.01 }

function Workspaces({ state }: { state: DeskState }) {
  const [name, setName] = useState('')
  const [transfer, setTransfer] = useState('')
  const [message, setMessage] = useState('')

  function importWorkspace() {
    try {
      const workspace = JSON.parse(transfer) as Workspace
      if (!workspace || typeof workspace.id !== 'string' || typeof workspace.name !== 'string') throw new Error('shape')
      desk.act({ type: 'workspace.import', workspace }) // the shell validates every field again
      setMessage(`Importado ${workspace.name}.`)
    } catch {
      setMessage('No es un espacio de trabajo: se esperaba el JSON que exporta uno.')
    }
  }

  return (
    <Panel title="Espacios de trabajo guardados" action={<span className={styles.mono}>{state.workspaces.length} de 24</span>}>
      <div className={styles.stack}>
        <div className={styles.row}>
          <input className={styles.input} aria-label="Nombre del espacio de trabajo" placeholder="Nombre del espacio" maxLength={40} value={name} onChange={event => setName(event.target.value)} />
          <Button disabled={!desk.native || !name.trim()} onClick={() => { desk.act({ type: 'workspace.save', name }); setName('') }}>Guardar la disposición actual</Button>
        </div>
        <p className={styles.note}>Un espacio de trabajo guarda el modo de ventana, las ventanas abiertas con su posición, tamaño, pantalla y opciones, el HUD, el aspecto y la disposición del Centro de mando.</p>
        {state.workspaces.length > 0 && (
          <ul className={styles.list}>
            {state.workspaces.map((workspace, index) => (
              <li key={workspace.id}>
                <span className={styles.name}>{workspace.name}</span>
                {state.activeWorkspace === workspace.id && <Badge tone="info">Activo</Badge>}
                <span className={styles.grow} />
                <Button onClick={() => desk.act({ type: 'workspace.apply', id: workspace.id })}>Aplicar</Button>
                <Button disabled={!name.trim()} title="Escriba antes el nuevo nombre arriba" onClick={() => { desk.act({ type: 'workspace.rename', id: workspace.id, name }); setName('') }}>Renombrar</Button>
                <Button onClick={() => desk.act({ type: 'workspace.import', workspace: { ...workspace, id: `${workspace.id.slice(0, 26)}-copy`, name: `${workspace.name.slice(0, 34)} copia` } })}>Duplicar</Button>
                <Button onClick={() => setTransfer(JSON.stringify(workspace, null, 1))}>Exportar</Button>
                <button type="button" className={styles.chrome} aria-label={`Subir ${workspace.name}`} disabled={index === 0} onClick={() => desk.act({ type: 'workspace.move', id: workspace.id, delta: -1 })}>↑</button>
                <button type="button" className={styles.chrome} aria-label={`Bajar ${workspace.name}`} disabled={index === state.workspaces.length - 1} onClick={() => desk.act({ type: 'workspace.move', id: workspace.id, delta: 1 })}>↓</button>
                <Button variant="danger" onClick={() => desk.act({ type: 'workspace.delete', id: workspace.id })}>Eliminar</Button>
              </li>
            ))}
          </ul>
        )}
        <textarea className={styles.textarea} aria-label="Espacio de trabajo en JSON" spellCheck={false} value={transfer} onChange={event => setTransfer(event.target.value)} placeholder="Exporte un espacio de trabajo o pegue uno aquí para importarlo" />
        <div className={styles.row}>
          <Button disabled={!desk.native || !transfer.trim()} onClick={importWorkspace}>Importar</Button>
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
    <Panel title="Ventanas" action={<span className={styles.mono}>{open.length} abiertas</span>}>
      <div className={styles.stack}>
        <div className={styles.row}>
          <select className={styles.select} aria-label="Módulo que abrir en una ventana" value={pick} onChange={event => setPick(event.target.value)}>
            <option value="">Abrir un módulo en su propia ventana…</option>
            {MODULES.filter(module => canShow(module, 'native') && !state.panels[module.id]?.open).map(module => <option key={module.id} value={module.id}>{module.name}</option>)}
          </select>
          <Button disabled={!desk.native || !pick} onClick={() => { show(pick, 'native'); setPick('') }}>Abrir</Button>
        </div>
        {open.length > 0 && (
          <ul className={styles.list}>
            {open.map(([id, panel]) => {
              const next = nextDisplay(state, panel.displayId)
              return (
                <li key={id}>
                  <span className={styles.name}>{moduleById(id)?.name ?? id}</span>
                  <span className={styles.mono}>{panel.width}×{panel.height}{state.displays.length > 1 ? ` · ${state.displays.find(display => display.id === panel.displayId)?.label ?? 'pantalla'}` : ''}</span>
                  <span className={styles.grow} />
                  <label className={styles.check}><input type="checkbox" checked={panel.alwaysOnTop} onChange={event => desk.act({ type: 'panel.set', module: id, alwaysOnTop: event.target.checked })} />Siempre visible</label>
                  <label className={styles.check}><input type="checkbox" checked={panel.clickThrough} onChange={event => desk.act({ type: 'panel.set', module: id, clickThrough: event.target.checked })} />Dejar pasar el ratón</label>
                  <Button onClick={() => desk.act({ type: 'panel.focus', module: id })}>Enfocar</Button>
                  {next !== undefined && <Button onClick={() => desk.act({ type: 'panel.display', module: id, displayId: next })}>Pantalla siguiente</Button>}
                  <Button onClick={() => desk.act({ type: 'panel.close', module: id })}>Cerrar</Button>
                  <div style={{ flexBasis: '100%' }}>
                    <Slider control={OPACITY} value={panel.opacity ?? state.windowOpacity} onChange={value => desk.act({ type: 'panel.set', module: id, opacity: value })} />
                  </div>
                </li>
              )
            })}
          </ul>
        )}
        <p className={styles.note}>Una ventana que deja pasar el ratón no se puede pulsar, así que se restablece desde aquí, desde el menú de la bandeja o con el atajo de recuperación.</p>
      </div>
    </Panel>
  )
}

function Hud({ state }: { state: DeskState }) {
  const { hud } = state
  return (
    <Panel title="HUD ambiental">
      <div className={styles.stack}>
        <div className={styles.row}>
          <label className={styles.check}><input type="checkbox" disabled={!desk.native} checked={hud.enabled} onChange={event => desk.act({ type: 'hud', enabled: event.target.checked })} />Mostrar en el escritorio</label>
          <label className={styles.check}><input type="checkbox" disabled={!hud.enabled} checked={hud.interactive} onChange={event => desk.act({ type: 'hud', interactive: event.target.checked })} />Desbloquear para moverlo</label>
        </div>
        <div className={styles.row} role="group" aria-label="Indicadores del HUD">
          {HUD_ELEMENTS.map(element => (
            <label key={element.id} className={styles.check}>
              <input type="checkbox" checked={!hud.hidden.includes(element.id)} onChange={event => desk.act({ type: 'hud', hidden: event.target.checked ? hud.hidden.filter(id => id !== element.id) : [...hud.hidden, element.id] })} />
              {element.name}
            </label>
          ))}
        </div>
        <p className={styles.note}>Bloqueado, el HUD nunca toma el ratón ni el teclado: los clics llegan a la aplicación de debajo. Es una ventana pequeña en una esquina, no una capa sobre toda la pantalla.</p>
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
      <Panel title="Modos de funcionamiento" action={<span className={styles.mono}>{state.mode ? MODE_LABEL[state.mode] : 'Revisión en el navegador'}</span>}>
        <ul className={styles.list}>
          {builtInWorkspaces().map(({ description, ...workspace }) => (
            <li key={workspace.id}>
              <span className={styles.name}>{workspace.name}</span>
              {state.activeWorkspace === workspace.id && <Badge tone="info">Activo</Badge>}
              <span className={styles.grow} />
              <Button disabled={!desk.native} onClick={() => desk.act({ type: 'workspace.apply', workspace })}>Activar</Button>
              <span className={styles.note} style={{ flexBasis: '100%' }}>{description}</span>
            </li>
          ))}
        </ul>
        {!desk.native && <p className={styles.note}>Los modos, las ventanas y el HUD son ventanas reales del sistema operativo: necesitan la aplicación de escritorio.</p>}
      </Panel>
      <div className={styles.groups}>
        <Windows state={state} />
        <Hud state={state} />
        <Workspaces state={state} />
        <Panel title="Compositor nativo">
          <div className={styles.stack}>
            <div className={styles.row}>
              <select className={styles.select} aria-label="Perfil del compositor" disabled={self.kind !== 'center'} value={state.compositor} onChange={event => desk.act({ type: 'compositor', profile: event.target.value })}>
                {profiles.map(profile => <option key={profile} value={profile} disabled={state.capabilities[profile]?.supported === false}>{PROFILE_LABEL[profile]}</option>)}
              </select>
              <span className={styles.note}>Al cambiarlo se reconstruyen todas las ventanas de Jarvis.</span>
            </div>
            <ul className={styles.list}>
              {profiles.map(profile => (
                <li key={profile}>
                  <Badge tone={state.capabilities[profile]?.supported ? 'success' : 'neutral'}>{state.capabilities[profile]?.supported ? 'Disponible' : 'No disponible'}</Badge>
                  <span className={styles.name}>{PROFILE_LABEL[profile]}</span>
                  <span className={styles.note} style={{ flexBasis: '100%' }}>{state.capabilities[profile]?.note ?? 'Lo comunica la aplicación de escritorio.'}</span>
                </li>
              ))}
            </ul>
            <Slider control={{ ...OPACITY, label: 'Opacidad de toda la ventana', hint: 'La aplica Windows a todas las ventanas de Jarvis, texto incluido. La opacidad de paneles y de fondo de Aspecto deja el texto sólido.' }} value={state.windowOpacity} onChange={value => desk.act({ type: 'windowOpacity', value })} />
            <p className={styles.note}>Para bajo consumo: transparencia real con el preajuste de aspecto PERFORMANCE (sin desenfoque, resplandor, grano ni bloom).</p>
          </div>
        </Panel>
        <Panel title="Recuperación">
          <div className={styles.stack}>
            <div className={styles.row}>
              <Button disabled={!desk.native} onClick={() => desk.act({ type: 'recover' })}>Recuperar la interfaz</Button>
              <Button disabled={!desk.native} onClick={() => desk.act({ type: 'reset.layout' })}>Restablecer la disposición</Button>
            </div>
            <p className={styles.note}>Recuperar restaura el aspecto por defecto, la opacidad completa y las ventanas pulsables, y devuelve cada ventana a una pantalla. También está en el menú de la bandeja y en Ctrl+Alt+Shift+R. Restablecer la disposición cierra todas las ventanas y olvida sus posiciones.</p>
          </div>
        </Panel>
        <Panel title="Pantallas" action={<span className={styles.mono}>{state.displays.length}</span>}>
          <ul className={styles.list}>
            {state.displays.map(display => (
              <li key={display.id}>
                <span className={styles.name}>{display.label || `Pantalla ${display.id}`}</span>
                {display.primary && <Badge tone="info">Principal</Badge>}
                <span className={styles.grow} />
                <span className={styles.mono}>{display.bounds.width}×{display.bounds.height} en {display.bounds.x},{display.bounds.y} · {Math.round(display.scaleFactor * 100)}%</span>
              </li>
            ))}
            {!state.displays.length && <li><span className={styles.note}>Lo comunica la aplicación de escritorio.</span></li>}
          </ul>
        </Panel>
      </div>
      <Panel title="Módulos" action={<span className={styles.mono}>{MODULES.length} registrados</span>}>
        <ul className={styles.list}>
          {MODULES.map(module => (
            <li key={module.id}>
              <Badge tone={STATUS_TONE[module.implementationStatus]}>{STATUS_LABEL[module.implementationStatus]}</Badge>
              <span className={styles.name}>{module.name}</span>
              <span className={styles.mono}>{module.category} · {module.roadmap}</span>
              <span className={styles.grow} />
              {canShow(module, 'embedded') && <Button onClick={() => show(module.id)}>Abrir</Button>}
              {canShow(module, 'native') && <Button disabled={!desk.native} onClick={() => show(module.id, 'native')}>Ventana</Button>}
              <span className={styles.note} style={{ flexBasis: '100%' }}>{module.statusNote}</span>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  )
}
