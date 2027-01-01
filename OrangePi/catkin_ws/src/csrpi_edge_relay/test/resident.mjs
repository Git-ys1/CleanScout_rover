// Real Express auth + cache, temporary DB, synthetic ROS only. No existing server or credentials.
import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {once} from 'node:events'
import {randomBytes} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import {setTimeout as sleep} from 'node:timers/promises'
import {startNavigationLocal} from '../../../../../vue3/backend/scripts/navigation-local.mjs'
import {liveNavigation} from '../../../../../vue3/backend/src/navigation/live.js'

process.env.NAV_LIVE_ENABLED='true'
delete process.env.NAV_LAN_HOST
const app=await startNavigationLocal()
const deviceId='nav-test-device', token=randomBytes(24).toString('hex')
const clients=new Set()
app.server.on('upgrade',(_req,socket)=>{clients.add(socket);socket.on('close',()=>clients.delete(socket))})
let child
try {
  const admin=await app.login('admin')
  const response=await app.call('/api/navigation/edge-devices',{method:'POST',token:admin.token,body:{deviceId,token}})
  assert.equal(response.status,201)
  child=spawn(process.argv[2]||'python',['-B',fileURLToPath(new URL('resident_fixture.py',import.meta.url)),new URL(app.base).port],
    {env:{...process.env,EDGE_TEST_SECRET:token},windowsHide:true,stdio:['pipe','inherit','inherit']})
  const exit=once(child,'exit')
  let last
  for(let i=0;i<2;i++){
    const deadline=Date.now()+7500
    while (Date.now()<deadline && child.exitCode===null){
      const s=liveNavigation.state(deviceId)
      if(s.streamId!==last && s.connected && s.snapshot?.ok && s.tfReady)break
      await sleep(40)
    }
    const s=liveNavigation.state(deviceId)
    assert.ok(s.connected && s.snapshot?.ok && s.tfReady, 'need fresh snapshot, TF and live stream')
    assert.notEqual(s.streamId,last)
    assert.equal(s.control.enabled,false)
    assert.equal(s.points.filter(p=>p.valid).length,2)
    const d=liveNavigation.devices.get(deviceId)
    assert.equal(d.catalog.commandCatalog.commands.length,8)
    assert.ok(d.catalog.commandCatalog.commands.every(c=>!c.mutates||!c.available))
    last=s.streamId
    console.log('PASS: fresh connection, snapshot, TF, A/B, no motion grant',i+1)
    if(!i) {
      assert.ok(d.send({op:'control_request',deviceId,streamId:last,requestId:'denied',command:'navigation.go_to_point'}))
      for(let k=0;k<60 && !d.lastError;k++)await sleep(25)
      assert.ok(JSON.stringify(d.lastError).includes('CONTROL_NOT_NEGOTIATED'))
      // Force a transport break, not a new request or a robot command.
      for(const conn of clients)conn.destroy()
    }
  }
  child.stdin.end('stop\n')
  assert.equal((await exit)[0],0)
} finally {
  if(child && child.exitCode===null)child.kill()
  await app.close()
}
