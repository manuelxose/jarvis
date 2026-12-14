/** Client of the setup service (src/jarvis/setup/service.py) through the desktop shell. The renderer only names operations. */
import { useCallback, useEffect, useRef, useState } from 'react'

export interface Option { value: string; label: string; hint?: string; disabled?: boolean }
export interface Field {
  id: string
  type: 'choice' | 'multi' | 'toggle' | 'range' | 'number' | 'text' | 'folders'
  label: string
  options: Option[] | null
  value: unknown
  why: string | null
  hint?: string
  min?: number
  max?: number
  visible: boolean
}
export interface Capability { id: string; name: string; description: string; examples: string[]; hardware: string; available?: boolean; reason?: string }
export interface StageView {
  id: string
  title: string
  panel: string
  say: string
  facts: Record<string, string>
  recommendation: string
  fields: Field[]
  widgets: string[]
  optional: boolean
  capabilities?: Capability[]
}
export interface Preferences { speech_volume?: number; speech_rate?: number; region?: string; text_only?: boolean; large_text?: boolean }
export interface SetupState {
  finished: boolean
  mode: 'voice' | 'manual'
  recovered: string
  current: StageView
  order: { id: string; title: string; status: string }[]
  panels: { id: string; panel: string; title: string }[]
  progress: number
  preferences: Preferences
  runtime_installed: boolean
}
export type Reply<T> = { ok: true; result: T } | { ok: false; error: string; errors?: Record<string, string> }
export interface SetupEvent { event: string; [key: string]: unknown }

export const inDesktop = (): boolean => Boolean(window.jarvisDesktop?.setup)

export async function call<T = unknown>(op: string, args: Record<string, unknown> = {}): Promise<Reply<T>> {
  const bridge = window.jarvisDesktop?.setup
  if (!bridge) return { ok: false, error: 'Esta pantalla solo funciona dentro de la aplicación de escritorio de Jarvis.' }
  return (await bridge.call(op, args)) as Reply<T>
}

export function useSetupEvent(handler: (event: SetupEvent) => void): void {
  const latest = useRef(handler)
  useEffect(() => { latest.current = handler })
  useEffect(() => window.jarvisDesktop?.setup?.onEvent(event => latest.current(event)), [])
}

/** A long operation of the service: `run` starts it, the result arrives as the event `<name>.done`. */
export function useJob<T>(name: string) {
  const [state, setState] = useState<{ running: boolean; result: T | null; error: string }>({ running: false, result: null, error: '' })
  useSetupEvent(event => {
    if (event.event !== `${name}.done`) return
    setState({ running: false, result: event.ok ? (event.result as T) : null, error: event.ok ? '' : String(event.explain || event.error || 'No ha podido completarse.') })
  })
  const run = useCallback(async (op: string, args: Record<string, unknown> = {}) => {
    setState({ running: true, result: null, error: '' })
    const reply = await call<{ running?: boolean }>(op, args)
    if (!reply.ok) setState({ running: false, result: null, error: reply.error })
  }, [])
  return { ...state, run }
}

/** Bootstrap voice: a voice Windows already has, so Jarvis can speak before anything is installed. */
/** The Windows voice: always there, and the only one before a cloned voice exists. */
export function speakWindows(text: string, prefs: Preferences = {}, onEnd?: () => void): void {
  const synth = window.speechSynthesis
  if (!synth || !text) { onEnd?.(); return }
  synth.cancel()
  const utterance = new SpeechSynthesisUtterance(text)
  const lang = prefs.region ?? 'es-ES'
  const voices = synth.getVoices()
  const voice = voices.find(v => v.lang === lang) ?? voices.find(v => v.lang.startsWith(lang.slice(0, 2)))
  utterance.lang = lang
  if (voice) utterance.voice = voice
  utterance.volume = (prefs.speech_volume ?? 80) / 100
  utterance.rate = (prefs.speech_rate ?? 100) / 100
  utterance.onend = utterance.onerror = () => onEnd?.()
  synth.speak(utterance)
}

let turn = 0 // every new sentence, and every silence, makes the earlier ones stale
let playing: AudioContext | undefined
let waiting: { id: number; volume: number; onEnd?: () => void; fallback: () => void } | undefined
let subscribed = false

/** Stops whatever is being said, in either voice. */
export function hush(): void {
  turn++
  waiting = undefined
  window.speechSynthesis?.cancel()
  void playing?.close().catch(() => {})
  playing = undefined
}

/** Says `text` with Jarvis's own cloned voice when that is the voice in use, and with the Windows voice otherwise or if it fails. */
export function speak(text: string, prefs: Preferences = {}, onEnd?: () => void): void {
  hush()
  if (prefs.text_only || !text) { onEnd?.(); return }
  const id = turn
  const fallback = () => { if (id === turn) { waiting = undefined; speakWindows(text, prefs, onEnd) } }
  const bridge = window.jarvisDesktop?.setup
  if (!bridge) { fallback(); return }
  if (!subscribed) {
    subscribed = true
    bridge.onEvent(event => {
      const mine = waiting
      if (event.event !== 'voice.say.done' || !mine || event.id !== mine.id) return
      waiting = undefined
      if (event.ok === true && Array.isArray(event.chunks)) void playWav(event.chunks as string[], mine.volume).then(() => { if (mine.id === turn) mine.onEnd?.() }, mine.fallback)
      else mine.fallback()
    })
  }
  waiting = { id, volume: (prefs.speech_volume ?? 80) / 100, onEnd, fallback }
  void call<{ started: boolean }>('voice.say', { text, id }).then(reply => { if (!(reply.ok && reply.result.started)) fallback() }, fallback)
}

export const hasSpanishVoice = (): boolean => Boolean(window.speechSynthesis?.getVoices().some(v => v.lang.startsWith('es')))

/** Plays WAV chunks produced by a real engine, in order. Returns when the last one ends; `hush()` cuts it short. */
export async function playWav(chunks: string[], volume = 1): Promise<void> {
  const context = new AudioContext()
  playing = context
  const gain = context.createGain()
  gain.gain.value = volume
  gain.connect(context.destination)
  try {
    for (const chunk of chunks) {
      const bytes = Uint8Array.from(atob(chunk), c => c.charCodeAt(0))
      const buffer = await context.decodeAudioData(bytes.buffer)
      await new Promise<void>(resolve => {
        const source = context.createBufferSource()
        source.buffer = buffer
        source.connect(gain)
        source.onended = () => resolve()
        source.start()
      })
    }
  } finally {
    if (playing === context) { playing = undefined; void context.close().catch(() => {}) }
  }
}

export const gb = (bytes: number): string => `${(bytes / 1024 ** 3).toFixed(1)} GB`
