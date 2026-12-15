import { useState } from 'react'
import { Button } from '../components/foundations/Button'
import { Panel } from '../components/layout/Panel'
import { CONTROLS, PRESETS, QUALITY_OPTIONS, effective, type AppearanceValues, type Control } from './appearance'
import { desk, useDesk } from './desk-store'
import styles from './desk.module.css'

const GROUPS = ['Transparencia', 'Óptica', 'Movimiento', 'Reactor'] as const
/** The same rule as desktop/src/desk.js, so the name applied is the name stored. */
const cleanName = (value: string) => value.replace(/[^\w .-]/g, '').trim().slice(0, 40)

export function Slider({ control, value, onChange }: { control: Pick<Control, 'label' | 'min' | 'max' | 'step' | 'hint'>; value: number; onChange: (value: number) => void }) {
  return (
    <label className={styles.field} title={control.hint}>
      <span>{control.label}</span>
      <output>{value.toFixed(control.max > 4 ? 0 : 2)}</output>
      <input type="range" min={control.min} max={control.max} step={control.step} value={value} onChange={event => onChange(Number(event.target.value))} />
    </label>
  )
}

/** Every visual setting of the environment. Changes apply while the slider moves, in every window, and are kept. */
export function AppearanceModule() {
  const { state } = useDesk()
  const { appearance, presets } = state
  const values = effective(appearance, presets)
  const set = (patch: AppearanceValues) => desk.act({ type: 'appearance', values: patch })
  const [name, setName] = useState('')
  const [transfer, setTransfer] = useState('')
  const [message, setMessage] = useState('')
  const custom = Object.hasOwn(presets, appearance.preset)

  function save() {
    const key = cleanName(name)
    if (!key) return setMessage('Dé un nombre al preajuste.')
    if (Object.hasOwn(PRESETS, key)) return setMessage('Ese nombre es de un preajuste incluido. Elija otro.')
    desk.act({ type: 'preset.save', name: key, values })
    desk.act({ type: 'appearance', preset: key })
    setName('')
    setMessage(`Guardado como ${key}.`)
  }

  function importPreset() {
    try {
      const parsed = JSON.parse(transfer) as { name?: unknown; values?: unknown }
      const key = cleanName(typeof parsed.name === 'string' ? parsed.name : '')
      if (!key || Object.hasOwn(PRESETS, key) || !parsed.values || typeof parsed.values !== 'object') throw new Error('shape')
      // Unknown keys and out-of-range numbers are dropped here and again by the shell.
      desk.act({ type: 'preset.save', name: key, values: effective({ preset: 'CINEMATIC', values: parsed.values as AppearanceValues }, {}) })
      desk.act({ type: 'appearance', preset: key })
      setMessage(`Importado ${key}.`)
    } catch {
      setMessage('No es un preajuste: se esperaba {"name": "...", "values": {...}} con un nombre que no sea de los incluidos.')
    }
  }

  return (
    <div className={styles.stack}>
      <Panel title="Aspecto">
        <div className={styles.stack}>
          <div className={styles.row} role="group" aria-label="Preajustes">
            {[...Object.keys(PRESETS), ...Object.keys(presets)].map(key => (
              <Button key={key} variant={appearance.preset === key ? 'primary' : 'default'} aria-pressed={appearance.preset === key} onClick={() => desk.act({ type: 'appearance', preset: key })}>{key}</Button>
            ))}
          </div>
          <p className={styles.note}>
            Un preajuste es un punto de partida: cualquier control de abajo se aplica al instante, en todas las ventanas.
            {Object.keys(appearance.values).length ? ' Este se ha modificado desde que se eligió.' : ''}
          </p>
          <div className={styles.row}>
            <Button onClick={() => desk.act({ type: 'appearance', preset: appearance.preset })} disabled={!Object.keys(appearance.values).length}>Volver a {appearance.preset}</Button>
            <input className={styles.input} aria-label="Nombre del nuevo preajuste" placeholder="Nombre del preajuste" maxLength={40} value={name} onChange={event => setName(event.target.value)} />
            <Button onClick={save} disabled={!desk.native}>Guardar como preajuste</Button>
            {custom && <Button variant="danger" onClick={() => { desk.act({ type: 'preset.delete', name: appearance.preset }); desk.act({ type: 'appearance', preset: 'CINEMATIC' }) }}>Eliminar {appearance.preset}</Button>}
          </div>
          {!desk.native && <p className={styles.note}>Los preajustes guardados necesitan la aplicación de escritorio. En el navegador los controles se aplican igualmente a esta página.</p>}
          {message && <p className={styles.note} role="status">{message}</p>}
        </div>
      </Panel>
      <div className={styles.groups}>
        {GROUPS.map(group => (
          <Panel key={group} title={group}>
            <div className={styles.stack}>
              {CONTROLS.filter(control => control.group === group).map(control => (
                <Slider key={control.key} control={control} value={values[control.key] as number} onChange={value => set({ [control.key]: value })} />
              ))}
              {group === 'Movimiento' && (
                <label className={styles.check}>
                  <input type="checkbox" checked={values.reducedMotion === true} onChange={event => set({ reducedMotion: event.target.checked })} />
                  Movimiento reducido
                </label>
              )}
              {group === 'Reactor' && (
                <label className={styles.row}>
                  <span className={styles.note}>Calidad de renderizado</span>
                  <select className={styles.select} value={String(values.quality)} onChange={event => set({ quality: event.target.value })}>
                    {QUALITY_OPTIONS.map(option => <option key={option} value={option}>{option === 'auto' ? 'Automática' : option}</option>)}
                  </select>
                </label>
              )}
            </div>
          </Panel>
        ))}
      </div>
      <Panel title="Importar y exportar">
        <div className={styles.stack}>
          <textarea className={styles.textarea} aria-label="Preajuste en JSON" spellCheck={false} value={transfer} onChange={event => setTransfer(event.target.value)} placeholder='{"name": "Mi preajuste", "values": { ... }}' />
          <div className={styles.row}>
            <Button onClick={() => setTransfer(JSON.stringify({ name: appearance.preset, values }, null, 1))}>Exportar el actual</Button>
            <Button onClick={importPreset} disabled={!desk.native || !transfer.trim()}>Importar</Button>
          </div>
        </div>
      </Panel>
    </div>
  )
}
