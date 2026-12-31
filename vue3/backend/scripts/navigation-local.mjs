import { mkdir, mkdtemp, writeFile, readFile, access, rm } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { createServer } from 'node:http'
import { randomBytes } from 'node:crypto'

export const backendRoot = fileURLToPath(new URL('../', import.meta.url))
export async function startNavigationLocal({ port = 0, regression = false, frontendDirectory = null, persistent = false } = {}) {
  const live=process.env.NAV_LIVE_ENABLED==='true'
  const temporaryRoot = path.join(backendRoot, '.test-tmp')
  await mkdir(temporaryRoot, { recursive: true })
  const directory = persistent ? path.resolve(backendRoot, '../.runtime.local/workbench') : await mkdtemp(path.join(temporaryRoot, 'navigation-'))
  await mkdir(directory, { recursive: true })
  const freshStore = await access(path.join(directory, 'workbench.db')).then(() => false, error => {
    if (error.code !== 'ENOENT') throw error
    return true
  })
  // On Windows Prisma migrate can fail before creating a new SQLite file.
  // Preserve first-run seeding and never truncate an existing workbench.
  if (freshStore) await writeFile(path.join(directory, 'workbench.db'), '', { flag: 'wx' })
  let signingKey = randomBytes(32).toString('hex')
  if (persistent) {
    const keyFile = path.join(directory, 'session.key')
    try { signingKey = await readFile(keyFile, 'utf8') }
    catch (error) { if (error.code !== 'ENOENT') throw error; await writeFile(keyFile, signingKey, { flag: 'wx' }) }
  }
  const envFile = path.join(directory, 'empty.env')
  await writeFile(envFile, '')
  Object.assign(process.env, {
    ENV_FILE: envFile, APP_PROFILE: 'local-lan', DATABASE_URL: `file:${path.join(directory, 'workbench.db').replaceAll('\\', '/')}`,
    LOCAL_AGENT_DB: path.join(directory, 'agent.sqlite'),
    JWT_SECRET: signingKey, JWT_EXPIRES_IN: '1h', CHAT_UPLOAD_DIR: path.join(directory, 'uploads'),
    ROS_ENABLED: String(regression||live), ROS_TRANSPORT: regression ? 'edge-relay' : 'mock', ROSBRIDGE_URL: 'ws://127.0.0.1:1',
    EDGE_RELAY_ENABLED: String(regression||live), EDGE_DEVICE_AUTH_REQUIRED: 'true', EDGE_RELAY_PATH: '/edge/ros',
    EDGE_DEVICE_BOOTSTRAP_ID: '', EDGE_DEVICE_BOOTSTRAP_TOKEN: '',
    AGENT_WS_ENABLED: String(regression), AGENT_WS_PATH: '/ws/agents', AGENT_SHARED_SECRET: 'local-simulation-agent-only-32-characters',
    CAMERA_INGEST_ENABLED: String(regression), CAMERA_INGEST_PATH: '/edge/camera', CAMERA_INGEST_TOKEN: 'local-simulation-camera-only-32-characters',
    CAMERA_ALLOWED_DEVICE_IDS: '', CAMERA_ALLOWED_CAMERA_IDS: '',
    OPENCLAW_ENABLED: 'false', OPENCLAW_BASE_URL: 'http://127.0.0.1:1', CHAT_PROVIDER: 'mock',
    OPENMV_ENABLED: 'false', OPENMV_BASE_URL: 'http://127.0.0.1:1', ASR_ENABLED: 'false', ASR_BASE_URL: 'http://127.0.0.1:1',
    YOLO_ENABLED: 'false', YOLO_BASE_URL: 'http://127.0.0.1:1', THERMAL_ENABLED: 'false',
    NAV_SIM_ENABLED: String(!live), NAV_SIM_USERS: 'nav-demo',
    CORS_ALLOWED_ORIGINS: 'http://127.0.0.1:5178,http://localhost:5178,http://127.0.0.1:5179',
  })
  execFileSync(process.execPath, [path.join(backendRoot, 'node_modules/prisma/build/index.js'), 'migrate', 'deploy'],
    { cwd: backendRoot, env: process.env, stdio: 'pipe', windowsHide: true })
  const { default: app } = await import('../src/app.js')
  const { prisma } = await import('../src/utils/prisma.js')
  const { default: bcrypt } = await import('bcrypt')
  const passwordHash = await bcrypt.hash('navigation-demo', 10)
  if (freshStore) for (const username of ['nav-demo', 'nav-denied']) await prisma.user.create({ data: { username, passwordHash, role: 'user' } })
  const admin = await prisma.user.findUnique({ where: { username: 'admin' }, select: { id: true } })
  const initialPassword = persistent ? process.env.CLEANSCOUT_ADMIN_PASSWORD : 'navigation-demo'
  if (!admin && initialPassword) {
    if (initialPassword.length < 6 || Buffer.byteLength(initialPassword) > 72) throw new Error('Initial administrator password must be 6–72 UTF-8 bytes')
    await prisma.user.create({ data: { username: 'admin', role: 'admin', passwordHash: await bcrypt.hash(initialPassword, 10) } })
  }
  delete process.env.CLEANSCOUT_ADMIN_PASSWORD
  let handler = app
  if (frontendDirectory) {
    const { default: express } = await import('express')
    handler = express()
    handler.use(['/api', '/navigation'], (req, res) => { req.url = req.originalUrl; app(req, res) })
    handler.use(express.static(frontendDirectory))
  }
  const server = createServer(handler)
  const { attachNavigationWsServer } = await import('../src/navigation/server.js')
  const { attachAgentWsServer } = await import('../src/agents/agentWsServer.js')
  const { attachCameraIngestWsServer } = await import('../src/camera/cameraIngestWsServer.js')
  const { getRosRuntimeConfig } = await import('../src/integrations/ros/index.js')
  const { createEdgeRelayHub } = await import('../src/integrations/ros/edgeRelayHub.js')
  const { createRosStateCache } = await import('../src/integrations/ros/stateCache.js')
  const nav = attachNavigationWsServer(server)
  const agent = attachAgentWsServer(server), camera = attachCameraIngestWsServer(server)
  const rosConfig = getRosRuntimeConfig()
  const edge = createEdgeRelayHub(rosConfig, createRosStateCache(rosConfig))
  let edgeServer=null
  if(live&&process.env.NAV_LAN_HOST){
    const host=process.env.NAV_LAN_HOST,edgePort=Number(process.env.NAV_LAN_PORT||3015)
    if(!/^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host)||!/^\d+\.\d+\.\d+\.\d+$/.test(host)||!Number.isInteger(edgePort)||edgePort<1024||edgePort>65535)throw new Error('Invalid private LAN listener')
    edgeServer=createServer((_req,res)=>{res.writeHead(404);res.end()})
    edge.attach(edgeServer)
    edgeServer.on('upgrade',(req,socket)=>{if(new URL(req.url,'http://localhost').pathname!=='/edge/ros')socket.destroy()})
    await new Promise((resolve,reject)=>{edgeServer.once('error',reject);edgeServer.listen(edgePort,host,resolve)})
    console.log(`Read-only navigation Edge: ws://${host}:${edgePort}/edge/ros`)
  }else edge.attach(server)
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(port, '127.0.0.1', resolve) })
  const base = `http://127.0.0.1:${server.address().port}`
  async function call(route, { token, body, ...options } = {}) {
    return fetch(base + route, { ...options, headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}), ...options.headers }, body: body ? JSON.stringify(body) : undefined })
  }
  async function login(username = 'nav-demo') {
    const response = await call('/api/auth/login', { method: 'POST', body: { username, password: 'navigation-demo' } })
    if (!response.ok) throw new Error('Isolated login failed')
    return (await response.json()).data
  }
  return { base, server, prisma, call, login, directory, async close() {
    const { agentHub } = await import('../src/agentLocal/hub.js')
    agentHub.close()
    nav.close()
    edge.close()
    if(edgeServer)await new Promise(resolve=>edgeServer.close(resolve))
    for (const wss of [agent, camera]) { for (const ws of wss.clients) ws.terminate(); wss.close() }
    await new Promise(resolve => { server.close(resolve); server.closeAllConnections() })
    await prisma.$disconnect()
    if (persistent) return
    const resolved = path.resolve(directory)
    if (!resolved.startsWith(path.resolve(temporaryRoot) + path.sep)) throw new Error('Unsafe cleanup path')
    await rm(resolved, { recursive: true, force: true })
  } }
}
