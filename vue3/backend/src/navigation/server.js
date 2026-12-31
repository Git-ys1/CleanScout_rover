import { Router } from 'express'
import { randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
import { WebSocketServer } from 'ws'
import { authRequired, resolveAuthenticatedUserByToken } from '../middleware/authRequired.js'
import { appAvailabilityRequired } from '../middleware/appAvailabilityRequired.js'
import { DEVICE, topics, mapMessage, costmapMessage, snapshot } from './fixture.js'
import { serveVizanti } from './vizanti.js'
import { getSystemConfig } from '../services/systemConfigService.js'
import { prisma } from '../utils/prisma.js'
import { liveNavigation,LIVE_TOPICS } from './live.js'
import bcrypt from 'bcrypt'

const sessions = new Map()
const ttl = 15 * 60_000
const error = (status, code) => Object.assign(new Error(code), { status, code })
const enabled = () => process.env.NAV_SIM_ENABLED === 'true'
function allowed(user) {
  const names = String(process.env.NAV_SIM_USERS || '').split(',').map(s => s.trim()).filter(Boolean)
  return enabled() && (user.role === 'admin' || names.includes(user.username))
}
async function grant(user, device) {
  if(device===DEVICE){if(!allowed(user))throw error(403,'NAV_DEVICE_FORBIDDEN');return}
  if(process.env.NAV_LIVE_ENABLED!=='true')throw error(403,'NAV_DEVICE_FORBIDDEN')
  let grants={};try{grants=JSON.parse(process.env.NAV_DEVICE_USERS||'{}')}catch{}
  if(user.role!=='admin'&&!grants[device]?.includes(user.username))throw error(403,'NAV_DEVICE_FORBIDDEN')
  const row=await prisma.edgeDevice.findUnique({where:{deviceId:device},select:{isEnabled:true}})
  if(!row?.isEnabled)throw error(403,'NAV_DEVICE_FORBIDDEN')
}
function destroy(session) {
  for (const socket of session.sockets) socket.close(1000, 'Session ended')
  sessions.delete(session.id)
}
function prune() {
  for (const session of sessions.values()) if (session.expires <= Date.now()) destroy(session)
}
const cookieName = id => `cs_nav_${id}`
function sessionCookie(req, session) {
  const value = String(req.headers.cookie || '').split(';').map(v => v.trim()).find(v => v.startsWith(cookieName(session.id) + '='))?.split('=')[1] || ''
  return value.length === session.secret.length && timingSafeEqual(Buffer.from(value), Buffer.from(session.secret))
}
async function authenticateSession(req, id) {
  prune()
  const session = sessions.get(id)
  if (!session || !sessionCookie(req, session)) throw error(401, 'NAV_SESSION_EXPIRED')
  let user
  try { user = await resolveAuthenticatedUserByToken(session.token) }
  catch (e) { throw e.status ? e : error(401, 'NAV_SESSION_EXPIRED') }
  await grant(user, session.device)
  if (user.role !== 'admin' && !(await getSystemConfig()).appEnabled) throw error(503, 'SYSTEM_MAINTENANCE')
  return session
}
function requireSameOrigin(req) {
  const origin = req.headers.origin
  // Browser assets omit Origin; WS and session mutation browsers send their actual origin.
  if (origin && !['http:', 'https:'].some(protocol => origin === `${protocol}//${req.headers.host}`)) throw error(403, 'NAV_ORIGIN_FORBIDDEN')
  if (req.headers['sec-fetch-site'] === 'cross-site') throw error(403, 'NAV_ORIGIN_FORBIDDEN')
}
export const navigationApi = Router()
navigationApi.use(authRequired, appAvailabilityRequired)
navigationApi.use((req, _res, next) => { try { requireSameOrigin(req); next() } catch (e) { next(e) } })
navigationApi.post('/edge-devices',async(req,res,next)=>{
  try{
    if(process.env.NAV_LIVE_ENABLED!=='true'||req.user.role!=='admin'||!['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress))throw error(403,'NAV_DEVICE_FORBIDDEN')
    const {deviceId,token}=req.body||{}
    if(typeof deviceId!=='string'||!/^[\w.-]{1,80}$/.test(deviceId)||typeof token!=='string'||token.length<24||Buffer.byteLength(token)>72)throw error(400,'NAV_REGISTRATION_INVALID')
    if(await prisma.edgeDevice.findUnique({where:{deviceId},select:{id:true}}))throw error(409,'NAV_DEVICE_ALREADY_REGISTERED')
    await prisma.edgeDevice.create({data:{deviceId,tokenHash:await bcrypt.hash(token,10)}})
    res.status(201).json({success:true,data:{deviceId}})
  }catch(e){next(e)}
})
navigationApi.get('/devices', async (req, res, next) => {
  try{
    const devices=[]
    if(process.env.NAV_LIVE_ENABLED==='true')for(const row of await prisma.edgeDevice.findMany({where:{isEnabled:true},select:{deviceId:true}})){
      try{await grant(req.user,row.deviceId);devices.push({id:row.deviceId,name:'香橙派 · '+row.deviceId,mode:'live',...liveNavigation.state(row.deviceId)})}catch(e){if(e.status!==403)throw e}
    }
    if(enabled()&&allowed(req.user))devices.push({id:DEVICE,name:'合成实验室',mode:'simulation'})
    if(enabled()&&!allowed(req.user)&&!devices.length)throw error(403,'NAV_DEVICE_FORBIDDEN')
    res.json({success:true,data:devices})
  }catch(e){next(e)}
})
navigationApi.post('/sessions', async (req, res, next) => {
  try {
    if(typeof req.body?.deviceId!=='string')throw error(400,'NAV_DEVICE_REQUIRED')
    await grant(req.user, req.body.deviceId)
    prune()
    if (sessions.size >= 100 || [...sessions.values()].filter(s => s.userId === req.user.id).length >= 3) throw error(429, 'NAV_SESSION_LIMIT')
    const id = randomUUID(), secret = randomBytes(32).toString('hex')
    const session = { id, secret, userId: req.user.id, token: req.token, device: req.body.deviceId,
      expires: Date.now() + ttl, sockets: new Set(), stats: { connections: 0, sent: 0, dropped: 0 } }
    sessions.set(id, session)
    res.cookie(cookieName(id), secret, { httpOnly: true, sameSite: 'strict', secure: req.secure || process.env.NODE_ENV === 'production',
      path: `/navigation/${id}/`, maxAge: ttl })
    res.status(201).json({ success: true, data: { id, url: `/navigation/${id}/`, deviceId:session.device, mode:session.device===DEVICE?'simulation':'live', expiresAt: session.expires } })
  } catch (e) { next(e) }
})
navigationApi.get('/sessions/:id', async (req, res, next) => {
  prune()
  const session = sessions.get(req.params.id)
  if (!session || session.userId !== req.user.id) return next(error(404, 'NAV_SESSION_NOT_FOUND'))
  try { await grant(req.user, session.device) } catch (e) { return next(e) }
  res.json({ success: true, data: { ...session.stats, active: session.sockets.size,
    subscriptions: [...session.sockets].map(s => s.navigationSubscriptions.size) } })
})
navigationApi.delete('/sessions/:id', (req, res, next) => {
  const session = sessions.get(req.params.id)
  if (session && session.userId !== req.user.id) return next(error(403, 'NAV_DEVICE_FORBIDDEN'))
  if (session) destroy(session)
  res.clearCookie(cookieName(req.params.id), { path: `/navigation/${req.params.id}/` })
  res.status(204).end()
})
export const navigationView = Router()
navigationView.use(async (req, res, next) => {
  try {
    requireSameOrigin(req)
    const match = /^\/([a-f0-9-]{36})\/(.*)$/.exec(req.path)
    if (!match || req.method !== 'GET') throw error(404, 'NAV_ASSET_NOT_FOUND')
    const session=await authenticateSession(req, match[1])
    serveVizanti(res, match[1], match[2],session.device===DEVICE?'simulation':'live')
  } catch (e) { next(e) }
})

export function attachNavigationWsServer(server) {
  const wss = new WebSocketServer({ noServer: true, maxPayload: 16384, perMessageDeflate: false })
  const upgrade = async (req, socket, head) => {
    if (!String(req.url || '').startsWith('/navigation/')) return
    try {
      const url = new URL(req.url, 'http://localhost')
      requireSameOrigin(req)
      const match = /^\/navigation\/([a-f0-9-]{36})\/ws$/.exec(url.pathname)
      if (!match || url.search) throw error(403, 'NAV_WS_PATH_FORBIDDEN')
      const session = await authenticateSession(req, match[1])
      if (session.sockets.size >= 1) throw error(429, 'NAV_CONNECTION_LIMIT')
      if (!socket.destroyed) wss.handleUpgrade(req, socket, head, ws => connect(ws, session))
    } catch (e) {
      if (!socket.destroyed) socket.end(`HTTP/1.1 ${e.status || 401} Rejected\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`)
    }
  }
  server.on('upgrade', upgrade)
  return { close() { server.off('upgrade', upgrade); for (const s of sessions.values()) destroy(s); wss.close() } }
}
function connect(ws, session) {
  if(session.device!==DEVICE)return connectLive(ws,session)
  session.sockets.add(ws)
  session.stats.connections++
  const subscriptions = ws.navigationSubscriptions = new Map()
  const epoch = Date.now(), started = performance.now()
  const maps = new Map([['/map', mapMessage(epoch)], ['/move_base/global_costmap/costmap', costmapMessage(0, epoch)]])
  let validating = false, stopped = false, messages = 0
  const send = data => {
    if (ws.readyState !== 1) return
    if (ws.bufferedAmount > 128 * 1024) { session.stats.dropped++; return }
    ws.send(JSON.stringify(data)); session.stats.sent++
  }
  const tickNow = () => Math.floor((performance.now() - started) / 100)
  const publish = (topic, msg) => {
    const sub = subscriptions.get(topic)
    if (sub) send({ op: 'publish', topic: sub.wireTopic, msg })
  }
  const reject = () => { send({ op: 'status', level: 'error', msg: 'NAV_READ_ONLY_PROTOCOL' }); ws.close(1008, 'Read-only protocol') }
  ws.on('error', () => {})
  ws.on('message', (raw, binary) => {
    if (stopped || ++messages > 100 || binary) return reject()
    try {
      const msg = JSON.parse(raw.toString())
      if (!msg || typeof msg !== 'object' || Array.isArray(msg) || (msg.id !== undefined && (typeof msg.id !== 'string' || msg.id.length > 200))) return reject()
      if (msg.op === 'call_service') {
        if (msg.service !== '/rosapi/topics' || (msg.args && (Array.isArray(msg.args) || Object.keys(msg.args).length))) return reject()
        return send({ op: 'service_response', service: msg.service, id: msg.id, result: true,
          values: { topics: Object.keys(topics), types: Object.values(topics) } })
      }
      if (!['subscribe', 'unsubscribe'].includes(msg.op) || typeof msg.topic !== 'string') return reject()
      const topic = '/' + msg.topic.replace(/^\//, '')
      if (!Object.hasOwn(topics, topic) || (msg.type && msg.type !== topics[topic]) ||
        (msg.compression && msg.compression !== 'none') || (msg.queue_length !== undefined && ![0, 1].includes(msg.queue_length))) return reject()
      if (msg.op === 'unsubscribe') { subscriptions.delete(topic); return }
      if (subscriptions.has(topic)) return // ROSLIB may resubscribe; never multiply stream work.
      subscriptions.set(topic, { wireTopic: msg.topic })
      if (maps.has(topic)) publish(topic, maps.get(topic))
      else if (topic === '/tf_static') publish(topic, snapshot(tickNow(), epoch)[topic])
    } catch { reject() }
  })
  const timer = setInterval(() => {
    if (stopped) return
    const tick = tickNow(), frame = snapshot(tick, epoch)
    // Matching timestamps; transform arrives before the scan and paths. No catch-up queue.
    for (const [topic, msg] of Object.entries(frame)) {
      if (topic === '/tf_static' || (topic === '/move_base/local_costmap/costmap' && tick % 5 !== 0)) continue
      publish(topic, msg)
    }
  }, 100)
  const authTimer = setInterval(async () => {
    messages = 0
    if (validating || stopped) return
    validating = true
    try {
      if (!sessions.has(session.id) || session.expires <= Date.now()) throw error(401, 'NAV_SESSION_EXPIRED')
      const user = await resolveAuthenticatedUserByToken(session.token)
      await grant(user, session.device)
      if (user.role !== 'admin' && !(await getSystemConfig()).appEnabled) throw error(503, 'SYSTEM_MAINTENANCE')
    } catch { ws.close(1008, 'Access ended') }
    finally { validating = false }
  }, 1000)
  ws.once('close', () => { stopped = true; clearInterval(timer); clearInterval(authTimer); subscriptions.clear(); session.sockets.delete(ws) })
}

function connectLive(ws,session){
  session.sockets.add(ws);session.stats.connections++
  const subscriptions=ws.navigationSubscriptions=new Map(),sent=new Map()
  let messages=0,validating=false,revision=null
  const send=data=>{if(ws.readyState!==1)return false;if(ws.bufferedAmount>1024*1024){session.stats.dropped++;return false}ws.send(JSON.stringify(data));session.stats.sent++;return true}
  const reject=()=>ws.close(1008,'Read-only protocol')
  ws.on('error',()=>{})
  ws.on('message',(raw,binary)=>{
    if(binary||++messages>150)return reject()
    try{
      const m=JSON.parse(raw.toString());if(!m||Array.isArray(m)||m.id!==undefined&&(typeof m.id!=='string'||m.id.length>200))return reject()
      if(m.op==='call_service'){
        if(m.service!=='/rosapi/topics'||m.args&&(Array.isArray(m.args)||Object.keys(m.args).length))return reject()
        return send({op:'service_response',service:m.service,id:m.id,result:true,values:{topics:Object.keys(LIVE_TOPICS),types:Object.values(LIVE_TOPICS)}})
      }
      if(!['subscribe','unsubscribe'].includes(m.op)||typeof m.topic!=='string')return reject()
      const topic='/'+m.topic.replace(/^\//,'')
      if(!Object.hasOwn(LIVE_TOPICS,topic)||m.type&&m.type!==LIVE_TOPICS[topic]||m.compression&&m.compression!=='none'||m.queue_length!==undefined&&![0,1].includes(m.queue_length))return reject()
      if(m.op==='unsubscribe'){subscriptions.delete(topic);sent.delete(topic)}else subscriptions.set(topic,m.topic)
    }catch{reject()}
  })
  const timer=setInterval(()=>{
    const current=liveNavigation.state(session.device)
    // Force an explicit new browser session on stream/map generation changes; no stale canvas reuse.
    const generation=current.streamId+':'+current.revision
    if(revision&&revision!==generation){send({op:'publish',topic:'/cleanscout/navigation_state',msg:{...current,connected:false,lastError:'NAV_SOURCE_CHANGED_RECONNECT'}});ws.close(1012,'Navigation source changed');return}
    if(current.streamId)revision=generation
    for(const [topic,msg,key] of liveNavigation.frames(session.device)){
      if(!subscriptions.has(topic)||topic!=='/cleanscout/navigation_state'&&sent.get(topic)===key)continue
      if(send({op:'publish',topic:subscriptions.get(topic),msg}))sent.set(topic,key)
    }
  },100)
  const authTimer=setInterval(async()=>{
    messages=0;if(validating)return;validating=true
    try{if(!sessions.has(session.id)||session.expires<=Date.now())throw error(401,'NAV_SESSION_EXPIRED');const user=await resolveAuthenticatedUserByToken(session.token);await grant(user,session.device);if(user.role!=='admin'&&!(await getSystemConfig()).appEnabled)throw error(503,'SYSTEM_MAINTENANCE')}
    catch{ws.close(1008,'Access ended')}finally{validating=false}
  },1000)
  ws.once('close',()=>{clearInterval(timer);clearInterval(authTimer);session.sockets.delete(ws);subscriptions.clear()})
}
