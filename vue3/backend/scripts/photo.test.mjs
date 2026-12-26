import assert from 'node:assert/strict'
import { test } from 'node:test'
import { startTestApp } from './chat-test-harness.mjs'

test('photo controls require login, acknowledge only registered photos and keep APP captures private', async t => {
  Object.assign(process.env, { AGENT_WS_ENABLED: 'true', CHAT_PROVIDER: 'orangepi',
    AGENT_SHARED_SECRET: 'photo-tests-isolated-agent-000000000000', ORANGEPI_CHAT_TIMEOUT_MS: '1500' })
  const app = await startTestApp()
  t.after(() => app.close())
  const { agentRegistry } = await import('../src/agents/agentRegistry.js')
  const { ingestVoicePhoto, voicePhotoState } = await import('../src/services/voicePhotoService.js')
  const api = '/api/yolo/photo'
  assert.equal((await app.call(api+'/demo?source=sample&action=photo', { method: 'POST' })).status, 401)
  assert.equal((await app.call(api)).status, 401)
  assert.equal((await app.call(api, { method: 'POST', body: { mode: 'photo' } })).status, 401)
  const { token } = await app.login('photo-test')
  const demo = api+'/demo?source=sample&action=measure'
  const options = { token, method: 'POST' }
  delete process.env.PHOTO_DEMO_PYTHON
  assert.equal((await app.call(demo, options)).status, 404)
  if (process.env.TEST_PHOTO_PYTHON) {
    process.env.APP_PROFILE = 'local-lan'
    process.env.BACKEND_BIND_HOST = '127.0.0.1'
    process.env.PHOTO_DEMO_PYTHON = process.env.TEST_PHOTO_PYTHON
    const mock = await app.call(demo, options)
    assert.equal(mock.body.data.source, 'sample')
    assert.match(mock.body.data.message, /120毫米.*60毫米/)
    assert.equal((await app.call(api+'/demo?source=sample&action=voice', options)).status, 400)
    assert.equal((await app.call(api, { token })).body.data.id, '')
    process.env.APP_PROFILE = 'public-cloud'
    assert.equal((await app.call(demo, options)).status, 404)
  }
  const request = mode => app.call(api, { token, method: 'POST', body: { mode } })
  assert.equal((await request('other')).status, 400)
  assert.equal((await request('photo')).status, 503)
  const now = Date.now()
  const frame = { id: 'a'.repeat(32), mode: 'photo', capturedAtMs: now, message: '已拍摄',
    imageBase64: Buffer.from([255,216,255,224,0,16,255,217]).toString('base64') }
  const socket = { readyState: 1, send(raw) {
    const { requestId, messages } = JSON.parse(raw)
    assert.ok(['拍张照片', '测量零件尺寸'].includes(messages.at(-1).content))
    setImmediate(() => agentRegistry.resolveOrangePiChat(socket, { requestId, ok: true, reply: '新照片',
      visionSource: 'photo', capturedAt: new Date().toISOString(), imageBase64: frame.imageBase64 }))
  } }
  assert.throws(() => ingestVoicePhoto(socket, frame), /registered/)
  agentRegistry.register(socket, { token: process.env.AGENT_SHARED_SECRET, agentId: 'photo-test',
    deviceId: 'cleanscout-001', agentType: 'orangepi-yolo-agent', capabilities: ['camera.photo'], modelReady: false })
  t.after(() => agentRegistry.unregister(socket))
  assert.throws(() => ingestVoicePhoto(socket, { ...frame, capturedAtMs: now-700000 }), /expired/)
  assert.throws(() => ingestVoicePhoto(socket, { ...frame, imageBase64: 'AAAA' }), /JPEG/)
  ingestVoicePhoto(socket, frame)
  assert.deepEqual((await app.call(api, { token })).body.data.photo, frame)
  assert.equal((await app.call(api+'?known='+frame.id, { token })).body.data.photo, undefined)
  assert.equal((await request('photo')).body.data.message, '新照片')
  assert.equal((await request('measure')).body.data.mode, 'measure')
  assert.deepEqual(voicePhotoState().photo, frame)
  assert.equal(voicePhotoState('', now+600001).id, '')
})
