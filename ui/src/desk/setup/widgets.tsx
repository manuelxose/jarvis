/** The live parts of a setup stage. Every control here runs a real operation of the setup service; none is decorative. */
import { useEffect, useState, type ReactNode } from 'react'
import { Badge } from '../../components/foundations/Badge'
import { Button } from '../../components/foundations/Button'
import { AppearanceModule } from '../AppearanceModule'
import desk from '../desk.module.css'
import { call, gb, hasSpanishVoice, playWav, speak, useJob, useSetupEvent, type SetupState, type StageView } from './client'
import styles from './setup.module.css'

interface WidgetProps { view: StageView; state: SetupState; refresh: () => void }
type Row = Record<string, unknown>
const text = (value: unknown): string => (value === null || value === undefined ? '' : String(value))
const Note = ({ children, alert }: { children: ReactNode; alert?: boolean }) => <p className={desk.note} role={alert ? 'alert' : undefined}>{children}</p>

/** A destructive action only runs after the owner types the word shown. (Electron has no window.prompt.) */
function ConfirmWord({ word, label, disabled, onConfirm }: { word: string; label: string; disabled?: boolean; onConfirm: (typed: string) => void }) {
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const close = () => { setOpen(false); setTyped('') }
  if (!open) return <Button variant="danger" disabled={disabled} onClick={() => setOpen(true)}>{label}</Button>
  return (
    <span className={desk.row}>
      <input className={desk.input} autoFocus aria-label={`Escriba ${word} para confirmar`} placeholder={`Escriba ${word}`} value={typed} onChange={event => setTyped(event.target.value)} />
      <Button variant="danger" disabled={typed !== word} onClick={() => { close(); onConfirm(typed) }}>Confirmar</Button>
      <Button onClick={close}>Cancelar</Button>
    </span>
  )
}

/** Loads one reply of the service when the widget appears, and again on demand. */
function useLoad<T>(op: string, args: Record<string, unknown> = {}): { data: T | null; error: string; reload: () => void } {
  const [state, setState] = useState<{ data: T | null; error: string }>({ data: null, error: '' })
  const [turn, setTurn] = useState(0)
  useEffect(() => {
    let live = true
    void call<T>(op, args).then(reply => { if (live) setState(reply.ok ? { data: reply.result, error: '' } : { data: null, error: reply.error }) })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- args are literals at every call site
  }, [op, turn])
  return { ...state, reload: () => setTurn(n => n + 1) }
}

function HardwareReport() {
  const first = useLoad<{ summary: string; profile: Row; facts: Row }>('hardware.get')
  const scan = useJob<{ summary: string; profile: Row; facts: Row }>('hardware')
  const [advanced, setAdvanced] = useState(false)
  const data = scan.result ?? first.data
  if (!data) return <Note alert={Boolean(first.error)}>{first.error || 'Analizando este ordenador…'}</Note>
  const p = data.profile
  const rows: [string, string][] = [
    ['Memoria', `${text(p.ram_total_gb)} GB (${text(p.ram_usable_gb)} utilizables)`],
    ['Gráfica para inteligencia', Number(p.vram_total_gb) > 0 ? `${text(p.vram_total_gb)} GB dedicados (${text(p.backend)})` : 'no disponible: usaré el procesador'],
    ['Disco libre', `${text(p.disk_free_gb)} GB`],
    ['Micrófonos', (p.microphones as string[] | undefined)?.join(', ') || 'ninguno detectado'],
    ['Altavoces', (p.speakers as string[] | undefined)?.join(', ') || 'ninguno detectado'],
    ['Pantallas', text(p.monitors)],
    ['Conexión a Internet', p.online ? 'sí' : 'no'],
    ['Alimentación', p.on_battery ? 'batería (el rendimiento puede bajar)' : 'conectado a la corriente'],
  ]
  return (
    <div className={desk.stack}>
      <p className={styles.say}>{data.summary}</p>
      {p.simulated === true && <Badge tone="warning">Perfil simulado: no es este equipo</Badge>}
      <dl className={styles.facts}>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {((p.notes as string[] | undefined) ?? []).map(note => <Note key={note}>{note}</Note>)}
      <div className={desk.row}>
        <Button disabled={scan.running} onClick={() => { void scan.run('hardware.get', { refresh: true }) }}>{scan.running ? 'Analizando…' : 'Volver a analizar'}</Button>
        <Button onClick={() => setAdvanced(v => !v)} aria-expanded={advanced}>{advanced ? 'Ocultar el informe técnico' : 'Ver el informe técnico'}</Button>
      </div>
      {scan.error && <Note alert>{scan.error}</Note>}
      {advanced && <pre className={styles.raw} tabIndex={0}>{JSON.stringify(data.facts, null, 2)}</pre>}
    </div>
  )
}

