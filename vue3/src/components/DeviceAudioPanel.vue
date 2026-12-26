<template>
  <view class="audio-panel">
    <view class="audio-heading">
      <text class="audio-title">车载音频</text>
      <button class="refresh" :disabled="busy || refreshing || !active" @tap="refresh">刷新</button>
    </view>
    <view class="audio-row">
      <view class="audio-description">
        <text class="audio-label">香橙派蓝牙</text>
        <text class="audio-status">{{ bluetoothLabel }}</text>
      </view>
      <button class="audio-action" :disabled="!canConnect" :loading="pending.startsWith('bluetooth.')" @tap="toggleBluetooth">
        {{ bluetooth?.connected ? '断开蓝牙' : '连接蓝牙' }}
      </button>
    </view>
    <view v-for="output in outputs" :key="output.key" class="audio-output">
      <view class="output-heading">
        <view class="audio-description">
          <text class="audio-label">{{ output.title }}</text>
          <text class="audio-status">{{ outputLabel(output) }}</text>
        </view>
        <button class="audio-action" :disabled="!canControlPlayback || busy || !active || !status?.[output.key]"
          :loading="pending === `${output.key}.set`" @tap="toggleOutput(output)">
          {{ status?.[output.key]?.enabled ? `关闭${output.name}` : `开启${output.name}` }}
        </button>
      </view>
      <view class="volume-label">
        <text>{{ output.name }}音量</text>
        <text>{{ volumeLabel(output.key) }}<text v-if="volumeTarget[output.key] !== null" class="saving"> · 保存中</text></text>
      </view>
      <!-- #ifdef H5 -->
      <component :is="'input'" type="range" class="audio-volume audio-range" :aria-label="`${output.name}音量`"
        :value="volumeValue(output.key) ?? 100" min="0" max="100" step="1"
        :disabled="!canAdjustVolume(output.key)"
        @input="previewVolume(output.key, Number($event.target.value))"
        @change="changeVolume(output, Number($event.target.value))"
        @pointercancel="volumeDraft[output.key] = null" />
      <!-- #endif -->
      <!-- #ifndef H5 -->
      <slider class="audio-volume" :aria-label="`${output.name}音量`"
        :value="confirmedOrPendingVolume(output.key) ?? 100" :min="0" :max="100" :step="1" :block-size="20"
        :disabled="!canAdjustVolume(output.key)"
        activeColor="#16785b" backgroundColor="#d3e0e6"
        @changing="previewVolume(output.key, $event.detail.value)" @change="changeVolume(output, $event.detail.value)"
        @touchcancel="volumeDraft[output.key] = null" />
      <!-- #endif -->
      <text v-if="output.key === 'speaker' && status?.speaker?.enabled" class="audio-status">
        关闭扬声器后，车载对话和温度语音提醒会静音。
      </text>
      <text v-if="output.key === 'headset' && canControlPlayback && status?.headset" class="audio-status">
        耳机设置从下一次播报生效。
      </text>
    </view>
    <text v-if="status && !canControlPlayback" class="audio-notice">当前账号可以查看音量。调节音量需管理员权限。</text>
    <text v-if="notice" class="audio-notice" :class="{ 'audio-error': noticeError }" role="status">{{ notice }}</text>
  </view>
</template>

<script setup>
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { getDeviceAudioStatus, setDeviceAudio } from '../api/deviceAudio.js'

const props = defineProps({
  active: Boolean,
  canControl: Boolean,
})
const status = ref(null)
const refreshing = ref(false)
const pending = ref('')
const notice = ref('')
const noticeError = ref(false)
const volumeDraft = reactive({ speaker: null, headset: null })
const volumeTarget = reactive({ speaker: null, headset: null })
const volumeQueue = new Map()
const outputs = [
  { key: 'speaker', title: '车载扬声器', name: '扬声器', waiting: '回放硬件未就绪' },
  { key: 'headset', title: 'FreeBuds 耳机播报', name: '耳机', waiting: '耳机通道未连接' },
]
const busy = computed(() => Boolean(pending.value))
const bluetooth = computed(() => status.value?.bluetooth)
const canControlPlayback = computed(() => status.value?.canControlPlayback ?? props.canControl)
const canControlBluetooth = computed(() => status.value?.canControlBluetooth ?? props.canControl)
const canConnect = computed(() => canControlBluetooth.value && props.active && !busy.value && bluetooth.value?.available && bluetooth.value.paired)

const bluetoothLabel = computed(() => {
  if (!bluetooth.value) return '状态未知'
  if (!bluetooth.value.available) return '蓝牙暂不可用'
  if (!bluetooth.value.paired) return '请先在香橙派上配对音频设备'
  const connection = bluetooth.value.connected ? '已连接' : '未连接'
  return bluetooth.value.name ? `${connection} · ${bluetooth.value.name}` : connection
})

function outputLabel(output) {
  const device = status.value?.[output.key]
  if (!device) return '状态未知'
  const setting = device.enabled ? '已启用' : '已关闭'
  return device.ready ? setting : `${setting} · ${output.waiting}`
}

