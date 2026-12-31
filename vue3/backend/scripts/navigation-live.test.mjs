import test from 'node:test'
import assert from 'node:assert/strict'
import {once} from 'node:events'
import {randomUUID} from 'node:crypto'
import WebSocket from 'ws'
import {LiveNavigation} from '../src/navigation/live.js'
import {snapshot,mapMessage} from '../src/navigation/fixture.js'
import {startNavigationLocal} from './navigation-local.mjs'
function data(cache,id='board-test'){
  const streamId=randomUUID(),seq=new Map(),epoch=Date.now(),frame=snapshot(0,epoch)
  cache.begin(id,streamId,()=>true)
  const emit=(op,fields={},mapId='map-one')=>{const k=fields.topic||op,n=(seq.get(k)||0)+1;seq.set(k,n);return cache.accept(id,streamId,{op,navVersion:1,deviceId:id,streamId,seq:n,sentAtMs:Date.now(),mapId,...fields})}
  const msg=(topic,type,msg,mapId)=>emit('nav_message',{topic,type,msg},mapId)
  return {id,streamId,emit,msg,frame,epoch}
}
test('static TF before map survives, scans require matched full TF, duplicate and stale sources are excluded',()=>{
  const c=new LiveNavigation(),d=data(c)
  d.msg('/tf_static','tf2_msgs/TFMessage',d.frame['/tf_static'],null)
  d.msg('/tf','tf2_msgs/TFMessage',d.frame['/vizanti/tf_consolidated'])
  d.msg('/scan','sensor_msgs/LaserScan',d.frame['/scan'])
  d.msg('/map','nav_msgs/OccupancyGrid',mapMessage(d.epoch))
  d.msg('/move_base/status','actionlib_msgs/GoalStatusArray',{header:{stamp:{secs:0,nsecs:0},frame_id:''},status_list:[]})
  assert.equal(c.state(d.id).tfReady,true);assert.ok(c.frames(d.id).some(([t])=>t==='/scan'))
  assert.equal(c.devices.get(d.id).statics.size,6)
  d.msg('/map','nav_msgs/OccupancyGrid',mapMessage(d.epoch));assert.equal(c.state(d.id).tfReady,true)
  const old=c.state(d.id).revision
  d.msg('/map','nav_msgs/OccupancyGrid',mapMessage(d.epoch),'map-two')
  assert.notEqual(c.state(d.id).revision,old);assert.equal(c.state(d.id).tfReady,false);assert.equal(c.devices.get(d.id).statics.size,6)
  c.end(d.id,d.streamId);assert.equal(c.state(d.id).connected,false);assert.equal(c.frames(d.id).length,1)
})
test('bad geometry, frame versions and cross-device identity rejected; stale TF is not substituted',()=>{
  const c=new LiveNavigation(),d=data(c)
  assert.throws(()=>d.msg('/map','nav_msgs/OccupancyGrid',{...mapMessage(d.epoch),data:[]}))
  assert.throws(()=>c.accept('other',d.streamId,{op:'nav_error'}))
  d.msg('/tf_static','tf2_msgs/TFMessage',d.frame['/tf_static'])
  d.msg('/tf','tf2_msgs/TFMessage',d.frame['/vizanti/tf_consolidated'])
  d.msg('/scan','sensor_msgs/LaserScan',snapshot(30,d.epoch)['/scan'])
  d.msg('/map','nav_msgs/OccupancyGrid',mapMessage(d.epoch))
  assert.equal(c.state(d.id).tfReady,false)
})
test('real authenticated Edge v1 and browser ROSLIB protocol share cache; unauthorized/control frames rejected',async()=>{
  process.env.NAV_LIVE_ENABLED='true';delete process.env.NAV_LAN_HOST
  const app=await startNavigationLocal(),sockets=[]
  const api=async(route,token,body)=>app.call('/api/navigation'+route,{token,...(body?{method:'POST',body}:{})})
  try{
    const admin=await app.login('admin'),ordinary=await app.login('nav-demo')
    const token='synthetic-device-token-for-test-only',deviceId='test-board'
    assert.equal((await api('/edge-devices',ordinary.token,{deviceId,token})).status,403)
    assert.equal((await api('/edge-devices',admin.token,{deviceId,token})).status,201)
    assert.equal((await api('/sessions',ordinary.token,{deviceId})).status,403)
    const edge=new WebSocket(app.base.replace('http:','ws:')+'/edge/ros');sockets.push(edge)
    const incoming=[];edge.on('message',raw=>incoming.push(JSON.parse(raw)))
    await once(edge,'open');const streamId=randomUUID()
    edge.send(JSON.stringify({op:'hello',deviceId,token,streamId,navVersion:1,capabilities:['navigation_readonly_v1']}))
    await once(edge,'message');assert.equal(incoming[0].navMode,'readonly')
    const response=await api('/sessions',admin.token,{deviceId}),cookie=response.headers.get('set-cookie').split(';')[0],session=(await response.json()).data
    assert.equal(session.mode,'live')
    const viewer=new WebSocket(app.base.replace('http:','ws:')+session.url+'ws',{headers:{Cookie:cookie}});sockets.push(viewer)
    await once(viewer,'open');const received=[];viewer.on('message',raw=>received.push(JSON.parse(raw)))
    viewer.send(JSON.stringify({op:'subscribe',topic:'/map',type:'nav_msgs/OccupancyGrid'}))
    viewer.send(JSON.stringify({op:'subscribe',topic:'/cleanscout/navigation_state',type:'cleanscout/NavigationState'}))
    edge.send(JSON.stringify({op:'nav_message',deviceId,streamId,navVersion:1,seq:1,sentAtMs:Date.now(),mapId:'test-map',topic:'/map',type:'nav_msgs/OccupancyGrid',msg:mapMessage()}))
    await new Promise((resolve,reject)=>{const timeout=setTimeout(()=>reject(new Error('map not delivered')),3000);viewer.on('message',()=>{if(received.some(x=>x.topic==='/map')){clearTimeout(timeout);resolve()}})})
    assert.equal(received.find(x=>x.topic==='/map').msg.data.length,9600)
    const closed=once(viewer,'close');viewer.send(JSON.stringify({op:'publish',topic:'/initialpose',msg:{}}));assert.equal((await closed)[0],1008)
  }finally{for(const s of sockets)s.terminate();await app.close();delete process.env.NAV_LIVE_ENABLED}
})
