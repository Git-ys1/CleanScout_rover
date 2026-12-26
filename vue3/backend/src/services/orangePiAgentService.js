import { randomUUID } from 'node:crypto'
import { agentRegistry } from '../agents/agentRegistry.js'
import { createHttpError } from '../utils/response.js'

const DEFAULT_DEVICE_ID = 'cleanscout-001'
const DEFAULT_CONVERSATION_ID = 'conv-cleanscout-001'
const MAX_IMAGE_BYTES = 5 * 1024 * 1024
const MAX_USER_IMAGE_BYTES = 10 * 1024 * 1024
const USER_IMAGE_MIME_TYPES = new Set(['image/jpeg', 'image/png', 'image/gif', 'image/webp'])
const THERMAL_QUERY = /(温度|热成像|热像|热点在哪|热源在哪|还在[升降]温吗|thermal|temperature)/i
const ITEM_QUERY = /^(?:(?:爱丽丝(?:01)?|请问)[，, ]*)*(?:记住.{1,52}在(?:当前)?画面(?:左上方|上方|右上方|左侧|中央|右侧|左下方|下方|右下方)|找物品.{1,49}|(?:你)?(?:最后一次|上次)(?:看见|看到).{1,55}|.{1,50}在哪(?:里|儿)?)[？！。?!]*$/

function normalizeString(value, fallback = '') {
  const normalized = String(value || '').trim()
  return normalized || fallback
}

function parsePositiveInt(value, fallback) {
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? Math.round(parsed) : fallback
}

function chatTimeoutMs() {
  return parsePositiveInt(process.env.ORANGEPI_CHAT_TIMEOUT_MS, 150000)
}

const PHOTO_QUERY = /(拍.{0,5}(?:照|相|图|一张)|回传照片|测量零件|零件.{0,3}(?:尺寸|大小|多大)|测.{0,9}(?:尺寸|长宽|大小))/
const VISION_INTENT_PATTERN = /(yolo|画面|截图|摄像头|相机|图像|图片|视觉|检测框|识别目标|看到什么|看见什么|目标物|瓶子|snapshot|camera|image|frame|detect|vision)/i

export function shouldUseOrangePiVision(message) {
  const text = normalizeString(message)
  if (THERMAL_QUERY.test(text) || ITEM_QUERY.test(text)) return false
  return VISION_INTENT_PATTERN.test(text)
}

function normalizeHistory(messages) {
  return Array.isArray(messages)
    ? messages.slice(-20).map((message) => ({
        role: message.role === 'assistant' ? 'assistant' : 'user',
        content: normalizeString(message.content),
      })).filter((message) => message.content)
    : []
}

export function decodeJpeg(value) {
  const encoded = normalizeString(value)
  if (!encoded || encoded.length % 4 !== 0 || !/^[A-Za-z0-9+/]+={0,2}$/.test(encoded)) {
    throw createHttpError(502, '香橙派 Agent 未返回有效截图', 'ORANGEPI_IMAGE_INVALID')
  }
  const buffer = Buffer.from(encoded, 'base64')
  if (!buffer.length || buffer.length > MAX_IMAGE_BYTES) {
    throw createHttpError(502, '香橙派 Agent 截图为空或超过 5 MB', 'ORANGEPI_IMAGE_INVALID')
  }
  if (!buffer.subarray(0, 3).equals(Buffer.from([0xff, 0xd8, 0xff])) ||
      !buffer.subarray(-2).equals(Buffer.from([0xff, 0xd9]))) {
    throw createHttpError(502, '香橙派 Agent 截图不是有效 JPEG', 'ORANGEPI_IMAGE_INVALID')
  }
  return buffer
}

function normalizeUserImage(userImage) {
  if (!userImage) return null
  const buffer = userImage.buffer
  const mimeType = normalizeString(userImage.mimeType).toLowerCase()
  if (!Buffer.isBuffer(buffer) || !buffer.length || buffer.length > MAX_USER_IMAGE_BYTES) {
    throw createHttpError(400, '上传图片为空或超过 10 MB', 'CHAT_IMAGE_INVALID')
  }
  if (!USER_IMAGE_MIME_TYPES.has(mimeType)) {
    throw createHttpError(415, '仅支持 JPEG、PNG、GIF 或 WebP 图片', 'CHAT_IMAGE_TYPE_UNSUPPORTED')
  }
  return {
    imageBase64: buffer.toString('base64'),
    mimeType,
    imageName: normalizeString(userImage.imageName, 'upload'),
  }
}

function statusMessage(status) {
  if (!status.agentOnline) return '香橙派 Agent 未在线。'
  if (!status.yoloReachable) return '香橙派 Agent 在线，但没有实时 YOLO 画面。'
  if (!status.modelReady) return '香橙派 Agent 在线，但模型 API 未配置。'
  return '香橙派 Agent 在线，YOLO 画面与模型均已就绪。'
}

