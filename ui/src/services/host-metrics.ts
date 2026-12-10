import type { SystemMetrics } from '../protocol/events'

/** One system.metrics event, with every field the daemon may leave out as null. Sizes in bytes, rates in bytes per second. */
export interface HostSample {
  readonly at: number
  readonly cpu: number
  readonly ram: number
  readonly cores: readonly number[]
  readonly ramUsed: number | null
  readonly ramTotal: number | null
  readonly diskFree: number | null
  readonly diskTotal: number | null
  readonly diskRead: number | null
  readonly diskWrite: number | null
  readonly netDown: number | null
  readonly netUp: number | null
  readonly uptimeS: number | null
  readonly gpuTemperature: number | null
}

export const HOST_HISTORY = 40

const num = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null)

export function hostSample(event: SystemMetrics): HostSample {
  const host = event.host ?? {}
  return {
    at: event.ts,
    cpu: num(event.cpu_percent) ?? 0,
    ram: num(event.ram_percent) ?? 0,
    cores: Array.isArray(host.cores) ? host.cores.map(c => Math.min(100, num(c) ?? 0)) : [],
    ramUsed: num(host.ram_used), ramTotal: num(host.ram_total),
    diskFree: num(host.disk_free), diskTotal: num(host.disk_total),
    diskRead: num(host.disk_read_bps), diskWrite: num(host.disk_write_bps),
    netDown: num(host.net_down_bps), netUp: num(host.net_up_bps),
    uptimeS: num(host.uptime_s),
    gpuTemperature: num(event.gpu?.temperature_c),
  }
}

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB']

export function formatBytes(bytes: number | null): string {
  if (bytes === null) return '--'
  let value = bytes
  let unit = 0
  while (value >= 1000 && unit < UNITS.length - 1) { value /= 1024; unit++ }
  return `${value.toFixed(unit < 2 || value >= 100 ? 0 : 1)} ${UNITS[unit]}`
}

export function formatUptime(seconds: number | null): string {
  if (seconds === null) return '--'
  const minutes = Math.floor(seconds / 60)
  const days = Math.floor(minutes / 1440)
  return `${days ? `${days}d ` : ''}${Math.floor(minutes / 60) % 24}h ${minutes % 60}m`
}

/** Points of a trace in a 100 x 100 box, newest at the right edge; *max* is the value at the top. */
export function tracePoints(values: readonly number[], max: number): string {
  const step = 100 / (HOST_HISTORY - 2) // one sample wider than the box: it slides in from outside
  const top = max > 0 ? max : 1
  return values.map((v, i) => `${(100 + step - (values.length - 1 - i) * step).toFixed(2)},${(100 - Math.min(1, v / top) * 96).toFixed(1)}`).join(' ')
}
