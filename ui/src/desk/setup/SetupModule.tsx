/**
 * Guided setup and the permanent Configuration Center: one screen over one state machine (src/jarvis/setup).
 * While the guide is unfinished it walks the stages in order; afterwards the same stages are panels to reconfigure.
 * Buttons and voice send the same operations; nothing is decided or validated here.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { EmptyState } from '../../components/data/EmptyState'
import { Badge } from '../../components/foundations/Badge'
import { Button } from '../../components/foundations/Button'
import { Panel } from '../../components/layout/Panel'
import desk from '../desk.module.css'
import { call, hush, inDesktop, speak, useSetupEvent, type Field, type SetupState, type StageView } from './client'
import styles from './setup.module.css'
import { Widgets } from './widgets'

const LOADING_VOICE = 'Estoy preparando mi voz. La primera vez puede tardar un par de minutos; después respondo en unos segundos.'
const QUESTIONS = ['¿Qué significa esto?', '¿Por qué lo recomiendas?', '¿Cuánto cuesta?', '¿Qué pasa si digo que no?', '¿Puedo cambiarlo después?']
type Values = Record<string, unknown>
const valuesOf = (view: StageView): Values => Object.fromEntries(view.fields.filter(f => f.visible).map(f => [f.id, f.value]))

function FieldControl({ field, value, error, onChange }: { field: Field; value: unknown; error?: string; onChange: (value: unknown, commit: boolean) => void }) {
  const describe = `${field.id}-why`
  const why = (field.why || field.hint || error) && <p id={describe} className={desk.note} role={error ? 'alert' : undefined}>{error || field.why || field.hint}</p>
  if (field.type === 'choice' || field.type === 'multi') {
    const many = field.type === 'multi', chosen = many ? ((value as string[] | undefined) ?? []) : [value]
    return (
      <fieldset className={styles.field} aria-describedby={why ? describe : undefined}>
        <legend>{field.label}</legend>
        {(field.options ?? []).map(option => (
          <label key={option.value} className={styles.option} data-checked={chosen.includes(option.value)}>
            <input type={many ? 'checkbox' : 'radio'} name={field.id} disabled={option.disabled} checked={chosen.includes(option.value)}
              onChange={event => onChange(many ? (event.target.checked ? [...chosen, option.value] : chosen.filter(v => v !== option.value)) : option.value, true)} />
            <span><strong>{option.label}</strong>{option.hint && <><br /><span className={desk.note}>{option.hint}</span></>}</span>
          </label>
        ))}
        {why}
      </fieldset>
    )
  }
  if (field.type === 'toggle') {
    return <div className={styles.field}><label className={desk.check}><input type="checkbox" checked={value === true} aria-describedby={why ? describe : undefined} onChange={event => onChange(event.target.checked, true)} />{field.label}</label>{why}</div>
  }
  if (field.type === 'range' || field.type === 'number') {
    return (
      <div className={styles.field}>
        <label className={desk.field}><span>{field.label}</span><output>{String(value ?? '')}</output>
          <input type={field.type} className={field.type === 'number' ? desk.input : undefined} min={field.min} max={field.max} value={Number(value ?? field.min ?? 0)} aria-describedby={why ? describe : undefined}
            onChange={event => onChange(Number(event.target.value), false)} /></label>
        {why}
      </div>
    )
  }
  if (field.type === 'folders') {
    return (
      <div className={styles.field}>
        <label>{field.label}
          <textarea className={desk.textarea} placeholder="Una carpeta por línea, por ejemplo C:\Users\usted\Documents" aria-describedby={why ? describe : undefined}
            value={((value as string[] | undefined) ?? []).join('\n')} onChange={event => onChange(event.target.value.split('\n').map(line => line.trim()).filter(Boolean), false)} /></label>
        {why}
      </div>
    )
  }
  return (
    <div className={styles.field}>
      <label className={desk.stack}>{field.label}
        <input className={desk.input} type="text" maxLength={field.max} value={String(value ?? '')} aria-describedby={why ? describe : undefined} aria-invalid={Boolean(error)} onChange={event => onChange(event.target.value, false)} /></label>
      {why}
    </div>
  )
}

export function SetupModule() {
  const [state, setState] = useState<SetupState | null>(null)
  const [view, setView] = useState<StageView | null>(null)
  const [values, setValues] = useState<Values>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [listening, setListening] = useState(false)
  const spoken = useRef('')

  const show = useCallback((next: StageView, prefs: SetupState['preferences']) => {
    setView(next)
    setValues(valuesOf(next))
    setErrors({})
    if (spoken.current !== next.id) { spoken.current = next.id; setMessage(''); speak(next.say, prefs) }
  }, [])
  /** Takes a new state from the service; the stage on screen follows the guide, or stays put in the Configuration Center. */
  const adopt = useCallback(async (next: SetupState, stay?: string) => {
    setState(next)
    const target = stay ?? (next.finished ? (view && next.panels.some(p => p.id === view.id) ? view.id : 'repair') : next.current.id)
    if (!next.finished && target === next.current.id) { show(next.current, next.preferences); return }
    const reply = await call<StageView>('stage.get', { stage: target })
    if (reply.ok) show(reply.result, next.preferences); else setMessage(reply.error)
  }, [show, view])
  const reload = useCallback(async (stay?: string) => {
    const reply = await call<SetupState>('state')
    if (reply.ok) await adopt(reply.result, stay); else setMessage(reply.error)
  }, [adopt])
  useEffect(() => { void reload() }, []) // eslint-disable-line react-hooks/exhaustive-deps -- once, on mount
  useEffect(() => hush, [])
  // Jarvis's own voice loads a model the first time: say so instead of staying silent.
  useSetupEvent(event => {
    if (event.event === 'voice.say.loading') setMessage(LOADING_VOICE)
    else if (event.event === 'voice.say.done') setMessage(now => (now === LOADING_VOICE ? '' : now))
  })

  if (!inDesktop()) return <Panel title="Configuración"><EmptyState title="Solo en la aplicación de escritorio" description="La guía de instalación y el Centro de configuración necesitan la aplicación de escritorio de Jarvis." /></Panel>
  if (!state || !view) return <Panel title="Configuración"><p className={desk.note} role="status">{message || 'Preparando la configuración…'}</p></Panel>

  const guided = !state.finished
  const last = guided && state.order[state.order.length - 1]?.id === view.id
  const run = async <T,>(op: string, args: Record<string, unknown>): Promise<T | null> => {
    setBusy(true)
    const reply = await call<T>(op, args)
    setBusy(false)
    if (reply.ok) { setErrors({}); return reply.result }
    setErrors(reply.errors ?? {})
    setMessage(reply.error)
    return null
  }
  const change = async (field: Field, value: unknown, commit: boolean) => {
    const next = { ...values, [field.id]: value }
    setValues(next)
    if (!commit) return
    // A choice can show or hide other questions: it is stored at once and the stage is asked again.
    const result = await run<SetupState>('stage.answer', { stage: view.id, values: next, advance: false })
    if (result) await adopt(result, view.id)
  }
  const forward = async () => {
    const answered = await run<SetupState>('stage.answer', { stage: view.id, values, advance: guided })
    if (!answered) return
    if (!guided) { setMessage('Guardado y aplicado.'); await adopt(answered, view.id); return }
    if (!last) { await adopt(answered); return }
    const finished = await run<SetupState>('finish', {})
    if (finished) { spoken.current = ''; await adopt(finished, 'repair') }
  }
  const navigate = async (op: string, args: Record<string, unknown> = {}) => { const next = await run<SetupState>(op, args); if (next) await adopt(next) }
  const open = async (id: string) => {
    if (guided) { await navigate('nav.goto', { stage: id }); return }
    const reply = await call<StageView>('stage.get', { stage: id })
    if (reply.ok) show(reply.result, state.preferences); else setMessage(reply.error)
  }
  const ask = async (text: string) => {
    if (!text.trim()) return
    const reply = await call<{ answer: string }>('ask', { stage: view.id, text })
    const answer = reply.ok ? reply.result.answer : reply.error
    setMessage(answer)
    setQuestion('')
    speak(answer, state.preferences)
  }
  const listen = async () => {
    hush()
    setListening(true)
    const reply = await call<{ heard: string; say?: string; error?: string; state?: SetupState }>('speech.listen', { stage: view.id, seconds: 6 })
    setListening(false)
    if (!reply.ok) { setMessage(reply.error); return }
    const said = reply.result.error ?? reply.result.say ?? ''
    setMessage(reply.result.heard ? `Le he entendido: «${reply.result.heard}». ${said}` : said)
    if (said) speak(said, state.preferences)
    if (reply.result.state) await adopt(reply.result.state, guided ? undefined : view.id)
  }
  const mode = async (target: 'voice' | 'manual') => { const next = await run<SetupState>('mode.set', { mode: target }); if (next) setState(next) }
  const items = guided ? state.order.map(item => ({ id: item.id, label: item.title, status: item.status })) : state.panels.map(item => ({ id: item.id, label: item.panel, status: '' }))

  return (
    <Panel title={guided ? 'Puesta en marcha de Jarvis' : 'Centro de configuración'} className={styles.root} data-large={state.preferences.large_text === true}
      action={<span className={desk.row}>
        {guided && <Badge tone="info">{Math.round(state.progress * 100)} %</Badge>}
        <Button role="switch" aria-checked={state.mode === 'voice'} onClick={() => { void mode(state.mode === 'voice' ? 'manual' : 'voice') }}>{state.mode === 'voice' ? 'Modo voz' : 'Modo manual'}</Button>
      </span>}>
      {state.recovered && <p className={desk.note} role="status">He recuperado su configuración tras un problema: {state.recovered}</p>}
      <div className={styles.layout}>
        <nav aria-label={guided ? 'Pasos de la guía' : 'Paneles de configuración'}>
          <ol className={styles.steps}>
            {items.map(item => (
              <li key={item.id}>
                <button type="button" aria-current={item.id === view.id ? 'step' : undefined} disabled={busy || (guided && item.status === 'pending' && item.id !== state.current.id)}
                  data-status={item.status} onClick={() => { void open(item.id) }}>{item.label}</button>
              </li>
            ))}
          </ol>
        </nav>
        <div className={styles.stage}>
          <h3 className={styles.title}>{view.title}</h3>
          <p className={styles.say}>{view.say}</p>
          {view.recommendation && !view.say.includes(view.recommendation) && <p className={styles.recommendation}><strong>Mi recomendación.</strong> {view.recommendation}</p>}
          {view.fields.filter(field => field.visible).map(field => (
            <FieldControl key={field.id} field={field} value={values[field.id]} error={errors[field.id]} onChange={(value, commit) => { void change(field, value, commit) }} />
          ))}
          <Widgets view={view} state={state} refresh={() => { void reload(view.id) }} />
          <div className={styles.ask}>
            <div className={desk.row}>
              {QUESTIONS.map(text => <Button key={text} onClick={() => { void ask(text) }}>{text}</Button>)}
            </div>
            <form className={desk.row} onSubmit={event => { event.preventDefault(); void ask(question) }}>
              <input className={`${desk.input} ${desk.grow}`} aria-label="Pregunte lo que quiera sobre este paso" placeholder="Pregunte lo que quiera sobre este paso" value={question} onChange={event => setQuestion(event.target.value)} />
              <Button type="submit" disabled={!question.trim()}>Preguntar</Button>
              <Button type="button" disabled={listening} onClick={() => { void listen() }}>{listening ? 'Le escucho…' : 'Responder hablando'}</Button>
              <Button type="button" onClick={() => speak(view.say, { ...state.preferences, text_only: false })}>Repetir</Button>
            </form>
            {message && <p className={styles.answer} role="status" aria-live="polite">{message}</p>}
          </div>
          <div className={styles.actions}>
            {guided && <Button disabled={busy || state.order[0]?.id === view.id} onClick={() => { void navigate('nav.back') }}>Atrás</Button>}
            {guided && view.optional && <Button disabled={busy} onClick={() => { void navigate('stage.skip', { stage: view.id }) }}>Omitir por ahora</Button>}
            <Button variant="primary" disabled={busy} onClick={() => { void forward() }}>{guided ? (last ? 'Terminar' : 'Continuar') : 'Guardar cambios'}</Button>
          </div>
        </div>
      </div>
    </Panel>
  )
}
