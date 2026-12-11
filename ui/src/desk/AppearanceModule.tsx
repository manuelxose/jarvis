import { useState } from 'react'
import { Button } from '../components/foundations/Button'
import { Panel } from '../components/layout/Panel'
import { CONTROLS, PRESETS, QUALITY_OPTIONS, effective, type AppearanceValues, type Control } from './appearance'
import { desk, useDesk } from './desk-store'
import styles from './desk.module.css'

const GROUPS = ['Transparency', 'Optics', 'Motion', 'Reactor'] as const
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
    if (!key) return setMessage('Give the preset a name.')
    if (Object.hasOwn(PRESETS, key)) return setMessage('That name belongs to a built-in preset. Choose another one.')
    desk.act({ type: 'preset.save', name: key, values })
    desk.act({ type: 'appearance', preset: key })
    setName('')
    setMessage(`Saved as ${key}.`)
  }

  function importPreset() {
    try {
      const parsed = JSON.parse(transfer) as { name?: unknown; values?: unknown }
      const key = cleanName(typeof parsed.name === 'string' ? parsed.name : '')
      if (!key || Object.hasOwn(PRESETS, key) || !parsed.values || typeof parsed.values !== 'object') throw new Error('shape')
      // Unknown keys and out-of-range numbers are dropped here and again by the shell.
      desk.act({ type: 'preset.save', name: key, values: effective({ preset: 'CINEMATIC', values: parsed.values as AppearanceValues }, {}) })
      desk.act({ type: 'appearance', preset: key })
      setMessage(`Imported ${key}.`)
    } catch {
      setMessage('Not a preset: expected {"name": "...", "values": {...}} with a name that is not built in.')
    }
  }

  return (
    <div className={styles.stack}>
      <Panel title="Appearance">
        <div className={styles.stack}>
          <div className={styles.row} role="group" aria-label="Presets">
            {[...Object.keys(PRESETS), ...Object.keys(presets)].map(key => (
              <Button key={key} variant={appearance.preset === key ? 'primary' : 'default'} aria-pressed={appearance.preset === key} onClick={() => desk.act({ type: 'appearance', preset: key })}>{key}</Button>
            ))}
          </div>
          <p className={styles.note}>
            A preset is a starting point: move any control below and it applies at once, in every window.
            {Object.keys(appearance.values).length ? ' This one has been changed since it was selected.' : ''}
          </p>
          <div className={styles.row}>
            <Button onClick={() => desk.act({ type: 'appearance', preset: appearance.preset })} disabled={!Object.keys(appearance.values).length}>Reset to {appearance.preset}</Button>
            <input className={styles.input} aria-label="New preset name" placeholder="New preset name" maxLength={40} value={name} onChange={event => setName(event.target.value)} />
            <Button onClick={save} disabled={!desk.native}>Save as preset</Button>
            {custom && <Button variant="danger" onClick={() => { desk.act({ type: 'preset.delete', name: appearance.preset }); desk.act({ type: 'appearance', preset: 'CINEMATIC' }) }}>Delete {appearance.preset}</Button>}
          </div>
          {!desk.native && <p className={styles.note}>Saved presets need the desktop application. In the browser the controls still apply to this page.</p>}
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
              {group === 'Motion' && (
                <label className={styles.check}>
                  <input type="checkbox" checked={values.reducedMotion === true} onChange={event => set({ reducedMotion: event.target.checked })} />
                  Reduced motion
                </label>
              )}
              {group === 'Reactor' && (
                <label className={styles.row}>
                  <span className={styles.note}>Render quality</span>
                  <select className={styles.select} value={String(values.quality)} onChange={event => set({ quality: event.target.value })}>
                    {QUALITY_OPTIONS.map(option => <option key={option} value={option}>{option === 'auto' ? 'Automatic' : option}</option>)}
                  </select>
                </label>
              )}
            </div>
          </Panel>
        ))}
      </div>
      <Panel title="Import and export">
        <div className={styles.stack}>
          <textarea className={styles.textarea} aria-label="Preset as JSON" spellCheck={false} value={transfer} onChange={event => setTransfer(event.target.value)} placeholder='{"name": "My preset", "values": { ... }}' />
          <div className={styles.row}>
            <Button onClick={() => setTransfer(JSON.stringify({ name: appearance.preset, values }, null, 1))}>Export current</Button>
            <Button onClick={importPreset} disabled={!desk.native || !transfer.trim()}>Import</Button>
          </div>
        </div>
      </Panel>
    </div>
  )
}
