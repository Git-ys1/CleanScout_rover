<template>
  <view class="nav-workbench" id="navigation-workbench">
    <view class="nav-header">
      <view class="nav-heading"><button class="nav-back" @tap="back">‹ 设备概况</button><text class="nav-title">导航工作台</text><text class="nav-version">V-3.0.2</text></view>
      <view class="nav-mode">{{ isLive ? '香橙派实车数据 · 只读' : '模拟数据 · 不控制实车' }}</view>
    </view>
    <view class="nav-body">
      <view class="nav-sidebar">
        <text class="nav-eyebrow">{{ isLive ? '实车导航' : '只读实验室' }}</text>
        <select v-if="devices.length>1" v-model="selectedDevice" class="device-picker" @change="restart"><option v-for="item in devices" :key="item.id" :value="item.id">{{item.mode==='live'?(item.connected?'实车在线 · ':'实车离线 · '):''}}{{item.id}}</option></select>
        <text class="nav-device">{{ device?.name || '未选择设备' }}</text>
        <text class="nav-muted">{{ device?.id || '等待设备授权' }}</text>
        <view class="nav-status" :class="{ live: state === 'live' }" role="status" data-testid="nav-status">● {{ statusText }}</view>
        <text class="nav-muted" data-testid="nav-age">{{ ageText }}</text>
        <view class="nav-divider"></view>
        <text class="nav-eyebrow" data-testid="nav-profile">my.rviz · 9 个图层</text>
        <button v-for="layer in layers" :key="layer.id" class="nav-layer" :aria-pressed="layer.visible" @tap="toggleLayer(layer)"><text :style="{ color: layer.color }">{{ layer.visible ? '●' : '○' }}</text> {{ layer.label }}</button>
        <view class="nav-divider"></view>
        <text class="nav-eyebrow">{{ isLive ? '当前实车地图 · map 坐标' : '合成场景 · map 坐标' }}</text>
        <text class="nav-detail">{{ mapText }}</text>
        <text class="nav-muted">{{ isLive ? '白色为实测激光，红色为定位粒子。A/B 箭头表示保存点位及朝向。' : '非对称墙角；白色扫描应落在固定墙面，红色箭头为模拟定位粒子。' }}</text>
        <text v-if="isLive" class="nav-muted">{{ liveDetail }}</text>
        <text v-if="isLive" class="nav-muted">{{ navigationStatus }}</text>
        <text class="nav-pose">{{ poseText }}</text>
        <view class="nav-credit">基于 Vizanti ROS1<br />原版图层 · CleanScout 中文接入</view>
      </view>
      <view class="nav-main">
        <view class="nav-toolbar">
          <view class="nav-tools"><button :class="{ selected: following }" @tap="toggleFollow" :disabled="!frameUrl">{{ following ? '已跟随机器人' : '跟随机器人' }}</button><button @tap="fit" :disabled="!frameUrl">显示全图</button></view>
          <view v-if="isLive" class="nav-tools"><button disabled title="C 线尚未提供受控初始位姿接口" style="color:#23895b">↗ 设置初始位姿</button><button disabled title="C 线尚未提供受控目标接口" style="color:#c04a4a">↗ 发送导航目标</button></view>
          <view class="nav-tools"><button @tap="showHelp = !showHelp" :aria-expanded="showHelp">使用说明</button><button @tap="restart" :disabled="busy">重新连接</button><button @tap="fullscreen">全屏</button></view>
        </view>
        <view v-if="showHelp" class="nav-help">
          <text>左侧开关图层；地图上方的中文图标打开参数。拖动平移，滚轮缩放；「显示全图」恢复视野。</text>
          <text>地图、激光、路径和坐标变换使用原版 Vizanti ROS1。实车通道缺失的数据会显示缺项，不能下发运动或初始位姿。</text>
          <text v-for="difference in profile.differences.filter(d=>!isLive||!d.includes('合成'))" :key="difference">{{ difference }}</text>
          <text>调整后可在「全局设置 → 恢复默认布局」恢复 my.rviz 显示配置。</text>
          <a href="https://github.com/MoffKalast/vizanti/tree/1eb2d3b158a1aeab445440ec9d90dcdb6b2acafb" target="_blank" rel="noopener noreferrer">查看使用的原版源码 ↗</a>
        </view>
        <view class="nav-viewport">
          <iframe v-if="frameUrl" ref="frame" :src="frameUrl" :title="isLive ? 'Vizanti 实车导航地图' : 'Vizanti 模拟导航地图'" allow="fullscreen" @load="frameLoaded"></iframe>
          <view v-if="!frameUrl" class="nav-empty"><text class="nav-empty-title">{{ statusText }}</text><text>{{ errorText || '正在建立受控的模拟会话…' }}</text><button v-if="!busy" @tap="restart">重新加载</button></view>
          <view v-else-if="state !== 'live'" class="nav-overlay">{{ statusText }} · 当前画面不代表实时状态</view>
          <view class="nav-hint">拖动平移 · 滚轮缩放 · 点击顶部图标设置图层</view>
        </view>
        <view class="nav-footer"><text>{{isLive?'当前只读 · 初始位姿/目标箭头等待车端受控接口':'只读 / 无目标下发 / 无远程停车'}}</text><text>TF：map → odom → base_link → laser</text></view>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { onShow, onHide, onUnload } from '@dcloudio/uni-app'
