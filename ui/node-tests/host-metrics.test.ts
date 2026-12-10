import assert from 'node:assert/strict'
import { it } from 'node:test'
import { formatBytes, formatUptime, HOST_HISTORY, hostSample, tracePoints } from '../src/services/host-metrics.ts'

const event = (extra: object) => ({ v: 1, name: 'system.metrics', ts: 5, mono_ms: 1, cpu_percent: 12, ram_percent: 40, gpu: null, ...extra }) as Parameters<typeof hostSample>[0]

it('an older daemon without host data, or a malformed one, leaves the values empty instead of inventing zeros', () => {
  for (const host of [undefined, {}, { cores: 'x', ram_used: 'x', disk_free: Number.NaN, net_up_bps: -1 }]) {
    const s = hostSample(event({ host }))
    assert.deepEqual([s.cpu, s.ram, s.cores], [12, 40, []])
    assert.deepEqual([s.ramUsed, s.diskFree, s.netUp, s.uptimeS, s.gpuTemperature], [null, null, null, null, null])
  }
  assert.equal(formatBytes(null), '--')
  assert.equal(formatUptime(null), '--')
})

it('reads the fields the daemon publishes', () => {
  const s = hostSample(event({ gpu: { temperature_c: 71 }, host: { cores: [10, 300], ram_used: 8, net_down_bps: 0 } }))
  assert.deepEqual([s.cores, s.ramUsed, s.netDown, s.gpuTemperature], [[10, 100], 8, 0, 71])
})

it('formats sizes and uptime', () => {
  assert.deepEqual([0, 999, 1024, 1536 * 1024, 14297915392].map(formatBytes), ['0 B', '999 B', '1 KB', '1.5 MB', '13.3 GB'])
  assert.equal(formatUptime(90_061), '1d 1h 1m')
  assert.equal(formatUptime(31_132), '8h 38m')
})

it('a full trace covers the box before and after it slides one step, and stays inside its height', () => {
  const points = tracePoints(Array(HOST_HISTORY).fill(500), 100).split(' ').map(p => p.split(',').map(Number))
  const step = points[1]![0]! - points[0]![0]!
  assert.ok(points[0]![0]! <= 0 && points.at(-1)![0]! - step >= 99.9)
  assert.ok(points.every(p => p[1]! >= 0 && p[1]! <= 100))
  assert.ok(tracePoints([0, 0], 0).split(' ').every(p => p.endsWith(',100.0')))
})
