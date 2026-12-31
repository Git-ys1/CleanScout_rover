import { API_BASE_URL } from './config.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../utils/constants.js'
import { get, post, patch, remove } from './http.js'
import { createSseParser } from '../../shared/sse.mjs'
export const agentPost = (route, data = {}) => post('/agent-local/' + route, data, { auth: true })
export const agentGet = route => get('/agent-local/' + route, { auth:true })
export const agentPatch = (route,data) => patch('/agent-local/' + route,data,{auth:true})
export const agentDelete = route => remove('/agent-local/' + route,{auth:true})
export async function followAgent(onEvent, signal, onConnected) {
  const response = await fetch(`${API_BASE_URL}/agent-local/events`, { signal,
    headers: { Authorization: `Bearer ${uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''}`, Accept: 'text/event-stream' } })
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).message || 'Agent 连接失败')
  if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) throw new Error('Agent 未提供事件流')
  const reader = response.body.getReader(), decoder = new TextDecoder()
  const parser = createSseParser(({ data }) => onEvent(JSON.parse(data)))
  onConnected()
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) throw new Error('会话连接已断开，请重新连接')
      parser.push(decoder.decode(value, { stream: true }))
    }
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
}
