import { defineStore } from 'pinia'
import { get } from '../api/http.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../utils/constants.js'

export const useThermalStore = defineStore('thermal', {
  state: () => ({ latest: { level: 'fault', error: '正在连接温度监测服务' }, alerts: [], fresh: false, online: false, revision: 0, running: false, notified: '' }),
  getters: {
    hotspotLabel: ({ latest }) => latest.hotspot?.zone ? `热点在热像画面${latest.hotspot.zone}` : '热点方位暂不明确',
    trendLabel: ({ latest }) => {
      const trend = latest.trend
      if (!trend) return latest.hotspot ? '正在收集连续测温数据' : '暂无可判断的升降趋势'
      const period = `近 ${trend.windowSeconds} 秒`
      if (trend.direction === 'stable') return `${period}最高温度平稳`
      const movement = trend.direction === 'rising' ? '升高' : '下降'
      return `${period}最高温度${movement}约 ${Math.abs(trend.deltaC).toFixed(1)}°C`
    },
  },
  actions: {
    async start() {
      if (this.running) return
      this.running = true
      const watchdog = setInterval(() => {
        if (this.fresh && Date.now() - (this.latest.capturedAtMs || 0) > 15000) {
          this.fresh = false
          this.latest = { ...this.latest, level: 'fault', imageBase64: '', error: '温度数据已过期，等待香橙派更新' }
        }
      }, 1000)
      let token = ''
      while (this.running) {
        const current = uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''
        if (!current) {
          token = ''; this.alerts = []; this.latest = { level: 'fault', error: '请登录查看温度监测' }; this.fresh = false
          await new Promise(r => setTimeout(r, 1500)); continue
        }
        try {
          const state = await get(current !== token ? '/thermal/status' : `/thermal/events?revision=${this.revision}`, { auth: true, timeout: 25000 })
          if (current !== uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)) continue
          token = current
          Object.assign(this, state)
          const liveAlert = this.fresh && ['warning', 'danger'].includes(this.latest.level) && this.latest.alertId
          if (liveAlert && this.notified !== liveAlert) {
            this.notified = liveAlert
            uni.showModal({ title: this.latest.level === 'danger' ? '高温风险警报' : '室内测试温度预警',
              content: `最高温度 ${this.latest.maxC.toFixed(1)}°C。${this.hotspotLabel}。${this.trendLabel}。${this.latest.assessment}`, showCancel: false })
          }
        } catch (error) {
          this.fresh = false; this.latest = { level: 'fault', error: '温度监测连接中断：' + error.message }
          await new Promise(r => setTimeout(r, 3000))
        }
      }
      clearInterval(watchdog)
    },
  },
})
