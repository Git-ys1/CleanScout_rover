import { streamChatTurn } from '../services/chatService.js'
import { resolveAuthenticatedUserByToken } from '../middleware/authRequired.js'

export async function stream(req, res) {
  const controller = new AbortController()
  let seq = 0, validating = false
  res.set({ 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no' })
  res.flushHeaders()
  const emit = (event, data) => {
    if (res.destroyed || res.writableEnded || controller.signal.aborted) return
    if (res.writableLength > 1024 * 1024) { controller.abort(); res.end(); return }
    res.write(`id: ${++seq}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
  }
  const close = () => controller.abort()
  res.once('close', close)
  const heartbeat = setInterval(() => { if (!res.destroyed) res.write(': heartbeat\n\n') }, 15000)
  const access = setInterval(async () => {
    if (validating || controller.signal.aborted) return
    validating = true
    try { await resolveAuthenticatedUserByToken(req.token) }
    catch { emit('error', { message: '账号权限已变更，请重新登录', code: 'AUTH_SESSION_REVOKED' }); controller.abort(); res.end() }
    finally { validating = false }
  }, 2000)
  try {
    emit('status', { phase: 'connecting', message: '正在连接助手…' })
    const result = await streamChatTurn(req.user.id, req.body?.content, req.file, req.body?.requestId, {
      signal: controller.signal,
      authVersion: req.user.authVersion,
      onStatus: transport => emit('status', { phase: 'waiting', transport, message: transport.realtimeStreaming ? '正在等待首段回复…' : '等待完整回复；当前入口不支持增量输出。' }),
      onDelta: delta => emit('delta', { text: delta }),
    })
    emit('done', result)
  } catch (error) {
    emit('error', { message: error.status ? error.message : '回复中断，请重试', code: error.code || 'CHAT_STREAM_ERROR' })
  } finally {
    clearInterval(heartbeat); clearInterval(access); res.off('close', close)
    if (!res.writableEnded) res.end()
  }
}
