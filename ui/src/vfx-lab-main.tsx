/** Development-only VFX laboratory. It mounts the production VisualCore and the production engine and edits the live
 * look; nothing here is part of the build (see vite.config.ts) and nothing here can change the Core's state.
 */
import { StrictMode, useEffect, useMemo, useState, type CSSProperties } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { App } from './app/App.tsx'
import { VisualCore } from './components/jarvis/visual-core/VisualCore.tsx'
import { engines, type EngineStats } from './components/jarvis/visual-core/engine/reactorEngine.ts'
import { DEFAULT_LOOK, LAYERS, QUALITY_LEVELS, lab, look, type ReactorLook } from './components/jarvis/visual-core/engine/reactorLook.ts'
import { AUDIO_FIXTURES, audioSource, type AudioFixture } from './components/jarvis/visual-core/fixtureSource.ts'
import type { MotionMode } from './components/jarvis/visual-core/visualCoreGeometry.ts'
import { VISUAL_STATES, type VisualState } from './components/jarvis/visual-core/visualCoreMachine.ts'

if (!import.meta.env.DEV) throw new Error('The VFX laboratory only runs on the development server')

type NumericKey = { [K in keyof ReactorLook]: ReactorLook[K] extends number ? K : never }[keyof ReactorLook]
const SLIDERS: readonly [NumericKey, string, number, number, number][] = [
  ['exposure', 'Exposure', 0.2, 3, 0.01],
  ['coreIntensity', 'Core emissive intensity', 0, 3, 0.01],
  ['plasmaDensity', 'Plasma density', 0, 3, 0.01],
  ['turbulence', 'Plasma turbulence', 0, 2, 0.01],
  ['segmentGain', 'Sector emission', 0, 8, 0.05],
  ['bloomThreshold', 'Bloom threshold', 0, 3, 0.01],
  ['bloomIntensity', 'Bloom intensity', 0, 3, 0.01],
  ['bloomRadius', 'Bloom radius', 0, 1, 0.01],
  ['scatter', 'Optical scattering', 0, 2, 0.01],
  ['hologramOpacity', 'Hologram opacity', 0, 2, 0.01],
  ['interference', 'Interference intensity', 0, 1, 0.01],
  ['distortion', 'Optical distortion', 0, 2, 0.01],
  ['speed', 'Animation speed', 0, 3, 0.01],
  ['maxPixelRatio', 'Render resolution (max pixel ratio)', 0.25, 3, 0.05],
]
const AUDIO_SLIDERS = [['attackMs', 'Attack (ms)', 5, 200, 1], ['releaseMs', 'Release (ms)', 20, 800, 1], ['noiseFloor', 'Noise floor', 0, 0.1, 0.001], ['onsetThreshold', 'Onset threshold', 0, 1, 0.01], ['displayLagMs', 'Display lag allowance (ms, live view)', 0, 200, 5]] as const
const BANDS = ['rms', 'bass', 'lowMid', 'highMid', 'treble'] as const

const panel: CSSProperties = { width: 330, flexShrink: 0, height: '100vh', overflowY: 'auto', padding: 12, fontSize: 12, borderRight: '1px solid var(--border-subtle, #123)', display: 'grid', gap: 6, alignContent: 'start' }
const rowStyle: CSSProperties = { display: 'grid', gridTemplateColumns: '1fr 110px 44px', gap: 6, alignItems: 'center' }

function Slider({ label, value, min, max, step, onChange }: { label: string; value: number; min: number; max: number; step: number; onChange(v: number): void }) {
  return (
    <label style={rowStyle}>
      <span>{label}</span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={e => onChange(Number(e.target.value))} />
      <output>{value.toFixed(step < 0.01 ? 3 : 2)}</output>
    </label>
  )
}

// scripts/measure-reactor.mjs reads frame statistics through this.
Object.assign(window, { reactorEngines: engines })

