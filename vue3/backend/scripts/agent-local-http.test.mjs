import test from 'node:test'
import assert from 'node:assert/strict'
import { startNavigationLocal } from './navigation-local.mjs'

test('local Agent API requires authentication, isolates owners and rejects malformed input without model calls', async () => {
  process.env.LOCAL_TEXT_AGENT = 'true'
  const app = await startNavigationLocal()
  try {
    assert.equal((await app.call('/api/agent-local/snapshot')).status, 401)
    const a = await app.login('nav-demo'), b = await app.login('nav-denied')
    const sa = await (await app.call('/api/agent-local/snapshot', { token: a.token })).json()
    const sb = await (await app.call('/api/agent-local/snapshot', { token: b.token })).json()
    assert.notEqual(sa.data.session_id, sb.data.session_id)
    const id=sa.data.payload.conversation.id
    for (const suffix of [`/conversations/${id}/messages`,`/conversations/${id}/select`]) {
      const options=suffix.endsWith('select')?{method:'POST',body:{}}:{}
      assert.equal((await app.call('/api/agent-local'+suffix,{token:b.token,...options})).status,404)
    }
    const memoryResponse=await app.call('/api/agent-local/memories',{token:a.token,method:'POST',body:{content:'测试用户偏好'}})
    assert.equal(memoryResponse.status,201)
    const memory=(await memoryResponse.json()).data
    assert.equal((await app.call('/api/agent-local/memories/'+memory.id,{token:b.token,method:'DELETE'})).status,404)
    assert.equal((await (await app.call('/api/agent-local/memories',{token:b.token})).json()).data.length,0)
    assert.equal((await app.call('/api/agent-local/conversations/'+id,{token:a.token,method:'PATCH',body:{archived:true}})).status,200)
    assert.equal((await app.call('/api/agent-local/messages',{token:a.token,method:'POST',body:{version:1,request_id:'archived-request',source:'web',content:'不能发送'}})).status,409)
    assert.equal((await app.call('/api/agent-local/conversations',{token:a.token,method:'POST',body:{}})).status,201)
    assert.equal((await app.call('/api/agent-local/messages', { token: a.token, method: 'POST', body: { version: 2 } })).status, 400)
    assert.equal((await app.call('/api/agent-local/cancel', { token: a.token, method: 'POST', body: { request_id: 'no-task' } })).status, 409)
    const control = new AbortController()
    const response = await app.call('/api/agent-local/events', { token: a.token, signal: control.signal })
    const reader = response.body.getReader()
    assert.match(new TextDecoder().decode((await reader.read()).value), /"type":"snapshot"/)
    control.abort(); await reader.cancel().catch(() => {})
    await app.prisma.user.update({ where: { id: a.user.id }, data: { isEnabled: false } })
    assert.equal((await app.call('/api/agent-local/snapshot', { token: a.token })).status, 403)
    process.env.LOCAL_TEXT_AGENT = 'false'
    assert.equal((await app.call('/api/agent-local/snapshot', { token: b.token })).status, 404)
    const admin=await app.login('admin')
    assert.equal((await app.call('/api/admin/users/'+a.user.id,{token:admin.token,method:'DELETE'})).status,200)
    const { agentHub }=await import('../src/agentLocal/hub.js')
    assert.equal(agentHub.memories(a.user.id).length,0)
    assert.equal(agentHub.list(a.user.id).items.length,0)
    assert.equal(agentHub.list(b.user.id).items.length,1)
  } finally { await app.close() }
})
