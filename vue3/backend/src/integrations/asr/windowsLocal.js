import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { mkdtemp, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHttpError } from '../../utils/response.js'

const run = promisify(execFile)
const script = fileURLToPath(new URL('../../../scripts/recognize-windows.ps1', import.meta.url))
const marker = Buffer.from('RIFF')
const wave = Buffer.from('WAVE')

export function windowsAsrEnabled() {
  return process.platform === 'win32' && process.env.APP_PROFILE === 'local-lan' &&
    process.env.ASR_PROVIDER === 'windows-local'
}

function recognizer(args) {
  return run('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script, ...args],
    { windowsHide: true, timeout: 36000, maxBuffer: 64 * 1024 })
}

let checkPromise
export function checkWindowsAsr() {
  checkPromise ||= recognizer(['-Check']).then(() => true).catch(() => { checkPromise = null; return false })
  return checkPromise
}

export async function recognizeWindowsAsr(buffer) {
  if (!buffer || buffer.length < 44 || buffer.length > 2 * 1024 * 1024 ||
      !buffer.subarray(0, 4).equals(marker) || !buffer.subarray(8, 12).equals(wave)) {
    throw createHttpError(400, '本地语音识别需要 16 kHz 单声道 PCM WAV', 'WINDOWS_ASR_INVALID_WAV')
  }
  const directory = await mkdtemp(join(tmpdir(), 'cleanscout-asr-'))
  try {
    const input = join(directory, 'recording.wav')
    await writeFile(input, buffer)
    const { stdout } = await recognizer(['-InputFile', input])
    return { text: String(JSON.parse(stdout).text || '').trim(), provider: 'windows-local',
      language: 'zh', model: 'Windows zh-CN Dictation', segments: [], audioFormat: 'wav', sampleRate: 16000 }
  } catch {
    throw createHttpError(502, 'Windows 中文语音识别失败，请检查录音或稍后重试', 'WINDOWS_ASR_FAILED')
  } finally {
    await rm(directory, { recursive: true, force: true })
  }
}
