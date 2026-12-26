<template>
  <view class="demo">
    <view class="heading">
      <text class="title">本地拍照演示</text>
      <text class="badge">不连接机器人</text>
      <button class="exit" @tap="$emit('exit')">退出演示</button>
    </view>
    <view class="body">
      <view class="screen" @tap="preview">
        <image v-if="photo" class="image" :src="photo" mode="aspectFit" aria-label="本机演示照片，点击放大" />
        <text v-else class="empty">{{ busy || (sample ? '等待示例照片' : '等待拍摄 · 摄像头未开启') }}</text>
        <text v-if="photo" class="caption">{{ sample ? '模拟 RGB-D' : '电脑摄像头' }} · {{ taken }} · 点击放大</text>
      </view>
      <view class="content">
        <view class="tabs">
          <button v-for="s in sources" :key="s.key" :class="{ selected: source === s.key }" :disabled="!!busy || recording" @tap="select(s.key)">{{ s.label }}</button>
        </view>
        <text class="hint">{{ sample ? '说「帮我拍一张照片」或「测量尺寸」' : '说「帮我拍一张照片」拍摄电脑前方' }}</text>
        <text class="info">{{ sample ? '使用 120 × 60 毫米的模拟零件，演示照片回传和轮廓测量。' : '仅拍摄一帧，照片留在此页。普通摄像头没有深度，不能测量毫米尺寸。' }}</text>
        <view class="actions">
          <button class="primary" :class="{ recording }" :disabled="!!busy" @tap="toggleVoice">{{ recording ? '结束并识别' : '语音指令' }}</button>
          <button :disabled="!!busy || recording" @tap="run('photo')">拍张照片</button>
          <button v-if="sample" :disabled="!!busy || recording" @tap="run('measure')">测量尺寸</button>
        </view>
        <text v-if="recording" class="info" role="status">正在收音，说完再点一次。最多录制 6 秒。</text>
        <text v-else-if="busy" class="info" role="status">{{ busy }}</text>
        <text v-if="heard" class="heard">识别到「{{ heard }}」</text>
        <text v-if="result" class="result" role="status">{{ result }}</text>
        <text v-if="error" class="error" role="alert">{{ error }}</text>
        <text class="info">录音仅在这台电脑上识别，退出后清空演示结果。</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { useSpeechRecorder } from '../composables/useSpeechRecorder.js'
import { makeWindowsAsrFile } from '../utils/asr-wav.js'
import { API_BASE_URL } from '../api/config.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../utils/constants.js'

defineEmits(['exit'])
const sources = [{key:'sample', label:'示例零件'}, {key:'webcam', label:'电脑摄像头'}]
const source = ref('sample')
const sample = computed(() => source.value === 'sample')
const recorder = useSpeechRecorder()
const photo = ref(''), taken = ref(''), error = ref(''), heard = ref(''), result = ref('')
const recording = ref(false), busy = ref('')
let stopTimer, controller, camera, closed = false

