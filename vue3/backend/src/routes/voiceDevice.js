import { Router } from 'express'
import { agentRegistry } from '../agents/agentRegistry.js'
import { adminOnly } from '../middleware/adminOnly.js'
import { appAvailabilityRequired } from '../middleware/appAvailabilityRequired.js'
import { authRequired } from '../middleware/authRequired.js'
import { isDirectLoopbackRequest, isLoopbackAddress } from '../middleware/localRequest.js'
import { createHttpError, sendSuccess } from '../utils/response.js'

const router = Router()
const bluetoothActions = new Set(['bluetooth.connect', 'bluetooth.disconnect'])
const playbackActions = new Set([
  'speaker.set', 'speaker.volume', 'headset.set', 'headset.volume',
])

function audioPermissions(req) {
  const admin = req.user.role === 'admin'
  const localPreview = process.env.APP_PROFILE === 'local-lan' &&
    isLoopbackAddress(process.env.BACKEND_BIND_HOST) && isDirectLoopbackRequest(req)
  return { canControlPlayback: admin || localPreview, canControlBluetooth: admin }
}

router.use(authRequired, appAvailabilityRequired, (_req, res, next) => {
  res.set('Cache-Control', 'no-store')
  next()
})

router.get('/status', async (req, res) => {
  const status = await agentRegistry.sendOrangePiAudio({ action: 'status' })
  return sendSuccess(res, { ...status, ...audioPermissions(req) })
})

router.post('/control', async (req, res, next) => {
  const { action, enabled, volume } = req.body || {}
  const permissions = audioPermissions(req)
  if (playbackActions.has(action) ? !permissions.canControlPlayback : !permissions.canControlBluetooth) {
    return adminOnly(req, res, next)
  }
  if (!playbackActions.has(action) && !bluetoothActions.has(action)) {
    throw createHttpError(400, '无效的音频操作', 'VOICE_DEVICE_INVALID_ACTION')
  }
  if (action.endsWith('.set') ? typeof enabled !== 'boolean' : enabled !== undefined) {
    throw createHttpError(400, '无效的音频开关状态', 'VOICE_DEVICE_INVALID_ENABLED')
  }
  if (action.endsWith('.volume') ? !Number.isInteger(volume) || volume < 0 || volume > 100 : volume !== undefined) {
    throw createHttpError(400, '音量须为 0 至 100 的整数', 'VOICE_DEVICE_INVALID_VOLUME')
  }
  const status = await agentRegistry.sendOrangePiAudio({ action, enabled, volume })
  return sendSuccess(res, { ...status, ...permissions })
})

export default router
