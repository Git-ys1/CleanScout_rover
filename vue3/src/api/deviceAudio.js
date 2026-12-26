import { get, post } from './http.js'

export function getDeviceAudioStatus() {
  return get('/voice/device/status', { auth: true, timeout: 16000 })
}

export function setDeviceAudio(action, settings = {}) {
  return post('/voice/device/control', { action, ...settings }, { auth: true, timeout: 18000 })
}
