<template>
  <view class="photo-card" :class="{ compact, filled: !!photo }">
    <!-- #ifdef H5 -->
    <LocalPhotoDemo v-if="demo" @exit="demo = false" />
    <!-- #endif -->
    <template v-if="!demo">
    <view v-if="photo" class="photo-frame" @tap="preview">
      <image :src="image" mode="aspectFit" class="photo-img" aria-label="现场照片，点击放大" />
      <text v-if="!compact" class="expand">点击放大</text>
    </view>
    <view class="copy">
      <view class="line">
        <text class="title">{{ photo ? (photo.mode === 'measure' ? '零件测量' : '现场照片') : '拍照回传' }}</text>
        <text class="state" :class="{ connected: online }">{{ online ? '相机服务在线' : '等待相机服务' }}</text>
      </view>
      <text v-if="photo" class="meta">{{ photo.id ? '车旁语音' : '本次拍摄' }} · {{ taken }}{{ photo.id && !online ? ' · 上次收到的照片' : '' }}</text>
      <text v-if="photo && (!compact || photo.mode === 'measure')" class="result">{{ photo.message }}</text>
      <text v-if="!online && !compact" class="hint">等待香橙派连接，连上后会自动接收照片。</text>
      <text v-else-if="!photo || !compact" class="hint">对爱丽丝说「帮我拍一张照片」或「这个零件有多大」</text>
      <text v-if="!compact" class="detail">测量时让一个零件正对镜头，四周留出纯色空白，保持静止。照片会标出估算的长宽。</text>
      <view v-if="!compact" class="actions">
        <button :disabled="!!busy || !online" :loading="busy === 'photo'" @tap="shoot('photo')">拍张照片</button>
        <button class="outline" :disabled="!!busy || !online" :loading="busy === 'measure'" @tap="shoot('measure')">测量零件尺寸</button>
        <!-- #ifdef H5 -->
        <button v-if="demoAvailable" :class="{ outline: online }" :disabled="!!busy" @tap="demo = true">本地演示</button>
        <!-- #endif -->
      </view>
      <text v-if="busy || notice" class="notice" role="status">{{ busy ? '正在获取新画面…' : notice }}</text>
      <text v-if="!compact" class="detail">车旁语音拍摄的最新一张照片会在已登录的设备上显示 10 分钟。</text>
    </view>
    </template>
    <view v-if="received && photo?.id && !demo" class="photo-receipt" role="status" @tap="preview">
      <image class="receipt-thumb" :src="image" mode="aspectFill" />
      <text>收到新照片 · 点击查看</text>
    </view>
  </view>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { get, post } from '../api/http.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../utils/constants.js'
// #ifdef H5
import LocalPhotoDemo from './LocalPhotoDemo.vue'
// #endif

const props = defineProps({ active: Boolean, compact: Boolean })
const photo = ref(null)
const online = ref(false)
const busy = ref('')
const notice = ref('')
const received = ref(false)
const demoAvailable = ref(false), demo = ref(false)
const image = computed(() => photo.value ? 'data:image/jpeg;base64,' + photo.value.imageBase64 : '')
const taken = computed(() => {
  if (!photo.value) return ''
  const date = new Date(photo.value.capturedAtMs)
  const pad = value => String(value).padStart(2, '0')
  return [date.getMonth()+1, date.getDate()].map(pad).join('/') + ' ' +
    [date.getHours(), date.getMinutes(), date.getSeconds()].map(pad).join(':')
})

