<template>
  <view class="record-page">
    <view class="layout">
      <view class="top">
        <button class="back" @tap="goBack">‹　巡检记录</button>
        <text class="heading">巡检录像</text>
        <text class="badge" :class="{offline:!online}">{{ online ? '●  实车已连接' : '○  等待同步' }}</text>
      </view>
      <view class="body">
        <view class="main">
          <view id="record-stage" class="stage" />
          <view class="controls">
            <button v-if="!recording" class="start" :disabled="!ready || working" @tap="start">{{ working ? '准备中…' : '开始录制 '+mode+' 段' }}</button>
            <button v-else class="stop" @tap="stop">■　停止并保存</button>
            <text class="elapsed">{{ elapsed }}</text>
            <button class="mic" :disabled="recording || working" :aria-pressed="mic" @tap="mic=!mic">{{ mic?'电脑麦克风已选':'添加麦克风原声' }}　{{ mic ? '✓' : '＋' }}</button>
          </view>
          <view class="footnote">只录上方画面，保存到这台电脑。{{ mic?'浏览器将申请麦克风权限，请先确认能录到现场声音。':'当前为无声录屏，建议用手机另拍现场，保留扬声器原声。' }}录制中请保持本页在前台。</view>
          <view v-if="notice || !ready" class="notice" role="status">{{ notice || reason }}</view>
          <view v-for="clip in clips" :key="clip.url" class="clip">
            <text>{{ clip.name }}　{{ clip.length }}</text>
            <button @tap="download(clip)">再次下载</button>
          </view>
        </view>
        <view class="sidebar">
          <view class="tabs">
            <button v-for="item in ['A','B']" :key="item" :disabled="recording || working" :class="{chosen:item===mode}" @tap="select(item)">{{ item==='A' ? 'A  温度预警' : 'B  巡检交接' }}</button>
          </view>
          <view class="label">现场口令</view>
          <template v-if="mode==='A'">
            <view class="phrase">“开始巡检二号测点”</view>
            <view class="note">先等画面显示正常，再说一次口令，开始新一轮。听到首测时间和温度后开始录制。</view>
            <view class="note">用密封温水容器模拟热源，和电路保持距离。温度达到测试预警线后，录下原声，等播报结束。</view>
            <view class="phrase">“再测一次”</view>
            <view class="note">保持朝向。听完复测后保存 A 段，切换到 B 段。不要重新开始巡检。</view>
          </template>
          <template v-else>
            <view class="note">核对两次记录的时间，点开始录制。每次等爱丽丝回答完再追问。</view>
            <view class="phrase">“二号测点第一次测温是什么时候？多少度？”</view>
            <view class="phrase">“后来又测了吗？变化了多少？”</view>
            <view class="phrase">“中间一直在升温吗？”</view>
            <view class="note">底部显示车端同步的回答文本。请用现场录音核对实际播报。</view>
          </template>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup>
import {computed, ref, shallowRef, onMounted, onUnmounted} from 'vue'
import {onHide,onShow} from '@dcloudio/uni-app'
import {get} from '../../api/http.js'
import {ensureLoggedIn} from '../../utils/auth-guard.js'
import {AUTH_TOKEN_STORAGE_KEY} from '../../utils/constants.js'
import {useThermalStore} from '../../stores/thermal.js'
import {clock,date,draw} from './frame.js'

