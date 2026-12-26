import { randomUUID } from 'node:crypto'
import WebSocket from 'ws'

function parseBoolean(value) {
  return String(value || '').trim().toLowerCase() === 'true'
}

function parsePositiveInt(value, fallback) {
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? Math.round(parsed) : fallback
}

function nowIso() {
  return new Date().toISOString()
}

function isOpen(socket) {
  return socket && socket.readyState === WebSocket.OPEN
}

function normalizeString(value, fallback = '') {
  const normalized = String(value || '').trim()
  return normalized || fallback
}

function normalizeDeviceId(value) {
  return normalizeString(value, 'cleanscout-001')
}

function createAgentError(code, message, status = 503) {
  const error = new Error(message)
  error.code = code
  error.status = status
  return error
}

function getAgentRuntimeConfig() {
  return {
    enabled: parseBoolean(process.env.AGENT_WS_ENABLED),
    sharedSecret: normalizeString(process.env.AGENT_SHARED_SECRET),
    chatTimeoutMs: parsePositiveInt(process.env.OPENCLAW_CHAT_TIMEOUT_MS, 60000),
    orangePiChatTimeoutMs: parsePositiveInt(process.env.ORANGEPI_CHAT_TIMEOUT_MS, 150000),
    heartbeatTimeoutMs: parsePositiveInt(process.env.AGENT_HEARTBEAT_TIMEOUT_MS, 30000),
  }
}

function safeSend(socket, payload) {
  if (!isOpen(socket)) {
    return false
  }

  socket.send(JSON.stringify(payload))
  return true
}

function invalidVoiceDeviceStatus() {
  return createAgentError('VOICE_DEVICE_INVALID_STATUS', '香橙派返回的音频状态不完整', 502)
}

function voiceOutputStatus(output, volumeOptional = false) {
  if (typeof output?.enabled !== 'boolean' || typeof output.ready !== 'boolean') {
    throw invalidVoiceDeviceStatus()
  }
  const { enabled, ready, volume } = output
  if (volumeOptional && volume === undefined) return { enabled, ready, volume: null }
  if (!Number.isInteger(volume) || volume < 0 || volume > 100) throw invalidVoiceDeviceStatus()
  return { enabled, ready, volume }
}

function voiceDeviceStatus(payload, action) {
  const { bluetooth, speaker, headset } = payload || {}
  if (typeof bluetooth?.name !== 'string' ||
      [bluetooth.available, bluetooth.paired, bluetooth.connected].some((value) => typeof value !== 'boolean')) {
    throw invalidVoiceDeviceStatus()
  }
  if (headset === undefined && action.startsWith('headset.')) throw invalidVoiceDeviceStatus()
  return {
    bluetooth: {
      available: bluetooth.available,
      paired: bluetooth.paired,
      connected: bluetooth.connected,
      name: bluetooth.name.slice(0, 100),
    },
    speaker: voiceOutputStatus(speaker, headset === undefined && action !== 'speaker.volume'),
    headset: headset === undefined ? null : voiceOutputStatus(headset),
  }
}

class AgentRegistry {
  constructor() {
    this.agents = new Map()
    this.pendingRequests = new Map()
  }

  makeKey(deviceId, agentType, agentId) {
    return `${deviceId}::${agentType}::${agentId}`
  }

  validateToken(payload) {
    const { sharedSecret } = getAgentRuntimeConfig()

    if (!sharedSecret) {
      return true
    }

    return normalizeString(payload?.token) === sharedSecret
  }

  register(socket, payload) {
    const deviceId = normalizeDeviceId(payload?.deviceId)
    const agentType = normalizeString(payload?.agentType)
    const agentId = normalizeString(payload?.agentId)

    if (!agentType || !agentId) {
      throw createAgentError('AGENT_REGISTER_INVALID', 'agentType and agentId are required', 400)
    }

    if (!this.validateToken(payload)) {
      throw createAgentError('AGENT_AUTH_FAILED', 'agent token is invalid', 401)
    }

    const key = this.makeKey(deviceId, agentType, agentId)
    this.unregister(socket)
    const existing = this.agents.get(key)
    if (existing) {
      this.unregister(existing.socket)
      if (isOpen(existing.socket)) existing.socket.close(4000, 'AGENT_REPLACED')
    }

    const registeredAt = nowIso()
    const agent = {
      key,
      socket,
      deviceId,
      agentId,
      agentType,
      version: normalizeString(payload?.version, '0.1.0'),
      capabilities: Array.isArray(payload?.capabilities) ? payload.capabilities : [],
      lastHeartbeatAt: registeredAt,
      registeredAt,
      openclawReachable: Boolean(payload?.openclawReachable),
      gatewayBaseUrl: normalizeString(payload?.gatewayBaseUrl),
      model: normalizeString(payload?.model, 'openclaw/default'),
      yoloReachable: Boolean(payload?.yoloReachable),
      modelReady: Boolean(payload?.modelReady),
      latestFrameAt: normalizeString(payload?.latestFrameAt),
      pendingRequests: new Set(),
    }

    socket.cleanScoutAgentKey = key
    this.agents.set(key, agent)

    return agent
  }

