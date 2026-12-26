<template>
  <view class="patrol">
    <view class="wrap">
      <view class="toolbar">
        <view class="identity">
          <PatrolSelect label="选择巡检轮次" :options="roundLabels" :index="roundIndex" @choose="selectRound">
            <view class="round"><text>{{ round ? '第 ' + round.id + ' 轮巡检' : '巡检记录' }}</text><view v-if="rounds.length" class="chevron" /></view>
          </PatrolSelect>
          <text v-if="round" class="date">{{ date(round.started) }}　{{ time(round.started) }} – {{ endLabel }}</text>
        </view>
        <view class="sync">
          <view class="connection" :class="{ online }"><view class="dot" />{{ syncText }}</view>
          <!-- #ifdef H5 -->
          <button class="refresh" @tap="openRecorder">录像</button>
          <!-- #endif -->
          <button class="refresh" :disabled="busy || deleting" @tap="load(true)"><image class="icon" :src="icon('refresh')" />刷新</button>
          <button v-if="round?.ended && data.canDelete" class="delete-round" :disabled="busy || deleting" @tap="confirmDelete()">删除本轮</button>
        </view>
      </view>
      <view v-if="error" class="error">{{ error }}<text v-if="round">，当前显示上次加载的记录</text></view>
      <view v-if="!round" class="card placeholder">
        <image class="empty-icon" :src="icon('chart')" />
        <text class="heading">{{ busy ? '正在读取巡检记录' : error ? '暂时无法读取记录' : '还没有同步到巡检记录' }}</text>
        <text>{{ error ? '请确认已登录，稍后刷新重试。' : '车端采集到的温度、测点和语音回答会自动显示在这里。' }}</text>
      </view>
      <template v-else>
        <view class="card overview">
          <view class="chart-title">
            <view class="heading"><image class="icon" :src="icon('chart')" />温度趋势</view>
            <PatrolSelect label="筛选测点" :options="pointLabels" :index="pointIndex" @choose="selectPoint">
              <view class="point-picker">{{ pointLabels[pointIndex] || '全部测点' }}<view class="chevron" /></view>
            </PatrolSelect>
          </view>
          <view class="metrics">
            <view class="metric">
              <text class="caption">末次温度</text>
              <view class="number" :class="tone(data.latest)">{{ degree(data.latest?.maxC) }}<text class="unit">℃</text></view>
              <text v-if="data.latest" class="small">{{ site(data.latest.point) }} · {{ time(data.latest.captured) }}</text>
            </view>
            <view class="metric">
              <text class="caption">最高温度</text>
              <view class="number">{{ degree(data.stats.peak) }}<text class="unit">℃</text></view>
              <text class="small">共 {{ data.stats.samples }} 次采样</text>
            </view>
            <view class="metric">
              <text class="caption">首次达到预警线</text>
              <view class="number time-value">{{ time(data.stats.firstHot) }}</view>
              <text class="small">{{ data.stats.firstHot ? date(data.stats.firstHot) : '没有越线记录' }}</text>
            </view>
            <view class="metric">
              <text class="caption">复测次数</text>
              <view class="number">{{ data.stats.retests }}<text class="unit">次</text></view>
              <text class="small">{{ point === null ? namedCount + ' 个编号测点' : site(point) }}</text>
            </view>
          </view>
          <view v-if="chart" class="graph">
            <view class="legend">
              <text><text class="key-line" />{{ data.stats.samples > data.series.length ? '分段最高温度' : '采样温度' }}</text>
              <text><text class="key-line dashed" />{{ chart.fixed ? '预警线 ' + chart.warning + '℃' : '当时预警线' }}</text>
            </view>
            <view class="plot">
              <view v-for="(tick,i) in chart.ticks" :key="i" class="grid" :style="{top:i*25+'%'}"><text>{{ tick }}°</text></view>
              <image class="curve" :src="chart.image" mode="scaleToFill" />
              <!-- #ifdef H5 -->
              <view ref="plotArea" class="cursor-hit" @mousemove="track" @tap="track" @mouseleave="hoverIndex = -1" />
              <!-- #endif -->
              <view v-if="hover" class="hair" :style="{left:hover.x+'%'}">
                <view class="mark" :style="{top:hover.y+'%'}" />
                <view class="tooltip" :class="{flip:hover.x>54}">{{ time(hover.at) }}　{{ degree(hover.value) }}℃</view>
              </view>
              <view class="axis"><text v-for="(t,i) in chart.times" :key="i">{{ time(t) }}</text></view>
            </view>
          </view>
          <view v-else class="empty">该测点还没有有效读数</view>
        </view>

        <view class="columns">
          <view class="card records" :class="{ editable:data.canDelete }">
            <view class="section">
              <view class="heading"><image class="icon" :src="icon('list')" />测温明细<text class="count">{{ data.count }}</text></view>
              <view class="switcher">
                <button v-for="option in modes" :key="option.key" :class="{active: !answerId && mode===option.key}" @tap="selectMode(option.key)">{{ option.label }}</button>
              </view>
            </view>
            <view v-if="answerId" class="evidence-note">
              <text>仅显示 {{ time(selectedAnswer?.asked) }} 回答引用的读数</text>
              <button @tap="selectMode('key')">返回明细 ×</button>
            </view>
            <view v-if="!answerId && mode==='points'" class="visit-note">只列编号测点的首测和复测，含自动复测。时间取自传感器采集的那一帧。</view>
            <view class="row header"><text>记录时间</text><text>测点<text class="zone-caption"> / 方位</text></text><text>类型</text><text>温度</text><text>状态</text><text v-if="data.canDelete" class="action-title">操作</text></view>
            <view v-for="r in data.rows" :key="r.id" class="row reading">
              <view><text class="record-time">{{ time(r.captured) }}</text><text class="sub">{{ date(r.captured) }}</text></view>
              <view><text>{{ site(r.point) }}</text><text class="sub">{{ r.zone || '方位不明' }}</text></view>
              <view><text :class="{ retest:r.kind==='retest' }">{{ kinds[r.kind] }}</text><text class="sub">#{{ r.id }}</text></view>
              <view><text class="measure" :class="tone(r)">{{ degree(r.maxC) }}℃</text></view>
              <view><text class="badge" :class="tone(r)">{{ status(r) }}</text><text class="sub">预警 {{ r.warning }}℃</text></view>
              <button v-if="data.canDelete" class="delete-reading" :disabled="busy || deleting" :aria-label="'删除读数 '+r.id" @tap="confirmDelete(r)">删除</button>
            </view>
            <view v-if="!data.rows.length" class="empty">{{ answerId ? '该回答暂无关联读数' : mode==='hot' ? '所选范围没有达到预警线的采样' : mode==='points' ? (point===0 ? '请切换到全部测点或选择编号测点。' : '还没有编号测点的记录。可对爱丽丝说「记录一号测点」。') : '该范围没有记录' }}</view>
            <view v-if="pageCount>1" class="pager">
              <button :disabled="page<=1" @tap="goPage(-1)">上一页</button>
              <text>{{ page }} / {{ pageCount }}</text>
              <button :disabled="page>=pageCount" @tap="goPage(1)">下一页</button>
            </view>
          </view>
          <view class="card replies">
            <view class="section"><view class="heading"><image class="icon" :src="icon('voice')" />语音交接<text class="count">{{ data.answerCount }}</text></view></view>
            <view v-for="a in data.answers" :key="a.id" class="reply" :class="{ selected:a.id === answerId }">
              <view class="reply-head"><text class="intent">{{ intents[a.intent] }}</text><text class="small">问答于 {{ date(a.asked) }} {{ time(a.asked) }}</text></view>
              <text class="quote">{{ a.reply }}</text>
              <text v-if="a.removedCount" class="removed">{{ a.removedCount }} 条引用的读数已从云端删除</text>
              <button v-if="a.evidence" class="proof" @tap="showAnswer(a.id)">{{ answerId===a.id ? '收起依据' : '查看依据 · '+a.evidence.split(',').length+' 条读数' }}<text>›</text></button>
            </view>
            <view v-if="!data.answerCount" class="empty">
              <text>本轮暂无语音交接。<template v-if="!round.ended">可以对爱丽丝说「总结一下刚才的巡检情况」。</template></text>
              <button v-if="roundIndex+1 < rounds.length" class="previous" @tap="selectRound(roundIndex+1)">查看上一轮巡检 ›</button>
            </view>
            <view v-if="answerPages>1" class="pager">
              <button :disabled="answerPage<=1" @tap="goAnswers(-1)">上一页</button>
              <text>{{ answerPage }} / {{ answerPages }}</text>
              <button :disabled="answerPage>=answerPages" @tap="goAnswers(1)">下一页</button>
            </view>
            <view class="footnote">回答按当时的测温记录保存，后续采样不会改写原话。</view>
          </view>
        </view>
        <text class="note">时间为北京时间。状态按采集时的阈值标注，整帧偏高的读数需现场核验。</text>
      </template>
    </view>
    <!-- #ifdef H5 -->
    <H5TabBarFallback current="patrol" />
    <!-- #endif -->
  </view>