const store=useThermalStore()
const mode=ref('A'), mic=ref(false), recording=ref(false), working=ref(false)
const notice=ref(''), elapsed=ref('00:00'), clips=ref([])
const patrol=shallowRef(null), online=ref(false), first=shallowRef(null), last=shallowRef(null)
const answer=computed(()=>patrol.value?.answers?.find(a=>a.point===2 && !a.removedCount && a.evidence))
const reason=computed(()=>{
  const r=patrol.value?.round
  if(!online.value) return '等待车载巡检记录同步。'
  if(!r || !first.value) return '等待本轮二号测点的首测记录。'
  if(mode.value==='B') return last.value ? '' : '尚未收到复测记录，请对着车说「再测一次」。'
  if(r.ended || r.point!==2) return '当前没有在巡检二号测点。'
  if(!store.fresh || !store.latest?.imageBase64) return '等待新的热像画面。'
  return ''
})
const ready=computed(()=>!reason.value)
let canvas, ctx, timer, polling, active=false, owner='', generation=0
let history=[], image=null, loadingAt=0, recorder, started=0, session, lastModeRound, crossing=null
const duration=ms=>[Math.floor(ms/60000),Math.floor(ms/1000)%60].map(n=>String(n).padStart(2,'0')).join(':')
const token=()=>uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)||''
function select(item) {
  mode.value=item
  notice.value=''
  elapsed.value='00:00'
  paint()
}
function goBack() {
  if(recording.value || working.value) { notice.value='请先停止并保存本段。'; return }
  uni.switchTab({url:'/pages/patrol/index'})
}
function paint(){
  if(!ctx || !active) return
  if(!owner || token()!==owner) { hide(); return }
  const t=store.fresh && store.latest?.imageBase64 ? store.latest : null
  if(!t) { image=null; loadingAt=0; history=[] }
  if(t && loadingAt!==t.capturedAtMs) {
    loadingAt=t.capturedAtMs
    const frame=new Image()
    image=null
    frame.onload=()=>{ if(active && loadingAt===t.capturedAtMs) image=frame }
    frame.src='data:image/jpeg;base64,'+t.imageBase64
    history=history.filter(p=>p.capturedAtMs>t.capturedAtMs-60000 && p.capturedAtMs<t.capturedAtMs)
    history.push({capturedAtMs:t.capturedAtMs,maxC:t.maxC})
  }
  if(recording.value && mode.value==='A' && !crossing && online.value && t && t.maxC>=t.warningC &&
     t.capturedAtMs>=first.value?.captured && ['warning','danger'].includes(t.level)) {
    crossing={time:t.capturedAtMs, max:t.maxC}
  }
  draw(ctx,{mode:mode.value,thermal:t,image,patrol:patrol.value,first:first.value,last:last.value,crossing,
    answer:answer.value,connected:online.value,history})
  if(recording.value) elapsed.value=duration(performance.now()-started)
}
async function load(v){
  const read=query=>get('/thermal/patrol?point=2&mode=points'+query,{auth:true,timeout:5000})
  try {
    const data=await read('')
    let initial=data.rows?.find(r=>r.kind==='first')
    if(!initial && data.count>data.pageSize) {
      const earliest=await read('&round='+data.round.id+'&through='+data.rows[0].id+'&page='+Math.ceil(data.count/data.pageSize))
      initial=earliest.rows?.find(r=>r.kind==='first')
    }
    if(v!==generation || !active || owner!==token()) return
    const key=data.round?.id+'-'+data.round?.point
    if(lastModeRound!==key) {
      if(recording.value) stop('巡检轮次或测点改变，上一段已停止。')
      crossing=null
      history=[]
      loadingAt=0
      lastModeRound=key
    }
    patrol.value=data
    online.value=!!data.online && !data.syncing
    first.value=initial
    last.value=data.rows?.find(r=>r.kind==='retest')
    paint()
  } catch {
    if(v===generation) online.value=false
  } finally {
    if(active && v===generation) polling=setTimeout(()=>load(v),1200)
  }
}
function download(clip){
  const link=document.createElement('a')
  link.href=clip.url
  link.download=clip.name
  link.click()
}
function closeStream(stream){ stream?.getTracks().forEach(t=>t.stop()) }
async function start(){
  if(!ready.value || working.value || recording.value) return
  const v=generation, key=lastModeRound
  working.value=true
  notice.value=''
  let audio, stream
  try {
    if(!canvas.captureStream || !window.MediaRecorder) throw new Error('请用新版 Edge 或 Chrome 打开本页。')
    if(mic.value) audio=await navigator.mediaDevices.getUserMedia({audio:true,video:false})
    if(!active || v!==generation || !ready.value || key!==lastModeRound) throw new Error('巡检状态已改变，请重新开始。')
    stream=canvas.captureStream(12)
    for(const track of audio?.getAudioTracks()||[]) stream.addTrack(track)
    // Prefer H.264 with AAC for presentation software. Some browsers default to VP9 in MP4.
    const mp4=mic.value?'video/mp4;codecs=avc1.42001f,mp4a.40.2':'video/mp4;codecs=avc1.42001f'
    const types=[mp4,'video/mp4',mic.value?'video/webm;codecs=vp8,opus':'video/webm;codecs=vp8','video/webm']
    let rec
    for(const mimeType of types) {
      if(!MediaRecorder.isTypeSupported(mimeType)) continue
      try {
        rec=new MediaRecorder(stream,{mimeType,videoBitsPerSecond:3200000})
        rec.start(1000)
        break
      } catch { rec=null }
    }
    if(!rec) throw new Error('当前浏览器无法启动视频编码，请换用新版 Edge 或 Chrome。')
    const chunks=[], now=Date.now()
    const base='巡检'+patrol.value.round.id+'-B点-片段'+mode.value+'-'+date(now)+'-'+clock(now).replace(/:/g,'')
    rec.ondataavailable=e=>{if(e.data.size) chunks.push(e.data)}
    rec.onerror=()=>stop('录制出现异常，请核对下载文件。')
    rec.onstop=()=>{
      closeStream(stream)
      recording.value=working.value=false
      recorder=null
      session=null
      if(!chunks.length) { notice.value='没有录到有效画面。'; return }
      const type=chunks[0].type||rec.mimeType
      const clip={name:base+(type.startsWith('video/mp4')?'.mp4':'.webm'),length:elapsed.value,
        url:URL.createObjectURL(new Blob(chunks,{type}))}
      clips.value.unshift(clip)
      download(clip)
      if(!notice.value) notice.value='已请求下载，请在浏览器下载列表确认文件。'
    }
    crossing=null
    session=stream
    recorder=rec
    started=performance.now()
    recording.value=true
    paint()
  } catch(e) {
    closeStream(audio)
    closeStream(stream)
    notice.value=e.name==='NotAllowedError'?'未获得麦克风权限，可以关闭录音后重试。':e.message
  } finally { working.value=false }
}
function stop(message){
  if(typeof message==='string') notice.value=message
  if(recorder?.state==='recording') {
    working.value=true
    elapsed.value=duration(performance.now()-started)
    recorder.stop()
  }
}
function hide(){
  generation++
  active=false
  clearInterval(timer)
  clearTimeout(polling)
  if(recording.value) stop('已离开录制页面，录像停止。')
  closeStream(session)
  ctx?.clearRect(0,0,1280,720)
  online.value=false
  history=[]
  crossing=null
  loadingAt=0
  image=null
  first.value=last.value=patrol.value=null
}
function background(){ if(document.hidden && recording.value) stop('已切至后台，录像停止。') }
function closing(e){ if(recording.value || working.value){ e.preventDefault(); e.returnValue='' } }
onMounted(()=>{
  canvas=document.createElement('canvas')
  canvas.width=1280
  canvas.height=720
  canvas.style.cssText='width:100%;display:block;aspect-ratio:16/9'
  ctx=canvas.getContext('2d',{alpha:false})
  document.getElementById('record-stage').appendChild(canvas)
  document.addEventListener('visibilitychange',background)
  window.addEventListener('beforeunload',closing)
})
onShow(async()=>{
  hide()
  const v=generation
  if(!await ensureLoggedIn({next:'record'}) || v!==generation) return
  owner=token()
  active=true
  load(v)
  timer=setInterval(paint,100)
})
onHide(hide)
onUnmounted(()=>{
  hide()
  document.removeEventListener('visibilitychange',background)
  window.removeEventListener('beforeunload',closing)
  clips.value.forEach(c=>URL.revokeObjectURL(c.url))
})
</script>
<style scoped>
.record-page{background:#edf3f5;color:#142f42;min-height:100vh;padding:0 24px 40px;box-sizing:border-box;font:16px/1.6 'Microsoft YaHei',sans-serif}
.layout{max-width:1390px;margin:auto}
.top,.controls,.tabs,.clip{display:flex;align-items:center;gap:14px}
.top{padding:20px 0}
.heading{font-size:23px;font-weight:700}
.badge{color:#00796e;margin-left:auto;font-size:15px}
.offline,.notice{color:#ac441e}
.body{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:22px;align-items:start}
.stage{border-radius:16px;overflow:hidden;aspect-ratio:16/9;box-shadow:0 3px 12px #142f4215}
.sidebar,.controls,.clip{background:white;border-radius:16px;padding:18px 22px}
.controls,.clip{margin:16px 0;flex-wrap:wrap}
button{background:#e8f1f2;font-size:16px;color:#145661;border-radius:10px;margin:0;padding:0 18px;line-height:44px}
button::after{border:0}
button[disabled]{opacity:.58}
button.chosen,button.start{background:#006f65;color:white}
button.back{padding:0 12px;background:white}
button.stop{color:white;background:#b13d20}
.mic,.clip button{margin-left:auto}
.mic[aria-pressed=true]{color:#006c55;background:#cbf4df}
.elapsed{font-variant-numeric:tabular-nums;font-size:18px}
.tabs{gap:6px}
.tabs button{flex:1;padding:0 6px;font-size:15px}
.label,.phrase{font-size:19px;font-weight:600;margin-top:21px}
.label,.footnote,.note{color:#506c7d;font-size:15px}
.phrase{color:#075b60}
.note,.notice{margin-top:10px}
.clip{font-size:14px;overflow-wrap:anywhere}
@media(max-width:930px){.body{grid-template-columns:1fr}.record-page{padding:0 12px 32px}.top{gap:8px}.heading{font-size:18px}.controls{padding:12px;gap:8px}.badge{font-size:12px}button{font-size:14px;padding:0 10px}.sidebar{padding:14px}}
</style>
