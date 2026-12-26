import assert from 'node:assert/strict'
import { createServer, request } from 'node:http'
import { once } from 'node:events'
import { test } from 'node:test'
import WebSocket from 'ws'
import { startTestApp } from './chat-test-harness.mjs'

test('cloud audio uses the registered Orange Pi and returns its confirmed state', async t => {
  const token = 'test-orange-pi-device-audio-auth'
  Object.assign(process.env, {
    AGENT_WS_ENABLED: 'true', AGENT_SHARED_SECRET: token,
    APP_PROFILE: 'local-lan', BACKEND_BIND_HOST: '0.0.0.0',
  })
  const app = await startTestApp()
  const { attachAgentWsServer } = await import('../src/agents/agentWsServer.js')
  const { agentRegistry } = await import('../src/agents/agentRegistry.js')
  const server = createServer()
  const wsServer = attachAgentWsServer(server)
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(async () => {
    for (const socket of wsServer.clients) socket.terminate()
    await new Promise(resolve => server.close(resolve))
    await app.close()
  })

  const statusPath = '/api/voice/device/status'
  const controlPath = '/api/voice/device/control'
  const user = await app.login('voice-device-test')
  const control = body => app.call(controlPath, { method: 'POST', token: user.token, body })
  const status = () => app.call(statusPath, { token: user.token })

  const connectAgent = async (agentId, capabilities = [], deviceId = 'cleanscout-001') => {
    const socket = new WebSocket(`ws://127.0.0.1:${server.address().port}/ws/agents`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    await once(socket, 'open')
    const ack = once(socket, 'message')
    socket.send(JSON.stringify({
      type: 'AGENT_REGISTER', agentType: 'orangepi-yolo-agent', agentId, capabilities, deviceId,
    }))
    assert.equal(JSON.parse((await ack)[0]).type, 'AGENT_REGISTER_ACK')
    return socket
  }

  assert.equal((await app.call(statusPath)).status, 401)
  assert.equal((await control({ action: 'speaker.set', enabled: false })).status, 403)
  assert.equal((await control({ action: 'headset.volume', volume: 50 })).status, 403)
  assert.equal((await status()).body.code, 'VOICE_DEVICE_OFFLINE')
  const olderAgent = await connectAgent('old-version')
  assert.equal((await status()).body.code, 'VOICE_DEVICE_UNSUPPORTED')
  const otherAgent = await connectAgent('other-device', ['voice.device'], 'other-device')
  assert.equal((await status()).body.code, 'VOICE_DEVICE_UNSUPPORTED')
  assert.equal(olderAgent.readyState, WebSocket.OPEN)

  await app.prisma.user.update({ where: { id: user.user.id }, data: { role: 'admin' } })
  assert.equal((await control({ action: 'shell.exec' })).body.code, 'VOICE_DEVICE_INVALID_ACTION')
  assert.equal((await control({ action: 'speaker.set', enabled: 'false' })).body.code, 'VOICE_DEVICE_INVALID_ENABLED')
  assert.equal((await control({ action: 'headset.set', enabled: 0 })).body.code, 'VOICE_DEVICE_INVALID_ENABLED')
  for (const volume of [undefined, null, '50', true, 50.5, -1, 101]) {
    assert.equal((await control({ action: 'headset.volume', volume })).body.code, 'VOICE_DEVICE_INVALID_VOLUME')
  }
  assert.equal((await control({ action: 'speaker.volume', volume: 50, enabled: true })).body.code,
    'VOICE_DEVICE_INVALID_ENABLED')
  assert.equal((await control({ action: 'speaker.set', enabled: true, volume: 50 })).body.code,
    'VOICE_DEVICE_INVALID_VOLUME')

  const sensor = await connectAgent('current', ['voice.device'])
  const state = {
    bluetooth: { available: true, paired: true, connected: false, name: '耳机' },
    speaker: { enabled: true, ready: false },
  }
  const passes = []
  sensor.on('message', data => {
    const outgoing = JSON.parse(data)
    if (outgoing.type !== 'task.audio.device') return
    passes.push(outgoing)
    const result = { type: 'task.audio.device.result', requestId: outgoing.requestId, ok: true, status: state }
    if (outgoing.action === 'bluetooth.connect') state.bluetooth.connected = true
    if (outgoing.action === 'speaker.set') state.speaker.enabled = outgoing.enabled
    if (outgoing.action === 'speaker.volume') state.speaker.volume = outgoing.volume
    if (outgoing.action === 'headset.set' && state.headset) state.headset.enabled = outgoing.enabled
    if (outgoing.action === 'headset.volume' && state.headset) state.headset.volume = outgoing.volume
    if (outgoing.action === 'bluetooth.disconnect') {
      result.ok = false
      result.error = '蓝牙设备没有响应'
    }
    // A connection for the other robot cannot complete this request.
    otherAgent.send(JSON.stringify({ ...result, ok: true, status: null }))
    sensor.send(JSON.stringify(result))
  })

  assert.deepEqual((await status()).body, { success: true, data: {
    bluetooth: state.bluetooth, speaker: { enabled: true, ready: false, volume: null }, headset: null,
    canControlPlayback: true, canControlBluetooth: true,
  } })
  assert.equal((await control({ action: 'headset.set', enabled: false })).body.code, 'VOICE_DEVICE_INVALID_STATUS')
  state.speaker.volume = 100
  state.headset = { enabled: true, ready: true, volume: 100 }
  assert.deepEqual((await status()).body, { success: true, data: {
    ...state, canControlPlayback: true, canControlBluetooth: true,
  } })
  const connected = await control({ action: 'bluetooth.connect' })
  assert.equal(connected.status, 200)
  assert.equal(connected.body.data.bluetooth.connected, true)
  const disabled = await control({ action: 'speaker.set', enabled: false })
  assert.equal(disabled.status, 200)
  assert.deepEqual(disabled.body.data.speaker, { enabled: false, ready: false, volume: 100 })
  const speakerVolume = await control({ action: 'speaker.volume', volume: 0 })
  assert.deepEqual(speakerVolume.body.data.speaker, { enabled: false, ready: false, volume: 0 })
  assert.deepEqual(speakerVolume.body.data.headset, { enabled: true, ready: true, volume: 100 })
  const headset = await control({ action: 'headset.set', enabled: false, endpoint: 'untrusted-device' })
  assert.deepEqual(headset.body.data.headset, { enabled: false, ready: true, volume: 100 })
  const headsetVolume = await control({ action: 'headset.volume', volume: 68, command: 'untrusted-command' })
  assert.deepEqual(headsetVolume.body.data.headset, { enabled: false, ready: true, volume: 68 })
  assert.deepEqual(headsetVolume.body.data.speaker, { enabled: false, ready: false, volume: 0 })
  const failed = await control({ action: 'bluetooth.disconnect' })
  assert.equal(failed.status, 502)
  assert.equal(failed.body.code, 'VOICE_DEVICE_OPERATION_FAILED')
  assert.equal(failed.body.message, '蓝牙设备没有响应')
  assert.deepEqual(passes.map(({ type, requestId, ...body }) => body), [
    { action: 'status' },
    { action: 'headset.set', enabled: false },
    { action: 'status' },
    { action: 'bluetooth.connect' },
    { action: 'speaker.set', enabled: false },
    { action: 'speaker.volume', volume: 0 },
    { action: 'headset.set', enabled: false },
    { action: 'headset.volume', volume: 68 },
    { action: 'bluetooth.disconnect' },
  ])

  await app.prisma.user.update({ where: { id: user.user.id }, data: { role: user.user.role } })
  process.env.BACKEND_BIND_HOST = '127.0.0.1'
  process.env.APP_PROFILE = 'public-edge'
  assert.equal((await status()).body.data.canControlPlayback, false)
  assert.equal((await control({ action: 'speaker.volume', volume: 50 })).body.code, 'AUTH_ADMIN_REQUIRED')
  process.env.APP_PROFILE = 'public-cloud'
  assert.equal((await control({ action: 'headset.volume', volume: 50 })).body.code, 'AUTH_ADMIN_REQUIRED')

  process.env.APP_PROFILE = 'local-lan'
  assert.equal((await status()).body.data.canControlPlayback, true)
  assert.equal((await status()).body.data.canControlBluetooth, false)
  assert.equal((await app.call(controlPath, { method: 'POST', body: { action: 'headset.set', enabled: true } })).status, 401)
  assert.equal((await control({ action: 'bluetooth.connect' })).body.code, 'AUTH_ADMIN_REQUIRED')
  assert.equal((await control({ action: 'shell.exec' })).body.code, 'AUTH_ADMIN_REQUIRED')
  const localControl = (body, headers) => new Promise((resolve, reject) => {
    const client = request(app.base + controlPath, {
      method: 'POST',
      headers: { Authorization: `Bearer ${user.token}`, 'Content-Type': 'application/json', ...headers },
    }, async response => {
      try {
        const chunks = []
        for await (const chunk of response) chunks.push(chunk)
        resolve({ status: response.statusCode, body: JSON.parse(Buffer.concat(chunks)) })
      } catch (error) {
        reject(error)
      }
    })
    client.on('error', reject)
    client.end(JSON.stringify(body))
  })
  const forwardedHeaders = [
    { Forwarded: 'for=203.0.113.24;host=example.test' },
    { 'X-Forwarded-Host': 'example.test' },
    { 'X-Real-IP': '203.0.113.24' },
    { Host: 'example.test' },
  ]
  for (const headers of forwardedHeaders) {
    const denied = await localControl({ action: 'headset.set', enabled: true }, headers)
    assert.equal(denied.body.code, 'AUTH_ADMIN_REQUIRED', JSON.stringify(headers))
  }
  const restored = await control({ action: 'speaker.set', enabled: true })
  assert.equal(restored.body.data.speaker.enabled, true)
  assert.equal(restored.body.data.canControlPlayback, true)
  assert.equal(restored.body.data.canControlBluetooth, false)
  const localVolume = await localControl({ action: 'headset.volume', volume: 50 }, { Origin: 'http://127.0.0.1:5173' })
  assert.equal(localVolume.status, 200)
  assert.deepEqual(localVolume.body.data.headset, { enabled: false, ready: true, volume: 50 })
  assert.equal(agentRegistry.pendingRequests.size, 0)
})
