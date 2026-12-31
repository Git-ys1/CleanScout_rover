<template>
  <!-- Existing multi-device chat outside the local Agent profile. -->
  <WorkbenchShell current="chat">
  <view class="chat-page v-page">
    <view v-show="showDevices" class="chat-devices"><ThermalPanel compact /><YoloLivePanel compact /><PhotoPanel compact :active="photosActive" /></view>
    <view class="page-header v-card">
      <view class="header-main">
        <view>
          <text class="page-kicker">工作空间 / 对话</text><text class="page-title">智能助手</text>
        </view>
        <view class="transport-row"><button class="detail-toggle" @tap="showDevices = !showDevices">{{ showDevices ? '收起设备' : '设备面板' }}</button>
          <StatusBadge :value="transport.mode" />
          <StatusBadge :value="transport.status" />
          <button class="detail-toggle" @tap="showDetails = !showDetails">{{ showDetails ? '收起' : '详情' }}</button>
        </view>
      </view>
      <view v-if="showDetails || transport.status === 'error' || transport.fallback" class="transport-banner" :class="{ warn: transport.fallback, error: transport.status === 'error' }">
        <text class="transport-label">{{ transportBannerText }}</text>
      </view>
      <view v-if="showDetails && transport.mode === 'orangepi'" class="agent-meta">
        <text>设备：{{ transport.deviceId || 'cleanscout-001' }}</text>
        <text>Agent：{{ transport.agentId || 'orangepi-rk3588-main' }}</text>
        <text>{{ transport.agentOnline ? 'Agent 在线' : 'Agent 离线' }}</text>
        <text>{{ transport.yoloReachable ? 'YOLO 实时画面正常' : 'YOLO 画面不可用' }}</text>
        <text>{{ transport.modelReady ? '模型已就绪' : '模型未就绪' }}</text>
        <text>{{ streamingModeText }}</text>
        <text v-if="transport.pendingRequests">处理中：{{ transport.pendingRequests }}</text>
      </view>
      <view v-else-if="showDetails && transport.mode === 'openclaw'" class="agent-meta">
        <text>设备：{{ transport.deviceId || 'cleanscout-001' }}</text>
        <text>Worker：{{ transport.agentId || 'pc-yusu-main' }}</text>
        <text>{{ transport.pcWorkerOnline ? 'Worker 在线' : 'Worker 离线' }}</text>
        <text>{{ streamingModeText }}</text>
        <text v-if="transport.pendingRequests">处理中：{{ transport.pendingRequests }}</text>
      </view>
      <view v-else-if="showDetails" class="agent-meta"><text v-if="transport.model">模型：{{ transport.model }}</text><text>{{ streamingModeText }}</text></view>
    </view>

    <scroll-view
      class="chat-list"
      scroll-y
      :scroll-into-view="scrollAnchorId"
      @scroll="trackScroll"
    >
      <view v-if="!messages.length" class="empty-chat"><view class="assistant-emblem">C</view><text class="empty-title">有什么需要我帮你？</text><text class="empty-description">了解设备状态，讨论巡检任务，或上传一张图片。</text><view class="empty-suggestions"><button v-for="item in suggestions.slice(0, 3)" :key="item" @tap="applySuggestion(item)">{{ item }} <text>↗</text></button></view></view>
      <view
        v-for="message in messages"
        :key="message.id"
        class="message-row"
        :class="[message.kind]"
      >
        <view v-if="message.kind === 'system'" class="system-message">
          <text class="system-message-text">{{ message.displayText || message.content }}</text>
        </view>

        <view v-else class="bubble-shell" :class="message.kind">
          <view class="bubble-card" :class="message.kind">
            <text class="bubble-role">{{ message.kind === 'user' ? '你' : 'CleanScout 助手' }}</text>
            <image
              v-if="message.type === 'image' && message.imageUrl"
              class="bubble-image"
              :src="message.imageUrl"
              mode="widthFix"
              @tap="previewImage(message.imageUrl)"
            />
            <MessageContent class="bubble-text" :content="message.displayText || message.content" />
            <text v-if="message.imageError" class="chat-error">{{ message.imageError }}</text>
            <text v-if="message.type === 'image'" class="bubble-image-name">{{ message.imageName || message.content }}</text>
            <text v-if="message.streaming" class="bubble-streaming">● 正在输出</text><text v-if="message.incomplete" class="chat-error">回复未完成 · 未作为完整记录保存</text>
            <text class="bubble-time">{{ formatDate(message.createdAt) }}</text>
          </view>
        </view>
      </view>
      <view :id="scrollAnchorId" class="scroll-anchor"></view>
    </scroll-view>

    <view class="composer-card">
      <view v-if="showTools" class="suggestion-row">
        <button
          v-for="item in suggestions"
          :key="item"
          class="suggestion-chip v-pressable"
          :disabled="sending || voiceBusy"
          @tap="applySuggestion(item)"
        >
          {{ item }}
        </button>
      </view>

      <view v-if="showTools || voiceChatEnabled || voiceBusy" class="voice-meta-row">
        <view class="voice-meta-left">
          <StatusBadge :value="voiceBadgeValue" />
          <StatusBadge :value="asrBadgeValue" />
        </view>
        <text class="voice-meta-text">{{ voiceHintText }}</text>
      </view>
      <text v-if="voiceDebugMessage" class="chat-notice" role="status">{{ voiceDebugMessage }}</text>

      <view v-if="pendingImage" class="pending-image-row">
        <image class="pending-image" :src="pendingImage" mode="aspectFit" @tap="previewImage(pendingImage)" />
        <button :disabled="sending || voiceBusy" @tap="chatStore.setImage('')">移除图片</button>
      </view>
      <text v-if="sending" class="chat-notice" role="status">{{ streamNotice }}</text>
      <text v-if="errorText" class="chat-error" role="alert">{{ errorText }}</text>
      <view class="input-row">
      <button class="tool-toggle" :aria-label="showTools ? '收起工具' : '图片和语音工具'" @tap="showTools = !showTools">{{ showTools ? '−' : '+' }}</button>
      <textarea
        v-model="draftText"
        class="composer-input"
        maxlength="12000"
        :disabled="sending || voiceBusy"
        placeholder="输入问题，Enter 发送，Shift + Enter 换行"
        @keydown="composerKeydown"
      />
      <button v-if="sending" class="composer-button cancel" @tap="chatStore.cancelSend()">停止等待</button><button v-else class="composer-button" :disabled="voiceBusy || (!draftText.trim() && !pendingImage)" @tap="handleSend">{{ errorText ? '重试' : '发送 ↑' }}</button>
      </view>
      <view v-if="showTools || voiceChatEnabled || voiceBusy" class="composer-actions">
        <button
          v-if="showTools"
          class="image-button v-pressable"
          :disabled="sending || voiceBusy"
          @tap="handleChooseImage"
        >
          选择图片
        </button>
        <button
          class="voice-button v-pressable"
          :disabled="!canUseVoiceAction"
          @tap="handleVoiceAction"
        >
          {{ voiceButtonText }}
        </button>
        <button
          v-if="voiceDebugLocal && (showTools || voiceChatEnabled)"
          class="voice-button v-pressable"
          :loading="voiceDebugChecking"
          :disabled="voiceDebugChecking || sending || voiceBusy"
          @tap="toggleVoiceChat"
        >
          {{ voiceChatEnabled ? '关闭语音对话' : '开启语音对话' }}
        </button>
      </view>
    </view>

    <!-- #ifdef H5 -->
    <H5TabBarFallback current="chat" />
    <!-- #endif -->
  </view>
  </WorkbenchShell>