</template>

<script setup>
import { computed, ref, onUnmounted } from 'vue'
import { onShow, onHide } from '@dcloudio/uni-app'
import { ensureLoggedIn } from '../../utils/auth-guard.js'
import { get, remove } from '../../api/http.js'
import { AUTH_TOKEN_STORAGE_KEY } from '../../utils/constants.js'
import H5TabBarFallback from '../../components/H5TabBarFallback.vue'
import PatrolSelect from './PatrolSelect.vue'
import { makeChart, icon } from './chart.js'

function openRecorder() {
  uni.navigateTo({ url: '/pages/record/index' })
}

const modes = [{key:'key',label:'关键记录'}, {key:'points',label:'测点记录'}, {key:'all',label:'全部采样'}, {key:'hot',label:'仅超温'}]
const kinds = { first:'首测', sample:'采样', retest:'复测', alert:'越线', clear:'回落' }
const intents = { overview:'异常概况', first:'首次发现', retest:'复测结果', trend:'温度变化', others:'其他测点', summary:'巡检总结', latest:'最新读数', times:'测点时间' }
const data = ref({})
const point = ref(null)
const roundId = ref(null)
const page = ref(1)
const mode = ref('key')
const answerPage = ref(1)
const answerId = ref(null)
const busy = ref(false)
const deleting = ref(false)
const error = ref('')
const hoverIndex = ref(-1)
const plotArea = ref(null)
let pageAnchor = null
const rounds = computed(() => data.value.rounds || [])
const round = computed(() => data.value.round)
const online = computed(() => !error.value && data.value.online)
const autoRefresh = computed(() => page.value===1 && answerPage.value===1 && !answerId.value)
const syncText = computed(() => {
  if (error.value) return '连接中断'
  if (!data.value.rounds) return '连接中'
  if (!online.value) return '离线 · 历史记录'
  if (data.value.syncing) return '补传中'
  if (round.value?.ended) return '历史记录'
  return autoRefresh.value ? '同步中' : '已暂停刷新'
})
const endLabel = computed(() => {
  const { lastCaptured, now } = data.value
  if (round.value.ended) return lastCaptured ? time(lastCaptured) : '已结束'
  if (!online.value || !autoRefresh.value || data.value.syncing) return lastCaptured ? time(lastCaptured) : '暂无采样'
  return lastCaptured && now-lastCaptured <= 30000 ? '进行中' : '等待新采样'
})
const pageCount = computed(() => Math.ceil(data.value.count/data.value.pageSize))
const answerPages = computed(() => Math.ceil(data.value.answerCount/5))
const selectedAnswer = computed(() => data.value.answers?.find(item => item.id===answerId.value))
const roundLabels = computed(() => rounds.value.map(r => '第 '+r.id+' 轮　'+date(r.started)+' '+time(r.started)))
const roundIndex = computed(() => Math.max(0,rounds.value.findIndex(r => r.id===round.value?.id)))
const pointLabels = computed(() => ['全部测点', ...(data.value.points || []).map(site)])
const namedCount = computed(() => data.value.points?.filter(p => p>0).length || 0)
const pointIndex = computed(() => point.value === null ? 0 : data.value.points.indexOf(point.value)+1)
const chart = computed(() => makeChart(data.value.series || []))
const hover = computed(() => chart.value?.coords[hoverIndex.value])
const site = p => p ? p+'号测点' : '未编号'
const degree = n => Number.isFinite(n) ? n.toFixed(2) : '—'
const china = ms => new Date(ms+28800000).toISOString()
const date = ms => ms ? china(ms).slice(0,10).replaceAll('-', '.') : '—'
const time = ms => ms ? china(ms).slice(11,19) : '—'
function tone(row) {
  if (!row) return ''
  return row.maxC >= row.danger ? 'danger' : row.maxC >= row.warning ? 'warning' : 'normal'
}
function status(row) {
  return row.suspect ? '待核验' : ({normal:'未超温',warning:'预警',danger:'高温'})[tone(row)]
}
function track(e) {
  const element = plotArea.value?.$el || plotArea.value
  const box = element?.getBoundingClientRect?.()
  const clientX = e.clientX ?? e.detail?.x ?? e.changedTouches?.[0]?.clientX
  if (!box?.width || !Number.isFinite(clientX) || !chart.value) return
  const pos = (clientX-box.left)/box.width*100
  const points = chart.value.coords
  hoverIndex.value = points.reduce((best,p,i) => Math.abs(p.x-pos) < Math.abs(points[best].x-pos) ? i : best, 0)
}
let timer, version = 0, visible = false, owner = ''
async function load(manual = false) {
  if (!visible || deleting.value || (busy.value && !manual)) return
  const id = ++version
  busy.value = true
  const query = ['mode='+mode.value, 'page='+page.value, 'answerPage='+answerPage.value]
  if (page.value>1 && pageAnchor) query.push('through='+pageAnchor)
  if (roundId.value) query.push('round='+roundId.value)
  if (point.value !== null) query.push('point='+point.value)
  if (answerId.value) query.push('answer='+answerId.value)
  try {
    const result = await get('/thermal/patrol?'+query.join('&'), {auth:true,timeout:8000})
    if (version !== id || owner !== uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)) return
    // Another browser may have removed the last record for this point or page.
    if (point.value !== null && !result.points?.includes(point.value)) {
      point.value = null
      page.value = 1
      return load(true)
    }
    if (page.value>1 && !result.rows?.length) {
      page.value = Math.max(1,Math.ceil(result.count/result.pageSize) || 1)
      return load(true)
    }
    data.value = result
    error.value = ''
  } catch (err) {
    if (version === id && err.code==='PATROL_ROUND_GONE' && roundId.value) {
      resetRound()
      return load(true)
    }
    if (version === id) error.value = err.message || '巡检记录读取失败'
  } finally {
    if (version === id) busy.value = false
  }
}
function resetRound() {
  data.value = {}
  roundId.value = point.value = answerId.value = null
  page.value = answerPage.value = 1
  mode.value = 'key'
  hoverIndex.value = -1
  pageAnchor = null
}
async function confirmDelete(reading = null) {
  const target = round.value
  if (!data.value.canDelete || !target || (!reading && !target.ended) || busy.value || deleting.value) return
  const token = owner
  const label = '第 '+target.id+' 轮 · '+date(reading?.captured || target.started)
  const details = reading
    ? label+' '+time(reading.captured)+'，'+site(reading.point)+'，'+degree(reading.maxC)+'℃（#'+reading.id+'）。仅删除此条云端读数，保留语音回答。'
    : label+'。本轮全部测温记录和语音交接都将从云端删除，包括筛选范围外的数据。'
  deleting.value = true
  let refresh = false
  try {
    const { confirm } = await uni.showModal({
      title:reading ? '删除这条测温记录？' : '删除第 '+target.id+' 轮巡检？',
      content:details+'所有账号都会受到影响。香橙派原始记录保留。',
      cancelText:'取消', confirmText:reading ? '删除' : '删除整轮', confirmColor:'#ba3935',
    })
    if (!confirm || !visible || owner!==token || token!==uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)) return
    const url = '/thermal/patrol/rounds/'+target.id+(reading ? '/readings/'+reading.id : '')
    uni.showLoading({title:'正在删除',mask:true})
    try {
      await remove(url,{ auth:true, timeout:8000 })
    } finally {
      uni.hideLoading()
    }
    if (owner!==token) return
    if (!reading) resetRound()
    else if (answerId.value && data.value.count===1) {
      answerId.value = null
      page.value = 1
    }
    hoverIndex.value = -1
    refresh = true
    uni.showToast({title:reading ? '已删除该条记录' : '已删除本轮巡检',icon:'none'})
  } catch (err) {
    refresh = true
    uni.showToast({ title:err.message || '删除未完成，请刷新核对',icon:'none' })
  } finally {
    deleting.value = false
    if (refresh) load(true)
  }
}
function update() {
  hoverIndex.value = -1
  load(true)
}
function selectRound(index) {
  if (!rounds.value[index]) return
  roundId.value = index ? rounds.value[index].id : null
  answerPage.value = 1
  point.value = null
  selectMode('key')
}
function selectPoint(index) {
  point.value = data.value.points[index-1] ?? null
  selectMode(mode.value)
}
function selectMode(value) {
  if (round.value && !roundId.value && (point.value !== null || value !== 'key')) roundId.value = round.value.id
  mode.value = value
  page.value = 1
  answerId.value = null
  update()
}
function goPage(delta) {
  if (page.value === 1) pageAnchor = data.value.rows[0]?.id
  roundId.value = round.value.id
  page.value += delta
  update()
}
function goAnswers(delta) {
  roundId.value = round.value.id
  answerPage.value += delta
  selectMode(mode.value)
}
function showAnswer(id) {
  answerId.value = answerId.value===id ? null : id
  roundId.value = round.value.id
  page.value = 1
  point.value = null
  update()
  // #ifdef H5
  if (window.innerWidth < 900 && answerId.value) uni.pageScrollTo({selector:'.records',duration:250})
  // #endif
}
function stop() {
  visible = false
  version++
  busy.value = false
  clearInterval(timer)
}
onShow(async () => {
  stop()
  const started = version
  const token = uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)
  if (owner !== token) resetRound()
  if (!await ensureLoggedIn({ next:'patrol' }) || version !== started) return
  owner = uni.getStorageSync(AUTH_TOKEN_STORAGE_KEY)
  visible = true
  load()
  timer = setInterval(() => {
    if (autoRefresh.value) load()
  }, 4000)
})
onHide(stop)
onUnmounted(stop)
</script>

