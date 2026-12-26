import assert from 'node:assert/strict'
import { test } from 'node:test'
import { startTestApp } from './chat-test-harness.mjs'

test('patrol: authenticated, resumable, device-scoped history with voice evidence', async t => {
  process.env.PATROL_DATA_DIR = ':memory:'
  const app = await startTestApp()
  t.after(() => app.close())
  const { agentRegistry } = await import('../src/agents/agentRegistry.js')
  const { patrolCursor, ingestPatrol } = await import('../src/services/patrolService.js')
  const socket = { readyState: 1 }
  const url = '/api/thermal/patrol'
  assert.equal((await app.call(url)).status, 401)
  const user = await app.login('patrol-test')
  const query = async (filter='') => (await app.call(url+filter, { token: user.token })).body.data
  assert.deepEqual((await query()).rounds, [])
  assert.throws(() => patrolCursor(socket), /Unregistered/)
  agentRegistry.register(socket, { token: process.env.AGENT_SHARED_SECRET, agentType: 'orangepi-yolo-agent',
    agentId: 'patrol', deviceId: 'cleanscout-001', capabilities: ['patrol.history'] })
  t.after(() => agentRegistry.unregister(socket))
  const now = Date.now()
  const batch = {
    rounds: [{ id:1, started:now-80000, ended:null, point:2 }],
    readings: [29,36,37,28].map((max_c,i) => ({
      id:i+1, rid:1, point:i?2:1, captured:now-(3-i)*15000, max_c, warning:30, danger:45,
      level:max_c>=30?'warning':'normal', kind:['first','first','retest','sample'][i], zone:'右侧', suspect:0,
    })),
    answers: [{ id:1,rid:1,asked:now,intent:'summary',point:2,evidence:'2,4',reply:'已低于预警线。' }],
  }
  assert.throws(() => ingestPatrol({},batch),/Unregistered/)
  ingestPatrol(socket,batch)
  ingestPatrol(socket,batch)
  assert.deepEqual(patrolCursor(socket),{ round:1,reading:4,answer:1 })
  const data = await query()
  assert.equal(data.count,3)
  assert.equal(data.online,true)
  assert.equal(data.latest.maxC,28)
  assert.equal(data.stats.peak,37)
  assert.equal(data.stats.retests,1)
  assert.deepEqual(data.points,[1,2])
  assert.equal((await query('?mode=hot')).count,2)
  assert.equal((await query('?mode=all&point=2')).count,3)
  const visits = await query('?mode=points&point=2')
  assert.deepEqual(visits.rows.map(r=>[r.kind,r.captured]),[['retest',now-15000],['first',now-30000]])
  assert.equal(visits.latest.captured,now)
  assert.equal((await query('?mode=all&through=2')).count,2)
  assert.deepEqual((await query('?answer=1')).rows.map(x=>x.id),[4,2])
  assert.equal((await app.call(url+'?point=100',{token:user.token})).status,400)
  assert.throws(() => ingestPatrol(socket,{...batch, readings:[{...batch.readings[0],max_c:999}]}), /Invalid/)
  const nextDay = now + 86400000
  ingestPatrol(socket,{
    rounds:[{...batch.rounds[0],ended:nextDay},{id:2,started:nextDay,ended:null,point:0}],
    readings:[{...batch.readings[0],id:5,rid:2,point:0,captured:nextDay}],
    answers:[],
  })
  assert.equal((await query()).round.id,2)
  assert.equal((await query()).answerCount,0)
  assert.equal((await query('?mode=points')).count,0)
  ingestPatrol(socket,{rounds:[], readings:[], answers:[{...batch.answers[0],id:2,rid:1,
    intent:'times',asked:nextDay,evidence:'2,3',reply:'上一轮的测点记录时间。'}]})
  assert.deepEqual((await query('?round=1&answer=2')).rows.map(r=>r.captured),[now-15000,now-30000])
  const filtered = await query('?round=1&point=1')
  assert.equal(filtered.latest.captured,now-45000)
  assert.equal(filtered.lastCaptured,now)
  assert.deepEqual((await query('?round=1&answer=1')).rows.map(x=>x.id),[4,2])
  assert.equal((await app.call(url+'?round=2&answer=1',{token:user.token})).status,400)
  agentRegistry.unregister(socket)
  const history = await query('?round=1')
  assert.equal(history.round.ended,nextDay)
  assert.equal(history.lastCaptured,now)
  assert.equal(history.online,false)
  assert.equal(history.answers[1].reply,batch.answers[0].reply)

  const erase = suffix => app.call(url+'/rounds/'+suffix,{method:'DELETE',token:user.token})
  assert.equal((await app.call(url+'/rounds/1',{method:'DELETE'})).status,401)
  process.env.APP_PROFILE = 'local-lan'
  process.env.BACKEND_BIND_HOST = '0.0.0.0'
  assert.equal((await query()).canDelete,false)
  assert.equal((await erase('1')).status,403)
  assert.equal((await erase('1/readings/2')).status,403)
  process.env.BACKEND_BIND_HOST = '127.0.0.1'
  assert.equal((await query()).canDelete,true)
  assert.equal((await erase('2')).status,409)
  assert.equal((await erase('2/readings/2')).status,404)
  assert.equal((await erase('1/readings/0')).status,400)
  assert.equal((await erase('1/readings/3')).status,200)
  assert.equal((await erase('1/readings/3')).status,404)
  const after = await query('?round=1')
  assert.equal(after.stats.peak,36)
  assert.equal(after.stats.retests,0)
  assert.equal(after.stats.samples,3)
  assert.equal(after.answers[0].evidence,'2')
  assert.equal(after.answers[0].removedCount,1)
  assert.deepEqual((await query('?round=1&answer=2')).rows.map(r=>r.id),[2])
  assert.equal((await erase('2/readings/5')).status,200)
  assert.equal((await query()).latest,null)
  agentRegistry.register(socket, { token:process.env.AGENT_SHARED_SECRET, agentType:'orangepi-yolo-agent',
    agentId:'patrol',deviceId:'cleanscout-001',capabilities:['patrol.history'] })
  assert.deepEqual(patrolCursor(socket),{round:2,reading:5,answer:2})
  const replay = { rounds:[{...batch.rounds[0],ended:nextDay}], readings:batch.readings, answers:batch.answers }
  ingestPatrol(socket,replay)
  assert.equal((await query('?round=1')).stats.samples,3)
  process.env.BACKEND_BIND_HOST = '0.0.0.0'
  await app.prisma.user.update({where:{id:user.user.id},data:{role:'admin'}})
  assert.equal((await erase('1')).status,200)
  assert.equal((await erase('1')).status,404)
  ingestPatrol(socket,replay)
  ingestPatrol(socket,{rounds:[], readings:[{...batch.readings[0],id:6,rid:2,captured:nextDay+3000}],
    answers:[{...batch.answers[0],id:3,asked:nextDay+3000}]})
  assert.deepEqual(patrolCursor(socket),{round:2,reading:6,answer:3})
  assert.equal((await app.call(url+'?round=1',{token:user.token})).status,404)
  const latest = await query('?mode=all')
  assert.deepEqual(latest.rounds.map(r=>r.id),[2])
  assert.deepEqual(latest.rows.map(r=>r.id),[6])
  ingestPatrol(socket,{rounds:[{id:2,started:nextDay,ended:nextDay+5000,point:0}],readings:[],answers:[]})
  assert.equal((await erase('2')).status,200)
  assert.deepEqual((await query()).rounds,[])
  assert.deepEqual(patrolCursor(socket),{round:2,reading:6,answer:3})
})
