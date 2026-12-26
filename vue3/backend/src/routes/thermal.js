import { Router } from 'express'
import { authRequired } from '../middleware/authRequired.js'
import { appAvailabilityRequired } from '../middleware/appAvailabilityRequired.js'
import { adminOnly } from '../middleware/adminOnly.js'
import { isDirectLoopbackRequest, isLoopbackAddress } from '../middleware/localRequest.js'
import { thermalState, waitForThermal } from '../services/thermalService.js'
import { deletePatrol, patrolHistory } from '../services/patrolService.js'
const router = Router()
router.use(authRequired, appAvailabilityRequired)
function canDeletePatrol(req) {
  // Same access as local audio controls: a directly connected local operator or an admin.
  return req.user.role === 'admin' || (process.env.APP_PROFILE === 'local-lan' &&
    isLoopbackAddress(process.env.BACKEND_BIND_HOST) && isDirectLoopbackRequest(req))
}
router.get('/patrol', (req, res) => {
  res.set('Cache-Control', 'no-store')
  res.json({ success: true, data: { ...patrolHistory(req.query), canDelete: canDeletePatrol(req) } })
})
router.delete(['/patrol/rounds/:rid/readings/:readingId','/patrol/rounds/:rid'], (req, res, next) => {
  if (!canDeletePatrol(req)) return adminOnly(req,res,next)
  res.set('Cache-Control', 'no-store')
  res.json({ success: true, data: deletePatrol(req.params.rid,req.params.readingId) })
})
router.get('/status', (req, res) => {
  // Same fixed device scope as the existing chat API.
  res.json({ success: true, data: thermalState('cleanscout-001') })
})
router.get('/events', (req, res) => {
  waitForThermal('cleanscout-001', Number(req.query.revision || 0), req, res)
})
export default router
