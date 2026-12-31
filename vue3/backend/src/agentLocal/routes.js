import { Router } from 'express'
import { authRequired, resolveAuthenticatedUserByToken } from '../middleware/authRequired.js'
import { appAvailabilityRequired } from '../middleware/appAvailabilityRequired.js'
import { getSystemConfig } from '../services/systemConfigService.js'
import { agentHub } from './hub.js'
import { fail } from './store.js'

function integer(value, fallback) {
  if (value === undefined) return fallback
  const number = Number(value)
  if (!Number.isSafeInteger(number) || number < 0) throw fail(400, '分页参数不正确。')
  return number
}

export const agentLocalRoutes = Router()
agentLocalRoutes.use((req, res, next) => {
  if (process.env.LOCAL_TEXT_AGENT !== 'true') return res.status(404).json({ message: '本地文字 Agent 未启用。' })
  if (!['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress)) return res.status(403).json({ message: '当前协议仅允许本机连接。' })
  next()
})
agentLocalRoutes.use(authRequired, appAvailabilityRequired)
agentLocalRoutes.get('/snapshot', (req, res) => res.json({ success: true, data: agentHub.snapshot(req.user.id) }))
agentLocalRoutes.post('/messages', (req, res) => res.status(202).json({ success: true, data: agentHub.submit(req.user.id, req.body) }))
agentLocalRoutes.post('/cancel', (req, res) => { agentHub.cancel(req.user.id, req.body?.request_id); res.json({ success: true }) })
agentLocalRoutes.post('/reset', (req, res) => { agentHub.reset(req.user.id); res.json({ success: true }) })
agentLocalRoutes.get('/conversations', (req,res) => res.json({success:true,data:agentHub.list(req.user.id,req.query.archived === 'true',integer(req.query.offset,0))}))
agentLocalRoutes.post('/conversations', (req,res) => res.status(201).json({success:true,data:agentHub.create(req.user.id)}))
agentLocalRoutes.post('/conversations/:id/select', (req,res) => res.json({success:true,data:agentHub.select(req.user.id,req.params.id)}))
agentLocalRoutes.patch('/conversations/:id', (req,res) => {
  if (!req.body || Object.keys(req.body).some(k => !['title','archived'].includes(k))) throw fail(400,'会话更新字段不正确。')
  res.json({success:true,data:agentHub.update(req.user.id,req.params.id,req.body)})
})
agentLocalRoutes.delete('/conversations/:id', (req,res) => { agentHub.remove(req.user.id,req.params.id);res.json({success:true}) })
agentLocalRoutes.get('/conversations/:id/messages', (req,res) => res.json({success:true,data:agentHub.history(req.user.id,req.params.id,integer(req.query.before,null))}))
agentLocalRoutes.get('/memories', (req,res) => res.json({success:true,data:agentHub.memories(req.user.id)}))
agentLocalRoutes.post('/memories', (req,res) => res.status(201).json({success:true,data:agentHub.remember(req.user.id,req.body)}))
agentLocalRoutes.patch('/memories/:id', (req,res) => res.json({success:true,data:agentHub.remember(req.user.id,req.body,req.params.id)}))
agentLocalRoutes.delete('/memories/:id', (req,res) => { agentHub.forget(req.user.id,req.params.id);res.json({success:true}) })
agentLocalRoutes.get('/events', (req, res) => {
  agentHub.snapshot(req.user.id)
  res.set({ 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no' })
  res.flushHeaders()
  let closed = false, checking = false, unsubscribe = () => {}
  const send = event => {
    if (closed) return
    if (res.writableLength > 262144) return res.destroy()
    res.write(`event: agent\ndata: ${JSON.stringify(event)}\n\n`)
  }
  unsubscribe = agentHub.subscribe(req.user.id, send)
  const timer = setInterval(async () => {
    if (closed || checking) return
    checking = true
    try {
      const user = await resolveAuthenticatedUserByToken(req.token)
      if (user.role !== 'admin' && !(await getSystemConfig()).appEnabled) throw new Error()
      if (!closed) res.write(': heartbeat\n\n')
    } catch { res.end() }
    finally { checking = false }
  }, 5000)
  res.once('close', () => { closed = true; clearInterval(timer); unsubscribe() })
})
