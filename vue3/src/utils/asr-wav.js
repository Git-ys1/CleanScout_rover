const SAMPLE_RATE = 16000

export function encodeMonoPcmWav(decoded) {
  if (decoded.sampleRate !== SAMPLE_RATE || !decoded.length || !decoded.numberOfChannels) {
    throw new Error('录音未包含有效的 16 kHz 音频')
  }

  const size = decoded.length * 2
  const bytes = new ArrayBuffer(44 + size)
  const view = new DataView(bytes)
  const writeTag = (offset, name) => [...name].forEach((char, index) => view.setUint8(offset + index, char.charCodeAt(0)))
  writeTag(0, 'RIFF')
  view.setUint32(4, 36 + size, true)
  writeTag(8, 'WAVE')
  writeTag(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, SAMPLE_RATE, true)
  view.setUint32(28, SAMPLE_RATE * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  writeTag(36, 'data')
  view.setUint32(40, size, true)

  const channels = Array.from({ length: decoded.numberOfChannels }, (_, channel) => decoded.getChannelData(channel))
  for (let index = 0; index < decoded.length; index++) {
    let sample = 0
    for (const channel of channels) sample += channel[index]
    sample = Math.min(1, Math.max(-1, sample / channels.length))
    view.setInt16(44 + index * 2, Math.round(sample * (sample < 0 ? 32768 : 32767)), true)
  }
  return bytes
}

export async function makeWindowsAsrFile(file) {
  if (typeof OfflineAudioContext === 'undefined') {
    throw new Error('Windows 本地语音识别需要支持 Web Audio 的浏览器')
  }

  // Decoding into an offline context resamples without opening an output device.
  const decoder = new OfflineAudioContext(1, 1, SAMPLE_RATE)
  const decoded = await decoder.decodeAudioData(await file.arrayBuffer()).catch(() => {
    throw new Error('无法解码这段录音，请重新录制')
  })
  return new File([encodeMonoPcmWav(decoded)], 'recording.wav', { type: 'audio/wav' })
}