  heartbeat(socket, payload) {
    const agent = this.getBySocket(socket)

    if (!agent) {
      throw createAgentError('AGENT_NOT_REGISTERED', 'agent must register before heartbeat', 400)
    }

    const heartbeatDate = payload?.ts ? new Date(Number(payload.ts)) : null
    agent.lastHeartbeatAt = heartbeatDate && !Number.isNaN(heartbeatDate.getTime())
      ? heartbeatDate.toISOString()
      : nowIso()

    if (payload?.openclawReachable !== undefined) {
      agent.openclawReachable = Boolean(payload.openclawReachable)
    }

    if (payload?.gatewayBaseUrl) {
      agent.gatewayBaseUrl = normalizeString(payload.gatewayBaseUrl)
    }

    if (payload?.model) {
      agent.model = normalizeString(payload.model, agent.model)
    }

    if (payload?.yoloReachable !== undefined) {
      agent.yoloReachable = Boolean(payload.yoloReachable)
    }

    if (payload?.modelReady !== undefined) {
      agent.modelReady = Boolean(payload.modelReady)
    }

    if (payload?.latestFrameAt !== undefined) {
      agent.latestFrameAt = normalizeString(payload.latestFrameAt)
    }

    return agent
  }

  unregister(socket) {
    const key = socket.cleanScoutAgentKey

    if (!key) {
      return
    }

    const agent = this.agents.get(key)

    if (agent?.socket === socket) {
      for (const requestId of agent.pendingRequests) {
        const pending = this.pendingRequests.get(requestId)

        if (pending) {
          if (pending.cleanup) pending.cleanup()
          else {
            clearTimeout(pending.timer)
            this.pendingRequests.delete(requestId)
          }
          pending.reject(createAgentError('AGENT_DISCONNECTED', `${agent.agentType} disconnected`))
        }
      }

      this.agents.delete(key)
    }
  }

  getBySocket(socket) {
    const key = socket.cleanScoutAgentKey
    return key ? this.agents.get(key) : null
  }

  isAgentOnline(agent) {
    if (!agent || !isOpen(agent.socket)) {
      return false
    }

    const { heartbeatTimeoutMs } = getAgentRuntimeConfig()
    const lastHeartbeat = new Date(agent.lastHeartbeatAt).getTime()

    return Number.isFinite(lastHeartbeat) && Date.now() - lastHeartbeat <= heartbeatTimeoutMs
  }

  findOpenClawAgent(deviceId) {
    const targetDeviceId = normalizeDeviceId(deviceId)

    for (const agent of this.agents.values()) {
      if (
        agent.deviceId === targetDeviceId &&
        agent.agentType === 'pc-openclaw-worker' &&
        this.isAgentOnline(agent)
      ) {
        return agent
      }
    }

    return null
  }

  findOrangePiAgent(deviceId, capability) {
    const targetDeviceId = normalizeDeviceId(deviceId)

    for (const agent of this.agents.values()) {
      if (
        agent.deviceId === targetDeviceId &&
        agent.agentType === 'orangepi-yolo-agent' &&
        (!capability || agent.capabilities.includes(capability)) &&
        this.isAgentOnline(agent)
      ) {
        return agent
      }
    }

    return null
  }

  getOpenClawStatus(deviceId) {
    const targetDeviceId = normalizeDeviceId(deviceId)
    const agent = this.findOpenClawAgent(targetDeviceId)
    const lastHeartbeatAt = agent?.lastHeartbeatAt || ''
    const lastHeartbeatTime = lastHeartbeatAt ? new Date(lastHeartbeatAt).getTime() : 0
    const lastHeartbeatAgeMs = Number.isFinite(lastHeartbeatTime) && lastHeartbeatTime > 0
      ? Date.now() - lastHeartbeatTime
      : null

    return {
      ok: true,
      deviceId: targetDeviceId,
      pcWorkerOnline: Boolean(agent),
      openclawReachable: Boolean(agent?.openclawReachable),
      gatewayBaseUrl: agent?.gatewayBaseUrl || '',
      model: agent?.model || 'openclaw/default',
      agentId: agent?.agentId || '',
      agentType: agent?.agentType || 'pc-openclaw-worker',
      version: agent?.version || '',
      capabilities: agent?.capabilities || [],
      registeredAt: agent?.registeredAt || '',
      lastHeartbeatAt,
      lastHeartbeatAgeMs,
      pendingRequests: agent?.pendingRequests?.size || 0,
    }
  }

