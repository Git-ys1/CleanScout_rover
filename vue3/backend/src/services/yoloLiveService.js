import { EventEmitter } from 'node:events'
import { agentRegistry } from '../agents/agentRegistry.js'

const frames = new Map()
const changes = new EventEmitter()
changes.setMaxListeners(200)

export function ingestYoloLive(socket, payload) {
  const agent = agentRegistry.getBySocket(socket)
  if (!agent || agent.agentType !== 'orangepi-yolo-agent') throw new Error('YOLO sender must be a registered Orange Pi')
  let frame
  if (payload.ok === true) {
    if (!Number.isFinite(payload.capturedAtMs) || Math.abs(Date.now()-payload.capturedAtMs) > 5000 ||
        typeof payload.imageBase64 !== 'string' || payload.imageBase64.length > 600000 ||
        !/^[A-Za-z0-9+/]+={0,2}$/.test(payload.imageBase64) ||
        !Number.isInteger(payload.width) || !Number.isInteger(payload.height) ||
        payload.width < 1 || payload.height < 1 || payload.width > 800 || payload.height > 600) throw new Error('Invalid or stale YOLO frame')
    const bytes = Buffer.from(payload.imageBase64, 'base64')
    if (!bytes.subarray(0, 3).equals(Buffer.from([255, 216, 255])) ||
        !bytes.subarray(-2).equals(Buffer.from([255, 217]))) throw new Error('YOLO frame must be JPEG')
    frame = { imageBase64: payload.imageBase64, capturedAtMs: payload.capturedAtMs,
      width: payload.width, height: payload.height, error: '', maxFps: 4 }
  } else {
    frame = { imageBase64: '', capturedAtMs: 0, error: String(payload.error || 'YOLO 暂无实时画面').slice(0, 300) }
  }
  const previous = frames.get(agent.deviceId)
  frames.set(agent.deviceId, { ...frame, agentId: agent.agentId, revision: (previous?.revision || 0)+1 })
  changes.emit(agent.deviceId)
}

export function yoloLiveState(deviceId = 'cleanscout-001', now = Date.now()) {
  const frame = frames.get(deviceId) || { revision: 0, capturedAtMs: 0, imageBase64: '', error: '等待香橙派YOLO画面' }
  const agent = agentRegistry.findOrangePiAgent(deviceId)
  const online = Boolean(agent)
  const fresh = online && frame.agentId === agent.agentId && now-frame.capturedAtMs <= 4000 && Boolean(frame.imageBase64)
  return { ...frame, deviceId, online, fresh, imageBase64: fresh ? frame.imageBase64 : '',
    error: fresh ? '' : !online ? '香橙派 Agent 离线' : frame.error || 'YOLO画面超过4秒未更新',
    imageAgeMs: frame.capturedAtMs ? Math.max(0, now-frame.capturedAtMs) : null }
}

export function waitForYoloLive(revision, res, deviceId = 'cleanscout-001') {
  const cleanup = () => { clearTimeout(timer); changes.off(deviceId, send); res.off('close', cleanup) }
  const send = () => { cleanup(); if (!res.destroyed) res.json({ success: true, data: yoloLiveState(deviceId) }) }
  const timer = setTimeout(send, 2000) // Also exposes capture stalls/disconnects promptly.
  changes.once(deviceId, send)
  res.on('close', cleanup)
  if (yoloLiveState(deviceId).revision !== revision) send()
}