</template>

<script setup>
import WorkbenchShell from '../../components/WorkbenchShell.vue'
import MessageContent from '../../components/MessageContent.vue'
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { onHide, onShow, onUnload } from '@dcloudio/uni-app'
import H5TabBarFallback from '../../components/H5TabBarFallback.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import ThermalPanel from '../../components/ThermalPanel.vue'
import YoloLivePanel from '../../components/YoloLivePanel.vue'
import PhotoPanel from '../../components/PhotoPanel.vue'
import { useYoloLiveStore } from '../../stores/yoloLive.js'
import { requestAsrStatus, uploadAsrRecording } from '../../api/asr.js'
import { getVoiceDebugStatus, speakDebug } from '../../api/voiceDebug.js'
import { useSpeechRecorder } from '../../composables/useSpeechRecorder.js'
import { useAppStore } from '../../stores/app.js'
import { useChatStore } from '../../stores/chat.js'
import { ensureLoggedIn } from '../../utils/auth-guard.js'
import { formatStatusText } from '../../utils/status-display.js'

const appStore = useAppStore()
const chatStore = useChatStore()
const { messages, draftText, sending, transport, pendingImage, errorText, streamNotice } = storeToRefs(chatStore)
const recorder = useSpeechRecorder()

const scrollAnchorId = ref(`chat-bottom-${Date.now()}`)
const showDevices = ref(false)
const nearBottom = ref(true)
function trackScroll(event) {
  const pane = typeof document !== 'undefined' ? document.querySelector('.chat-list') : null
  nearBottom.value = !pane || event.detail.scrollHeight - event.detail.scrollTop - pane.clientHeight < 120
}
function composerKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) { event.preventDefault(); if (!sending.value) handleSend() }
}
const showDetails = ref(false)
const showTools = ref(false)
const photosActive = ref(false)
const asrStatus = ref({
  enabled: false,
  provider: 'funasr',
  language: 'zh',
  status: 'disabled',
  message: '语音识别未启用',
  model: '',
})
const voiceState = ref('idle')
const voiceChatEnabled = ref(false)
const voiceDebugChecking = ref(false)
const voiceDebugMessage = ref('')
const voiceOutputName = ref('')
const voiceDebugLocal = typeof location !== 'undefined' && ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const voiceBusy = computed(() => ['starting', 'recording', 'transcribing', 'speaking'].includes(voiceState.value))
let voicePageGeneration = 0
const suggestions = computed(() => {
  if (transport.value.mode === 'orangepi') {
    return ['拍张照片', '测量零件尺寸', '温度检测', '当前 YOLO 看到了什么？', '我的水瓶在哪？']
  }
  return transport.value.mode === 'openclaw'
    ? ['前进', '停止', '查看状态', '打开风机']
    : ['描述这张图片', '有哪些值得注意的细节？', '请简要总结']
})

