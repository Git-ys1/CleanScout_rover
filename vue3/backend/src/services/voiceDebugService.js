import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { createHttpError } from '../utils/response.js'

const player = fileURLToPath(new URL('../../scripts/windows_voice.py', import.meta.url))
let active

function config() {
  const endpoint = process.env.VOICE_DEBUG_ENDPOINT_ID?.trim()
  const python = process.env.VOICE_DEBUG_PYTHON?.trim()
  const outputName = process.env.VOICE_DEBUG_OUTPUT_NAME?.trim() || '指定的蓝牙耳机'
  const enabled = process.platform === 'win32' && process.env.APP_PROFILE === 'local-lan' &&
    process.env.VOICE_DEBUG_ENABLED === 'true' && Boolean(endpoint && python)
  return { enabled, endpoint, python, outputName }
}

function launch(settings, text, check = false) {
  const args = ['-B', player, '--endpoint', settings.endpoint]
  if (check) args.push('--check')
  const child = spawn(settings.python, args, { windowsHide: true, stdio: ['pipe', 'ignore', 'pipe'] })
  const result = new Promise((resolve, reject) => {
    let diagnostic = ''
    const timer = setTimeout(() => child.kill(), check ? 5000 : 60000)
    child.stderr.setEncoding('utf8')
    child.stderr.on('data', chunk => { diagnostic = (diagnostic + chunk).slice(-500) })
    child.once('error', reject)
    child.once('close', code => {
      clearTimeout(timer)
      if (code === 0) resolve()
      else reject(new Error(diagnostic.trim() || `Playback process exited (${code})`))
    })
    child.stdin.on('error', () => {})
    child.stdin.end(text, 'utf8')
  })
  return { child, result }
}

export function voiceDebugEnabled() { return config().enabled }

export async function voiceDebugStatus() {
  const settings = config()
  if (!settings.enabled) return { enabled: false, ready: false, outputName: '', message: '本机蓝牙语音调试未启用' }
  let ready = false
  try { await launch(settings, '', true).result; ready = true } catch { /* keep unavailable */ }
  return { enabled: true, ready, outputName: settings.outputName,
    message: ready ? '蓝牙耳机已就绪' : '指定的蓝牙耳机当前不可用' }
}

export async function speakDebug(text, priority = false) {
  const settings = config()
  if (!settings.enabled) throw createHttpError(503, '本机蓝牙语音调试未启用', 'VOICE_DEBUG_DISABLED')
  if (active) {
    if (!priority) throw createHttpError(409, '正在播报，请稍后再试', 'VOICE_DEBUG_BUSY')
    active.child.kill()
  }
  const job = launch(settings, text)
  active = job
  try { await job.result }
  catch (error) {
    if (active === job) console.warn('[voice-debug] playback:', error.message)
    throw createHttpError(503, '指定的蓝牙耳机当前不可用，或播放已中断', 'VOICE_DEBUG_OUTPUT_UNAVAILABLE')
  }
  finally { if (active === job) active = undefined }
  return { outputName: settings.outputName }
}

export function announceDebugAlarm(thermal) {
  if (!voiceDebugEnabled()) return
  const level = thermal.level === 'danger' ? '高温风险警报' : '温度异常预警'
  const prefix = thermal.testMode ? `室内测试，${level}` : level
  const message = `${prefix}。当前检测最高温度，摄氏${thermal.maxC.toFixed(1)}度。请检查现场热源。`
  speakDebug(message, true)
    .then(() => console.info('[voice-debug] thermal announcement completed', thermal.alertId))
    .catch(error => console.warn('[voice-debug] thermal announcement:', error.code || error.message))
}
