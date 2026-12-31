import { get, post } from './http.js'
import { API_BASE_URL } from './config.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../utils/constants.js'
import { createSseParser } from '../../shared/sse.mjs'

export function requestChatHistory() {
  return get('/chat/history', { auth: true })
}

export function requestChatStatus() {
  return get('/chat/status', { auth: true })
}

export function requestSendChatMessage(content, requestId, options) {
  // #ifdef H5
  if (typeof window !== 'undefined' && options?.onEvent) return requestStream({ content, requestId }, options)
  // #endif
  return post(
    '/chat/send',
    { content, requestId },
    { auth: true, timeout: 150000 }
  )
}

export function requestSendChatImage(tempFilePath, content, requestId, options) {
  // #ifdef H5
  if (typeof window !== 'undefined' && options?.onEvent) return requestStream({ content, requestId, image: tempFilePath }, options)
  // #endif
  return new Promise((resolve, reject) => {
    const token = uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''

    uni.uploadFile({
      url: `${API_BASE_URL}/chat/image`,
      filePath: tempFilePath,
      name: 'file',
      formData: { content, requestId },
      timeout: 150000,
      header: token ? { Authorization: `Bearer ${token}` } : {},
      success(response) {
        let body = {}

        try {
          body = typeof response.data === 'string' ? JSON.parse(response.data) : response.data || {}
        } catch (_error) {
          body = {}
        }

        if (response.statusCode >= 200 && response.statusCode < 300 && body.success !== false) {
          resolve(body.data)
          return
        }

        reject(Object.assign(new Error(body.message || `图片发送失败，状态码 ${response.statusCode}`), { code: body.code, status: response.statusCode }))
      },
      fail(error) {
        reject(new Error(error.errMsg || '图片上传失败'))
      },
    })
  })
}

async function requestStream({ content, requestId, image }, { onEvent, signal } = {}) {
  const controller = new AbortController(), abort = () => controller.abort()
  signal?.addEventListener('abort', abort, { once: true })
  if (signal?.aborted) controller.abort()
  const timer = setTimeout(abort, 150000)
  let reader
  try {
    let body = JSON.stringify({ content, requestId })
    if (image) {
      const asset = await fetch(image, { signal: controller.signal })
      if (!asset.ok) throw new Error('所选图片已不可读取，请重新选择')
      const blob = await asset.blob()
      body = new FormData(); body.append('content', content); body.append('requestId', requestId)
      body.append('file', blob, 'upload.' + ({ 'image/png': 'png', 'image/gif': 'gif', 'image/webp': 'webp' }[blob.type] || 'jpg'))
    }
    const response = await fetch(`${API_BASE_URL}/chat/stream`, {
      method: 'POST', body, signal: controller.signal,
      headers: { Authorization: `Bearer ${uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''}`, Accept: 'text/event-stream', ...(!image ? { 'Content-Type': 'application/json' } : {}) },
    })
    if (!response.ok) {
      const error = await response.json().catch(() => ({}))
      throw Object.assign(new Error(error.message || '聊天请求失败'), { status: response.status, code: error.code })
    }
    if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) throw new Error('服务未提供流式响应，请更新后端')
    let result, failure
    const parser = createSseParser(({ event, data }) => {
      const payload = JSON.parse(data)
      if (event === 'done') result = payload
      else if (event === 'error') failure = Object.assign(new Error(payload.message), { code: payload.code })
      else if (event === 'status' || event === 'delta') onEvent(event, payload)
    })
    reader = response.body.getReader()
    const decoder = new TextDecoder()
    while (!result && !failure) {
      const { done, value } = await reader.read()
      if (done) { parser.push(decoder.decode()); parser.finish(); break }
      parser.push(decoder.decode(value, { stream: true }))
    }
    if (failure) throw failure
    if (!result) throw new Error('连接提前结束，回复未完成')
    return result
  } catch (error) {
    if (controller.signal.aborted) throw Object.assign(new Error(signal?.aborted ? '已停止等待回复' : '回复超时'), { code: signal?.aborted ? 'CHAT_CANCELLED' : 'CHAT_TIMEOUT' })
    throw error
  } finally {
    clearTimeout(timer); signal?.removeEventListener('abort', abort)
    if (reader) { await reader.cancel().catch(() => {}); reader.releaseLock() }
  }
}

export function downloadChatImage(imageUrl) {
  const origin = API_BASE_URL.replace(/\/api\/?$/, '')
  // Only send the user's bearer token to our own backend.
  if (!/^\/uploads\/chat\/[a-zA-Z0-9-]+\.(jpg|png|gif|webp)$/.test(imageUrl)) return Promise.reject(new Error('图片地址无效'))
  return new Promise((resolve, reject) => uni.downloadFile({
    url: `${origin}${imageUrl}`,
    header: { Authorization: `Bearer ${uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''}` },
    timeout: 30000,
    success: (response) => response.statusCode === 200 ? resolve(response.tempFilePath) : reject(new Error('图片不可读取')),
    fail: () => reject(new Error('图片下载失败，请刷新重试')),
  }))
}
