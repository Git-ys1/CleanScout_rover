import { execFile } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { existsSync } from 'node:fs'
import { isDirectLoopbackRequest, isLoopbackAddress } from '../middleware/localRequest.js'
import { createHttpError } from '../utils/response.js'

const script = fileURLToPath(new URL('../../scripts/photo_demo.py', import.meta.url))
const model = fileURLToPath(new URL('../../../.runtime.local/photo/model.int8.onnx', import.meta.url))
let running = false

export function demoAvailable(req) {
  return process.env.APP_PROFILE === 'local-lan' && isLoopbackAddress(process.env.BACKEND_BIND_HOST) &&
    isDirectLoopbackRequest(req) && Boolean(process.env.PHOTO_DEMO_PYTHON) &&
    existsSync(process.env.PHOTO_DEMO_PYTHON) && existsSync(model)
}

export async function runDemo({ source, action }, audio) {
  if (!['sample', 'webcam'].includes(source) || !['photo', 'measure', 'voice'].includes(action) ||
      (action === 'voice' && (!audio?.length || audio.length > 340000))) {
    throw createHttpError(400, '请使用本机录音或示例按钮。', 'PHOTO_DEMO_INVALID')
  }
  if (running) throw createHttpError(429, '上一条演示指令仍在处理，请稍候。', 'PHOTO_DEMO_BUSY')
  running = true
  try {
    return await new Promise((resolve, reject) => {
      const child = execFile(process.env.PHOTO_DEMO_PYTHON, ['-B', '-X', 'utf8', script, source, action],
        { timeout: 12000, windowsHide: true, maxBuffer: 512000 }, (error, out) => {
          if (!error) {
            try { return resolve(JSON.parse(out)) } catch { /* report invalid worker output */ }
          }
          reject(createHttpError(503, '本地演示处理失败，请检查麦克风录音或识别模型。', 'PHOTO_DEMO_FAILED'))
        })
      child.stdin.on('error', () => {}) // execFile reports early process termination.
      child.stdin.end(audio)
    })
  } finally {
    running = false
  }
}