function SpeakerTest({ state }: WidgetProps) {
  const [heard, setHeard] = useState<boolean | null>(null)
  return (
    <div className={desk.stack}>
      <div className={desk.row}>
        <Button onClick={() => { setHeard(null); speak('Esta es una prueba de sonido. Si me oye con claridad, pulse «Sí, le oigo».', { ...state.preferences, text_only: false }) }}>Reproducir la prueba de sonido</Button>
        <Button onClick={() => setHeard(true)}>Sí, le oigo</Button>
        <Button onClick={() => setHeard(false)}>No oigo nada</Button>
      </div>
      {!hasSpanishVoice() && <Note>Windows no tiene instalada una voz en español; hablaré con la voz disponible hasta que instale la mía.</Note>}
      {heard === true && <Note>Perfecto. Puede ajustar el volumen y la velocidad con los controles de arriba.</Note>}
      {heard === false && <Note alert>Compruebe que los altavoces están encendidos y elegidos como salida en Windows (icono de sonido de la barra de tareas) y vuelva a probar. Mientras tanto puede seguir leyendo: marque «No hablar».</Note>}
    </div>
  )
}

function ListenTest({ view }: WidgetProps) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Row | null>(null)
  const listen = async () => {
    setBusy(true)
    const reply = await call<Row>('speech.listen', { stage: view.id, seconds: 6 })
    setBusy(false)
    setResult(reply.ok ? reply.result : { error: reply.error })
  }
  return (
    <div className={desk.stack}>
      <Note>Pulse el botón y diga con voz normal: «qué significa eso». Escucho durante seis segundos, en este equipo; nada sale de él.</Note>
      <div className={desk.row}><Button disabled={busy} onClick={() => { void listen() }}>{busy ? 'Escuchando…' : 'Probar el micrófono'}</Button></div>
      {result && (text(result.heard)
        ? <Note>Le he entendido: «{text(result.heard)}» (seguridad {Math.round(Number(result.confidence) * 100)} %).</Note>
        : <Note alert>{text(result.error) || text(result.say) || 'No he oído nada. Compruebe el micrófono elegido en Windows y vuelva a probar.'}</Note>)}
    </div>
  )
}