const transportBannerText = computed(() => {
  const modeText = formatStatusText(transport.value.mode, '未知链路')
  const statusText = formatStatusText(transport.value.status, '未知状态')
  const heartbeatText = formatHeartbeatAge(transport.value.lastHeartbeatAgeMs)

  if (transport.value.fallback) {
    return `当前回复已回退到${modeText}，链路状态为${statusText}。${heartbeatText}`
  }

  const baseText = transport.value.message || `当前链路为${modeText}，状态为${statusText}。`

  return `${baseText}${heartbeatText}`
})

const streamingModeText = computed(() => {
  if (transport.value.realtimeStreaming) {
    return '真流式'
  }

  if (transport.value.displayStreaming === 'frontend-typewriter') {
    return '伪流式展示'
  }

  return '一次性回复'
})

const asrReady = computed(() => asrStatus.value.enabled && asrStatus.value.status === 'healthy')
const voiceBadgeValue = computed(() => ({ starting: '等待麦克风', speaking: '播报中' })[voiceState.value] || voiceState.value)
const asrBadgeValue = computed(() => {
  if (!recorder.isSupported.value) {
    return 'disabled'
  }

  return asrStatus.value.status || 'disabled'
})

const voiceButtonText = computed(() => {
  if (voiceState.value === 'recording') {
    return '结束录音'
  }

  if (voiceState.value === 'transcribing') {
    return '识别中'
  }

  if (voiceState.value === 'speaking') return '播报中'
  return voiceChatEnabled.value ? '录音提问' : '语音录入'
})

const canUseVoiceAction = computed(() => {
  if (voiceDebugChecking.value || sending.value) {
    return false
  }

  if (voiceState.value === 'recording') {
    return true
  }

  return !voiceBusy.value && recorder.isSupported.value && asrReady.value
})

const voiceHintText = computed(() => {
  if (!recorder.isSupported.value) {
    return '当前平台不支持语音录入'
  }

  if (!asrReady.value) {
    return asrStatus.value.message || '语音识别服务未就绪'
  }

  if (voiceState.value === 'recording') {
    return `录音中，已录 ${formatDuration(recorder.durationMs.value)}`
  }

  if (voiceState.value === 'transcribing') {
    return voiceChatEnabled.value ? '正在识别语音并提交香橙派 Agent…' : '正在识别语音，请稍候…'
  }

  if (voiceState.value === 'speaking') return '正在通过蓝牙耳机播报回复'

  if (voiceState.value === 'error') {
    return recorder.errorMessage.value || '语音录入失败，请重试'
  }

  return voiceChatEnabled.value
    ? `结束录音后会自动提问并播报。输出设备：${voiceOutputName.value}`
    : '识别结果会先回填输入框，由你确认发送'
})

watch(
  () => [messages.value.length, messages.value.at(-1)?.displayText],
  () => {
    if (nearBottom.value) scrollAnchorId.value = `chat-bottom-${Date.now()}`
  }
)

