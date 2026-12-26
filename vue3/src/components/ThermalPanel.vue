<template>
  <view class="thermal-card" :class="[store.fresh ? store.latest.level : 'fault', { compact }]">
    <view class="thermal-head"><text class="thermal-title">实验室温度预警</text><text>{{ label }}</text><button v-if="compact" @tap="expanded = !expanded">{{ expanded ? '收起' : '展开' }}</button></view>
    <button v-if="!compact" class="patrol-link" @tap="openPatrol">查看巡检记录 ›</button>
    <text class="thermal-note">室内测试模式 · 预警 {{ store.latest.warningC || 30 }}°C · 高温风险 {{ store.latest.dangerC || 45 }}°C</text>
    <template v-if="store.fresh">
      <view class="thermal-stats"><text class="thermal-max">{{ store.latest.maxC.toFixed(1) }}°C</text><text>最高温度 · 平均 {{ store.latest.meanC.toFixed(1) }}°C</text></view>
      <view class="thermal-observations">
        <text>{{ store.hotspotLabel }}</text>
        <text :class="{ 'rising-temperature': store.latest.trend?.direction === 'rising' }">{{ store.trendLabel }}</text>
      </view>
      <image v-if="!compact || expanded" class="thermal-image" :src="'data:image/jpeg;base64,' + store.latest.imageBase64" mode="widthFix" @tap="preview" />
      <text v-if="!compact || expanded" class="thermal-note">{{ store.latest.assessment }}</text>
      <text v-if="!compact || expanded" class="thermal-note">采集：{{ new Date(store.latest.capturedAt).toLocaleString() }} · 原始分辨率 32×24</text>
    </template>
    <text v-else class="thermal-error">{{ store.latest.error || '传感器离线，不能判断当前温度' }}</text>
    <text v-if="!compact || expanded" class="thermal-note">异常自动上报，无需发送消息；对话输入“温度检测”可获取当前热像与温度。</text>
    <view v-if="store.alerts.length && (!compact || expanded)" class="thermal-history">
      <text class="thermal-title">最近报警记录</text>
      <view v-for="item in store.alerts.slice(0, 5)" :key="item.alertId" class="thermal-event">
        <text>{{ new Date(item.capturedAt).toLocaleString() }} · {{ item.maxC.toFixed(1) }}°C · {{ item.level === 'danger' ? '高温风险' : '测试预警' }} · 当时阈值 {{ item.level === 'danger' ? item.dangerC : item.warningC }}°C<text v-if="item.hotspot"> · 热像{{ item.hotspot.zone }}</text></text>
      </view>
    </view>
  </view>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useThermalStore } from '../stores/thermal.js'
const store = useThermalStore()
defineProps({ compact: { type: Boolean, default: false } })
const expanded = ref(false)
function openPatrol() {
  uni.switchTab({ url: '/pages/patrol/index' })
}
const label = computed(() => !store.fresh ? '采集不可用' : ({ normal: '监测中', warning: '温度超限', danger: '高温风险' }[store.latest.level]))
function preview() { uni.previewImage({ urls: ['data:image/jpeg;base64,' + store.latest.imageBase64] }) }
</script>
<style scoped>
.thermal-card { margin: 20rpx 0; padding: 26rpx; border: 2rpx solid #9dbbb0; border-radius: 24rpx; background: #f4faf8; color: #153d39; }
.thermal-card.warning,.thermal-card.danger { border-color: #d54b37; background: #fff0e9; color: #912719; }
.thermal-card.fault { border-color: #c4b392; background: #faf6ec; color: #75581f; }
.thermal-card.compact { flex: 0 0 auto; box-sizing: border-box; width: 100%; max-width: 980px; max-height: 28vh; overflow-y: auto; margin: 0 auto; padding: 12px 16px; border-radius: 0; }
.compact .thermal-title { font-size: 15px; }
.compact .thermal-note,.compact .thermal-error { font-size: 12px; margin-top: 4px; }
.compact .thermal-max { font-size: 26px; }
.compact .thermal-stats { margin-top: 4px; }
.thermal-head button { margin: 0; padding: 0 8px; font-size: 12px; line-height: 24px; }
.patrol-link { background: transparent; margin: 8px 0 0; padding: 0; text-align: left; color: inherit; font-size: 15px; line-height: 28px; font-weight: 600; }
.patrol-link::after { border: 0; }
.thermal-head { display: flex; justify-content: space-between; gap: 20rpx; }
.thermal-title { font-size: 30rpx; font-weight: 700; }
.thermal-note,.thermal-error { display: block; margin-top: 14rpx; font-size: 24rpx; line-height: 1.6; }
.thermal-error { font-weight: 600; }
.thermal-stats { display: flex; align-items: baseline; gap: 20rpx; margin-top: 20rpx; flex-wrap: wrap; }
.thermal-observations { display: grid; gap: 4rpx; margin-top: 12rpx; font-size: 24rpx; }
.compact .thermal-observations { font-size: 12px; }
.rising-temperature { font-weight: 700; }
.thermal-max { font-size: 60rpx; font-weight: 700; }
.thermal-image { display: block; width: 100%; max-width: 640px; margin-top: 16rpx; border-radius: 12rpx; }
.thermal-history { margin-top: 22rpx; padding-top: 16rpx; border-top: 1rpx solid #d7b9aa; }
.thermal-event { font-size: 23rpx; margin-top: 12rpx; }
</style>
