import { Router, raw } from 'express'
import { authRequired } from '../middleware/authRequired.js'
import { appAvailabilityRequired } from '../middleware/appAvailabilityRequired.js'
import { yoloLiveState, waitForYoloLive } from '../services/yoloLiveService.js'
import { requestPhoto, voicePhotoState } from '../services/voicePhotoService.js'
import { demoAvailable, runDemo } from '../services/photoDemoService.js'
const router = Router()
router.use(authRequired, appAvailabilityRequired)
router.get('/photo', (req, res) => {
  res.set('Cache-Control', 'no-store')
  res.json({ success: true, data: { ...voicePhotoState(req.query.known), demoAvailable: demoAvailable(req) } })
})
router.post('/photo/demo', (req, res, next) => {
  if (!demoAvailable(req)) return res.status(404).json({ success: false, message: '本地演示未启用' })
  next()
}, raw({ type: 'audio/wav', limit: 340000 }), async (req, res) => {
  res.set('Cache-Control', 'no-store')
  const audio = Buffer.isBuffer(req.body) ? req.body : undefined
  res.json({ success: true, data: await runDemo(req.query, audio) })
})
router.post('/photo', async (req, res, next) => {
  try {
    res.set('Cache-Control', 'no-store')
    res.json({ success: true, data: await requestPhoto(req.body?.mode, req.user.id) })
  } catch (error) { next(error) }
})
router.get('/live', (req, res) => {
  res.set('Cache-Control', 'no-store')
  if (req.query.revision !== undefined) return waitForYoloLive(Number(req.query.revision), res)
  res.json({ success: true, data: yoloLiveState() })
})
export default router