watch(
  () => recorder.status.value,
  (nextStatus) => {
    if (!['starting', 'transcribing', 'speaking'].includes(voiceState.value)) {
      voiceState.value = nextStatus
    }
  }
)

onShow(async () => {
  const generation = ++voicePageGeneration
  const allowed = await ensureLoggedIn()

  if (!allowed || generation !== voicePageGeneration) {
    return
  }

  appStore.setCurrentTab('chat')
  photosActive.value = true
  useYoloLiveStore().open('chat')
  await Promise.allSettled([
    chatStore.loadHistory(),
    chatStore.syncTransportStatus(),
    refreshAsrStatus(),
  ])
})

onHide(() => {
  useYoloLiveStore().close('chat')
  leaveVoicePage()
})

onUnload(() => {
  useYoloLiveStore().close('chat')
  leaveVoicePage()
})

function leaveVoicePage() {
  photosActive.value = false
  voicePageGeneration++
  voiceChatEnabled.value = false
  voiceDebugChecking.value = false
  voiceDebugMessage.value = ''
  if (recorder.status.value === 'recording') recorder.cancelRecording()
  voiceState.value = 'idle'
}

async function refreshAsrStatus() {
  try {
    asrStatus.value = await requestAsrStatus()
  } catch (error) {
    asrStatus.value = {
      enabled: false,
      provider: 'funasr',
      language: 'zh',
      status: 'error',
      message: error.message || '语音识别状态获取失败',
      model: '',
    }
  }
}

function requireVoiceChatAgent(status) {
  if (status?.mode !== 'orangepi' || !status.agentOnline || !status.modelReady) {
    throw new Error('香橙派 Agent 或对话模型未就绪')
  }
}

async function toggleVoiceChat() {
  voiceDebugMessage.value = ''
  if (voiceChatEnabled.value) {
    voiceChatEnabled.value = false
    return
  }
  if (!voiceDebugLocal || voiceDebugChecking.value || voiceBusy.value || sending.value) return

  const generation = voicePageGeneration
  voiceDebugChecking.value = true
  try {
    if (!recorder.isSupported.value) throw new Error('当前浏览器无法录音')
    const [output, agent] = await Promise.all([getVoiceDebugStatus(), chatStore.syncTransportStatus(), refreshAsrStatus()])
    if (generation !== voicePageGeneration) return
    if (!output?.enabled || !output.ready) throw new Error(output?.message || '蓝牙耳机输出未就绪')
    if (!asrReady.value) throw new Error(asrStatus.value.message || '语音识别服务未就绪')
    requireVoiceChatAgent(agent)
    voiceOutputName.value = output.outputName || '蓝牙耳机'
    voiceChatEnabled.value = true
  } catch (error) {
    if (generation === voicePageGeneration) voiceDebugMessage.value = error.message || '语音对话暂不可用'
  } finally {
    if (generation === voicePageGeneration) voiceDebugChecking.value = false
  }
}

async function handleVoiceAction() {
  if (!canUseVoiceAction.value) return
  if (voiceState.value === 'recording') {
    await stopAndTranscribe()
    return
  }

  voiceDebugMessage.value = ''
  if (voiceChatEnabled.value && (draftText.value.trim() || pendingImage.value)) {
    voiceDebugMessage.value = '请先处理输入框或附件，再开始语音提问。'
    return
  }

  const generation = voicePageGeneration
  voiceState.value = 'starting'
  try {
    await recorder.startRecording()
    if (generation === voicePageGeneration) voiceState.value = 'recording'
  } catch (error) {
    if (generation !== voicePageGeneration) return
    voiceState.value = 'error'
    uni.showToast({
      title: error.message || '录音启动失败',
      icon: 'none',
    })
  }
}

