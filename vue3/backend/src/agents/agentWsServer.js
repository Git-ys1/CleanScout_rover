import WebSocket, { WebSocketServer } from 'ws'
import { agentRegistry } from './agentRegistry.js'
import { ingestThermal } from '../services/thermalService.js'
import { ingestPatrol, patrolCursor } from '../services/patrolService.js'
import { ingestYoloLive } from '../services/yoloLiveService.js'
import { ingestVoicePhoto } from '../services/voicePhotoService.js'

function parseBoolean(value) {
  return String(value || '').trim().toLowerCase() === 'true'
}

function getAgentWsConfig() {
  return {
    enabled: parseBoolean(process.env.AGENT_WS_ENABLED),
    path: String(process.env.AGENT_WS_PATH || '/ws/agents').trim() || '/ws/agents',
  }
}

function writeHttpError(socket, status, message) {
  socket.write(`HTTP/1.1 ${status} ${message}\r\nConnection: close\r\n\r\n`)
  socket.destroy()
}

function logAgent(event, details = {}) {
  console.log(
    `[agent-ws] ${event} ${JSON.stringify({
      ...details,
      at: new Date().toISOString(),
    })}`
  )
}

function safeJsonParse(data) {
  try {
    return JSON.parse(String(data || ''))
  } catch (_error) {
    return null
  }
}

function safeSend(socket, payload) {
  if (socket.readyState !== WebSocket.OPEN) {
    return false
  }

  socket.send(JSON.stringify(payload))
  return true
}

function readBearerToken(header) {
  const normalized = String(header || '')

  if (!normalized.startsWith('Bearer ')) {
    return ''
  }

  return normalized.slice(7).trim()
}

function sendAgentError(socket, error) {
  safeSend(socket, {
    type: 'AGENT_ERROR',
    ok: false,
    code: error.code || 'AGENT_WS_ERROR',
    message: error.message || 'agent websocket error',
    ts: Date.now(),
  })
}

export function attachAgentWsServer(server) {
  const wss = new WebSocketServer({ noServer: true, maxPayload: 8 * 1024 * 1024 })

  wss.on('connection', (socket, request) => {
    let patrolTimer
    function pullPatrol() {
      try {
        safeSend(socket, { type: 'PATROL_PULL', cursor: patrolCursor(socket) })
      } catch (error) {
        logAgent('patrol-read-error', { message: error.message })
      }
    }
    socket.cleanScoutAgentRemoteAddress = request.socket?.remoteAddress || ''
    socket.cleanScoutAgentAuthToken = readBearerToken(request.headers.authorization)

    logAgent('connection-open', {
      remoteAddress: socket.cleanScoutAgentRemoteAddress,
    })

    socket.on('message', (data) => {
      const payload = safeJsonParse(data)

      if (!payload || typeof payload !== 'object') {
        sendAgentError(socket, {
          code: 'AGENT_INVALID_JSON',
          message: 'message must be JSON',
        })
        return
      }

      try {
        if (payload.type === 'AGENT_REGISTER') {
          const agent = agentRegistry.register(socket, {
            ...payload,
            token: payload.token || socket.cleanScoutAgentAuthToken,
          })

          logAgent('register-accepted', {
            deviceId: agent.deviceId,
            agentId: agent.agentId,
            agentType: agent.agentType,
          })

          safeSend(socket, {
            type: 'AGENT_REGISTER_ACK',
            ok: true,
            deviceId: agent.deviceId,
            agentId: agent.agentId,
            agentType: agent.agentType,
            ts: Date.now(),
          })
          clearInterval(patrolTimer)
          if (agent.agentType === 'orangepi-yolo-agent' && agent.capabilities.includes('patrol.history')) {
            pullPatrol()
            patrolTimer = setInterval(pullPatrol, 3000)
          }
          return
        }

        if (payload.type === 'PATROL_BATCH') {
          ingestPatrol(socket, payload)
          if (payload.more === true && payload.readings?.length + payload.rounds?.length + payload.answers?.length > 0) {
            pullPatrol()
          }
          return
        }

        if (payload.type === 'THERMAL_STATUS') {
          ingestThermal(socket, payload.thermal)
          return
        }

        if (payload.type === 'VOICE_PHOTO') {
          ingestVoicePhoto(socket, payload)
          safeSend(socket, { type: 'VOICE_PHOTO_ACK', id: payload.id })
          return
        }

        if (payload.type === 'YOLO_LIVE_FRAME') {
          ingestYoloLive(socket, payload)
          return
        }

        if (payload.type === 'AGENT_HEARTBEAT') {
          const agent = agentRegistry.heartbeat(socket, payload)

          safeSend(socket, {
            type: 'AGENT_HEARTBEAT_ACK',
            ok: true,
            deviceId: agent.deviceId,
            agentId: agent.agentId,
            ts: Date.now(),
          })
          return
        }

        if (payload.type === 'OPENCLAW_CHAT_RESULT') {
          const resolved = agentRegistry.resolveOpenClawChat(socket, payload)

          if (!resolved) {
            logAgent('chat-result-orphan', {
              requestId: payload.requestId || '',
              agentId: agentRegistry.getBySocket(socket)?.agentId || '',
            })
          }
          return
        }

        if (payload.type === 'ORANGEPI_CHAT_RESULT') {
          const resolved = agentRegistry.resolveOrangePiChat(socket, payload)

          if (!resolved) {
            logAgent('orangepi-result-orphan', {
              requestId: payload.requestId || '',
              agentId: agentRegistry.getBySocket(socket)?.agentId || '',
            })
          }
          return
        }

        if (payload.type === 'task.audio.device.result') {
          agentRegistry.resolveOrangePiAudio(socket, payload)
          return
        }

        sendAgentError(socket, {
          code: 'AGENT_UNSUPPORTED_MESSAGE',
          message: `unsupported agent message type: ${payload.type || 'missing'}`,
        })
      } catch (error) {
        logAgent('message-error', {
          code: error.code || 'AGENT_MESSAGE_FAILED',
          message: error.message || '',
        })
        sendAgentError(socket, error)
      }
    })

    socket.on('close', (code, reason) => {
      clearInterval(patrolTimer)
      const agent = agentRegistry.getBySocket(socket)

      logAgent('connection-close', {
        code,
        reason: String(reason || ''),
        deviceId: agent?.deviceId || '',
        agentId: agent?.agentId || '',
      })
      agentRegistry.unregister(socket)
    })

    socket.on('error', (error) => {
      logAgent('socket-error', {
        message: error.message || '',
      })
    })
  })

  server.on('upgrade', (request, socket, head) => {
    const config = getAgentWsConfig()
    const pathname = new URL(request.url || '/', 'http://127.0.0.1').pathname

    if (pathname !== config.path) {
      return
    }

    if (!config.enabled) {
      logAgent('upgrade-rejected', {
        reason: 'disabled',
        path: pathname,
      })
      writeHttpError(socket, 503, 'Service Unavailable')
      return
    }

    logAgent('upgrade-accepted', {
      path: pathname,
      remoteAddress: request.socket?.remoteAddress || '',
    })

    wss.handleUpgrade(request, socket, head, (ws) => {
      wss.emit('connection', ws, request)
    })
  })

  return wss
}
