import assert from 'node:assert/strict'
import { test } from 'node:test'
import path from 'node:path'
import { tmpdir } from 'node:os'
import { randomUUID } from 'node:crypto'
import { rm } from 'node:fs/promises'
import { startTestApp } from './chat-test-harness.mjs'

test('thermal: authenticated proactive delivery, history dedup, stale/offline, chat routing', async t => {
  const directory = path.join(tmpdir(), 'cleanscout-thermal-' + randomUUID())
  process.env.THERMAL_DATA_DIR = directory
  const app = await startTestApp()
  t.after(async () => { await app.close(); await rm(directory, { recursive: true, force: true }) })
  const { agentRegistry } = await import('../src/agents/agentRegistry.js')
  const { ingestThermal, thermalState } = await import('../src/services/thermalService.js')
  const { shouldUseOrangePiVision } = await import('../src/services/orangePiAgentService.js')
  const socket = { readyState: 1 }
  agentRegistry.register(socket, { token: process.env.AGENT_SHARED_SECRET, deviceId: 'cleanscout-001', agentId: 'thermal-test', agentType: 'orangepi-yolo-agent' })
  t.after(() => agentRegistry.unregister(socket))
  assert.equal((await app.call('/api/thermal/status')).status, 401)
  const user = await app.login('thermal-test')
  const base = { level: 'warning', minC: 20, meanC: 22, maxC: 32, warningC: 30, dangerC: 45,
    capturedAtMs: Date.now(), capturedAt: new Date().toISOString(), imageBase64: '/9j/2Q==', alertId: 'test-1',
    hotspot: { x: 4, y: 17, zone: '左下方' }, trend: { direction: 'rising', deltaC: 2.4, windowSeconds: 25 } }
  const waiting = app.call('/api/thermal/events?revision=0', { token: user.token })
  setTimeout(() => ingestThermal(socket, base), 50)
  const pushed = await waiting
  assert.equal(pushed.body.data.latest.level, 'warning')
  assert.deepEqual(pushed.body.data.latest.hotspot, base.hotspot)
  assert.deepEqual(pushed.body.data.latest.trend, base.trend)
  assert.equal(pushed.body.data.alerts.length, 1)
  assert.deepEqual(pushed.body.data.alerts[0].hotspot, base.hotspot)
  ingestThermal(socket, base)
  assert.equal(thermalState().alerts.length, 1)
  assert.throws(() => ingestThermal({}, base), /registered/)
  assert.throws(() => ingestThermal(socket, { ...base, maxC: NaN }), /Invalid/)
  assert.throws(() => ingestThermal(socket, { ...base, capturedAtMs: Date.now()-60000 }), /stale/)
  ingestThermal(socket, { ...base, hotspot: { x: 100, y: 0, zone: '右上方' } })
  assert.equal(thermalState().latest.hotspot, null)
  assert.equal(thermalState().latest.trend, null)
  ingestThermal(socket, { level: 'fault', error: 'sensor disconnected' })
  assert.equal(thermalState().fresh, false)
  assert.equal(thermalState().latest.imageBase64, '')
  assert.equal(thermalState().alerts.length, 1)
  agentRegistry.unregister(socket)
  assert.equal(thermalState().online, false)
  assert.equal(shouldUseOrangePiVision('温度检测，请给热成像图片'), false)
  assert.equal(shouldUseOrangePiVision('热点在哪一侧，请给我截图'), false)
  assert.equal(shouldUseOrangePiVision('YOLO截图'), true)
})