<style scoped>
.patrol { min-height:100vh; box-sizing:border-box; background:#f2f6f8; padding:24px 22px calc(74px + env(safe-area-inset-bottom)); color:#172f40; font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; font-variant-numeric:tabular-nums }
.wrap { max-width:1176px; margin:auto }
button { background:transparent; color:inherit; font:inherit; margin:0; padding:0; border:none; border-radius:8px; cursor:pointer }
button::after { border:none }
button[disabled] { opacity:.45; cursor:default }
.toolbar,.section,.chart-title,.reply-head,.evidence-note,.legend,.pager,.sync,.identity,.refresh,.heading,.round,.point-picker,.connection,.proof { display:flex; align-items:center; gap:9px }
.toolbar,.section,.chart-title,.reply-head,.evidence-note { justify-content:space-between }
.toolbar { margin:0 0 20px; gap:12px }
.round,.point-picker { cursor:pointer }
.round { font-size:23px; line-height:1.4; font-weight:700; letter-spacing:.3px; gap:13px }
.chevron { width:7px; height:7px; border:solid currentColor; border-width:0 1.8px 1.8px 0; transform:rotate(45deg); margin:-4px 3px 0 0 }
.date,.small,.caption,.note,.footnote,.sub,.legend,.axis,.grid text,.pager { color:#617889 }
.identity { gap:20px }
.date { font-size:13px; border-left:1px solid #cedbe1; padding-left:18px }
.sync { gap:16px }
.connection { color:#75848e; font-size:13px; gap:7px }
.connection.online { color:#186755 }
.dot { width:7px; height:7px; background:currentColor; border-radius:50% }
.online .dot { background:#219978; box-shadow:0 0 0 4px #dbeee8 }
.refresh,.point-picker,.pager button { background:#fff; border:1px solid #d6e1e6; border-radius:8px; padding:6px 13px; color:#264e5e; font-size:13px }
.refresh:hover,.pager button:hover,.point-picker:hover { background:#f4f9fa }
.icon { width:20px; height:20px; flex-shrink:0 }
.refresh .icon { width:15px; height:15px }
.point-picker { gap:14px }
.delete-round,.delete-reading { font-size:13px; color:#b53936; white-space:nowrap; line-height:1.6 }
.delete-round { padding:6px 12px; border:1px solid #edcfcc; background:#fff }
.delete-reading { padding:7px 0; width:100% }
.delete-round:hover,.delete-reading:hover { background:#fff1ee }
.removed { display:block; font-size:12px; color:#93601f; margin-bottom:6px }
.action-title { text-align:center }
.editable .row { grid-template-columns:1.12fr 1.2fr .8fr 1.1fr .9fr 48px }
.previous { margin:12px auto 0; padding:4px 14px; background:#edf7f7; color:#126976; font-size:13px }
.card { background:#fff; border:1px solid #dfe7eb; border-radius:16px; box-shadow:0 3px 10px rgba(25,52,63,.025); min-width:0 }
.overview { padding:19px 24px 22px }
.heading { font-size:17px; font-weight:650; color:#173746 }
.metrics { display:grid; grid-template-columns:repeat(4,1fr); margin:20px 0 14px }
.metric { display:flex; flex-direction:column; gap:4px; padding-left:clamp(18px,4vw,60px); border-left:1px solid #e3ebef }
.metric:first-child { padding-left:0; border:0 }
.caption { font-size:13px }
.number { font-size:30px; font-weight:650; line-height:1.26; letter-spacing:-.4px }
.unit { font-size:16px; margin-left:4px; font-weight:500 }
.small { font-size:12px }
.normal { color:#127363 }
.warning { color:#ae5a0c }
.danger { color:#b6312d }
.legend { justify-content:flex-end; gap:18px; font-size:12px; margin:14px 0 18px }
.key-line { display:inline-block; width:18px; margin:0 6px 3px 0; border-top:2px solid #14747b }
.dashed { border-top:2px dashed #db8b31 }
.plot { height:166px; position:relative; margin:0 7px 25px 42px; font-size:12px }
.grid { position:absolute; height:0; left:0; right:0; border-top:1px solid #eaf0f2 }
.grid text { position:absolute; right:calc(100% + 12px); top:-10px }
.axis { position:absolute; top:calc(100% + 9px); left:0; right:0; display:flex; justify-content:space-between }
.curve,.cursor-hit { position:absolute; width:100%; height:100%; top:0; left:0 }
.cursor-hit { cursor:crosshair }
.hair { position:absolute; top:0; bottom:0; border-left:1px solid #71a6ad; pointer-events:none }
.mark { width:8px; height:8px; background:#14747b; border:2px solid #fff; border-radius:50%; position:absolute; transform:translate(-55%,-50%); box-shadow:0 0 0 1px #14747b }
.tooltip { position:absolute; top:0; left:9px; padding:7px 10px; color:white; background:#193e4d; border-radius:6px; white-space:nowrap }
.tooltip.flip { left:auto; right:9px }
.columns { display:grid; grid-template-columns:minmax(0,1.85fr) minmax(292px,1fr); gap:18px; align-items:start; margin:18px 0 }
.section { min-height:36px; padding:16px 20px; gap:8px; flex-wrap:wrap }
.count { background:#edf3f6; border-radius:7px; color:#496678; padding:1px 7px; font-size:12px; font-weight:500 }
.switcher { display:flex; background:#f0f4f6; border-radius:9px; padding:3px }
.switcher button { padding:5px 12px; font-size:13px; color:#526b7c; line-height:1.6; border-radius:6px }
.switcher .active { background:#fff; color:#155867; font-weight:600; box-shadow:0 1px 4px #17394d22 }
.row { display:grid; grid-template-columns:1.12fr 1.2fr .8fr 1.1fr .9fr; column-gap:4px; align-items:center; padding:11px 21px; font-size:14px; border-top:1px solid #eaf0f2 }
.header { background:#f6f9fa; color:#587283; font-size:13px; padding-block:9px }
.record-time { font-weight:600; white-space:nowrap }
.visit-note { padding:0 20px 12px; line-height:1.6; font-size:12px; color:#526b7c }
.reading:hover { background:#f8fbfc }
.measure { font-weight:650; white-space:nowrap }
.sub { display:block; font-size:11px; margin-top:2px }
.retest { font-weight:600; color:#17637c }
.badge { display:inline-block; font-size:12px; border-radius:6px; padding:1px 8px; font-weight:550 }
.badge.normal { background:#e6f5ef }
.badge.warning { background:#fff1d9 }
.badge.danger { background:#ffebe7 }
.reply { padding:18px 20px; border-top:1px solid #e5ecef }
.reply.selected,.evidence-note { background:#edf8f7 }
.intent { color:#1b5567; font-weight:650 }
.quote { display:block; margin:10px 0; font-size:14px; line-height:1.85; color:#344e60 }
.proof,.evidence-note button { font-size:13px; color:#126976; font-weight:600 }
.proof text { font-size:18px; line-height:1 }
.evidence-note { padding:10px 20px; font-size:13px; color:#265969 }
.footnote,.note { display:block; font-size:12px; line-height:1.8 }
.footnote { margin:0 20px 17px; padding-top:12px; border-top:1px dashed #dbe6e9 }
.pager { justify-content:center; border-top:1px solid #eef2f4; padding:14px; gap:18px; font-size:13px }
.empty,.placeholder { padding:32px 20px; color:#617889; text-align:center; line-height:1.9 }
.placeholder { display:flex; flex-direction:column; align-items:center; gap:14px; padding:80px 20px }
.empty-icon { width:38px; height:38px }
.error { margin-bottom:12px; padding:12px; background:#fff3dd; border-radius:10px; color:#91500f }
@media(max-width:900px) {
 .columns { grid-template-columns:minmax(0,1fr) }
 .identity { flex-direction:column; align-items:flex-start; gap:4px }
 .date { padding-left:0; border:0 }
 .number { font-size:25px }
 .metric { padding-left:18px }
}
@media(max-width:610px) {
 .patrol { padding:16px 12px calc(60px + env(safe-area-inset-bottom)) }
 .toolbar { align-items:flex-start; position:relative; margin-bottom:13px }
 .round { font-size:19px }
 .date { font-size:12px }
 .sync { position:absolute; top:0; right:0; gap:12px }
 .delete-round { position:absolute; top:32px; right:0; font-size:12px; padding:2px 9px }
 .toolbar { min-height:57px }
 .date { line-height:26px }
 .connection { font-size:11px }
 .refresh { font-size:12px; padding:4px 8px; gap:4px }
 .card { border-radius:13px }
 .heading { font-size:16px; gap:6px }
 .overview { padding:14px 14px 18px }
 .metrics { grid-template-columns:1fr 1fr; gap:16px 0; margin:16px 0 }
 .metric { gap:3px }
 .metric:nth-child(3) { padding-left:0; border:0 }
 .number { font-size:24px }
 .small { font-size:11px }
 .legend { font-size:11px; margin:20px 0 14px }
 .axis text:nth-child(even) { display:none }
 .plot { height:126px; margin:0 3px 23px 34px; font-size:11px }
 .columns { gap:12px; margin:12px 0 }
 .section,.reply { padding:14px 12px }
 .visit-note { padding:0 12px 12px }
 .switcher { flex:1 0 240px }
 .switcher button { flex:1; padding:6px 3px; font-size:12px }
 .row { padding:10px 10px; font-size:12px; grid-template-columns:1.18fr 1.1fr .68fr 1.04fr .98fr; column-gap:2px }
 .editable .row { grid-template-columns:1.18fr 1.06fr .68fr 1fr 1fr 36px; padding-inline:9px }
 .delete-reading { font-size:12px; padding:9px 0 }
 .header,.sub { font-size:10px }
 .badge { padding:1px 5px; font-size:11px }
 .evidence-note,.evidence-note button { font-size:12px }
 .evidence-note { padding:10px }
 .footnote { margin:0 12px 12px }
}
@media(max-width:375px) {
 .section { flex-direction:column; align-items:stretch }
 .switcher { flex:none; align-items:center }
 .zone-caption { display:none }
 .row { font-size:11px; padding:9px 7px }
 .editable .row { padding-inline:6px; grid-template-columns:1.15fr 1.05fr .68fr 1fr 1fr 30px; column-gap:1px }
 .sub { font-size:9px }
 .small { font-size:10px }
 .sync .refresh .icon { display:none }
}
</style>