async function stopAndTranscribe() {
  const generation = voicePageGeneration
  const speakReply = voiceChatEnabled.value
  voiceState.value = 'transcribing'
  try {
    const recording = await recorder.stopRecording()
    if (generation !== voicePageGeneration) return

    const result = await uploadAsrRecording({
      tempFilePath: recording.tempFilePath,
      file: recording.file,
      fileName: recording.fileName,
      lang: 'zh',
      provider: asrStatus.value.provider,
    })
    if (generation !== voicePageGeneration) return

    const recognizedText = String(result.text || '').trim()

    if (!recognizedText) {
      throw new Error('语音识别未返回有效文本')
    }

    const nextDraft = String(draftText.value || '').trim()
      ? `${draftText.value}\n${recognizedText}`
      : recognizedText

    chatStore.setDraftText(nextDraft)
    if (speakReply) {
      const agent = await chatStore.syncTransportStatus()
      if (generation !== voicePageGeneration) return
      requireVoiceChatAgent(agent)
      const reply = await chatStore.sendMessage()
      if (generation !== voicePageGeneration) return
      if (!reply) throw new Error('对话请求未完成，问题已保留在输入框')
      if (reply.transport?.mode === 'orangepi' && reply.replyMessage?.content) {
        voiceState.value = 'speaking'
        try {
          await speakDebug(reply.replyMessage.content, { kind: 'reply' })
        } catch (error) {
          if (generation === voicePageGeneration) voiceDebugMessage.value = error.message || '耳机播报失败，回复已显示'
        }
      }
      if (generation === voicePageGeneration) voiceState.value = 'idle'
      return
    }

    chatStore.appendSystemMessage('语音识别结果已回填输入框，请确认后发送。', 'asr-filled')
    voiceState.value = 'idle'

    uni.showToast({
      title: '识别结果已回填',
      icon: 'success',
    })
  } catch (error) {
    if (generation !== voicePageGeneration) return
    voiceState.value = 'error'
    uni.showToast({
      title: error.message || '语音识别失败',
      icon: 'none',
    })
  }
}

async function handleSend() {
  if (voiceBusy.value) return
  nearBottom.value = true
  try {
    await chatStore.sendMessage()
  } catch (error) {
    uni.showToast({
      title: error.message || '发送失败',
      icon: 'none',
    })
  }
}

function handleChooseImage() {
  uni.chooseImage({
    count: 1,
    sizeType: ['compressed'],
    sourceType: ['album'],
    async success(result) {
      try {
        if (voiceBusy.value || sending.value) return
        chatStore.setImage(result.tempFilePaths?.[0])
        showTools.value = false
      } catch (error) {
        uni.showToast({
          title: error.message || '图片发送失败',
          icon: 'none',
        })
      }
    },
  })
}

function previewImage(url) {
  if (!url) {
    return
  }

  uni.previewImage({
    current: url,
    urls: [url],
  })
}

function applySuggestion(text) {
  chatStore.setDraftText(text)
}

function formatDate(value) {
  if (!value) {
    return '--'
  }

  return String(value).replace('T', ' ').slice(11, 19)
}

function formatDuration(value) {
  const totalSeconds = Math.max(0, Math.floor(Number(value || 0) / 1000))
  const minutes = String(Math.floor(totalSeconds / 60)).padStart(2, '0')
  const seconds = String(totalSeconds % 60).padStart(2, '0')
  return `${minutes}:${seconds}`
}

function formatHeartbeatAge(value) {
  if (value === null || value === undefined || value === '') {
    return ''
  }

  const seconds = Math.max(0, Math.round(Number(value || 0) / 1000))

  if (!Number.isFinite(seconds)) {
    return ''
  }

  return ` 最近心跳 ${seconds}s 前。`
}
</script>