  getOrangePiStatus(deviceId) {
    const targetDeviceId = normalizeDeviceId(deviceId)
    const agent = this.findOrangePiAgent(targetDeviceId)
    const lastHeartbeatAt = agent?.lastHeartbeatAt || ''
    const lastHeartbeatTime = lastHeartbeatAt ? new Date(lastHeartbeatAt).getTime() : 0
    const lastHeartbeatAgeMs = Number.isFinite(lastHeartbeatTime) && lastHeartbeatTime > 0
      ? Date.now() - lastHeartbeatTime
      : null

    return {
      ok: true,
      deviceId: targetDeviceId,
      agentOnline: Boolean(agent),
      yoloReachable: Boolean(agent?.yoloReachable),
      modelReady: Boolean(agent?.modelReady),
      latestFrameAt: agent?.latestFrameAt || '',
      model: agent?.model || '',
      agentId: agent?.agentId || '',
      agentType: agent?.agentType || 'orangepi-yolo-agent',
      version: agent?.version || '',
      capabilities: agent?.capabilities || [],
      registeredAt: agent?.registeredAt || '',
      lastHeartbeatAt,
      lastHeartbeatAgeMs,
      pendingRequests: agent?.pendingRequests?.size || 0,
    }
  }

  sendOpenClawChat({ deviceId, conversationId, messages, userId, timeoutMs, requestId: providedRequestId }) {
    const agent = this.findOpenClawAgent(deviceId)

    if (!agent) {
      throw createAgentError('PC_OPENCLAW_WORKER_OFFLINE', 'pc-openclaw-worker 当前不在线')
    }

    const requestId = normalizeString(providedRequestId, randomUUID())
    const startedAt = Date.now()
    const requestTimeoutMs = parsePositiveInt(timeoutMs, getAgentRuntimeConfig().chatTimeoutMs)

    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        agent.pendingRequests.delete(requestId)
        this.pendingRequests.delete(requestId)
        reject(createAgentError('OPENCLAW_WORKER_TIMEOUT', 'pc-openclaw-worker 响应超时', 504))
      }, requestTimeoutMs)

      this.pendingRequests.set(requestId, {
        requestId,
        agentKey: agent.key,
        kind: 'openclaw',
        startedAt,
        timer,
        resolve,
        reject,
      })
      agent.pendingRequests.add(requestId)

      const sent = safeSend(agent.socket, {
        type: 'OPENCLAW_CHAT_REQUEST',
        requestId,
        conversationId,
        deviceId: agent.deviceId,
        userId,
        messages,
      })

      if (!sent) {
        clearTimeout(timer)
        agent.pendingRequests.delete(requestId)
        this.pendingRequests.delete(requestId)
        reject(createAgentError('AGENT_SOCKET_CLOSED', 'pc-openclaw-worker socket is closed'))
      }
    })
  }

  resolveOpenClawChat(socket, payload) {
    const requestId = normalizeString(payload?.requestId)
    const pending = this.pendingRequests.get(requestId)
    const sender = this.getBySocket(socket)

    if (!pending || pending.kind !== 'openclaw' || sender?.key !== pending.agentKey) {
      return false
    }

    clearTimeout(pending.timer)
    this.pendingRequests.delete(requestId)

    const agent = this.agents.get(pending.agentKey)

    if (agent) {
      agent.pendingRequests.delete(requestId)
      if (payload?.openclawReachable !== undefined) {
        agent.openclawReachable = Boolean(payload.openclawReachable)
      }
      if (payload?.model) {
        agent.model = normalizeString(payload.model, agent.model)
      }
    }

    pending.resolve({
      ...payload,
      agent,
      latencyMs: Date.now() - pending.startedAt,
    })

    return true
  }

  sendOrangePiChat({ deviceId, conversationId, messages, userId, includeVision = false, userImage = null, timeoutMs, requestId: providedRequestId }) {
    const agent = this.findOrangePiAgent(deviceId)

    if (!agent) {
      throw createAgentError('ORANGEPI_AGENT_OFFLINE', '香橙派 Agent 当前不在线')
    }

    const requestId = normalizeString(providedRequestId, randomUUID())
    const startedAt = Date.now()
    const requestTimeoutMs = parsePositiveInt(timeoutMs, getAgentRuntimeConfig().orangePiChatTimeoutMs)

    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        agent.pendingRequests.delete(requestId)
        this.pendingRequests.delete(requestId)
        reject(createAgentError('ORANGEPI_AGENT_TIMEOUT', '香橙派 Agent 响应超时', 504))
      }, requestTimeoutMs)

      this.pendingRequests.set(requestId, {
        requestId,
        agentKey: agent.key,
        kind: 'orangepi',
        startedAt,
        timer,
        resolve,
        reject,
      })
      agent.pendingRequests.add(requestId)

      const sent = safeSend(agent.socket, {
        type: 'ORANGEPI_CHAT_REQUEST',
        requestId,
        conversationId,
        deviceId: agent.deviceId,
        userId,
        messages,
        includeVision: Boolean(includeVision),
        userImage,
      })

      if (!sent) {
        clearTimeout(timer)
        agent.pendingRequests.delete(requestId)
        this.pendingRequests.delete(requestId)
        reject(createAgentError('AGENT_SOCKET_CLOSED', '香橙派 Agent socket 已关闭'))
      }
    })
  }

  resolveOrangePiChat(socket, payload) {
    const requestId = normalizeString(payload?.requestId)
    const pending = this.pendingRequests.get(requestId)
    const sender = this.getBySocket(socket)

    if (!pending || pending.kind !== 'orangepi' || sender?.key !== pending.agentKey) {
      return false
    }

    clearTimeout(pending.timer)
    this.pendingRequests.delete(requestId)

    const agent = this.agents.get(pending.agentKey)

    if (agent) {
      agent.pendingRequests.delete(requestId)
      if (payload?.yoloReachable !== undefined) agent.yoloReachable = Boolean(payload.yoloReachable)
      if (payload?.modelReady !== undefined) agent.modelReady = Boolean(payload.modelReady)
      if (payload?.latestFrameAt !== undefined) agent.latestFrameAt = normalizeString(payload.latestFrameAt)
      if (payload?.model) agent.model = normalizeString(payload.model, agent.model)
    }

    pending.resolve({
      ...payload,
      agent,
      latencyMs: Date.now() - pending.startedAt,
    })

    return true
  }

  sendOrangePiAudio({ action, enabled, volume }) {
    const { sharedSecret } = getAgentRuntimeConfig()
    if (!sharedSecret) {
      throw createAgentError('VOICE_DEVICE_AUTH_UNAVAILABLE', '香橙派音频控制尚未配置身份验证')
    }
    const agent = this.findOrangePiAgent(undefined, 'voice.device')
    if (!agent) {
      if (this.findOrangePiAgent()) {
        throw createAgentError('VOICE_DEVICE_UNSUPPORTED', '当前香橙派 Agent 尚未接入音频控制')
      }
      throw createAgentError('VOICE_DEVICE_OFFLINE', '香橙派 Agent 当前离线')
    }

    const requestId = randomUUID()
    const { socket } = agent
    return new Promise((resolve, reject) => {
      const cleanup = () => {
        clearTimeout(timer)
        this.pendingRequests.delete(requestId)
        agent.pendingRequests.delete(requestId)
      }
      const timer = setTimeout(() => {
        cleanup()
        reject(createAgentError('VOICE_DEVICE_TIMEOUT', '香橙派音频控制响应超时', 504))
      }, action === 'status' ? 6000 : 15000)
      this.pendingRequests.set(requestId, { kind: 'voice.device', action, agentKey: agent.key, socket, cleanup, resolve, reject })
      agent.pendingRequests.add(requestId)

      try {
        if (safeSend(socket, {
          type: 'task.audio.device', requestId, action,
          ...(action.endsWith('.set') ? { enabled } : {}),
          ...(action.endsWith('.volume') ? { volume } : {}),
        })) return
      } catch { /* Network errors can occur after the socket state check. */ }
      cleanup()
      reject(createAgentError('VOICE_DEVICE_OFFLINE', '香橙派 Agent 连接已断开'))
    })
  }

  resolveOrangePiAudio(socket, payload) {
    const pending = this.pendingRequests.get(payload?.requestId)
    const agent = this.getBySocket(socket)
    if (payload?.type !== 'task.audio.device.result' || pending?.kind !== 'voice.device' ||
        pending.socket !== socket || agent?.socket !== socket || agent.key !== pending.agentKey) return false

    pending.cleanup()
    try {
      if (payload.ok !== true) {
        const message = typeof payload.error === 'string' ? payload.error.trim().slice(0, 160) : ''
        throw createAgentError('VOICE_DEVICE_OPERATION_FAILED', message || '香橙派未能完成音频操作', 502)
      }
      pending.resolve(voiceDeviceStatus(payload.status, pending.action))
    } catch (error) {
      pending.reject(error)
    }
    return true
  }
}

export const agentRegistry = new AgentRegistry()
