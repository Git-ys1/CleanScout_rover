import fs from 'node:fs'
import path from 'node:path'
import { EventEmitter } from 'node:events'
import { agentRegistry } from '../agents/agentRegistry.js'
import { announceDebugAlarm } from './voiceDebugService.js'

const events = new EventEmitter()
events.setMaxListeners(200)
const directory = path.resolve(process.env.THERMAL_DATA_DIR || 'data/thermal')
const file = path.join(directory, 'state.json')
let saved = {}
try { saved = JSON.parse(fs.readFileSync(file, 'utf8')) } catch {}
const devices = new Map(Object.entries(saved))
const hotspotZones = ['左上方', '上方', '右上方', '左侧', '中央', '右侧', '左下方', '下方', '右下方']

export function ingestThermal(socket, raw) {
  const agent = agentRegistry.getBySocket(socket)
  if (!agent || agent.agentType !== 'orangepi-yolo-agent') throw new Error('Thermal sender is not a registered Orange Pi')
  if (!raw || !['normal', 'warning', 'danger', 'fault'].includes(raw.level)) throw new Error('Invalid thermal state')
  if (raw.level !== 'fault') {
    if (!['minC', 'maxC', 'meanC', 'warningC', 'dangerC'].every(k => Number.isFinite(raw[k])) ||
        raw.minC < -40 || raw.maxC > 300 || raw.minC > raw.maxC ||
        !Number.isFinite(raw.capturedAtMs) || Math.abs(Date.now() - raw.capturedAtMs) > 15000 ||
        !raw.imageBase64 || raw.imageBase64.length > 1024 * 1024 || !/^[A-Za-z0-9+/]+={0,2}$/.test(raw.imageBase64)) throw new Error('Invalid or stale thermal frame')
  }
  const previous = devices.get(agent.deviceId) || { alerts: [] }
  const { hotspot, trend } = raw
  const validHotspot = hotspot && Number.isInteger(hotspot.x) && hotspot.x >= 0 && hotspot.x < 32 &&
    Number.isInteger(hotspot.y) && hotspot.y >= 0 && hotspot.y < 24 && hotspotZones.includes(hotspot.zone)
  const validTrend = trend && ['rising', 'falling', 'stable'].includes(trend.direction) &&
    Number.isFinite(trend.deltaC) && Math.abs(trend.deltaC) <= 340 &&
    Number.isInteger(trend.windowSeconds) && trend.windowSeconds >= 15 && trend.windowSeconds <= 30
  const latest = {
    level: raw.level, minC: raw.minC, maxC: raw.maxC, meanC: raw.meanC,
    warningC: raw.warningC, dangerC: raw.dangerC, testMode: true,
    assessment: String(raw.assessment || '').slice(0, 1000), error: String(raw.error || '').slice(0, 500),
    capturedAt: raw.capturedAt || '', capturedAtMs: raw.capturedAtMs || 0,
    imageBase64: raw.level === 'fault' ? '' : raw.imageBase64,
    hotspot: raw.level !== 'fault' && validHotspot ? { x: hotspot.x, y: hotspot.y, zone: hotspot.zone } : null,
    trend: raw.level !== 'fault' && validHotspot && validTrend ?
      { direction: trend.direction, deltaC: trend.deltaC, windowSeconds: trend.windowSeconds } : null,
    alertId: String(raw.alertId || ''), receivedAt: Date.now(), agentId: agent.agentId,
  }
  const alerts = previous.alerts || []
  const newAlert = ['warning', 'danger'].includes(latest.level) && latest.alertId && !alerts.some(a => a.alertId === latest.alertId)
  if (newAlert) {
    alerts.unshift({ ...latest })
    alerts.splice(50)
  }
  const state = { latest, alerts, revision: (previous.revision || 0) + 1 }
  devices.set(agent.deviceId, state)
  fs.mkdirSync(directory, { recursive: true })
  fs.writeFileSync(file + '.tmp', JSON.stringify(Object.fromEntries(devices)))
  fs.renameSync(file + '.tmp', file)
  events.emit(agent.deviceId)
  if (newAlert) announceDebugAlarm(latest)
}

export function thermalState(deviceId = 'cleanscout-001') {
  const state = devices.get(deviceId) || { latest: { level: 'fault', error: '尚未收到温度数据' }, alerts: [], revision: 0 }
  const online = agentRegistry.getOrangePiStatus(deviceId).agentOnline
  const fresh = online && Date.now() - (state.latest.capturedAtMs || 0) <= 15000 && state.latest.level !== 'fault'
  return { ...state, deviceId, online, fresh,
    latest: fresh ? state.latest : { ...state.latest, level: 'fault', imageBase64: '', hotspot: null, trend: null,
      error: !online ? '香橙派 Agent 离线' : state.latest.error || '温度数据过期或采集故障' } }
}

export function waitForThermal(deviceId, revision, req, res) {
  const send = () => { cleanup(); if (!res.destroyed) res.json({ success: true, data: thermalState(deviceId) }) }
  const cleanup = () => { clearTimeout(timer); events.off(deviceId, send); res.off('close', cleanup) }
  const timer = setTimeout(send, 20000)
  res.on('close', cleanup)
  events.once(deviceId, send)
  if (thermalState(deviceId).revision !== revision) send()
}
