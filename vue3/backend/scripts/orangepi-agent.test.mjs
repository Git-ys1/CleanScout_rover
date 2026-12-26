import assert from 'node:assert/strict'
import { test } from 'node:test'
import WebSocket from 'ws'
import { imageForm, png, startTestApp } from './chat-test-harness.mjs'

const jpeg = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0xff, 0xd9])

test('Orange Pi agent supports basic chat, uploaded images, and YOLO snapshots as separate paths', async t => {
  Object.assign(process.env, {
    CHAT_PROVIDER: 'orangepi',
    AGENT_WS_ENABLED: 'true',
    AGENT_SHARED_SECRET: 'test-orangepi-agent-secret-at-least-32-chars',
    ORANGEPI_CHAT_TIMEOUT_MS: '2000',
  })
  const app = await startTestApp()
  t.after(() => app.close())
  const { agentRegistry } = await import('../src/agents/agentRegistry.js')
  const requests = []
  const socket = {
    readyState: WebSocket.OPEN,
    cleanScoutAgentKey: '',
    send(raw) {
      const payload = JSON.parse(raw)
      requests.push(payload)
      if (payload.type === 'ORANGEPI_CHAT_REQUEST') {
        const prompt = payload.messages.at(-1).content
        const itemQuery = ['我的水瓶在哪？', '找物品：手表'].includes(prompt)
        const foundItem = prompt === '我的水瓶在哪？'
        setImmediate(() => agentRegistry.resolveOrangePiChat(socket, {
          type: 'ORANGEPI_CHAT_RESULT',
          requestId: payload.requestId,
          ok: true,
          reply: payload.userImage
            ? 'Uploaded image analyzed.'
            : payload.includeVision ? 'Vision test: one bottle detected.'
            : itemQuery ? (foundItem ? '水瓶最后出现在画面右侧。' : '目前没有手表记录。')
            : 'Hello, I am the robot assistant.',
          ...(payload.includeVision || foundItem ? {
            imageBase64: jpeg.toString('base64'),
            imageName: 'yolo-test.jpg',
            capturedAt: new Date().toISOString(),
            imageAgeMs: 120,
          } : {}),
          visionUsed: Boolean(payload.userImage || payload.includeVision || foundItem),
          visionSource: payload.userImage ? 'upload' : payload.includeVision ? 'yolo' : itemQuery ? 'item_memory' : 'none',
          yoloReachable: payload.includeVision,
          modelReady: true,
          model: 'agnes-2.5-flash',
        }))
      }
    },
    close() { this.readyState = WebSocket.CLOSED },
  }
  agentRegistry.register(socket, {
    token: process.env.AGENT_SHARED_SECRET,
    deviceId: 'cleanscout-001',
    agentId: 'orangepi-rk3588-test',
    agentType: 'orangepi-yolo-agent',
    capabilities: ['chat', 'yolo.snapshot'],
    yoloReachable: false,
    modelReady: true,
    model: 'agnes-2.5-flash',
  })
  t.after(() => agentRegistry.unregister(socket))

  const user = await app.login('orangepi-test-user')
  const status = await app.call('/api/chat/status', { token: user.token })
  assert.equal(status.status, 200)
  assert.equal(status.body.data.mode, 'orangepi')
  assert.equal(status.body.data.status, 'healthy')
  assert.equal(status.body.data.agentId, 'orangepi-rk3588-test')

  const basic = await app.call('/api/chat/send', {
    token: user.token,
    method: 'POST',
    body: { content: 'Hello, introduce yourself.', requestId: crypto.randomUUID() },
  })
  assert.equal(basic.status, 201)
  assert.equal(requests.at(-1).includeVision, false)
  assert.equal(basic.body.data.replyMessage.type, 'text')
  assert.equal(basic.body.data.replyMessage.content, 'Hello, I am the robot assistant.')
  assert.equal(basic.body.data.replyMessage.imageUrl, '')
  assert.equal(basic.body.data.transport.visionUsed, false)

  const response = await app.call('/api/chat/send', {
    token: user.token,
    method: 'POST',
    body: { content: 'Show the current YOLO image.', requestId: crypto.randomUUID() },
  })
  assert.equal(response.status, 201)
  assert.equal(requests.at(-1).messages.at(-1).content, 'Show the current YOLO image.')
  assert.equal(requests.at(-1).includeVision, true)
  assert.equal(response.body.data.transport.mode, 'orangepi')
  assert.equal(response.body.data.replyMessage.type, 'image')
  assert.equal(response.body.data.replyMessage.content, 'Vision test: one bottle detected.')
  assert.match(response.body.data.replyMessage.imageUrl, /^\/uploads\/chat\/[a-zA-Z0-9-]+\.jpg$/)

  const saved = await fetch(app.base + response.body.data.replyMessage.imageUrl, {
    headers: { Authorization: `Bearer ${user.token}` },
  })
  assert.equal(saved.status, 200)
  assert.deepEqual(Buffer.from(await saved.arrayBuffer()), jpeg)

  const history = await app.call('/api/chat/history', { token: user.token })
  assert.equal(history.body.data.length, 4)
  assert.equal(history.body.data[1].type, 'text')
  assert.equal(history.body.data[3].type, 'image')

  const upload = await app.call('/api/chat/image', {
    token: user.token,
    method: 'POST',
    body: imageForm({ content: '请分析用户上传的图片' }),
  })
  assert.equal(upload.status, 201)
  assert.equal(requests.at(-1).includeVision, false)
  assert.equal(requests.at(-1).userImage.mimeType, 'image/png')
  assert.equal(requests.at(-1).userImage.imageBase64, png.toString('base64'))
  assert.equal(upload.body.data.userMessage.type, 'image')
  assert.equal(upload.body.data.replyMessage.type, 'text')
  assert.equal(upload.body.data.replyMessage.content, 'Uploaded image analyzed.')
  assert.equal(upload.body.data.transport.visionUsed, true)
  assert.equal(upload.body.data.transport.visionSource, 'upload')

  const historyAfterUpload = await app.call('/api/chat/history', { token: user.token })
  assert.equal(historyAfterUpload.body.data.length, 6)
  assert.equal(historyAfterUpload.body.data[4].type, 'image')
  assert.equal(historyAfterUpload.body.data[5].type, 'text')

  for (const [content, type] of [['我的水瓶在哪？', 'image'], ['找物品：手表', 'text']]) {
    const lookup = await app.call('/api/chat/send', {
      token: user.token, method: 'POST', body: { content, requestId: crypto.randomUUID() },
    })
    assert.equal(lookup.status, 201)
    assert.equal(requests.at(-1).includeVision, false)
    assert.equal(lookup.body.data.transport.visionSource, 'item_memory')
    assert.equal(lookup.body.data.replyMessage.type, type)
  }
})
