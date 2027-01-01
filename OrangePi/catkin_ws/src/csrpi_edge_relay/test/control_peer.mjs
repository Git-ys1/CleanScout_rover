// Offline interop fixture only. Never deploy its public test vector.
import { createHmac, timingSafeEqual } from 'node:crypto'
import { spawnSync } from 'node:child_process'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'

const peer=fileURLToPath(new URL('./control_peer.py',import.meta.url))
const key=Buffer.from(Array.from({length:32},(_,i)=>i))
const deviceId='fixture',streamId='s1'
function sign(direction,seq,payload) {
  return createHmac('sha256',key).update([direction,deviceId,streamId,String(seq),payload].join('\n')).digest('hex')
}
const actor={userId:'admin1'},leaseId='l1'
const lease={op:'control_lease',action:'renew'}
const go={op:'control_request',commandVersion:1,startWithinMs:3000,requestId:'q1',
          command:'navigation.go_to_point',args:{mapId:'1'.repeat(64),name:'A'}}
const cancel={...go,requestId:'q2',command:'navigation.cancel',args:{targetRequestId:'q1'}}
const lines=[lease,go,go,cancel].map((frame,i)=>{
  const payload=JSON.stringify({...frame,controlVersion:1,deviceId,streamId,actor,leaseId})
  return JSON.stringify({op:'control_signed',seq:i+1,payload,mac:sign('pc',i+1,payload)})
})
const proc=spawnSync(process.argv[2]||'python',[peer],{input:lines.join('\n')+'\n',encoding:'utf8',timeout:8000})
assert.equal(proc.status,0,proc.stderr)
const results=proc.stdout.trim().split(/\r?\n/).map((line,i)=>{
  const {op,seq,payload,mac}=JSON.parse(line)
  assert.equal(op,'control_signed')
  assert.equal(seq,i+1)
  assert.ok(timingSafeEqual(Buffer.from(mac,'hex'),Buffer.from(sign('edge',seq,payload),'hex')))
  const reply=JSON.parse(payload)
  assert.equal(reply.streamId,streamId)
  console.log(JSON.stringify(reply))
  return reply
})
assert.equal(results[0].accepted,true)
assert.deepEqual(results.slice(1).map(r=>r.status),['accepted','running','running','accepted','canceled','succeeded'])
assert.deepEqual(results[2],results[3])
assert.ok(results.at(-1).stopped)
