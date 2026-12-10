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
  readonly swapUsed: number | null
  readonly swapTotal: number | null
  readonly processes: number | null
  readonly cpuMhz: number | null
  readonly batteryPercent: number | null
  readonly batteryPlugged: boolean | null
  /** Bytes through the network since this computer started. */
  readonly netDownTotal: number | null
  readonly netUpTotal: number | null
  readonly volumes: readonly HostVolume[]
  /** Null when the daemon has no reading: no NVIDIA GPU, or on battery, where it does not wake the GPU to ask. */
  readonly gpu: HostGpu | null
}

export interface HostVolume { readonly mount: string; readonly free: number; readonly total: number }
export interface HostGpu { readonly name: string | null; readonly util: number | null; readonly memoryUsed: number | null; readonly memoryTotal: number | null; readonly clockMhz: number | null }

export const HOST_HISTORY = 40

const num = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null)
const megabytes = (value: unknown) => { const mb = num(value); return mb === null ? null : mb * 1_048_576 }

function volume(value: unknown): HostVolume[] {
  const v = (value ?? {}) as Record<string, unknown>
  const free = num(v.free), total = num(v.total)
  return typeof v.mount === 'string' && free !== null && total ? [{ mount: v.mount, free: Math.min(free, total), total }] : []
}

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
    swapUsed: num(host.swap_used), swapTotal: num(host.swap_total),
    processes: num(host.processes), cpuMhz: num(host.cpu_mhz),
    batteryPercent: num(host.battery_percent), batteryPlugged: typeof host.battery_plugged === 'boolean' ? host.battery_plugged : null,
    netDownTotal: num(host.net_down_total), netUpTotal: num(host.net_up_total),
    volumes: Array.isArray(host.volumes) ? host.volumes.flatMap(volume) : [],
    gpu: event.gpu ? {
      name: typeof event.gpu.name === 'string' ? event.gpu.name : null, util: num(event.gpu.util_percent),
      memoryUsed: megabytes(event.gpu.memory_used_mb), memoryTotal: megabytes(event.gpu.memory_total_mb), clockMhz: num(event.gpu.sm_clock_mhz),
    } : null,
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
