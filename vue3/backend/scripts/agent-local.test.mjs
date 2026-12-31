import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { createInterface } from 'node:readline'
import { createAgentHub } from '../src/agentLocal/hub.js'
import { AgentStore } from '../src/agentLocal/store.js'
import { applyAgentEvent, emptyAgentState } from '../../shared/agent-protocol.mjs'

function fixture() {
  const children = []
  const hub = createAgentHub({ store: new AgentStore(':memory:'), launch() {
    const child = new EventEmitter()
    child.stdin = new PassThrough(); child.stdout = new PassThrough(); child.stderr = new PassThrough()
    child.kill = () => { child.killed = true; child.emit('exit', 0) }
    child.commands = []
    createInterface({ input: child.stdin }).on('line', line => child.commands.push(JSON.parse(line)))
    child.emitEvent = (request_id, event) => child.stdout.write(JSON.stringify({ request_id, ...event }) + '\n')
    children.push(child); return child
  } })
  return { hub, children }
}
const body = (id, source = 'cli') => ({ version: 1, request_id: id, source, content: 'hello' })

test('CLI and browser share deltas, duplicate requests do not execute twice, users are isolated', () => {
  const { hub, children } = fixture(), web = emptyAgentState(), terminal = emptyAgentState()
  try {
    hub.subscribe('admin', e => applyAgentEvent(web, structuredClone(e)))
    hub.subscribe('admin', e => applyAgentEvent(terminal, structuredClone(e)))
    hub.submit('admin', body('request-0001'))
    assert.equal(hub.submit('admin', body('request-0001')).duplicate, true)
    assert.equal(children[0].commands.length, 1)
    assert.throws(() => hub.submit('admin', body('request-0002')), { status: 409 })
    children[0].emitEvent('request-0001', { type: 'text_delta', text: '第一段' })
    assert.equal(web.messages[1].content, '第一段'); assert.equal(web.messages[1].status, 'streaming')
    children[0].emitEvent('request-0001', { type: 'done' })
    assert.equal(web.busy, null); assert.deepEqual(web, terminal)
    assert.equal(hub.snapshot('someone-else').payload.messages.length, 0)
    hub.submit('admin', body('request-0002', 'web'))
    assert.equal(children[0].commands.length, 2)
    assert.equal(terminal.messages[2].source, 'web')
  } finally { hub.close() }
})
test('cancel kills only the current user worker and new conversation preserves old records', () => {
  const { hub, children } = fixture()
  try {
    hub.submit('a', body('request-0001')); hub.submit('b', body('request-0002'))
    assert.throws(() => hub.cancel('b', 'request-0001'), { status: 409 })
    hub.cancel('a', 'request-0001')
    assert.equal(children[0].killed, true); assert.equal(children[1].killed, undefined)
    assert.equal(hub.snapshot('a').payload.messages[1].status, 'cancelled')
    hub.reset('a'); assert.equal(hub.snapshot('a').payload.messages.length, 0)
    assert.equal(hub.list('a').items.length,2)
  } finally { hub.close() }
})

test('synchronous launch failure is persisted as error, not a permanently streaming turn', () => {
  const hub=createAgentHub({store:new AgentStore(':memory:'),launch(){throw new Error('test launch failure')}})
  try {
    hub.submit('a',body('request-fail'))
    const snapshot=hub.snapshot('a').payload
    assert.equal(snapshot.busy,null)
    assert.equal(snapshot.messages[1].status,'error')
    hub.create('a')
  } finally {hub.close()}
})
test('invalid envelopes, conflicting IDs, and event gaps are rejected', () => {
  const { hub } = fixture()
  try {
    assert.throws(() => hub.submit('a', { ...body('request-0001'), version: 2 }), { status: 400 })
    hub.submit('a', body('request-0001'))
    assert.throws(() => hub.submit('a', { ...body('request-0001'), content: 'different' }), { status: 409 })
    const state = emptyAgentState(), snapshot = hub.snapshot('a')
    applyAgentEvent(state, snapshot)
    assert.throws(() => applyAgentEvent(state, { ...snapshot, type: 'done', seq: snapshot.seq + 2 }), /序列/)
  } finally { hub.close() }
})
test('dead worker ends the current request and permits a new worker on explicit next message', () => {
  const { hub, children } = fixture()
  try {
    hub.submit('a', body('request-0001')); children[0].emit('exit', 1)
    assert.equal(hub.snapshot('a').payload.messages[1].status, 'error')
    hub.submit('a', body('request-0002')); assert.equal(children.length, 2)
    children[0].emitEvent('request-0001', { type: 'text_delta', text: 'late' })
    assert.equal(hub.snapshot('a').payload.messages[3].content, '')
  } finally { hub.close() }
})
