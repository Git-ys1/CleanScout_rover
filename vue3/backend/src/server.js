import { createServer } from 'node:http'
import app from './app.js'
import { attachAgentWsServer } from './agents/agentWsServer.js'
import { printRuntimeProfile } from './bootstrap/loadRuntimeEnv.js'
import { attachCameraIngestWsServer } from './camera/cameraIngestWsServer.js'
import { attachRosEdgeRelayServer } from './integrations/ros/index.js'
import { attachNavigationWsServer } from './navigation/server.js'

const port = Number(process.env.PORT || 3000)
const server = createServer(app)

attachRosEdgeRelayServer(server)
attachAgentWsServer(server)
attachCameraIngestWsServer(server)
attachNavigationWsServer(server)

server.listen({ port, host: process.env.BACKEND_BIND_HOST || undefined }, () => {
  console.log(`V-1.7.0 backend service listening on http://127.0.0.1:${port}`)
  printRuntimeProfile()
})

export default server