function select(key) {
  source.value = key
  photo.value = result.value = heard.value = error.value = ''
}
function releaseCamera() {
  camera?.getTracks().forEach(track => track.stop())
  camera = null
}
onBeforeUnmount(() => {
  closed = true
  clearTimeout(stopTimer)
  controller?.abort()
  releaseCamera()
})
async function webcamShot() {
  busy.value = '正在打开电脑摄像头…'
  const stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false })
  camera = stream
  const video = document.createElement('video')
  video.muted = true
  video.playsInline = true
  try {
    if (closed) return
    video.srcObject = stream
    await video.play()
    await new Promise(resolve => setTimeout(resolve, 450))
    if (closed) return
    const canvas = document.createElement('canvas')
    canvas.width = video.videoWidth
    canvas.height = video.videoHeight
    if (!canvas.width || !canvas.height) throw new Error('没有读到摄像头画面。')
    canvas.getContext('2d').drawImage(video, 0, 0)
    photo.value = canvas.toDataURL('image/jpeg', .92)
    result.value = '电脑摄像头已拍摄一张照片。'
  } finally {
    releaseCamera()
    video.srcObject = null
  }
}
function explain(e) {
  if (e.name === 'NotAllowedError') return '设备访问未获允许，可在浏览器地址栏调整权限。'
  if (e.name === 'NotFoundError' || e.name === 'NotReadableError') return '没有可用的输入设备，请检查设备连接或使用示例按钮。'
  return e.message || '本次演示没有完成，请重试。'
}
async function run(action, file) {
  if (closed) return
  busy.value = file ? '正在本机识别…' : '正在获取画面…'
  photo.value = result.value = error.value = heard.value = ''
  try {
    if (file || sample.value) {
      controller = new AbortController()
      const body = file ? await makeWindowsAsrFile(file) : undefined
      if (closed) return
      const response = await fetch(API_BASE_URL + '/yolo/photo/demo?source=' + source.value + '&action=' + action, {
        method:'POST', signal:controller.signal, body,
        headers:{ Authorization:'Bearer ' + uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY), ...(body ? {'Content-Type':'audio/wav'} : {}) }
      })
      if (!response.ok) throw new Error('本机处理失败，请检查登录状态和演示服务。')
      const { data } = await response.json()
      if (closed) return
      heard.value = data.text
      if (!data.mode) throw new Error('没有识别到拍照或测量口令，请再说一次。')
      if (sample.value) {
        photo.value = 'data:image/jpeg;base64,' + data.imageBase64
        result.value = data.message
      } else if (data.mode !== 'photo') throw new Error('电脑摄像头只支持拍照，请切到示例零件演示测量。')
    }
    if (!sample.value) await webcamShot()
    taken.value = new Date().toTimeString().slice(0, 8)
  } catch (e) { error.value = explain(e) }
  finally { busy.value = '' }
}
async function toggleVoice() {
  if (busy.value || closed) return
  error.value = ''
  try {
    if (!recording.value) {
      busy.value = '等待麦克风权限…'
      await recorder.startRecording()
      if (closed) return
      recording.value = true
      stopTimer = setTimeout(toggleVoice, 6000)
    } else {
      clearTimeout(stopTimer)
      recording.value = false
      busy.value = '正在读取录音…'
      const clip = await recorder.stopRecording()
      await run('voice', clip.file)
    }
  } catch (e) { error.value = explain(e) }
  finally { busy.value = '' }
}
function preview() {
  if (photo.value) uni.previewImage({ urls:[photo.value], current:photo.value })
}
</script>

<style scoped>
.demo { flex: 1 1 100%; min-width: 0; }
.heading,.body,.tabs,.actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.heading { padding-bottom: 12px; }
.title { font-size: 18px; font-weight: 700; }
.badge { padding: 4px 9px; font-size: 12px; color: #825516; background: #fff2d9; border-radius: 14px; }
.body { gap: 20px; }
.content { flex: 1 1 300px; min-width: 0; display: flex; flex-direction: column; gap: 9px; }
.screen { flex: 0 1 410px; position: relative; height: 270px; border-radius: 12px; overflow: hidden; display: flex; justify-content: center; align-items: center; background: #102937; color: #c4d8e1; font-size: 14px; }
.image { width: 100%; height: 100%; cursor: zoom-in; }
.caption { position: absolute; bottom: 8px; right: 8px; background: #102937df; font-size: 12px; color: white; padding: 4px 9px; border-radius: 6px; }
.hint,.result { font-weight: 600; font-size: 16px; }
.info,.heard,.error { font-size: 13px; line-height: 1.5; color: #51687a; }
.error { color: #ae3f23; }
.result { color: #12654c; }
.demo button { margin: 0; padding: 0 14px; border-radius: 9px; background: #e8f3fa; color: #14557c; font-size: 14px; line-height: 38px; }
.demo button[disabled] { opacity: .56; }
.demo button::after { border: 0; }
.demo .exit { margin-left: auto; line-height: 30px; background: #f0f4f7; }
.tabs { padding: 3px; background: #edf2f5; border-radius: 10px; gap: 3px; align-self: flex-start; }
.tabs button { background: transparent; line-height: 32px; }
.tabs .selected { background: white; box-shadow: 0 1px 4px #17384e1a; font-weight: 700; }
.demo .primary { background: #165f85; color: #fff; }
.demo .recording { background: #ac3826; }
@media (max-width: 780px) {
  .screen { flex: 1 1 100%; height: 53vw; max-height: 280px; }
  .body { gap: 12px; }
  .demo button { padding: 0 10px; font-size: 13px; }
}
</style>
