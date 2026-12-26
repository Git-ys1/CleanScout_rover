import { defineStore } from 'pinia'
import { get } from '../api/http.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../utils/constants.js'

export const useYoloLiveStore = defineStore('yolo-live', {
  state: () => ({ frame: {}, viewers: [], running: false, enabled: false, paused: false, generation: 0, error: '', fps: 0 }),
  actions: {
    open(owner) { if (!this.viewers.includes(owner)) this.viewers.push(owner); this.start() },
    close(owner) {
      this.viewers = this.viewers.filter(item => item !== owner)
      if (!this.viewers.length) { this.generation++; this.frame = {}; this.fps = 0 }
    },
    toggle() {
      this.enabled = !this.enabled
      this.paused = false
      this.generation++
      this.frame = {}; this.error = ''; this.fps = 0
      if (this.enabled) this.start()
    },
    togglePause() {
      if (!this.enabled) return
      this.paused = !this.paused
      this.generation++
      this.error = ''; this.fps = 0
      if (!this.paused) { this.frame = {}; this.start() }
    },
    async start() {
      if (this.running || !this.enabled || this.paused || !this.viewers.length) return
      this.running = true
      const generation = this.generation
      let token = ''
      let revision
      try {
        while (this.viewers.length && this.enabled && !this.paused && generation === this.generation) {
          const current = uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY) || ''
          if (!current) { this.frame = {}; this.error = '请登录查看YOLO实时画面'; break }
          try {
            const value = await get('/yolo/live' + (current === token && revision !== undefined ? `?revision=${revision}` : ''), { auth: true, timeout: 7000 })
            if (generation !== this.generation || !this.enabled || this.paused || !this.viewers.length) break
            if (current !== uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)) { this.frame = {}; token = ''; continue }
            const delta = value.capturedAtMs - (this.frame.capturedAtMs || 0)
            if (delta > 0 && delta < 3000) this.fps = this.fps ? this.fps*0.7 + 1000/delta*0.3 : 1000/delta
            if (!value.fresh) this.fps = 0
            this.frame = value; this.error = ''; token = current; revision = value.revision
          } catch (error) {
            if (generation !== this.generation || !this.enabled || this.paused || !this.viewers.length) break
            this.frame = {}; this.error = '直播连接中断，正在重连：' + error.message
            await new Promise(resolve => setTimeout(resolve, 1500))
          }
        }
      } finally {
        this.running = false
        if (generation !== this.generation && this.enabled && !this.paused && this.viewers.length) this.start()
      }
    },
  },
})