function ApiKeys() {
  const catalog = useLoad<{ entries: Row[] }>('models.catalog', { kind: 'llm' })
  const [present, setPresent] = useState<Record<string, boolean>>({})
  const [name, setName] = useState('')
  const [value, setValue] = useState('')
  const [message, setMessage] = useState('')
  const names = [...new Set((catalog.data?.entries ?? []).map(e => text(e.api_key_env)).filter(Boolean)), 'DASHSCOPE_API_KEY']
  const key = names.join(',')
  useEffect(() => {
    let live = true
    void Promise.all(names.map(async n => [n, await call<{ present: boolean }>('secret.has', { name: n })] as const)).then(rows => {
      if (live) setPresent(Object.fromEntries(rows.map(([n, reply]) => [n, reply.ok && reply.result.present])))
    })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` is the names
  }, [key, message])
  const save = async () => {
    const reply = await call<{ where: string }>('secret.set', { name: name || names[0], value })
    setValue('')
    setMessage(reply.ok ? `Guardada en el ${reply.result.where}. No se escribe en ningún archivo.` : reply.error)
  }
  const remove = async (target: string) => { const reply = await call('secret.delete', { name: target }); setMessage(reply.ok ? 'Clave eliminada.' : reply.error) }
  return (
    <div className={desk.stack}>
      <Note>Solo hace falta si elige un servicio externo. La clave se guarda cifrada por Windows, nunca en la configuración ni en las copias de seguridad.</Note>
      <ul className={desk.list}>{names.map(n => <li key={n}><span className={desk.grow}><code>{n}</code></span>
        <Badge tone={present[n] ? 'success' : 'neutral'}>{present[n] ? 'configurada' : 'sin configurar'}</Badge>
        {present[n] && <Button onClick={() => { void remove(n) }}>Eliminar</Button>}</li>)}</ul>
      <div className={desk.row}>
        <select className={desk.select} aria-label="Servicio" value={name || names[0]} onChange={event => setName(event.target.value)}>{names.map(n => <option key={n}>{n}</option>)}</select>
        <input className={`${desk.input} ${desk.grow}`} type="password" autoComplete="off" aria-label="Clave de acceso" placeholder="Pegue aquí la clave" value={value} onChange={event => setValue(event.target.value)} />
        <Button disabled={value.length < 8} onClick={() => { void save() }}>Guardar clave</Button>
      </div>
      {message && <Note>{message}</Note>}
    </div>
  )
}

function ModelTable() {
  const rec = useLoad<{ workloads: Record<string, Row>; explain: Record<string, string> }>('models.recommend')
  const bench = useJob<Row>('models.benchmark')
  const [progress, setProgress] = useState('')
  useSetupEvent(event => { if (event.event === 'models.benchmark.progress') setProgress(`${text(event.stage)} ${Math.round(Number(event.fraction) * 100)} %`) })
  useEffect(() => { if (bench.result) rec.reload() }, [bench.result]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!rec.data) return <Note alert={Boolean(rec.error)}>{rec.error || 'Calculando la recomendación…'}</Note>
  return (
    <div className={desk.stack}>
      <ul className={desk.list}>
        {Object.entries(rec.data.workloads).map(([id, workload]) => {
          const choice = workload.choice as Row | null
          return (
            <li key={id}>
              <span className={desk.grow}><strong>{text(workload.label) || 'Órdenes básicas'}</strong><br />
                <span className={desk.note}>{choice ? `${text(choice.name)} · ${choice.where === 'cloud' ? 'servicio externo' : choice.where === 'gpu' ? 'en su gráfica' : 'en su procesador'}` : (workload.why as string[] | undefined)?.[0] ?? 'Ningún modelo del catálogo cabe en este equipo.'}</span></span>
              {choice && <Badge tone={choice.measured ? 'success' : 'neutral'}>{choice.measured ? 'medido aquí' : 'estimación'}</Badge>}
              {choice && <details className={styles.why}><summary>Por qué</summary><p>{rec.data!.explain[id]}</p><ul>{(choice.why as string[]).map(w => <li key={w}>{w}</li>)}</ul><p>{text(choice.fit)}</p></details>}
              {choice && choice.where !== 'cloud' && <Button disabled={bench.running} onClick={() => { setProgress(''); void bench.run('models.benchmark', { id: text(choice.id) }) }}>Medir en este equipo</Button>}
            </li>
          )
        })}
      </ul>
      {bench.running && <Note>Midiendo el modelo de verdad (puede tardar unos minutos)… {progress}</Note>}
      {bench.error && <Note alert>{bench.error}</Note>}
      {bench.result && <Note>Medición: {text(bench.result.tokens_per_s)} tokens por segundo, primera palabra en {text(bench.result.ttft_s)} s, {Math.round(Number(bench.result.task_success) * 100)} % de aciertos, {text(bench.result.vram_gb)} GB de memoria gráfica.</Note>}
    </div>
  )
}

function VoiceAudition({ state }: WidgetProps) {
  const preview = useJob<Row>('voice.preview')
  const [times, setTimes] = useState<Record<string, Row>>({})
  const sentence = 'Buenas tardes. Todos los sistemas están a su disposición.'
  useEffect(() => {
    const result = preview.result
    if (!result) return
    setTimes(current => ({ ...current, [text(result.engine)]: result }))
    if (Array.isArray(result.chunks)) void playWav(result.chunks as string[]).catch(() => {})
  }, [preview.result])
  const engines: [string, string][] = [['sapi', 'Voz de Windows'], ['qwen_clone', 'Voz clonada (local)'], ['alibaba_qwen', 'Voz en la nube']]
  return (
    <div className={desk.stack}>
      <Note>Todas dicen la misma frase: «{sentence}»</Note>
      <div className={desk.row}>
        <Button onClick={() => speak(sentence, { ...state.preferences, text_only: false })}>Voz de arranque (ya disponible)</Button>
        {state.runtime_installed && engines.map(([id, label]) => <Button key={id} disabled={preview.running} onClick={() => { void preview.run('voice.preview', { engine: id, text: sentence }) }}>{label}</Button>)}
      </div>
      {!state.runtime_installed && <Note>Las demás voces podrán escucharse y medirse cuando el motor esté instalado, desde el Estudio de voz.</Note>}
      {preview.running && <Note>Generando la frase con el motor real… la voz clonada tarda alrededor de un minuto la primera vez.</Note>}
      {preview.error && <Note alert>{preview.error}</Note>}
      {preview.result?.error !== undefined && <Note alert>Ese motor no ha podido hablar: {text(preview.result.error)}</Note>}
      <ul className={desk.list}>{Object.entries(times).filter(([, t]) => t.first_audio_s !== undefined).map(([engine, t]) => (
        <li key={engine}><span className={desk.grow}>{engines.find(([id]) => id === engine)?.[1] ?? engine}</span>
          <span className={desk.mono}>primer sonido {text(t.first_audio_s)} s · frase completa {text(t.total_s)} s{Number(t.load_s) > 1 ? ` · carga ${text(t.load_s)} s` : ''}</span></li>))}</ul>
    </div>
  )
}

function VoiceProfiles() {
  const list = useLoad<{ profiles: { name: string; ready: boolean }[]; worker: boolean }>('voice.profiles')
  const enroll = useJob<Row>('voice.enroll')
  const [name, setName] = useState('')
  const [consent, setConsent] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => { if (enroll.result) list.reload() }, [enroll.result]) // eslint-disable-line react-hooks/exhaustive-deps
  const remove = async (profile: string, typed: string) => {
    const reply = await call('voice.delete', { profile, confirm: typed })
    setMessage(reply.ok ? 'Perfil borrado.' : reply.error)
    list.reload()
  }
  return (
    <div className={desk.stack}>
      <ul className={desk.list}>
        {(list.data?.profiles ?? []).map(profile => <li key={profile.name}><span className={desk.grow}>{profile.name}</span>
          <Badge tone={profile.ready ? 'success' : 'warning'}>{profile.ready ? 'listo' : 'incompleto'}</Badge><ConfirmWord word="BORRAR" label="Borrar" onConfirm={typed => { void remove(profile.name, typed) }} /></li>)}
        {list.data && !list.data.profiles.length && <li><span className={desk.note}>No hay ninguna voz clonada en este equipo.</span></li>}
      </ul>
      {list.data && !list.data.worker && <Note>El motor de voz clonada no está instalado. Elija «Voz clonada» arriba y se añadirá al plan de instalación (unos 7 GB).</Note>}
      {list.data?.worker && <>
        <label className={desk.check}><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />La voz que voy a grabar es la mía, o tengo permiso de su dueño para clonarla.</label>
        <div className={desk.row}>
          <input className={desk.input} aria-label="Nombre del perfil" placeholder="nombre-del-perfil" value={name} onChange={event => setName(event.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, '').slice(0, 32))} />
          <Button disabled={!consent || !name || enroll.running} onClick={() => { void enroll.run('voice.enroll', { profile: name, consent: true, seconds: 12 }) }}>{enroll.running ? 'Grabando y preparando…' : 'Grabar 12 segundos y crear el perfil'}</Button>
        </div>
        <Note>Al pulsar, lea en voz alta con su voz natural: «Hola, soy yo. Hoy he quedado a las diez y cuarto con Juan en la plaza, pero antes quiero comprobar el correo y la agenda de mañana.» La grabación no sale de este equipo.</Note>
      </>}
      {(enroll.error || message) && <Note alert={Boolean(enroll.error)}>{enroll.error || message}</Note>}
    </div>
  )
}

function CapabilityCards({ view }: WidgetProps) {
  return (
    <ul className={desk.list}>{(view.capabilities ?? []).map(capability => (
      <li key={capability.id}>
        <span className={desk.grow}><strong>{capability.name}</strong><br /><span className={desk.note}>{capability.description}</span>
          {capability.examples.length > 0 && <><br /><span className={desk.note}>Por ejemplo: {capability.examples.slice(0, 3).join(' · ')}</span></>}
          {capability.hardware && <><br /><span className={desk.note}>{capability.hardware}</span></>}</span>
        {capability.available === false && <Badge tone="warning" title={capability.reason}>no disponible aquí</Badge>}
      </li>))}</ul>
  )
}

function AgentsProbe() {
  const probe = useLoad<{ agents: Row[] }>('agents.probe')
  if (!probe.data) return <Note alert={Boolean(probe.error)}>{probe.error || 'Buscando agentes instalados…'}</Note>
  return (
    <ul className={desk.list}>{probe.data.agents.map(agent => (
      <li key={text(agent.id)}><span className={desk.grow}><strong>{text(agent.name)}</strong><br /><span className={desk.note}>{text(agent.note)}</span></span>
        <Badge tone={agent.location === 'cloud' ? 'info' : 'neutral'}>{agent.location === 'cloud' ? 'usa un servicio externo' : 'local'}</Badge>
        <Badge tone={agent.installed ? 'success' : 'neutral'}>{agent.installed ? 'instalado' : 'no instalado'}</Badge></li>))}</ul>
  )
}

function MemoryTools() {
  const report = useLoad<{ data: Record<string, { paths: string[]; bytes: number }> }>('data.report')
  const [message, setMessage] = useState('')
  const labels: Record<string, string> = { memory: 'Lo que recuerdo de usted', voice: 'Perfiles y grabaciones de voz', history: 'Registros e historial', automations: 'Rutinas y automatizaciones' }
  const remove = async (kind: string, typed: string) => {
    const reply = await call<{ deleted: string[] }>('data.delete', { kinds: [kind], confirm: typed })
    setMessage(reply.ok ? `Borrado: ${reply.result.deleted.length} elemento(s).` : reply.error)
    report.reload()
  }
  return (
    <div className={desk.stack}>
      <ul className={desk.list}>{Object.entries(report.data?.data ?? {}).map(([kind, info]) => (
        <li key={kind}><span className={desk.grow}>{labels[kind] ?? kind}</span><span className={desk.mono}>{info.bytes ? `${(info.bytes / 1024 ** 2).toFixed(1)} MB` : 'vacío'}</span>
          <ConfirmWord word="BORRAR" label="Borrar para siempre" disabled={!info.bytes} onConfirm={typed => { void remove(kind, typed) }} /></li>))}</ul>
      {message && <Note>{message}</Note>}
    </div>
  )
}

function StartupStudio({ state, refresh }: WidgetProps) {
  const saved = useLoad<{ sequence: Row; description: string }>('startup.get')
  const [draft, setDraft] = useState('')
  const [parsed, setParsed] = useState<{ sequence: Row; unresolved: string[]; description: string } | null>(null)
  const [message, setMessage] = useState('')
  const test = useJob<Row>('startup.test')
  const understand = async () => {
    const reply = await call<{ sequence: Row; unresolved: string[]; description: string }>('startup.parse', { text: draft })
    if (reply.ok) { setParsed(reply.result); setMessage('') } else setMessage(reply.error)
  }
  const save = async () => {
    if (!parsed) return
    const reply = await call<{ description: string }>('startup.set', { sequence: parsed.sequence })
    setMessage(reply.ok ? 'Secuencia guardada.' : reply.error)
    if (reply.ok) { setParsed(null); setDraft(''); saved.reload(); refresh() }
  }
  return (
    <div className={desk.stack}>
      <Note>Ahora mismo: {saved.data?.description ?? '…'}</Note>
      <textarea className={desk.textarea} aria-label="Describa qué quiere que ocurra al activarme" placeholder="Por ejemplo: cuando me active salúdame, abre Spotify y dime el estado del sistema" value={draft} onChange={event => setDraft(event.target.value)} />
      <div className={desk.row}>
        <Button disabled={draft.trim().length < 4} onClick={() => { void understand() }}>Entender la descripción</Button>
        {parsed && <Button variant="primary" onClick={() => { void save() }}>Guardar esta secuencia</Button>}
        {state.runtime_installed && <Button disabled={test.running} onClick={() => { void test.run('startup.test') }}>{test.running ? 'Ejecutando…' : 'Probar la secuencia guardada'}</Button>}
      </div>
      {parsed && <Note>He entendido: {parsed.description || 'nada todavía'}</Note>}
      {parsed?.unresolved.map(item => <Note key={item} alert>{item}</Note>)}
      {(message || test.error) && <Note alert={Boolean(test.error)}>{test.error || message}</Note>}
      {test.result && <Note>Prueba terminada: {text(test.result.phase ?? test.result.state ?? 'completada')}.</Note>}
    </div>
  )
}

interface PlanStep { id: string; label: string; done: boolean; size_gb: number; why: string }
interface Plan { steps: PlanStep[]; download_gb: number; disk_free_gb: number; fits: boolean; needs_network: boolean; summary: Record<string, unknown> }

function PlanSummary() {
  const plan = useLoad<Plan>('plan.preview')
  if (!plan.data) return <Note alert={Boolean(plan.error)}>{plan.error || 'Preparando el plan…'}</Note>
  const s = plan.data.summary
  const list = (value: unknown) => (value as string[] | undefined)?.join(', ') || 'ninguna'
  return (
    <div className={desk.stack}>
      <dl className={styles.facts}>
        <div><dt>Se activa</dt><dd>{list(s.enabled)}</dd></div>
        <div><dt>Queda desactivado</dt><dd>{list(s.disabled)}</dd></div>
        <div><dt>Inteligencia</dt><dd>{text(s.intelligence)}{s.local_model ? ` · modelo local ${text(s.local_model)}` : ''}</dd></div>
        <div><dt>Voz y escucha</dt><dd>{text(s.voice)} · {text(s.hearing) || 'sin escucha local'}</dd></div>
        <div><dt>Servicios externos</dt><dd>{list(s.external_services)}{Number(s.monthly_budget_usd) > 0 ? ` (límite ${text(s.monthly_budget_usd)} USD al mes)` : ''}</dd></div>
        <div><dt>Autonomía</dt><dd>{text(s.autonomy)}</dd></div>
        <div><dt>Descarga</dt><dd>{plan.data.download_gb} GB (quedan {plan.data.disk_free_gb} GB libres)</dd></div>
      </dl>
      {(s.undecided as string[] | undefined)?.length ? <Note>Sin decidir todavía (usaré mi recomendación): {list(s.undecided)}.</Note> : null}
      {!plan.data.fits && <Note alert>No hay espacio suficiente en el disco para este plan. Libere espacio o desactive alguna función.</Note>}
      <ul className={desk.list}>{plan.data.steps.map(step => (
        <li key={step.id}><span className={desk.grow}>{step.label}<br /><span className={desk.note}>{step.why}</span></span>
          <Badge tone={step.done ? 'success' : 'info'}>{step.done ? 'ya instalado' : step.size_gb ? `${step.size_gb} GB` : 'pendiente'}</Badge></li>))}</ul>
    </div>
  )
}

function InstallProgress({ refresh }: WidgetProps) {
  const install = useJob<{ ok: boolean; cancelled?: boolean; error?: string }>('install')
  const [steps, setSteps] = useState<Record<string, Row>>({})
  const [line, setLine] = useState('')
  useSetupEvent(event => {
    if (event.event === 'install.step') setSteps(current => ({ ...current, [text(event.step)]: { ...current[text(event.step)], ...event } }))
    if (event.event === 'install.output') setLine(text(event.line))
    if (event.event === 'install.progress') setLine(`${text(event.detail)} ${Math.round(Number(event.fraction) * 100)} %`)
    if (event.event === 'install.retry') setLine(`Reintentando (${text(event.attempt)})…`)
  })
  useEffect(() => { if (install.result) refresh() }, [install.result]) // eslint-disable-line react-hooks/exhaustive-deps
  const label: Record<string, string> = { running: 'instalando…', installed: 'instalado', present: 'ya estaba', failed: 'ha fallado', skipped: 'omitido', cancelled: 'cancelado' }
  const tone = (state: string) => (state === 'failed' ? 'danger' : state === 'skipped' || state === 'cancelled' ? 'warning' : state === 'running' ? 'info' : 'success')
  return (
    <div className={desk.stack}>
      <div className={desk.row}>
        <Button variant="primary" disabled={install.running} onClick={() => { setSteps({}); setLine(''); void install.run('plan.run') }}>{install.running ? 'Instalando…' : install.result ? 'Reintentar lo pendiente' : 'Instalar ahora'}</Button>
        {install.running && <Button onClick={() => { void call('plan.cancel') }}>Cancelar</Button>}
      </div>
      {install.running && <Note>{line || 'Preparando…'}</Note>}
      <ul className={desk.list} aria-live="polite">{Object.entries(steps).map(([id, step]) => (
        <li key={id}><span className={desk.grow}>{text((step as Row).label) || id}{text((step as Row).explain) && <><br /><span className={desk.note}>{text((step as Row).explain)}</span></>}</span>
          <Badge tone={tone(text((step as Row).state))}>{label[text((step as Row).state)] ?? text((step as Row).state)}</Badge></li>))}</ul>
      {install.error && <Note alert>{install.error}</Note>}
      {install.result && (install.result.ok
        ? <Note>Instalación completada. Continúe para comprobar que todo funciona.</Note>
        : <Note alert>{install.result.error ?? (install.result.cancelled ? 'Instalación cancelada. Lo ya instalado se conserva; puede continuar cuando quiera.' : 'Algún paso no se ha completado. Lo demás está instalado; puede reintentar solo lo pendiente.')}</Note>)}
    </div>
  )
}

function Health() {
  const health = useJob<{ verdict: string; ok: boolean; all_verified: boolean; checks: Row[] }>('health')
  const [rows, setRows] = useState<Row[]>([])
  useSetupEvent(event => { if (event.event === 'health.check') setRows(current => [...current.filter(r => r.id !== event.id), event]) })
  const tone = (state: string) => (state === 'ok' ? 'success' : state === 'failed' ? 'danger' : state === 'skipped' ? 'neutral' : 'warning')
  const label: Record<string, string> = { ok: 'funciona', failed: 'falla', degraded: 'reducido', pending_owner: 'pruébelo usted', skipped: 'no aplica' }
  const repair = async (action: string) => { await call('repair', { action }); void health.run('health.run') }
  return (
    <div className={desk.stack}>
      <div className={desk.row}><Button variant="primary" disabled={health.running} onClick={() => { setRows([]); void health.run('health.run') }}>{health.running ? 'Comprobando…' : 'Comprobar todos los sistemas'}</Button></div>
      {health.error && <Note alert>{health.error}</Note>}
      {health.result && <p className={styles.say} role="status">{health.result.verdict}</p>}
      <ul className={desk.list} aria-live="polite">{(health.result?.checks ?? rows).map(row => (
        <li key={text(row.id)}><span className={desk.grow}>{text(row.label)}<br /><span className={desk.note}>{text(row.detail)}</span></span>
          {typeof row.repair === 'string' && <Button onClick={() => { void repair(text(row.repair)) }}>Reparar</Button>}
          <Badge tone={tone(text(row.state))}>{label[text(row.state)] ?? text(row.state)}</Badge></li>))}</ul>
    </div>
  )
}

function Updates() {
  const catalog = useLoad<{ policy: string; candidates: Record<string, Row>; pins: Record<string, string>; active: Record<string, string> }>('models.catalog', { kind: 'llm' })
  const discover = useJob<{ found: Row[]; errors: string[] }>('models.discover')
  const evaluate = useJob<Row>('models.evaluate')
  const [message, setMessage] = useState('')
  useEffect(() => { if (discover.result || evaluate.result) catalog.reload() }, [discover.result, evaluate.result]) // eslint-disable-line react-hooks/exhaustive-deps
  const policies: [string, string][] = [['notify', 'Avisarme y decidir yo'], ['manual', 'Solo cuando yo lo pida'], ['auto_low_risk', 'Aplicar solas las de bajo riesgo'], ['experimental', 'Canal experimental']]
  const setPolicy = async (policy: string) => { const reply = await call('models.policy', { policy }); setMessage(reply.ok ? 'Política guardada.' : reply.error); catalog.reload() }
  const approve = async (id: string, workload: string) => { const reply = await call('models.approve', { id, workload }); setMessage(reply.ok ? 'Modelo activado. Puede volver al anterior cuando quiera.' : reply.error); catalog.reload() }
  const rollback = async (workload: string) => { const reply = await call('models.rollback', { workload }); setMessage(reply.ok ? 'He vuelto al modelo anterior.' : reply.error); catalog.reload() }
  return (
    <div className={desk.stack}>
      <label className={desk.row}>Actualizaciones de modelos
        <select className={desk.select} value={catalog.data?.policy ?? 'notify'} onChange={event => { void setPolicy(event.target.value) }}>{policies.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
      <Note>Un cambio de voz, de proveedor, de coste o de dónde se procesan sus datos siempre le pide permiso, con cualquier política.</Note>
      <div className={desk.row}><Button disabled={discover.running} onClick={() => { void discover.run('models.discover') }}>{discover.running ? 'Buscando…' : 'Buscar modelos nuevos'}</Button></div>
      {discover.result && <Note>{discover.result.found.length ? `He encontrado ${discover.result.found.length} novedad(es).` : 'No hay novedades.'} {discover.result.errors.join(' ')}</Note>}
      <ul className={desk.list}>{Object.entries(catalog.data?.candidates ?? {}).map(([id, candidate]) => {
        const entry = (candidate.entry ?? {}) as Row
        const workload = (entry.workloads as string[] | undefined)?.[0] ?? 'conversation'
        return (<li key={id}><span className={desk.grow}>{text(entry.name) || id}<br /><span className={desk.note}>{text(candidate.reason) || text(candidate.stage)}</span></span>
          <Badge>{text(candidate.stage)}</Badge>
          <Button disabled={evaluate.running} onClick={() => { void evaluate.run('models.evaluate', { id }) }}>Evaluar aquí</Button>
          {candidate.stage === 'recommended' && <Button variant="primary" onClick={() => { void approve(id, workload) }}>Aprobar</Button>}</li>)
      })}</ul>
      {Object.keys(catalog.data?.active ?? {}).map(workload => <div key={workload} className={desk.row}><span className={desk.grow}>{workload}: {catalog.data!.active[workload]}</span><Button onClick={() => { void rollback(workload) }}>Volver al anterior</Button></div>)}
      {(message || discover.error || evaluate.error) && <Note>{discover.error || evaluate.error || message}</Note>}
    </div>
  )
}

function Backup({ refresh }: WidgetProps) {
  const [exported, setExported] = useState('')
  const [incoming, setIncoming] = useState('')
  const [message, setMessage] = useState('')
  const storage = useLoad<{ components: { id: string; label: string; bytes: number }[]; data_dir: string }>('storage.list')
  const exportProfile = async () => {
    const reply = await call<{ profile: Row; note: string }>('profile.export')
    if (reply.ok) { setExported(JSON.stringify(reply.result.profile, null, 2)); setMessage(reply.result.note) } else setMessage(reply.error)
  }
  const importProfile = async () => {
    let profile: unknown
    try { profile = JSON.parse(incoming) } catch { setMessage('Ese texto no es un perfil de Jarvis válido.'); return }
    const reply = await call<{ dropped?: string[] }>('profile.import', { profile: profile as Row })
    setMessage(reply.ok ? `Perfil restaurado. ${(reply.result.dropped ?? []).length ? `No he podido aplicar en este equipo: ${(reply.result.dropped ?? []).join(', ')}.` : 'El hardware se ha vuelto a evaluar aquí.'}` : reply.error)
    if (reply.ok) refresh()
  }
  return (
    <div className={desk.stack}>
      <div className={desk.row}><Button onClick={() => { void exportProfile() }}>Exportar mis preferencias</Button></div>
      {exported && <textarea className={desk.textarea} readOnly aria-label="Perfil exportado: selecciónelo y cópielo" value={exported} onFocus={event => event.target.select()} />}
      <textarea className={desk.textarea} aria-label="Pegue aquí un perfil exportado" placeholder="Pegue aquí un perfil exportado para restaurarlo" value={incoming} onChange={event => setIncoming(event.target.value)} />
      <div className={desk.row}><Button disabled={incoming.trim().length < 10} onClick={() => { void importProfile() }}>Restaurar este perfil</Button></div>
      {message && <Note>{message}</Note>}
      <ul className={desk.list} aria-label="Espacio ocupado">{(storage.data?.components ?? []).map(item => <li key={item.id}><span className={desk.grow}>{item.label}</span><span className={desk.mono}>{gb(item.bytes)}</span></li>)}</ul>
      {storage.data && <Note>Carpeta de datos: {storage.data.data_dir}</Note>}
    </div>
  )
}

function Reset({ refresh }: WidgetProps) {
  const [message, setMessage] = useState('')
  const reset = async (typed: string) => {
    const reply = await call<{ backup: string }>('reset.settings', { confirm: typed })
    setMessage(reply.ok ? `Configuración restablecida. Copia de la anterior: ${reply.result.backup}` : reply.error)
    if (reply.ok) refresh()
  }
  return (
    <div className={desk.stack}>
      <Note>Vuelve a la configuración inicial y repite la guía. Sus datos personales (memoria, voces) no se borran.</Note>
      <div className={desk.row}><ConfirmWord word="RESTABLECER" label="Restablecer la configuración" onConfirm={typed => { void reset(typed) }} /></div>
      {message && <Note>{message}</Note>}
    </div>
  )
}

const WIDGETS: Record<string, { title: string; render: (props: WidgetProps) => ReactNode }> = {
  hardware_report: { title: 'Lo que he encontrado', render: () => <HardwareReport /> },
  speaker_test: { title: 'Prueba de sonido', render: props => <SpeakerTest {...props} /> },
  mic_test: { title: 'Prueba de micrófono', render: props => <ListenTest {...props} /> },
  listen_test: { title: 'Prueba de escucha', render: props => <ListenTest {...props} /> },
  api_key: { title: 'Claves de servicios externos', render: () => <ApiKeys /> },
  model_table: { title: 'Qué modelo haría cada trabajo', render: () => <ModelTable /> },
  voice_audition: { title: 'Escuchar y comparar voces', render: props => <VoiceAudition {...props} /> },
  voice_profiles: { title: 'Voces clonadas', render: () => <VoiceProfiles /> },
  capability_cards: { title: 'Qué incluye', render: props => <CapabilityCards {...props} /> },
  agents_probe: { title: 'Agentes en este equipo', render: () => <AgentsProbe /> },
  memory_tools: { title: 'Sus datos', render: () => <MemoryTools /> },
  startup_studio: { title: 'Estudio de secuencias', render: props => <StartupStudio {...props} /> },
  appearance: { title: 'Aspecto', render: () => <AppearanceModule /> },
  plan_summary: { title: 'Lo que voy a hacer', render: () => <PlanSummary /> },
  install_progress: { title: 'Instalación', render: props => <InstallProgress {...props} /> },
  calibration: { title: 'Comprobación final', render: () => <Health /> },
  health: { title: 'Estado de los sistemas', render: () => <Health /> },
  updates: { title: 'Modelos y actualizaciones', render: () => <Updates /> },
  backup: { title: 'Copia, restauración y espacio', render: props => <Backup {...props} /> },
  reset: { title: 'Restablecer', render: props => <Reset {...props} /> },
}

/** Widgets the stage declares and this interface implements. An unknown name draws nothing rather than a dead control. */
export function Widgets(props: WidgetProps) {
  return <>{props.view.widgets.map(name => {
    const widget = WIDGETS[name]
    return widget && <section key={name} className={styles.widget} aria-label={widget.title}><h4>{widget.title}</h4>{widget.render(props)}</section>
  })}</>
}
