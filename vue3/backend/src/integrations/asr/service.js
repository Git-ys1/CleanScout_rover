import { fetchAsrHealth, getAsrRuntimeConfig, submitAsrRecognition } from './client.js'
import { checkWindowsAsr, recognizeWindowsAsr, windowsAsrEnabled } from './windowsLocal.js'

function buildDisabledStatus(message = '语音识别服务未启用') {
  const config = getAsrRuntimeConfig()

  return {
    enabled: false,
    provider: config.provider,
    language: config.language,
    status: 'disabled',
    message,
  }
}

export async function getAsrStatus() {
  const config = getAsrRuntimeConfig()

  if (!config.enabled) {
    return buildDisabledStatus()
  }

  if (windowsAsrEnabled()) {
    const ready = await checkWindowsAsr()
    return { enabled: true, provider: config.provider, language: 'zh', status: ready ? 'healthy' : 'error',
      message: ready ? 'Windows 中文语音识别已就绪' : 'Windows 中文语音识别不可用', model: 'Windows zh-CN Dictation' }
  }

  try {
    const payload = await fetchAsrHealth()

    return {
      enabled: true,
      provider: config.provider,
      language: payload?.data?.language || config.language,
      status: payload?.data?.status || 'healthy',
      message: payload?.data?.message || 'FunASR 服务运行正常',
      model: payload?.data?.model || '',
    }
  } catch (error) {
    return {
      enabled: true,
      provider: config.provider,
      language: config.language,
      status: 'error',
      message: error.message || 'FunASR 服务不可用',
      model: '',
    }
  }
}

export async function transcribeAudioFile({ buffer, filename, mimeType, language }) {
  const config = getAsrRuntimeConfig()
  if (config.enabled && windowsAsrEnabled()) return recognizeWindowsAsr(buffer)
  const payload = await submitAsrRecognition({
    buffer,
    filename,
    mimeType,
    language,
  })
  const data = payload?.data || {}

  return {
    text: String(data.text || '').trim(),
    durationMs: Number(data.durationMs || 0),
    provider: config.provider,
    language: data.language || language || config.language,
    model: data.model || 'paraformer-zh',
    segments: Array.isArray(data.segments) ? data.segments : [],
    audioFormat: data.audioFormat || '',
    sampleRate: Number(data.sampleRate || 0),
  }
}