import { useAuthStore } from '../../stores/auth.js'
import { ensureLoggedIn } from '../../utils/auth-guard.js'
import { profile } from '../../../shared/navigation-profile.mjs'

const auth = useAuthStore()
const devices=ref([]),selectedDevice=ref(''),live=ref(null)
const isLive=computed(()=>device.value?.mode==='live')
const mapText=computed(()=>{const i=live.value?.map?.info;return isLive.value?(i?`${i.width} × ${i.height} 格 · ${i.resolution.toFixed(3)} m/格\n原点 (${i.origin.position.x.toFixed(2)}, ${i.origin.position.y.toFixed(2)}) m`:'等待实车地图'):'分辨率 0.10 m / 格\n原点 (−3, −2) m\n画布 12 × 8 m'})
const liveDetail=computed(()=>{const n=live.value;if(!n)return '等待车端连接';return [n.missing?.length?'缺少：'+n.missing.join('、'):'地图/扫描/TF 已齐',n.lastError||'',n.available?.includes('/particlecloud')?'定位粒子已收到':'等待定位粒子',n.available?.some(t=>t.endsWith('_plan'))?'规划路径已收到':'暂无规划路径（停车无目标时可能正常）','操作箭头等待 C 线控制接口'].filter(Boolean).join(' · ')})
const navigationStatus=computed(()=>{const list=live.value?.navigation||[],labels=['等待执行','执行中','已取消','目标成功','执行失败','被拒绝','取消中','撤回中','已撤回','目标丢失'];return list.length?'导航状态：'+[...new Set(list.map(s=>labels[s.status]||'未知状态'))].join('、'):'导航状态：当前无目标状态记录'})
const frame = ref(null), frameUrl = ref(''), device = ref(null), state = ref('loading'), errorText = ref(''), busy = ref(false)
const following = ref(false), age = ref(null), position = ref(null)
const showHelp = ref(false)
const layers = ref(profile.layers.map(({ id, label, color, visible }) => ({ id, label, color, visible })))
const statusText = computed(() => ({ loading: '正在连接', live: isLive.value?'实车数据在线':'模拟数据在线', incomplete:'等待完整地图 / TF', stale: '数据已过期', disconnected: age.value > 1500 ? '连接已中断 · 数据已过期' : '连接已中断', denied: '没有设备权限', empty: '没有可用设备', error: '无法打开工作台' })[state.value])
const ageText = computed(() => age.value === null ? '尚未收到扫描' : `最近扫描 ${(age.value / 1000).toFixed(1)} 秒前`)
const poseText = computed(() => position.value ? `x ${position.value.x.toFixed(2)} m  ·  y ${position.value.y.toFixed(2)} m` : '等待机器人位姿')
let session = null, generation = 0, timer = null, lastReport = 0, openedAt = 0, visible = false, appliedLayers = false
async function request(path, options = {}) {
  const response = await fetch(`/api/navigation${path}`, { ...options, credentials: 'same-origin',
    headers: { Authorization: `Bearer ${auth.token}`, 'Content-Type': 'application/json', ...options.headers } })
  if (!response.ok) throw Object.assign(new Error('Navigation request failed'), { status: response.status })
  return response.status === 204 ? null : (await response.json()).data
}
function release(old) {
  if (!old) return
  return fetch(`/api/navigation/sessions/${old.id}`, { method: 'DELETE', credentials: 'same-origin', keepalive: true,
    headers: { Authorization: `Bearer ${old.token}` } }).catch(() => {})
}
function send(action, extra = {}) { frame.value?.contentWindow?.postMessage({ source: 'cleanscout-shell', action, ...extra }, location.origin) }
function receive(event) {
  if (event.origin !== location.origin || event.source !== frame.value?.contentWindow || event.data?.source !== 'cleanscout-nav') return
  const data = event.data
  if (data.ready && !appliedLayers) { appliedLayers = true; frameLoaded() }
  lastReport = Date.now(); age.value = data.ageMs; position.value = data.pose
  live.value=data.live||null
  state.value = data.forbidden ? 'denied' : !data.connected ? 'disconnected' : data.ageMs === null ? (Date.now() - openedAt > 3000 ? 'stale' : 'loading') : data.ageMs > 1500 ? 'stale' : 'live'
  if(state.value==='live'&&isLive.value&&(!live.value?.map||!live.value?.tfReady))state.value='incomplete'
}
function stop() {
  generation++
  send('dispose')
  frameUrl.value = ''
  clearInterval(timer); timer = null
  window.removeEventListener('message', receive)
  window.removeEventListener('pagehide', pageHidden)
  const old = session; session = null
  busy.value = false
  return release(old)
}
async function restart() {
  await stop()
  if (!visible) return
  const run = ++generation
  busy.value = true; state.value = 'loading'; errorText.value = ''; age.value = null; lastReport = Date.now(); following.value = false; appliedLayers = false
  try {
    if (!await ensureLoggedIn()) return
    const list = await request('/devices')
    if (run !== generation) return
    devices.value=list;device.value=list.find(d=>d.id===selectedDevice.value)||list.find(d=>d.mode==='live'&&d.connected)||list.find(d=>d.mode==='live')||list[0]||null;selectedDevice.value=device.value?.id||''
    if (!device.value) { state.value = 'empty'; errorText.value = '当前服务未启用模拟设备，或尚未分配设备。'; return }
    const created = await request('/sessions', { method: 'POST', body: JSON.stringify({ deviceId: device.value.id }) })
    const owned = { ...created, token: auth.token }
    if (run !== generation) { await release(owned); return }
    session = owned
    openedAt = Date.now()
    window.addEventListener('message', receive)
    window.addEventListener('pagehide', pageHidden, { once: true })
    frameUrl.value = created.url
    timer = setInterval(() => {
      if (Date.now() - lastReport > 2000 && state.value !== 'denied') {
        state.value = 'stale'
        if (age.value !== null) age.value += 500
      }
    }, 500)
  } catch (e) {
    if (run !== generation) return
    state.value = [401, 403].includes(e.status) ? 'denied' : e instanceof TypeError ? 'disconnected' : 'error'
    errorText.value = [401, 403].includes(e.status) ? '当前登录账号没有这个设备的导航查看权限。' : '会话未建立。恢复服务或网络后点击重新连接。'
  } finally { if (run === generation) busy.value = false }
}
function frameLoaded() { for (const layer of layers.value) send('layer', { id: layer.id, value: layer.visible }) }
function pageHidden() { visible = false; stop() }
function toggleLayer(layer) { layer.visible = !layer.visible; send('layer', { id: layer.id, value: layer.visible }) }
function toggleFollow() { following.value = !following.value; send('follow', { value: following.value }) }
function fit() { following.value = false; send('fit') }
function back() { uni.switchTab({ url: '/pages/index/index' }) }
async function fullscreen() {
  try { if (document.fullscreenElement) await document.exitFullscreen(); else await document.getElementById('navigation-workbench').requestFullscreen() } catch { uni.showToast({ title: '当前浏览器不支持全屏', icon: 'none' }) }
}
onShow(() => { visible = true; restart() })
onHide(() => { visible = false; stop() })
onUnload(() => { visible = false; stop() })
watch(() => auth.token, token => { if (!token) { stop(); state.value = 'denied' } })
</script>