let timer, receiptTimer, generation = 0, known = '', synced = false
const token = () => uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''
function show(value) {
  if (!photo.value || value.capturedAtMs >= photo.value.capturedAtMs) {
    clearTimeout(receiptTimer)
    received.value = Boolean(synced && value.id && value.id !== photo.value?.id)
    if (received.value) receiptTimer = setTimeout(() => { received.value = false }, 4500)
    photo.value = value
    notice.value = ''
  }
}
function reset() {
  demo.value = demoAvailable.value = false
  clearTimeout(timer)
  clearTimeout(receiptTimer)
  received.value = false
  synced = false
  generation++
  known = ''
  photo.value = null
  online.value = false
  notice.value = ''
  busy.value = ''
}
async function refresh(version, owner) {
  try {
    const data = await get('/yolo/photo?known=' + known, { auth: true, timeout: 5000 })
    if (version !== generation || owner !== token()) return
    online.value = data.online
    demoAvailable.value = data.demoAvailable === true
    // #ifdef H5
    if (!synced && !props.compact && demoAvailable.value &&
        new URLSearchParams(window.location.search).get('photoDemo') === '1') {
      demo.value = true
      const url = new URL(window.location.href)
      url.searchParams.delete('photoDemo')
      window.history.replaceState(window.history.state, '', url)
    }
    // #endif
    known = data.id
    if (data.photo) show(data.photo)
    else if (!known && photo.value?.id) photo.value = null
    synced = true
  } catch (error) {
    if (version !== generation) return
    online.value = false
    if ([401, 403].includes(error.status)) { reset(); return }
  } finally {
    if (version === generation) {
      if (owner !== token()) reset()
      else timer = setTimeout(() => refresh(version, owner), 1200)
    }
  }
}
watch(() => props.active, active => {
  reset()
  if (active && token()) refresh(generation, token())
}, { immediate: true })
onUnmounted(reset)
async function shoot(mode) {
  if (busy.value || !online.value) return
  const version = generation, owner = token()
  busy.value = mode
  notice.value = ''
  try {
    const value = await post('/yolo/photo', { mode }, { auth: true, timeout: 22000 })
    if (version === generation && owner === token()) show(value)
  } catch (error) {
    if (version === generation) notice.value = error.message || '没有收到照片，请重试'
  } finally {
    if (version === generation) busy.value = ''
  }
}
function preview() {
  received.value = false
  if (image.value) uni.previewImage({ urls: [image.value], current: image.value })
}
</script>

<style scoped>
.photo-receipt { display: flex; align-items: center; gap: 10px; position: fixed; left: 50%; transform: translateX(-50%); bottom: calc(76px + env(safe-area-inset-bottom)); z-index: 90; padding: 7px 14px 7px 7px; background: #15384a; color: #fff; font-size: 14px; white-space: nowrap; border-radius: 12px; box-shadow: 0 4px 16px #10253130; cursor: pointer; }
.receipt-thumb { width: 48px; height: 36px; border-radius: 6px; }
.photo-card { display: flex; align-items: center; flex-wrap: wrap; gap: 20px; background: white; border: 1px solid #d6e0e9; border-radius: 18px; padding: 18px; margin-bottom: 16px; color: #183442; }
.copy { flex: 1 1 280px; min-width: 0; display: flex; flex-direction: column; gap: 7px; }
.line, .actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.title { font-size: 18px; font-weight: 700; }
.state { color: #735316; background: #fff5df; font-size: 12px; padding: 3px 9px; border-radius: 14px; }
.connected { color: #136849; background: #e3f7ed; }
.meta, .detail, .hint { font-size: 13px; color: #526b7c; line-height: 1.5; }
.hint { color: #244e70; font-size: 15px; }
.result { font-size: 16px; font-weight: 600; line-height: 1.4; }
.photo-frame { position: relative; flex: 0 1 390px; background: #101e29; border-radius: 12px; overflow: hidden; cursor: zoom-in; }
.photo-img { display: block; width: 100%; height: 262px; }
.expand { position: absolute; bottom: 9px; right: 10px; background: rgba(10,25,39,.76); color: white; padding: 4px 9px; border-radius: 5px; font-size: 12px; }
.actions { margin: 4px 0; }
.actions button { margin: 0; padding: 0 16px; background: #165f85; color: white; font-size: 14px; line-height: 38px; border-radius: 9px; }
.actions .outline { background: #e8f3fa; color: #16557b; }
.actions button[disabled] { opacity: .58; }
.notice { color: #a54622; font-size: 14px; }
.compact { flex: none; padding: 8px 12px; margin: 0 0 8px; flex-wrap: nowrap; gap: 10px; border-radius: 12px; }
.compact .copy { flex: 1; gap: 3px; }
.compact .title { font-size: 14px; }
.compact .line { gap: 5px; }
.compact .meta, .compact .state, .compact .hint, .compact .result { font-size: 12px; }
.compact .photo-frame { flex: 0 0 82px; }
.compact .photo-img { height: 62px; }
@media (max-width: 680px) {
  .photo-card:not(.compact) { padding: 12px; gap: 12px; }
  .photo-card:not(.compact) .photo-frame { flex: 1 1 100%; }
  .photo-card:not(.compact) .photo-img { height: 56vw; }
}
</style>
