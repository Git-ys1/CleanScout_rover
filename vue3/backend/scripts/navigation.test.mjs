import { test } from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import WebSocket from 'ws'
import bcrypt from 'bcrypt'
import { startNavigationLocal } from './navigation-local.mjs'
import { DEVICE, topics, snapshot, robotPose, mapMessage, costmapMessage, walls } from '../src/navigation/fixture.js'

test('synthetic LaserScan remains on the same asymmetric walls after translation and 90 degree rotation', () => {
  const map = mapMessage(1700000000000)
  assert.deepEqual(map.info.origin.position, { x: -3, y: -2, z: 0 })
  assert.equal(map.info.resolution, 0.1)
  assert.equal(map.data.length, 9600)
  assert.deepEqual(robotPose(80), { x: 2, y: 0, yaw: Math.PI / 2 })
  for (const tick of [0, 40, 80, 100]) {
    const frame = snapshot(tick, 1700000000000), robot = robotPose(tick), scan = frame['/scan']
    assert.equal(scan.ranges.length, 360)
    assert.equal(scan.ranges[53], null)
    let hits = 0
    for (let i = 0; i < scan.ranges.length; i++) {
      const range = scan.ranges[i]
      if (range === null) continue
      const angle = scan.angle_min + i * scan.angle_increment + robot.yaw
      const x = robot.x + 0.25 * Math.cos(robot.yaw) + range * Math.cos(angle)
      const y = robot.y + 0.25 * Math.sin(robot.yaw) + range * Math.sin(angle)
      // Independent axis-aligned segment membership, not the ray intersection implementation.
      assert.ok(walls.some(([[ax, ay], [bx, by]]) =>
        (Math.abs(ax - bx) < 1e-9 ? Math.abs(x - ax) < 1e-8 && y >= Math.min(ay, by) - 1e-8 && y <= Math.max(ay, by) + 1e-8 :
          Math.abs(y - ay) < 1e-8 && x >= Math.min(ax, bx) - 1e-8 && x <= Math.max(ax, bx) + 1e-8)))
      hits++
    }
    assert.ok(hits > 340)
    assert.deepEqual(scan.header.stamp, frame['/vizanti/tf_consolidated'].transforms[1].header.stamp)
  }
})

test('synthetic particle cloud follows pose and rolling odom costmap agrees with fixed map cells', () => {
  const epoch = 1700000000000, global = costmapMessage(0, epoch)
  assert.equal(global.header.frame_id, 'map')
  assert.ok(global.data.includes(100) && global.data.includes(99) && global.data.includes(0))
  for (const tick of [0, 40, 80, 100]) {
    const frame = snapshot(tick, epoch), robot = robotPose(tick)
    const cloud = frame['/particlecloud'], local = frame['/move_base/local_costmap/costmap']
    assert.equal(cloud.header.frame_id, 'map')
    assert.equal(cloud.poses.length, 24)
    for (const axis of ['x', 'y']) assert.ok(Math.abs(cloud.poses.reduce((sum, p) => sum + p.position[axis], 0) / 24 - robot[axis]) < 1e-8)
    assert.equal(local.header.frame_id, 'odom')
    assert.equal(local.data.length, 1600)
    // Independent alignment using the configured map->odom translation and cell centers.
    local.data.forEach((cost, i) => {
      const x = local.info.origin.position.x + (i % 40 + 0.5) * 0.1 + 0.4
      const y = local.info.origin.position.y + (Math.floor(i / 40) + 0.5) * 0.1 + 0.3
      const gx = Math.floor((x + 3) / 0.1), gy = Math.floor((y + 2) / 0.1)
      assert.equal(cost, global.data[gy * 120 + gx])
    })
    assert.equal(frame['/tf_static'].transforms.length, 6)
  }
})