function volumeValue(key) {
  return volumeDraft[key] ?? confirmedOrPendingVolume(key)
}

function confirmedOrPendingVolume(key) {
  const value = volumeTarget[key] ?? status.value?.[key]?.volume
  return Number.isInteger(value) ? value : undefined
}

function canAdjustVolume(key) {
  return props.active && canControlPlayback.value && confirmedOrPendingVolume(key) !== undefined
}

function volumeLabel(key) {
  const volume = volumeValue(key)
  return volume === undefined ? '暂未获取' : `${volume}%`
}

let timer
let viewGeneration = 0
let writeRevision = 0

async function refresh() {
  if (busy.value || refreshing.value || !props.active) return
  const generation = viewGeneration
  const revision = writeRevision
  refreshing.value = true
  try {
    const result = await getDeviceAudioStatus()
    if (generation !== viewGeneration || revision !== writeRevision) return
    status.value = result
    if (noticeError.value) notice.value = ''
    noticeError.value = false
  } catch (error) {
    if (generation !== viewGeneration || revision !== writeRevision) return
    notice.value = error.message || '无法读取车载音频状态'
    noticeError.value = true
  } finally {
    if (generation === viewGeneration) refreshing.value = false
  }
}

async function control(action, settings, success, volumeKey = null) {
  const permitted = action.startsWith('bluetooth.') ? canControlBluetooth.value : canControlPlayback.value
  if (!permitted || busy.value) return
  writeRevision += 1
  pending.value = action
  notice.value = ''
  noticeError.value = false
  try {
    const result = await setDeviceAudio(action, settings)
    status.value = result
    notice.value = success(result)
  } catch (error) {
    const message = error.message || '请稍后重试'
    notice.value = volumeKey ? `音量未保存。${message}` : message
    noticeError.value = true
  } finally {
    if (volumeKey && !volumeQueue.has(volumeKey)) volumeTarget[volumeKey] = null
    pending.value = ''
    saveQueuedVolume()
  }
}

function toggleBluetooth() {
  if (!canConnect.value) return
  const action = bluetooth.value.connected ? 'bluetooth.disconnect' : 'bluetooth.connect'
  control(action, {}, result => result.bluetooth.connected ? '蓝牙已连接' : '蓝牙已断开')
}

function toggleOutput({ key, name }) {
  const device = status.value?.[key]
  if (!props.active || !device) return
  control(`${key}.set`, { enabled: !device.enabled }, result => (
    result[key].enabled ? `${name}播报已开启` : `${name}播报已关闭`
  ))
}

function previewVolume(key, volume) {
  if (canAdjustVolume(key)) volumeDraft[key] = volume
}

function changeVolume({ key, name }, volume) {
  if (canAdjustVolume(key) && volume !== confirmedOrPendingVolume(key)) {
    volumeTarget[key] = volume
    volumeQueue.set(key, { name, volume })
  }
  volumeDraft[key] = null
  saveQueuedVolume()
}

function saveQueuedVolume() {
  if (busy.value || !volumeQueue.size) return
  if (!canControlPlayback.value) {
    for (const key of volumeQueue.keys()) volumeTarget[key] = null
    volumeQueue.clear()
    return
  }
  const [key, { name, volume }] = volumeQueue.entries().next().value
  volumeQueue.delete(key)
  control(`${key}.volume`, { volume }, result => `${name}音量已设为 ${result[key].volume}%`, key)
}

function stopUpdates() {
  clearInterval(timer)
  viewGeneration += 1
  refreshing.value = false
  volumeDraft.speaker = null
  volumeDraft.headset = null
}

watch(() => props.active, active => {
  stopUpdates()
  if (active) {
    refresh()
    timer = setInterval(refresh, 15000)
  }
}, { immediate: true })
onUnmounted(stopUpdates)
</script>

<style scoped>
.audio-panel { background: #fff; border: 1px solid #d6e0e9; border-radius: 18px; padding: 16px; color: #183442; }
.audio-heading, .audio-row, .output-heading, .volume-label { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.audio-title { font-size: 18px; font-weight: 700; }
.audio-row, .audio-output { border-top: 1px solid #eaf0f4; padding-top: 12px; margin-top: 12px; }
.volume-label { margin-top: 12px; font-size: 13px; color: #526b7b; }
.audio-volume { margin: 4px 0 0; min-height: 32px; }
.audio-range { display: block; box-sizing: border-box; width: 100%; padding: 0; accent-color: #16785b; cursor: pointer; }
.audio-range:disabled { cursor: default; }
.saving { color: #607683; }
.audio-description { display: grid; gap: 4px; min-width: 0; }
.audio-label { font-size: 14px; font-weight: 600; }
.audio-status, .audio-notice { color: #526b7b; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.audio-notice { display: block; margin-top: 12px; }
.audio-error { color: #a5432d; }
.audio-panel button { margin: 0; min-height: 36px; padding: 0 12px; font-size: 13px; line-height: 36px; white-space: nowrap; }
.audio-action { background: #e8f4ee; color: #175940; }
.audio-panel button[disabled] { color: #647886; background: #edf1f4; }
</style>