export function getOrangePiAgentStatus(deviceId = DEFAULT_DEVICE_ID) {
  const status = agentRegistry.getOrangePiStatus(deviceId)
  const health = !status.agentOnline ? 'disabled'
    : status.modelReady ? 'healthy' : 'degraded'
  return {
    ...status,
    mode: 'orangepi',
    activeTransport: 'orangepi',
    fallback: false,
    status: health,
    message: statusMessage(status),
    apiMode: 'chat',
    chatTimeoutMs: chatTimeoutMs(),
    realtimeStreaming: false,
    displayStreaming: 'frontend-typewriter',
  }
}

export async function sendOrangePiAgentChat({ userId, content, historyMessages = [], deviceId, conversationId, userImage = null }) {
  const message = normalizeString(content)
  const targetDeviceId = normalizeString(deviceId, DEFAULT_DEVICE_ID)
  const targetConversationId = normalizeString(conversationId, DEFAULT_CONVERSATION_ID)
  if (!message) throw createHttpError(400, '消息内容不能为空', 'ORANGEPI_CHAT_MESSAGE_REQUIRED')

  const status = getOrangePiAgentStatus(targetDeviceId)
  if (!status.agentOnline) throw createHttpError(503, '香橙派 Agent 当前不在线', 'ORANGEPI_AGENT_OFFLINE')
  const thermalIntent = THERMAL_QUERY.test(message) && !userImage
  const itemIntent = ITEM_QUERY.test(message) && !userImage
  const photoIntent = !userImage && PHOTO_QUERY.test(message) && agentRegistry.findOrangePiAgent(targetDeviceId, 'camera.photo')
  if (!status.modelReady && !thermalIntent && !itemIntent && !photoIntent) throw createHttpError(503, '香橙派 Agent 未配置模型 API', 'ORANGEPI_MODEL_NOT_READY')

  const requestId = randomUUID()
  const normalizedUserImage = normalizeUserImage(userImage)
  const hasUserImage = Boolean(normalizedUserImage)
  const includeVision = !hasUserImage && shouldUseOrangePiVision(message)
  let result
  try {
    result = await agentRegistry.sendOrangePiChat({
      deviceId: targetDeviceId,
      conversationId: targetConversationId,
      messages: [...normalizeHistory(historyMessages), { role: 'user', content: message }],
      userId,
      includeVision,
      userImage: normalizedUserImage,
      timeoutMs: chatTimeoutMs(),
      requestId,
    })
  } catch (error) {
    throw error.status ? error : createHttpError(502, error.message || '香橙派 Agent 调用失败', error.code)
  }

  if (!result.ok) {
    throw createHttpError(502, result.error?.message || '香橙派 Agent 返回失败',
      result.error?.code || 'ORANGEPI_AGENT_FAILED')
  }
  const replyText = normalizeString(result.reply)
  if (!replyText) throw createHttpError(502, '香橙派 Agent 返回空回复', 'ORANGEPI_EMPTY_REPLY')
  const imageBuffer = result.imageBase64 ? decodeJpeg(result.imageBase64) : null
  if (includeVision && !imageBuffer) {
    throw createHttpError(502, '香橙派 Agent 未返回视觉请求所需的截图', 'ORANGEPI_IMAGE_REQUIRED')
  }
  const capturedAt = normalizeString(result.capturedAt)
  const itemResult = result.visionSource === 'item_memory'
  const photoResult = result.visionSource === 'photo'
  if (photoResult && !imageBuffer) throw createHttpError(502, '未收到新照片', 'ORANGEPI_IMAGE_REQUIRED')

  return {
    replyText,
    replyImage: imageBuffer ? {
      buffer: imageBuffer,
      mimeType: 'image/jpeg',
      imageName: normalizeString(result.imageName, `yolo-${Date.now()}.jpg`),
    } : null,
    transport: {
      ...getOrangePiAgentStatus(targetDeviceId),
      status: 'healthy',
      message: photoResult ? '香橙派已拍摄并回传新照片。' : itemResult ? '香橙派 Agent 已查询物品记录。' : thermalIntent ? '香橙派 Agent 已返回温度传感器状态。' : includeVision
        ? '香橙派 Agent 已处理消息并返回 YOLO 截图。'
        : hasUserImage
          ? '香橙派 Agent 已分析用户上传的图片。'
          : '香橙派 Agent 已完成基础对话，本次未请求 YOLO 画面。',
      model: normalizeString(result.model, status.model),
      agentId: normalizeString(result.agent?.agentId, status.agentId),
      requestId,
      latencyMs: result.latencyMs || 0,
      capturedAt,
      imageAgeMs: Number(result.imageAgeMs || 0),
      visionUsed: Boolean(imageBuffer) || hasUserImage || includeVision,
      visionSource: photoResult ? 'photo' : itemResult ? 'item_memory' : thermalIntent ? 'thermal' : hasUserImage ? 'upload' : includeVision ? 'yolo' : 'none',
      yoloReachable: Boolean(result.yoloReachable),
      modelReady: status.modelReady,
    },
  }
}
