<template>
  <view class="live-card" :class="{ compact }">
    <view class="live-heading">
      <text class="live-title">YOLO 实时画面</text>
      <text class="live-state" :class="{ active: fresh && live.enabled && !live.paused }">{{ !live.enabled ? '已关闭' : live.paused ? '已暂停' : fresh ? '● 实时' : '等待画面' }}</text>
      <view class="live-controls">
        <button :disabled="!live.enabled" :aria-label="live.paused ? '继续YOLO直播' : '暂停YOLO直播'" @tap="live.togglePause()">{{ live.paused ? '继续' : '暂停' }}</button>
        <button :class="{ 'live-open': !live.enabled }" :aria-label="live.enabled ? '关闭YOLO直播' : '开启YOLO直播'" @tap="live.toggle()">{{ live.enabled ? '关闭直播' : '开启直播' }}</button>
      </view>
    </view>
    <text v-if="!live.enabled" class="live-closed">直播默认关闭，点击“开启直播”查看实时画面。温度监测与报警继续运行。</text>
    <view v-if="live.enabled" class="live-screen">
      <image v-if="fresh || (live.paused && live.frame.imageBase64)" :src="'data:image/jpeg;base64,' + live.frame.imageBase64" class="live-image" mode="aspectFit" @tap="preview" />
      <view v-else class="live-empty"><text>{{ live.paused ? '已暂停，点击“继续”获取实时画面' : live.error || live.frame.error || '正在连接香橙派YOLO…' }}</text><text>识别画面会自动更新，无需发送消息</text></view>
      <text v-if="live.paused && live.frame.imageBase64" class="live-paused">已暂停 · 定格画面</text>
    </view>
    <view v-if="live.enabled" class="live-footer"><text>{{ live.paused ? '已暂停更新，点击“继续”恢复直播' : fresh ? `接收约 ${Math.min(4, live.fps || 0).toFixed(1)} 帧/秒 · 输出后 ${(age/1000).toFixed(1)}秒` : '连续JPEG预览 · 最高4帧/秒' }}</text><text v-if="live.frame.capturedAtMs">画面输出 {{ new Date(live.frame.capturedAtMs).toLocaleTimeString() }}</text></view>
  </view>
</template>
<script setup>
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { useYoloLiveStore } from '../stores/yoloLive.js'
defineProps({ compact: { type: Boolean, default: false } })
const live = useYoloLiveStore()
const now = ref(Date.now())
const age = computed(() => Math.max(0, now.value - (live.frame.capturedAtMs || 0)))
const fresh = computed(() => live.frame.fresh && age.value <= 4000 && Boolean(live.frame.imageBase64))
let timer
onMounted(() => { timer = setInterval(() => { now.value = Date.now() }, 250) })
onUnmounted(() => clearInterval(timer))
function preview() { if (live.frame.imageBase64) uni.previewImage({ urls: ['data:image/jpeg;base64,' + live.frame.imageBase64] }) }
</script>
<style scoped>
.live-card { border: 1px solid #d6e0e9; background: #fff; border-radius: 18px; padding: 16px; margin: 16px 0; color: #183442; }
.live-heading,.live-footer { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.live-title { font-size: 18px; font-weight: 700; }
.live-state { font-size: 12px; color: #896337; }
.live-state.active { color: #178454; }
.live-controls { display: flex; gap: 6px; margin-left: auto; }
.live-heading button { margin: 0; padding: 0 12px; font-size: 12px; line-height: 28px; }
.live-screen { position: relative; margin-top: 12px; background: #0e1825; border-radius: 12px; overflow: hidden; }
.live-image { display: block; width: 100%; height: 420px; max-height: 55vh; }
.live-empty { min-height: 220px; display: flex; justify-content: center; align-items: center; flex-direction: column; gap: 12px; color: #c2d2e0; font-size: 14px; padding: 20px; text-align: center; }
.live-footer { justify-content: space-between; color: #687f90; margin-top: 10px; font-size: 12px; }
.live-closed { display: block; color: #687f90; font-size: 12px; line-height: 1.7; margin-top: 10px; }
.live-heading button.live-open { background: #16785b; color: white; }
.live-paused { position: absolute; top: 10px; right: 10px; background: #000b; color: white; padding: 4px 10px; border-radius: 6px; font-size: 12px; }
.compact { flex: 0 0 auto; width: 100%; max-width: 980px; box-sizing: border-box; margin: 0 auto; border-radius: 0; padding: 8px 16px; }
.compact .live-title { font-size: 15px; }
.compact .live-screen { margin-top: 6px; }
.compact .live-image { height: 140px; max-height: 20vh; }
.compact .live-empty { min-height: 65px; padding: 8px; font-size: 12px; gap: 4px; }
.compact .live-footer { margin-top: 4px; font-size: 11px; }
@media(max-width: 480px) { .live-image { height: 260px; } .live-card { padding: 12px; } .compact { padding: 6px 10px; } }
</style>