<style scoped>
.device-picker{width:100%;box-sizing:border-box;background:#203448;color:#dbe9f4;border:1px solid #38556d;border-radius:6px;padding:8px;font-size:11px}
/* Scroll the sidebar at short viewport heights; uni-button clips its text if flex shrinks it. */
.nav-sidebar > * { flex-shrink: 0; }
.nav-workbench .nav-sidebar .nav-layer { min-height: 32px; display: flex; align-items: center; }
.nav-toolbar { flex-shrink: 0; }
.nav-help{display:flex;flex-direction:column;gap:6px;padding:14px 20px;background:#21364b;border-bottom:1px solid #354d66;color:#c3d4e3;font-size:12px;line-height:1.8}.nav-help a{color:#8ec9ff;align-self:flex-start}
.nav-workbench{height:100vh;display:flex;flex-direction:column;background:#101c2b;color:#deebf5;font-family:Inter,"Microsoft YaHei",sans-serif;font-size:14px;overflow:hidden}.nav-header{height:68px;padding:0 24px;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #2b3b4e;background:#162436;flex-shrink:0}.nav-heading{display:flex;align-items:center;gap:18px}.nav-title{font-size:22px;font-weight:600;letter-spacing:1px}.nav-version{font-size:12px;color:#9bafc5}.nav-mode{border:1px solid #917236;background:#3b3322;color:#ffcf78;border-radius:6px;padding:7px 12px;font-size:13px}.nav-body{display:flex;flex:1;min-height:0}.nav-sidebar{width:226px;padding:25px 22px;box-sizing:border-box;display:flex;flex-direction:column;gap:10px;background:#142235;overflow:auto;border-right:1px solid #2b3b4e;flex-shrink:0}.nav-eyebrow{font-size:11px;letter-spacing:2px;color:#8fa6bc}.nav-device{font-size:19px;font-weight:600}.nav-muted{font-size:12px;line-height:1.8;color:#93a9be}.nav-status{padding:9px 0;color:#ffbf6d;font-size:13px}.nav-status.live{color:#78ddbb}.nav-divider{height:1px;background:#2a3c50;margin:10px 0;flex-shrink:0}.nav-detail{font-size:13px;line-height:2;color:#c3d4e3}.nav-pose{font-size:12px;color:#9dc3dc;font-variant-numeric:tabular-nums}.nav-credit{margin-top:auto;padding-top:24px;font-size:11px;line-height:1.8;color:#7f96ad}.nav-main{flex:1;min-width:0;display:flex;flex-direction:column}.nav-toolbar{display:flex;align-items:center;justify-content:space-between;padding:10px 16px;border-bottom:1px solid #2b3b4e;background:#172538;gap:8px}.nav-tools{display:flex;gap:8px}.nav-workbench button{background:#22364c;color:#d2e1ef;border:1px solid #354d66;border-radius:5px;font-size:12px;line-height:30px;padding:0 12px;margin:0;white-space:nowrap}.nav-workbench button:after{border:0}.nav-workbench button:hover{background:#304963}.nav-workbench button[disabled]{opacity:.5}.nav-workbench button.selected{color:#85e5c4;border-color:#468d7c;background:#1e403f}.nav-workbench .nav-back{background:transparent;border:0;padding:0;color:#a9bdd1}.nav-workbench .nav-layer{background:transparent;border:0;text-align:left;padding:0;line-height:28px}.nav-layer text{margin-right:9px}.nav-viewport{position:relative;flex:1;min-height:0;background:#101c2b}.nav-viewport iframe{width:100%;height:100%;border:0;display:block}.nav-hint{position:absolute;bottom:18px;left:20px;font-size:11px;color:#a8bacb;background:#101c2bdb;padding:7px 11px;border-radius:5px;pointer-events:none}.nav-footer{height:33px;padding:0 16px;background:#172538;color:#89a0b8;display:flex;align-items:center;justify-content:space-between;font-size:11px;flex-shrink:0}.nav-overlay{position:absolute;top:84px;left:50%;transform:translateX(-50%);background:#553b1cf0;color:#ffda97;padding:12px 22px;border:1px solid #8b6734;border-radius:6px;white-space:nowrap}.nav-empty{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:18px;color:#a9bdd1}.nav-empty-title{font-size:22px;color:#deebf5}@media(max-width:800px){.nav-sidebar{width:172px;padding:18px 12px}.nav-header{padding:0 12px}.nav-heading{gap:8px}.nav-title{font-size:17px}.nav-version{display:none}.nav-mode{font-size:11px;padding:6px}.nav-footer text:last-child{display:none}.nav-toolbar{padding:8px}.nav-tools{gap:4px}.nav-workbench button{padding:0 6px;font-size:11px}}
</style>
