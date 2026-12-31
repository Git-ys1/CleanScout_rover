import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { startTestApp, imageForm } from './chat-test-harness.mjs'
import { createSseParser } from '../../shared/sse.mjs'

Object.assign(process.env, { ROS_ENABLED: 'false', ROS_TRANSPORT: 'mock', EDGE_RELAY_ENABLED: 'false',
  ASR_ENABLED: 'false', OPENMV_ENABLED: 'false', AGENT_WS_ENABLED: 'false', CAMERA_INGEST_ENABLED: 'false', CHAT_PROVIDER: 'mock' })

test('account management, revocation, isolation and genuine incremental chat', async t => {
  const app = await startTestApp(); t.after(() => app.close())
  const admin = await app.login('owner'), alice = await app.login('alice'), bob = await app.login('bob')
  await app.prisma.user.update({ where: { id: admin.user.id }, data: { role: 'admin' } })
  const login = async (username, password) => app.call('/api/auth/login', { method: 'POST', body: { username, password } })
  const manage = (method, route = '', body, token = admin.token) => app.call('/api/admin/users' + route, { method, body, token })

  await t.test('anonymous and ordinary users cannot list, create, update or delete accounts', async () => {
    for (const method of ['GET', 'POST', 'PATCH', 'DELETE']) {
      const route = ['PATCH', 'DELETE'].includes(method) ? '/' + alice.user.id : ''
      assert.equal((await manage(method, route, undefined, '')).status, 401)
      assert.equal((await manage(method, route, method === 'GET' ? undefined : { username: 'bad', password: 'testing-password', role: 'admin' }, alice.token)).status, 403)
    }
    assert.equal((await manage('DELETE', '/' + admin.user.id)).status, 409)
    assert.equal((await manage('PATCH', '/' + admin.user.id, { isEnabled: false })).status, 409)
    assert.equal((await manage('PATCH', '/' + admin.user.id, { role: 'user' })).status, 409)
  })
  await t.test('create validates fields, handles duplicate creation and never returns password hashes', async () => {
    assert.equal((await manage('POST', '', { username: 'new-user', password: 'testing-password', isEnabled: 'false' })).status, 400)
    assert.equal((await manage('POST', '', { username: 'new-user', password: 'short' })).status, 400)
    const results = await Promise.all([1, 2].map(() => manage('POST', '', { username: 'new-user', password: 'testing-password', role: 'user' })))
    assert.deepEqual(results.map(r => r.status).sort(), [201, 409])
    assert.ok(!JSON.stringify(results).includes('passwordHash'))
    assert.equal((await login('new-user', 'testing-password')).status, 200)
  })
  await t.test('reset, disable, reenable and role changes invalidate old tokens', async () => {
    assert.equal((await manage('PATCH', '/' + alice.user.id, { password: 'replacement-password' })).status, 200)
    assert.equal((await app.call('/api/chat/history', { token: alice.token })).status, 401)
    assert.equal((await login('alice', alice.password)).status, 401)
    const next = await login('alice', 'replacement-password')
    assert.equal(next.status, 200)
    assert.equal((await manage('PATCH', '/' + alice.user.id, { isEnabled: false })).status, 200)
    assert.equal((await app.call('/api/chat/history', { token: next.body.data.token })).status, 403)
    assert.equal((await manage('PATCH', '/' + alice.user.id, { isEnabled: true, role: 'admin' })).status, 200)
    assert.equal((await app.call('/api/chat/history', { token: next.body.data.token })).status, 401)
    const elevated = await login('alice', 'replacement-password')
    assert.equal((await manage('GET', '', undefined, elevated.body.data.token)).status, 200)
    assert.equal((await manage('PATCH', '/' + alice.user.id, { role: 'user' })).status, 200)
    assert.equal((await manage('GET', '', undefined, elevated.body.data.token)).status, 401)
  })
  await t.test('deletion removes only the selected account and its history', async () => {
    const created = await manage('POST', '', { username: 'delete-me', password: 'testing-password' })
    const session = await login('delete-me', 'testing-password')
    await app.call('/api/chat/send', { token: session.body.data.token, method: 'POST', body: { content: 'private message', requestId: 'delete-history' } })
    assert.equal((await app.call('/api/chat/history', { token: bob.token })).body.data.length, 0)
    assert.equal((await manage('DELETE', '/' + created.body.data.id)).status, 200)
    assert.equal((await app.call('/api/chat/history', { token: session.body.data.token })).status, 401)
    assert.equal((await login('delete-me', 'testing-password')).status, 401)
    assert.equal(await app.prisma.messageCache.count({ where: { userId: created.body.data.id } }), 0)
    assert.equal(await app.prisma.chatRequest.count({ where: { userId: created.body.data.id } }), 0)
    assert.equal((await app.call('/api/chat/history', { token: bob.token })).status, 200)
  })

  let upstreamCalls = 0, finishReply, started, sawImage = false, disconnected = false
  const upstream = createServer(async (req, res) => {
    let raw = ''; for await (const part of req) raw += part
    const body = JSON.parse(raw); upstreamCalls++
    assert.equal(body.stream, true)
    const content = body.messages.at(-1).content
    const prompt = typeof content === 'string' ? content : content[0].text
    sawImage ||= Array.isArray(content) && content.some(c => c.type === 'image_url')
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    res.on('close', () => { disconnected = true })
    const delta = text => `data: ${JSON.stringify({ choices: [{ delta: { content: text, reasoning_content: 'not a public answer' } }] })}\r\n\r\n`
    res.write(delta('你好，'))
    if (prompt === 'incomplete') return res.end()
    if (prompt === 'gated' || prompt === 'cancel') {
      started?.(); await new Promise(resolve => { finishReply = resolve })
    }
    if (res.destroyed) return
    const bytes = Buffer.from(delta('世界 🌱'))
    for (let i = 0; i < bytes.length; i += 7) res.write(bytes.subarray(i, i + 7))
    res.end('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
  })
  await new Promise(resolve => upstream.listen(0, '127.0.0.1', resolve))
  t.after(async () => { finishReply?.(); upstream.closeAllConnections(); await new Promise(resolve => upstream.close(resolve)) })
  Object.assign(process.env, { CHAT_PROVIDER: 'agnes', AGNES_API_KEY: 'local-test-placeholder', AGNES_BASE_URL: `http://127.0.0.1:${upstream.address().port}/v1`, AGNES_TIMEOUT_MS: '10000' })
  const stream = async (content, requestId, options = {}) => {
    const response = await fetch(app.base + '/api/chat/stream', { method: 'POST', headers: { Authorization: `Bearer ${bob.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ content, requestId }), ...options })
    assert.equal(response.status, 200)
    const events = [], reader = response.body.getReader(), decoder = new TextDecoder()
    const parser = createSseParser(({ event, data }) => { events.push({ event, data: JSON.parse(data) }); options.onEvent?.(event) })
    while (true) { const { done, value } = await reader.read(); if (done) break; parser.push(decoder.decode(value, { stream: true })) }
    parser.push(decoder.decode()); parser.finish(); return events
  }
  await t.test('first delta arrives before upstream completion; commit and replay are idempotent', async () => {
    let first; const firstDelta = new Promise(resolve => { first = resolve })
    const pending = stream('gated', 'stream-id', { onEvent: event => { if (event === 'delta') first() } })
    await firstDelta
    assert.equal(await app.prisma.messageCache.count({ where: { userId: bob.user.id } }), 0)
    finishReply()
    const events = await pending
    assert.equal(events.filter(e => e.event === 'delta').map(e => e.data.text).join(''), '你好，世界 🌱')
    assert.ok(!JSON.stringify(events).includes('not a public answer'))
    assert.equal(events.at(-1).event, 'done')
    assert.equal(await app.prisma.messageCache.count({ where: { userId: bob.user.id } }), 2)
    const calls = upstreamCalls, replay = await stream('gated', 'stream-id')
    assert.equal(upstreamCalls, calls); assert.equal(replay.at(-1).data.replyMessage.id, events.at(-1).data.replyMessage.id)
  })
  await t.test('truncated upstream is an error, never a saved successful answer', async () => {
    const events = await stream('incomplete', 'incomplete-id')
    assert.equal(events.at(-1).event, 'error')
    assert.ok(!events.some(e => e.event === 'done'))
    assert.equal(await app.prisma.messageCache.count({ where: { userId: bob.user.id } }), 2)
  })
  await t.test('browser cancellation aborts upstream and stores no incomplete turn', async () => {
    disconnected = false
    const controller = new AbortController(); let first
    const arrived = new Promise(resolve => { first = resolve })
    const pending = stream('cancel', 'cancel-id', { signal: controller.signal, onEvent: event => { if (event === 'delta') first() } }).catch(error => error)
    await arrived; controller.abort(); await pending
    await new Promise(resolve => setTimeout(resolve, 150))
    finishReply(); assert.equal(disconnected, true)
    assert.equal(await app.prisma.messageCache.count({ where: { userId: bob.user.id } }), 2)
  })
  await t.test('streamed image requests use the same authenticated multimodal pipeline', async () => {
    const response = await fetch(app.base + '/api/chat/stream', { method: 'POST', headers: { Authorization: `Bearer ${bob.token}` }, body: imageForm({ requestId: 'stream-image' }) })
    const result = await response.text()
    assert.match(result, /event: done/); assert.ok(sawImage)
  })
  await t.test('password reset during an in-flight reply prevents committing with the old session', async () => {
    const before = await app.prisma.messageCache.count({ where: { userId: bob.user.id } })
    let first; const arrived = new Promise(resolve => { first = resolve })
    const pending = stream('gated', 'revoked-stream', { onEvent: event => { if (event === 'delta') first() } })
    await arrived
    assert.equal((await manage('PATCH', '/' + bob.user.id, { password: 'new-stream-password' })).status, 200)
    finishReply()
    const events = await pending
    assert.equal(events.at(-1).event, 'error')
    assert.equal(events.at(-1).data.code, 'AUTH_SESSION_REVOKED')
    assert.ok(!events.some(event => event.event === 'done'))
    assert.equal(await app.prisma.messageCache.count({ where: { userId: bob.user.id } }), before)
  })
})

test('SSE framing preserves UTF-8 and CRLF when every byte is split', () => {
  const events = [], decoder = new TextDecoder(), parser = createSseParser(e => events.push(e))
  for (const byte of Buffer.from(': comment\r\nevent: delta\r\ndata: 你好🌱\r\n\r\nevent: done\ndata: {}\n\n')) parser.push(decoder.decode(Uint8Array.of(byte), { stream: true }))
  parser.push(decoder.decode()); parser.finish()
  assert.deepEqual(events, [{ event: 'delta', data: '你好🌱' }, { event: 'done', data: '{}' }])
})
