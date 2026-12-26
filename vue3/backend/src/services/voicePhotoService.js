import { agentRegistry } from '../agents/agentRegistry.js'
import { createHttpError } from '../utils/response.js'
import { decodeJpeg, sendOrangePiAgentChat } from './orangePiAgentService.js'

// Same device visibility as the authenticated live view. Chat photos stay private.
const latest = new Map()
const ttl = 10 * 60 * 1000
const deviceId = 'cleanscout-001'

export function ingestVoicePhoto(socket, payload, now = Date.now()) {
  const agent = agentRegistry.getBySocket(socket)
  if (!agent || agent.agentType !== 'orangepi-yolo-agent' || !agent.capabilities.includes('camera.photo')) {
    throw new Error('Photo sender must be a registered camera agent')
  }
  const { id, mode, capturedAtMs, message, imageBase64 } = payload
  if (typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id) || !['photo', 'measure'].includes(mode)
    || !Number.isSafeInteger(capturedAtMs) || now - capturedAtMs > ttl || capturedAtMs > now + 5000
    || typeof message !== 'string' || message.length > 180 || typeof imageBase64 !== 'string'
    || imageBase64.length > 1000000) throw new Error('Invalid or expired voice photo')
  decodeJpeg(imageBase64)
  const old = latest.get(agent.deviceId)
  if (old && old.capturedAtMs > capturedAtMs) throw new Error('Older photo discarded')
  if (old?.id === id) return
  const photo = { id, mode, capturedAtMs, message, imageBase64 }
  latest.set(agent.deviceId, photo)
  setTimeout(() => {
    if (latest.get(agent.deviceId)?.id === id) latest.delete(agent.deviceId)
  }, ttl - (now - capturedAtMs)).unref()
}

export function voicePhotoState(known, now = Date.now()) {
  const online = Boolean(agentRegistry.findOrangePiAgent(deviceId, 'camera.photo'))
  const photo = latest.get(deviceId)
  if (!photo || now - photo.capturedAtMs > ttl) return { online, id: '' }
  return { online, id: photo.id, photo: known === photo.id ? undefined : photo }
}

export async function requestPhoto(mode, userId) {
  if (!['photo', 'measure'].includes(mode)) throw createHttpError(400, '请选择拍照或测量', 'INVALID_PHOTO_MODE')
  if (!agentRegistry.findOrangePiAgent(deviceId, 'camera.photo')) {
    throw createHttpError(503, '相机服务未连接，请检查香橙派连接。', 'PHOTO_OFFLINE')
  }
  const result = await sendOrangePiAgentChat({ userId, deviceId, content: mode === 'measure' ? '测量零件尺寸' : '拍张照片' })
  const capturedAtMs = Date.parse(result.transport.capturedAt)
  if (!result.replyImage || result.transport.visionSource !== 'photo' || !Number.isFinite(capturedAtMs)) {
    throw createHttpError(502, '没有收到本次拍摄的照片', 'PHOTO_INVALID')
  }
  return { mode, capturedAtMs, message: result.replyText, imageBase64: result.replyImage.buffer.toString('base64') }
}