<style scoped>
.chat-page{height:100%;min-height:0;display:flex;flex-direction:column;background:#fafcfb;padding:0;overflow:hidden}.page-header{display:block;flex:0 0 auto;padding:24px 36px 20px;border:0;border-bottom:1px solid #e7ece9;border-radius:0;background:#fff;box-shadow:none}.header-main{display:flex;align-items:center;justify-content:space-between;gap:16px}.page-kicker{display:block;font-size:10px;color:#8b9992;margin-bottom:9px;letter-spacing:1px}.page-title{font-size:20px;color:#243d35;font-weight:600}.transport-row{display:flex;align-items:center;gap:8px}.detail-toggle{margin:0;padding:0 9px;font-size:11px;line-height:30px;color:#778a81;background:transparent;border:1px solid #e5ebe7;border-radius:6px}.detail-toggle:after{border:0}.transport-banner{margin-top:14px;padding:10px 13px;background:#f2f7f4;border-radius:6px;color:#667d6e;font-size:12px;line-height:1.7}.transport-banner.error{background:#fff2ef;color:#a0483b}.agent-meta{display:flex;flex-wrap:wrap;gap:12px;font-size:11px;color:#7e8f86;margin-top:8px}.chat-devices{max-height:30%;overflow:auto;background:#f3f7f5;padding:10px;flex-shrink:0}
.chat-list{height:0;min-height:0;flex:1 1 0;width:100%;box-sizing:border-box}.empty-chat{max-width:640px;margin:80px auto 40px;padding:0 28px;text-align:center}.assistant-emblem{width:52px;height:52px;line-height:52px;background:#e7f2eb;color:#247152;border:1px solid #d9e8dd;border-radius:17px;font-size:29px;margin:0 auto 24px;font-weight:600}.empty-title{display:block;font-size:28px;font-weight:500;letter-spacing:-1px;color:#2b4438}.empty-description{display:block;font-size:13px;line-height:1.8;color:#91a095;margin-top:13px}.empty-suggestions{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:32px}.empty-suggestions button{margin:0;padding:15px;text-align:left;white-space:normal;line-height:1.8;font-size:12px;border:1px solid #e1e8e3;border-radius:10px;background:white;color:#61786b;display:flex;gap:8px;justify-content:space-between}.empty-suggestions button:after{border:0}
.message-row{max-width:850px;margin:28px auto 0;padding:0 32px;box-sizing:border-box}.bubble-shell{display:flex}.bubble-shell.user{justify-content:flex-end}.bubble-card{max-width:94%;min-width:0;padding:8px 0;border-radius:10px}.bubble-card.user{max-width:78%;background:#edf3ef;padding:14px 18px}.bubble-role{display:block;font-size:11px;color:#749280;font-weight:600;margin-bottom:8px}.bubble-text{color:#30483c}.bubble-time{display:block;margin-top:10px;color:#a0aca4;font-size:10px}.bubble-image{width:260px;max-width:100%;border-radius:8px;margin:8px 0}.bubble-image-name{display:block;font-size:10px;color:#8b9a91}.bubble-streaming{display:block;color:#2b8061;font-size:11px;margin-top:10px}.system-message{text-align:center;color:#98a39c;font-size:11px}.scroll-anchor{height:30px}.composer-card{flex:0 0 auto;width:calc(100% - 64px);max-width:786px;box-sizing:border-box;margin:0 auto 24px;padding:16px;border:1px solid #dce6df;border-radius:14px;background:white;box-shadow:0 6px 24px #23433106;max-height:42%;overflow:auto}.input-row{display:flex;gap:12px;align-items:flex-end}.composer-input{flex:1;min-width:0;width:0;height:64px;min-height:64px;padding:4px 0;box-sizing:border-box;font-size:14px;line-height:24px;color:#30483c}.tool-toggle{flex:0 0 28px;margin:0;padding:0;font-size:25px;line-height:36px;background:transparent;color:#8d9c91}.tool-toggle:after,.composer-button:after{border:0}.composer-button{flex:0 0 auto;border-radius:8px;background:#216c53;color:#fff;margin:0;padding:0 16px;line-height:36px;font-size:12px}.composer-button[disabled]{background:#e8eeea;color:#9ca9a0}.composer-button.cancel{background:#fff4e5;color:#a27031}.chat-notice,.chat-error{display:block;font-size:11px;line-height:1.7;margin:0 0 8px;color:#83958a}.chat-error{color:#af5644}.suggestion-row{display:flex;gap:7px;overflow:auto;padding-bottom:10px}.suggestion-chip,.image-button,.voice-button{margin:0;padding:0 10px;line-height:30px;font-size:11px;border-radius:6px;background:#f1f6f2;color:#557761;white-space:nowrap;flex-shrink:0}.suggestion-chip:after,.image-button:after,.voice-button:after{border:0}.composer-actions,.voice-meta-row,.voice-meta-left{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.voice-meta-row{margin-bottom:8px}.voice-meta-text{font-size:10px;color:#94a094}.composer-actions{margin-top:10px}.pending-image-row{display:flex;align-items:center;gap:10px;margin-bottom:10px}.pending-image{width:56px;height:56px;border-radius:6px}.pending-image-row button{margin:0;font-size:11px;line-height:28px;background:#f4f6f5;color:#7c8f82}
@media(max-width:700px){.page-header{padding:16px}.page-title{font-size:18px}.transport-row{gap:4px;flex-wrap:wrap;justify-content:flex-end}.detail-toggle{font-size:10px;padding:0 5px}.message-row{padding:0 18px;margin-top:20px}.composer-card{width:calc(100% - 28px);margin-bottom:14px;padding:12px}.empty-chat{margin-top:45px}.empty-title{font-size:24px}.empty-suggestions{grid-template-columns:1fr;gap:8px;margin-top:20px}.empty-suggestions button{padding:10px 14px}.bubble-card.user{max-width:88%}.input-row{gap:8px}}
</style>