test('authenticated read-only navigation and existing WS paths on one isolated Express server', { timeout: 90000 }, async t => {
  const app = await startNavigationLocal({ regression: true })
  t.after(() => app.close())
  const { token, user } = await app.login(), denied = await app.login('nav-denied')
  const request = (route, options) => app.call('/api/navigation' + route, { token, ...options })
  async function session() {
    const response = await request('/sessions', { method: 'POST', body: { deviceId: DEVICE } })
    assert.equal(response.status, 201)
    const cookie = response.headers.get('set-cookie').split(';')[0]
    const data = (await response.json()).data
    return { ...data, cookie }
  }
  async function connect(s, suffix = '') {
    const ws = new WebSocket(app.base.replace('http:', 'ws:') + s.url + 'ws' + suffix, { headers: { Cookie: s.cookie } })
    ws.on('error', () => {})
    await once(ws, 'open')
    return ws
  }
  const close = async ws => { const event = once(ws, 'close'); ws.close(); await event }
  const nextMessage = ws => once(ws, 'message').then(([data]) => JSON.parse(data.toString()))
  async function rejectedUpgrade(url, headers = {}) {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(app.base.replace('http:', 'ws:') + url, { headers })
      ws.on('error', () => {})
      ws.on('open', () => { ws.close(); reject(new Error('Unexpected accepted upgrade')) })
      ws.on('unexpected-response', (_req, res) => { resolve(res.statusCode); res.resume(); ws.terminate() })
    })
  }
  await t.test('login, missing grants, cross-device and origin restrictions', async () => {
    assert.equal((await app.call('/api/auth/me', { token })).status, 200)
    assert.equal((await app.call('/api/navigation/devices')).status, 401)
    assert.equal((await request('/devices', { token: denied.token })).status, 403)
    assert.equal((await request('/sessions', { method: 'POST', body: { deviceId: 'real-rover' } })).status, 403)
    assert.equal((await request('/sessions', { method: 'POST', body: { deviceId: DEVICE }, headers: { Origin: 'https://invalid.example' } })).status, 403)
    process.env.NAV_SIM_ENABLED = 'false'
    assert.deepEqual((await (await request('/devices')).json()).data, [])
    process.env.NAV_SIM_ENABLED = 'true'
  })
  await t.test('session cookie protects HTML/assets; only pinned read-only templates served', async () => {
    const s = await session()
    assert.equal((await app.call(s.url)).status, 401)
    assert.equal(await rejectedUpgrade(s.url + 'ws'), 401)
    assert.equal(await rejectedUpgrade(s.url + 'ws?deviceId=other', { Cookie: s.cookie }), 403)
    assert.equal(await rejectedUpgrade(s.url + 'ws', { Cookie: s.cookie, Origin: 'https://invalid.example' }), 403)
    const response = await app.call(s.url, { headers: { Cookie: s.cookie } })
    assert.equal(response.status, 200)
    assert.ok(response.headers.get('content-security-policy').includes("frame-ancestors 'self'"))
    for (const asset of ['css/style.css', 'assets/map.svg', 'templates/map/map_worker.js', 'js/modules/tf.js', 'zh-cn.js', 'cleanscout.css', 'profile.js']) {
      const result = await app.call(s.url + asset, { headers: { Cookie: s.cookie } })
      assert.equal(result.status, 200, asset)
      assert.ok(!result.headers.get('content-type').includes('application/json'), asset)
    }
    const template = await app.call(s.url + 'templates/files', { headers: { Cookie: s.cookie } })
    const text = await template.text()
    assert.ok(text.includes('Map Widget Loaded'))
    assert.ok(!text.includes('name: \\"/vizanti/save_map'))
    assert.equal((await app.call(s.url + 'templates/simplegoal/simplegoal_script.js', { headers: { Cookie: s.cookie } })).status, 404)
    assert.equal((await request('/sessions/' + s.id, { token: denied.token })).status, 404)
    assert.equal((await request('/sessions/' + s.id, { method: 'DELETE', token: denied.token })).status, 403)
    await request('/sessions/' + s.id, { method: 'DELETE' })
  })
  await t.test('single bounded subscription set, current frames, map/static TF on reconnect', async () => {
    const s = await session()
    for (let round = 0; round < 2; round++) {
      const ws = await connect(s), received = []
      ws.on('message', raw => received.push(JSON.parse(raw.toString())))
      for (const [topic, type] of Object.entries(topics)) {
        const msg = { op: 'subscribe', topic, type, queue_length: 1, compression: 'none' }
        ws.send(JSON.stringify(msg)); ws.send(JSON.stringify(msg))
      }
      await new Promise(resolve => setTimeout(resolve, 550))
      const stats = (await (await request('/sessions/' + s.id)).json()).data
      assert.deepEqual(stats.subscriptions, [9])
      assert.equal(received.filter(m => m.topic === '/map').length, 1)
      assert.equal(received.filter(m => m.topic === '/move_base/global_costmap/costmap').length, 1)
      assert.ok(received.some(m => m.topic === '/move_base/local_costmap/costmap'))
      assert.ok(received.some(m => m.topic === '/particlecloud'))
      assert.equal(received.filter(m => m.topic === '/tf_static').length, 1)
      const scans = received.filter(m => m.topic === '/scan')
      assert.ok(scans.length >= 3 && scans.length <= 6)
      assert.equal(new Set(scans.map(m => m.msg.header.seq)).size, scans.length)
      assert.ok(scans.every(m => Date.now() - (m.msg.header.stamp.secs * 1000 + m.msg.header.stamp.nsecs / 1e6) < 1000))
      await close(ws)
    }
    assert.equal((await (await request('/sessions/' + s.id)).json()).data.active, 0)
    await request('/sessions/' + s.id, { method: 'DELETE' })
  })
  await t.test('reject publish, advertise, arbitrary service, bad type/topic, invalid JSON, binary and oversized frames', async () => {
    const s = await session()
    for (const payload of [
      { op: 'publish', topic: '/cmd_vel', msg: {} }, { op: 'advertise', topic: '/drive/goal' },
      { op: 'call_service', service: '/vizanti/save_map', args: {} },
      { op: 'subscribe', topic: '/secret', type: 'std_msgs/String' },
      { op: 'subscribe', topic: '/scan', type: 'std_msgs/String' }, '{invalid', Buffer.from([0, 1]), 'x'.repeat(17000),
    ]) {
      const ws = await connect(s), closed = once(ws, 'close')
      ws.send(typeof payload === 'string' || Buffer.isBuffer(payload) ? payload : JSON.stringify(payload))
      const [code] = await closed
      assert.ok([1008, 1009].includes(code))
    }
    await request('/sessions/' + s.id, { method: 'DELETE' })
  })
  await t.test('revocation and maintenance close active subscriptions', async () => {
    const s = await session(), ws = await connect(s), closed = once(ws, 'close')
    await app.prisma.user.update({ where: { id: user.id }, data: { isEnabled: false } })
    assert.equal((await closed)[0], 1008)
    await app.prisma.user.update({ where: { id: user.id }, data: { isEnabled: true } })
    const ws2 = await connect(s), closed2 = once(ws2, 'close')
    await app.prisma.systemConfig.update({ where: { id: 'system' }, data: { appEnabled: false } })
    assert.equal((await closed2)[0], 1008)
    await app.prisma.systemConfig.update({ where: { id: 'system' }, data: { appEnabled: true } })
    await request('/sessions/' + s.id, { method: 'DELETE' })
  })
  await t.test('agent, camera and Edge authenticated handshakes still reach their own handlers', async () => {
    const agent = new WebSocket(app.base.replace('http:', 'ws:') + '/ws/agents', { headers: { Authorization: `Bearer ${process.env.AGENT_SHARED_SECRET}` } })
    await once(agent, 'open')
    let reply = nextMessage(agent)
    agent.send(JSON.stringify({ type: 'AGENT_REGISTER', deviceId: 'nav-test-device', agentId: 'nav-test-agent', agentType: 'orangepi-yolo-agent', capabilities: [] }))
    assert.equal((await reply).type, 'AGENT_REGISTER_ACK')
    await close(agent)
    const camera = new WebSocket(app.base.replace('http:', 'ws:') + '/edge/camera', { headers: { Authorization: `Bearer ${process.env.CAMERA_INGEST_TOKEN}` } })
    await once(camera, 'open'); reply = nextMessage(camera)
    camera.send(JSON.stringify({ type: 'CAMERA_REGISTER', deviceId: 'nav-test-device', cameraId: 'synthetic-camera' }))
    assert.equal((await reply).type, 'CAMERA_REGISTER_ACK')
    await close(camera)
    const edgeToken = 'local-test-edge'
    await app.prisma.edgeDevice.create({ data: { deviceId: 'nav-test-device', tokenHash: await bcrypt.hash(edgeToken, 4) } })
    const edge = new WebSocket(app.base.replace('http:', 'ws:') + '/edge/ros')
    await once(edge, 'open'); reply = nextMessage(edge)
    edge.send(JSON.stringify({ op: 'hello', deviceId: 'nav-test-device', token: edgeToken, topics: {}, capabilities: [] }))
    assert.equal((await reply).op, 'hello_ack')
    await close(edge)
    // Allow existing Edge handler to finish its asynchronous disconnect DB update.
    await new Promise(resolve => setTimeout(resolve, 100))
  })
})
