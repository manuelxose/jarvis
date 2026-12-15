import { useEffect, useRef } from 'react'
import type { ECharts } from 'echarts/core'
import type { HostSample } from '../services/host-metrics'
import { cx } from '../lib/cx'
import { motion } from './motion'
import styles from './desk.module.css'

const SERIES = [
  { name: 'Procesador', token: '--accent-primary', read: (s: HostSample) => s.cpu },
  { name: 'Memoria', token: '--accent-processing', read: (s: HostSample) => s.ram },
  { name: 'Gráfica', token: '--accent-speaking', read: (s: HostSample) => s.gpu?.util ?? null },
] as const

/** A design token as a colour the canvas understands. */
function colour(el: HTMLElement, token: string) {
  el.style.color = `var(${token})`
  const value = getComputedStyle(el).color
  el.style.color = ''
  return value
}

const clock = (seconds: number) => new Date(seconds * 1000).toLocaleTimeString([], { hour12: false })

function data(history: readonly HostSample[]) {
  return { xAxis: { data: history.map(s => clock(s.at)) }, series: SERIES.map(s => ({ data: history.map(sample => s.read(sample)) })) }
}

/** Measured load of this computer over the samples the interface holds. Real data only: no sample, no line. */
export function LoadChart({ history, className }: { history: readonly HostSample[]; className?: string }) {
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<ECharts | null>(null)
  const latest = useRef(history)
  latest.current = history

  useEffect(() => {
    let disposed = false
    let observer: ResizeObserver | undefined
    void import('./echarts').then(({ echarts }) => {
      const el = box.current
      if (disposed || !el) return
      const dim = colour(el, '--text-secondary'), line = colour(el, '--border-strong')
      const created = chart.current = echarts.init(el, null, { renderer: 'canvas' })
      created.setOption({
        // A new sample lands every two seconds: gliding to it kept the canvas repainting half of the time.
      animation: !motion().off, animationDurationUpdate: 0,
        textStyle: { fontFamily: getComputedStyle(el).fontFamily },
        grid: { left: 34, right: 46, top: 26, bottom: 22 },
        legend: { top: 0, right: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 2, textStyle: { color: dim, fontSize: 11 } },
        xAxis: { type: 'category', boundaryGap: false, axisLine: { lineStyle: { color: line } }, axisTick: { show: false }, axisLabel: { color: dim, fontSize: 10, hideOverlap: true } },
        yAxis: { type: 'value', min: 0, max: 100, interval: 50, axisLabel: { color: dim, fontSize: 10, formatter: '{value}%' }, splitLine: { lineStyle: { color: line, type: 'dashed', opacity: 0.5 } } },
        series: SERIES.map(s => {
          const tint = colour(el, s.token)
          return {
            name: s.name, type: 'line', smooth: 0.35, showSymbol: false, connectNulls: false, color: tint,
            lineStyle: { width: 1.6, shadowColor: tint, shadowBlur: 10 },
            areaStyle: { opacity: 0.22, color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: tint }, { offset: 1, color: 'rgba(0,0,0,0)' }]) },
            endLabel: { show: true, color: tint, fontSize: 11, formatter: (p: { value: unknown }) => (typeof p.value === 'number' ? `${Math.round(p.value)}%` : '') },
          }
        }),
      })
      created.setOption(data(latest.current))
      observer = new ResizeObserver(() => created.resize())
      observer.observe(el)
    })
    return () => { disposed = true; observer?.disconnect(); chart.current?.dispose(); chart.current = null }
  }, [])

  useEffect(() => { chart.current?.setOption(data(history)) }, [history])

  const last = history.at(-1)
  const summary = last ? SERIES.map(s => { const v = s.read(last); return `${s.name} ${v == null ? 'sin medir' : `${Math.round(v)}%`}` }).join(', ') : 'sin muestras todavía'
  return <div ref={box} className={cx(styles.chart, className)} role="img" aria-label={`Historial de carga: ${summary}`} />
}
