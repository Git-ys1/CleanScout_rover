import assert from 'node:assert/strict'
import { test } from 'node:test'
import { startTestApp } from './chat-test-harness.mjs'

test('YOLO live requires login and registered sender; delivers new frames and detects stale/offline streams', async t => {
  const app = await startTestApp()
  t.after(() => app.close())
  const { agentRegistry } = await import('../src/agents/agentRegistry.js')
  const { ingestYoloLive, yoloLiveState } = await import('../src/services/yoloLiveService.js')
  const socket = { readyState: 1 }
  agentRegistry.register(socket, { token: process.env.AGENT_SHARED_SECRET, deviceId: 'cleanscout-001', agentId: 'yolo-live-test', agentType: 'orangepi-yolo-agent' })
  t.after(() => agentRegistry.unregister(socket))
  assert.equal((await app.call('/api/yolo/live')).status, 401)
  const user = await app.login('yolo-live-test')
  const jpeg = Buffer.from([255,216,255,224,0,16,255,217]).toString('base64')
  const frame = { ok: true, imageBase64: jpeg, width: 640, height: 480, capturedAtMs: Date.now() }
  const waiting = app.call('/api/yolo/live?revision=0', { token: user.token })
  setTimeout(() => ingestYoloLive(socket, frame), 30)
  const received = await waiting
  assert.equal(received.body.data.fresh, true)
  assert.equal(received.body.data.imageBase64, jpeg)
  assert.equal(received.body.data.revision, 1)
  assert.throws(() => ingestYoloLive({}, frame), /registered/)
  assert.throws(() => ingestYoloLive(socket, { ...frame, capturedAtMs: Date.now()-60000 }), /stale/)
  assert.throws(() => ingestYoloLive(socket, { ...frame, imageBase64: 'aaaa' }), /JPEG/)
  assert.throws(() => ingestYoloLive(socket, { ...frame, width: 5000 }), /Invalid/)
  const stale = yoloLiveState('cleanscout-001', Date.now()+5000)
  assert.equal(stale.fresh, false); assert.equal(stale.imageBase64, '')
  ingestYoloLive(socket, { ok: false, error: 'camera disconnected' })
  assert.equal(yoloLiveState().imageBase64, '')
  assert.equal(yoloLiveState().error, 'camera disconnected')
  agentRegistry.unregister(socket)
  assert.equal(yoloLiveState().online, false)
})
