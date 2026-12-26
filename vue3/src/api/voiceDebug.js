import { get, post } from './http.js'

export function getVoiceDebugStatus() {
  return get('/voice/debug/status', { auth: true })
}

export function speakDebug(text, { kind = 'reply' } = {}) {
  return post('/voice/debug/speak', { kind, text }, { auth: true, timeout: 65000 })
}
