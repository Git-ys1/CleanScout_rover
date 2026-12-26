import { Router } from 'express'
import { authRequired } from '../middleware/authRequired.js'
import { appAvailabilityRequired } from '../middleware/appAvailabilityRequired.js'
import { isLoopbackAddress } from '../middleware/localRequest.js'
import { createHttpError, sendSuccess } from '../utils/response.js'
import { speakDebug, voiceDebugStatus } from '../services/voiceDebugService.js'

const router = Router()
router.use((req, _res, next) => {
  if (!isLoopbackAddress(req.socket.remoteAddress)) {
    return next(createHttpError(403, '蓝牙语音调试仅供本机使用', 'VOICE_DEBUG_LOCAL_ONLY'))
  }
  next()
}, authRequired, appAvailabilityRequired)

router.get('/status', async (_req, res) => sendSuccess(res, await voiceDebugStatus()))
router.post('/speak', async (req, res) => {
  const kind = req.body?.kind
  if (kind !== 'test' && kind !== 'reply') throw createHttpError(400, '无效播报类型', 'VOICE_DEBUG_INVALID_KIND')
  const reply = typeof req.body?.text === 'string' ? req.body.text.trim().replace(/[`*_#]+/g, '') : ''
  if (kind === 'reply' && !reply) throw createHttpError(400, '没有可播报内容', 'VOICE_DEBUG_TEXT_REQUIRED')
  const message = kind === 'test' ? '这是蓝牙耳机报警测试。温度异常，请检查现场热源。' : Array.from(reply).slice(0, 230).join('')
  return sendSuccess(res, await speakDebug(message))
})

export default router