function Lab() {
  const [, bump] = useState(0)
  const [view, setView] = useState<'reactor' | 'dashboard'>('reactor')
  const [state, setState] = useState<VisualState>('SPEAKING')
  const [audio, setAudio] = useState<AudioFixture>('speech')
  const [amp, setAmp] = useState(0.5)
  const [motion, setMotion] = useState<MotionMode>('full')
  const [freeze, setFreeze] = useState('')
  const [reference, setReference] = useState<string | null>(null)
  const [stats, setStats] = useState<EngineStats | null>(null)
  const source = useMemo(() => audioSource(state, audio, amp), [state, audio, amp])

  // Every edit redraws: a still state has no loop of its own.
  const edit = (change: () => void) => { change(); engines.forEach(engine => engine.redraw()); bump(n => n + 1) }
  useEffect(() => {
    const id = setInterval(() => setStats([...engines][0]?.stats() ?? null), 500)
    return () => clearInterval(id)
  }, [])
  lab.freezeAt = view === 'reactor' && freeze !== '' && Number.isFinite(Number(freeze)) ? Number(freeze) : null

  return (
    <div style={{ display: 'flex', minHeight: '100vh' }}>
      <aside style={panel}>
        <strong>VFX laboratory · look v{look.version}</strong>
        <p role="status" style={{ margin: 0, padding: 6, border: '1px solid var(--accent-processing)', color: 'var(--accent-processing)' }}>
          {view === 'reactor' ? 'PREVIEW: fixture state and synthetic levels. Not the Core.' : 'LIVE: the real dashboard on the real Core link. Only the look is being edited.'}
        </p>
        <label style={rowStyle}><span>View</span>
          <select value={view} onChange={e => setView(e.target.value as typeof view)}><option value="reactor">Reactor only (fixtures)</option><option value="dashboard">Full dashboard (live Core, real TTS)</option></select><span />
        </label>
        <fieldset disabled={view !== 'reactor'} style={{ display: 'grid', gap: 6, border: 0, padding: 0 }}>
          <label style={rowStyle}><span>Application state</span>
            <select value={state} onChange={e => setState(e.target.value as VisualState)}>{VISUAL_STATES.map(s => <option key={s}>{s}</option>)}</select><span />
          </label>
          <label style={rowStyle}><span>Audio fixture</span>
            <select value={audio} onChange={e => setAudio(e.target.value as AudioFixture)}>{AUDIO_FIXTURES.map(a => <option key={a}>{a}</option>)}</select><span />
          </label>
          <Slider label="Fixture amplitude" value={amp} min={0} max={1} step={0.01} onChange={setAmp} />
          <label style={rowStyle}><span>Motion</span>
            <select value={motion} onChange={e => setMotion(e.target.value as MotionMode)}><option>full</option><option>reduced</option><option>disabled</option></select><span />
          </label>
          <label style={rowStyle}><span>Freeze clock at (s)</span><input value={freeze} placeholder="running" onChange={e => setFreeze(e.target.value)} /><span /></label>
        </fieldset>

        <strong>Look</strong>
        {SLIDERS.map(([key, label, min, max, step]) => <Slider key={key} label={label} value={look[key]} min={min} max={max} step={step} onChange={v => edit(() => { look[key] = v })} />)}
        <label style={rowStyle}><span>Volumetric quality</span>
          <select value={look.quality} onChange={e => edit(() => { look.quality = e.target.value as ReactorLook['quality'] })}><option>auto</option>{QUALITY_LEVELS.map(q => <option key={q}>{q}</option>)}</select><span />
        </label>

        <strong>Audio response</strong>
        {AUDIO_SLIDERS.map(([key, label, min, max, step]) => <Slider key={key} label={label} value={look.audio[key]} min={min} max={max} step={step} onChange={v => edit(() => { look.audio[key] = v })} />)}
        {BANDS.map(band => <Slider key={band} label={`Sensitivity: ${band}`} value={look.audio.sensitivity[band]} min={0} max={16} step={0.1} onChange={v => edit(() => { look.audio.sensitivity[band] = v })} />)}

        <strong>Passes</strong>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {LAYERS.map(id => <label key={id}><input type="checkbox" checked={look.layers[id]} onChange={e => edit(() => { look.layers[id] = e.target.checked })} /> {id}</label>)}
          <label><input type="checkbox" checked={look.bloom} onChange={e => edit(() => { look.bloom = e.target.checked })} /> bloom</label>
        </div>

        <strong>Frame</strong>
        <pre style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{stats
          ? `GPU ${stats.gpuMs === null ? 'n/a (no timer query)' : `${stats.gpuMs.toFixed(2)} ms`} · JS ${stats.cpuMs.toFixed(2)} ms · interval ${stats.intervalMs.toFixed(1)} ms\n${stats.quality} · ${stats.steps} steps · ${stats.pixels.join(' x ')} px\n${stats.renderer}`
          : 'No engine: SVG fallback (no real GPU) or still loading'}</pre>

        <label style={rowStyle}><span>Reference image</span><input type="file" accept="image/*" onChange={e => setReference(e.target.files?.[0] ? URL.createObjectURL(e.target.files[0]) : null)} /><span /></label>
        <div style={{ display: 'flex', gap: 6 }}>
          <button type="button" onClick={() => void navigator.clipboard.writeText(JSON.stringify(look, null, 2))}>Copy look JSON</button>
          <button type="button" onClick={() => edit(() => { Object.assign(look, structuredClone(DEFAULT_LOOK)) })}>Reset to approved look</button>
        </div>
      </aside>
      <main style={{ flex: 1, display: 'flex', gap: 16, alignItems: 'center', justifyContent: 'center', minWidth: 0 }}>
        {view === 'reactor'
          ? <VisualCore key={`${state}:${motion}:${freeze}`} source={source} variant="command-center" motion={motion} />
          : <div style={{ flex: 1, height: '100vh', position: 'relative', overflow: 'hidden' }}><App /></div>}
        {reference ? <img src={reference} alt="Reference" style={{ maxWidth: '45%', maxHeight: '90vh' }} /> : null}
      </main>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><Lab /></StrictMode>)
