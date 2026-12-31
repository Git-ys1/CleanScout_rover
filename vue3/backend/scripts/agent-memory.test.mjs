import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync,rmSync,mkdirSync } from 'node:fs'
import path from 'node:path'
import { AgentStore } from '../src/agentLocal/store.js'

function turn(store,owner,id,index,question='测试问题',answer='完整回答') {
  const messages=store.addTurn(owner,id,'test-request-'+index,question,'cli')
  store.finish(messages[1].id,answer,'complete')
  return messages
}
test('SQLite reopen preserves conversations, core and archive memory; interrupted replies excluded from restored context',()=>{
  const root=path.resolve('.test-tmp');mkdirSync(root,{recursive:true})
  const dir=mkdtempSync(path.join(root,'memory-')),file=path.join(dir,'agent.sqlite')
  let store=new AgentStore(file)
  try{
    const c=store.create('alice');turn(store,'alice',c.id,1,'我是测试用户','你好')
    store.saveMemory('alice',{content:'我喜欢简短回答',source_conversation:c.id})
    store.saveMemory('alice',{content:'实验柜位于东侧',kind:'archive'})
    const partial=store.addTurn('alice',c.id,'interrupted-001','未完成提问','web')
    store.flush(partial[1].id,'仅有部分')
    store.close();store=new AgentStore(file)
    assert.equal(store.active('alice').id,c.id)
    assert.equal(store.page('alice',c.id).messages.at(-1).status,'error')
    assert.equal(store.context('alice',c.id).history.length,2)
    assert.equal(store.context('alice',c.id).memory.core.length,1)
    assert.equal(store.memories('alice').length,2)
    assert.equal(store.request('alice',c.id,'test-request-1').content,'我是测试用户')
  }finally{store.close();rmSync(dir,{recursive:true,force:true})}
})
test('new sessions keep old history; archive is read-only; delete removes only linked memories',()=>{
  const s=new AgentStore(':memory:')
  try{
    const a=s.create('u');turn(s,'u',a.id,1)
    s.saveMemory('u',{content:'会话关联偏好',source_conversation:a.id})
    s.saveMemory('u',{content:'手动独立记忆'})
    const b=s.create('u');assert.notEqual(a.id,b.id);assert.equal(s.page('u',a.id).messages.length,2)
    s.update('u',a.id,{archived:true});s.select('u',a.id)
    assert.equal(s.active('u').archived,1)
    assert.throws(()=>s.addTurn('u',a.id,'new-request','no','web'),{status:409})
    s.update('u',a.id,{archived:false});assert.equal(s.list('u').items.length,2)
    s.remove('u',a.id);assert.throws(()=>s.page('u',a.id),{status:404})
    assert.deepEqual(s.memories('u').map(m=>m.content),['手动独立记忆'])
    assert.equal(s.active('u').id,b.id)
  }finally{s.close()}
})
test('owner checks apply to lists, messages, edits, memory retrieval and deletion; LIKE wildcards are literal',()=>{
  const s=new AgentStore(':memory:')
  try{
    const a=s.create('a');turn(s,'a',a.id,1,'秘密测试词甲','只属于甲')
    const m=s.saveMemory('a',{content:'秘密测试词甲'})
    for(const op of [()=>s.own('b',a.id),()=>s.page('b',a.id),()=>s.remove('b',a.id),()=>s.update('b',a.id,{title:'wrong'}),()=>s.forget('b',m.id),()=>s.saveMemory('b',{content:'wrong'},m.id)])assert.throws(op,{status:404})
    assert.equal(s.search('b','memory_search',{query:'测试词'}).results.length,0)
    assert.equal(s.search('b','conversation_search',{query:'测试词'}).results.length,0)
    assert.equal(s.search('a','conversation_search',{query:'%'}).results.length,0)
    assert.equal(s.search('a','conversation_search',{query:'测试词'}).results.length,1)
    assert.equal(s.search('a','memory_search',{query:'测试词',owner:'b'}).ok,false)
    s.purge('a');assert.equal(s.list('a').items.length,0);assert.equal(s.memories('a').length,0)
  }finally{s.close()}
})
test('history pages do not overlap; bounded context and older excerpts retain searchable full records',()=>{
  const s=new AgentStore(':memory:')
  try{
    const c=s.create('u')
    for(let i=0;i<40;i++)turn(s,'u',c.id,i,`问题编号 ${i}`,'答'.repeat(300))
    const first=s.page('u',c.id),second=s.page('u',c.id,first.before)
    assert.equal(first.messages.length,50);assert.equal(first.has_more,true);assert.equal(second.messages.length,30)
    assert.equal(new Set([...first.messages,...second.messages].map(m=>m.id)).size,80)
    const ctx=s.context('u',c.id);assert.equal(ctx.history.length,20);assert.ok(ctx.memory.summary.length>0)
    assert.equal(s.search('u','conversation_search',{query:'问题编号 0'}).results.length,1)
  }finally{s.close()}
})
test('memory changes replace old values and enforce budgets',()=>{
  const s=new AgentStore(':memory:')
  try{
    const m=s.saveMemory('u',{content:'旧偏好'})
    s.saveMemory('u',{content:'新偏好'},m.id)
    assert.equal(s.memories('u').length,1);assert.equal(s.memories('u')[0].content,'新偏好')
    for(let i=0;i<5;i++)s.saveMemory('u',{content:String(i)+'字'.repeat(999)})
    assert.throws(()=>s.saveMemory('u',{content:'大'.repeat(1000)}),{status:409})
    assert.throws(()=>s.saveMemory('u',{content:'a'.repeat(1001)}),{status:400})
    assert.throws(()=>s.saveMemory('u',null),{status:400})
    assert.throws(()=>s.saveMemory('u',{content:'hello',owner:'other'}),{status:400})
    s.forget('u',m.id);assert.equal(s.memories('u').length,5)
  }finally{s.close()}
})
