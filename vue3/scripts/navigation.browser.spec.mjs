import { test, expect } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
const button = (page, text) => page.locator('uni-button').filter({ hasText: text })

async function login(page, user = 'nav-demo') {
  await page.goto('/#/pages/auth/login')
  await page.locator('input').nth(0).fill(user)
  await page.locator('input').nth(1).fill('navigation-demo')
  await button(page, '登录').click()
  await button(page, '导航工作台 ›').click()
  await expect(page.getByText('登录成功', { exact: true })).toBeHidden()
}
async function iframe(page) {
  const element = await page.locator('iframe').elementHandle()
  return element.contentFrame()
}
test('sidebar labels stay readable and scroll into view at short and zoomed viewport sizes', async ({ page }) => {
  await login(page)
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  for (const viewport of [{ width: 1680, height: 800 }, { width: 1366, height: 600 }, { width: 1024, height: 600 }, { width: 800, height: 600 }]) {
    await page.setViewportSize(viewport)
    const layers = page.locator('.nav-sidebar .nav-layer')
    await expect(layers).toHaveCount(9)
    for (const layer of await layers.all()) {
      await layer.scrollIntoViewIfNeeded()
      const geometry = await layer.evaluate(element => {
        const box = element.getBoundingClientRect(), panel = element.parentElement.getBoundingClientRect()
        const range = document.createRange(); range.selectNodeContents(element)
        const text = range.getBoundingClientRect()
        // Chromium can round the scroll offset while the box keeps a fractional CSS pixel.
        return { height: box.height, textFits: text.top >= box.top && text.bottom <= box.bottom && text.left >= box.left && text.right <= box.right,
          inPanel: text.top >= panel.top && text.bottom <= panel.bottom && box.top >= panel.top - 1 && box.bottom <= panel.bottom + 1,
          scrolls: element.parentElement.scrollHeight > element.parentElement.clientHeight }
      })
      expect(geometry.height).toBeGreaterThanOrEqual(32)
      expect(geometry.textFits).toBe(true)
      expect(geometry.inPanel).toBe(true)
      expect(geometry.scrolls).toBe(true)
    }
    await layers.last().click()
    await expect((await iframe(page)).locator('#global_costmap_canvas')).toHaveCSS('visibility', 'hidden')
    await layers.last().click()
    await expect((await iframe(page)).locator('#global_costmap_canvas')).toHaveCSS('visibility', 'visible')
  }
  await page.setViewportSize({ width: 1366, height: 700 })
  await page.locator('.nav-sidebar').evaluate(element => { element.scrollTop = 0 })
  await button(page, '显示全图').click()
  await mkdir('docs/releases/V-3.0.0', { recursive: true })
  await page.screenshot({ path: 'docs/releases/V-3.0.0/navigation-sidebar-fixed.png' })
  await button(page, '‹ 设备概况').click()
})

test('real Vizanti rendering, geometry, interaction, reconnect and exit lifecycle', async ({ page }) => {
  const failures = []
  page.on('pageerror', error => failures.push(error.message))
  // Instrument only this app's parent-window listener/timer; iframe realms die with their element.
  await page.addInitScript(() => {
    const timers = new Set(), listeners = new Set()
    const interval = window.setInterval.bind(window), clear = window.clearInterval.bind(window)
    window.setInterval = (fn, ms, ...args) => {
      const id = interval(fn, ms, ...args)
      if (ms === 500 && String(fn).includes('stale')) timers.add(id)
      return id
    }
    window.clearInterval = id => { timers.delete(id); clear(id) }
    const add = window.addEventListener.bind(window), remove = window.removeEventListener.bind(window)
    window.addEventListener = (type, fn, ...args) => { if (type === 'message' && String(fn).includes('cleanscout-nav')) listeners.add(fn); add(type, fn, ...args) }
    window.removeEventListener = (type, fn, ...args) => { if (type === 'message') listeners.delete(fn); remove(type, fn, ...args) }
    window.navigationResources = () => ({ timers: timers.size, listeners: listeners.size })
  })
  const sockets = []
  page.on('websocket', socket => { if (socket.url().includes('/navigation/')) sockets.push(socket) })
  const sessionIds = []
  page.on('response', async response => {
    if (response.url().endsWith('/api/navigation/sessions') && response.request().method() === 'POST' && response.status() === 201) sessionIds.push((await response.json()).data.id)
  })
  const token = (await (await page.request.post('/api/auth/login', { data: { username: 'nav-demo', password: 'navigation-demo' } })).json()).data.token
  async function expectReleased() {
    for (const id of sessionIds) {
      await expect.poll(async () => (await page.request.get(`/api/navigation/sessions/${id}`, { headers: { Authorization: `Bearer ${token}` } })).status()).toBe(404)
    }
    expect(await page.evaluate(() => window.navigationResources())).toEqual({ timers: 0, listeners: 0 })
  }
  await login(page)
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  let child = await iframe(page)
  await expect(child.locator('#map_default_canvas')).toBeVisible()
  await expect(child.locator('#scan_default_status')).toContainText('正常')
  await expect(child.locator('#global_path_status')).toContainText('正常')
  await expect(child.locator('#local_path_status')).toContainText('正常')
  expect(await page.evaluate(() => window.navigationResources())).toEqual({ timers: 1, listeners: 1 })
  await button(page, '全屏').click()
  await expect.poll(() => page.evaluate(() => !!document.fullscreenElement)).toBe(true)
  await button(page, '全屏').click()
  await expect.poll(() => page.evaluate(() => !!document.fullscreenElement)).toBe(false)
  await button(page, '显示全图').click()
  const geometry = await child.evaluate(async () => {
    const { view } = await import(`${base_url}/js/modules/view.js`)
    const a = view.fixedToScreen({ x: 0, y: 0 }), x = view.fixedToScreen({ x: 1, y: 0 }), y = view.fixedToScreen({ x: 0, y: 1 })
    return { x: x.x - a.x, y: y.y - a.y, scale: view.scale }
  })
  expect(geometry.x).toBeCloseTo(geometry.scale)
  expect(geometry.y).toBeCloseTo(-geometry.scale)
  // Pixel evidence from upstream scan canvas against independently specified wall segments.
  async function checkScanPixels() {
    return child.evaluate(async () => {
      const { view } = await import(`${base_url}/js/modules/view.js`)
      const canvas = document.getElementById('scan_default_canvas'), data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data
      const corners = [[-2,-1],[7,-1],[7,2],[5,2],[5,5],[-2,5]].map(([x,y]) => view.fixedToScreen({x,y}))
      let count = 0, outside = 0
      for (let y = 0; y < canvas.height; y++) for (let x = 0; x < canvas.width; x++) {
        if (data[(y * canvas.width + x) * 4 + 3] < 128) continue
        count++
        const distance = Math.min(...corners.map((a, i) => {
          const b = corners[(i+1)%corners.length], dx = b.x-a.x, dy=b.y-a.y
          const t = Math.max(0,Math.min(1,((x-a.x)*dx+(y-a.y)*dy)/(dx*dx+dy*dy)))
          return Math.hypot(x-a.x-t*dx,y-a.y-t*dy)
        }))
        if (distance > 5) outside++
      }
      return { count, outside }
    })
  }
  let pixels = await checkScanPixels()
  expect(pixels.count).toBeGreaterThan(200)
  expect(pixels.outside).toBe(0)
  await child.waitForFunction(async () => {
    const { tf } = await import(`${base_url}/js/modules/tf.js`)
    const q = tf.absoluteTransforms.base_link?.rotation
    return q && Math.abs(q.z - Math.SQRT1_2) < 0.002
  }, null, { timeout: 20000 })
  pixels = await checkScanPixels()
  expect(pixels.count).toBeGreaterThan(200); expect(pixels.outside).toBe(0)
  await mkdir('docs/releases/V-3.0.0', { recursive: true })
  await page.screenshot({ path: 'docs/releases/V-3.0.0/navigation-live.png' })
  await button(page, '激光扫描').click()
  await expect(child.locator('#scan_default_canvas')).toHaveCSS('visibility', 'hidden')
  await button(page, '激光扫描').click()
  await button(page, '跟随机器人').click()
  await expect.poll(() => child.evaluate(async () => {
    const { view } = await import(`${base_url}/js/modules/view.js`), { tf } = await import(`${base_url}/js/modules/tf.js`)
    return Math.abs(view.center.x-tf.absoluteTransforms.base_link.translation.x) + Math.abs(view.center.y+tf.absoluteTransforms.base_link.translation.y)
  })).toBeLessThan(0.01)
  await button(page, '显示全图').click()
  const previous = await child.evaluate(async () => (await import(`${base_url}/js/modules/view.js`)).view.scale)
  const box = await page.locator('iframe').boundingBox()
  await page.mouse.move(box.x+box.width/2, box.y+box.height/2)
  await page.mouse.wheel(0, -180)
  await expect.poll(() => child.evaluate(async () => (await import(`${base_url}/js/modules/view.js`)).view.scale)).toBeGreaterThan(previous)
  const center = await child.evaluate(async () => (await import(`${base_url}/js/modules/view.js`)).view.center.x)
  await page.mouse.down(); await page.mouse.move(box.x+box.width/2+100,box.y+box.height/2+40,{steps:8}); await page.mouse.up()
  await expect.poll(() => child.evaluate(async () => (await import(`${base_url}/js/modules/view.js`)).view.center.x)).not.toBe(center)
  await child.evaluate(async () => {
    const socket = (await import(`${base_url}/js/modules/rosbridge.js`)).rosbridge.ros.socket
    window.savedNavigationMessage = socket.onmessage; socket.onmessage = () => {}
  })
  await expect(page.getByTestId('nav-status')).toContainText('数据已过期')
  await page.screenshot({ path: 'docs/releases/V-3.0.0/navigation-stale.png' })
  await child.evaluate(async () => {
    (await import(`${base_url}/js/modules/rosbridge.js`)).rosbridge.ros.socket.onmessage = window.savedNavigationMessage
    delete window.savedNavigationMessage
  })
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  // Suspend incoming messages without swapping to another datasource.
  await child.evaluate(async () => (await import(`${base_url}/js/modules/rosbridge.js`)).rosbridge.ros.close())
  await expect(page.getByTestId('nav-status')).toContainText('连接已中断')
  await page.screenshot({ path: 'docs/releases/V-3.0.0/navigation-disconnected.png' })
  await button(page, '重新连接').click()
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  child = await iframe(page)
  await expect(child.locator('#map_default_status')).toContainText('正常')
  await expect.poll(() => child.evaluate(async () => !!(await import(`${base_url}/js/modules/tf.js`)).tf.absoluteTransforms.laser)).toBe(true)
  await page.reload()
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  await button(page, '‹ 设备概况').click()
  await expect(page.locator('iframe')).toHaveCount(0)
  // Chromium may omit a WS close event when the owning iframe is destroyed on reload.
  // Verify server deletion (which closes its socket) and parent resources, not that observer artifact.
  await expectReleased()
  for (let i=0;i<2;i++) {
    await button(page, '导航工作台 ›').click()
    await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
    await expect(page.locator('iframe')).toHaveCount(1)
    await button(page, '‹ 设备概况').click()
    await expectReleased()
  }
  expect(failures).toEqual([])
})
test('Chinese upstream controls preserve protocol values, settings and keyboard access', async ({ page }) => {
  await login(page)
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  const child = await iframe(page)
  await button(page, '使用说明').click()
  await expect(page.getByRole('link', { name: '查看使用的原版源码' })).toHaveAttribute('href', /MoffKalast\/vizanti\/tree\/1eb2d3b/)
  await button(page, '使用说明').click()
  for (const [id, label] of Object.entries({ settings_default: '全局设置', grid_default: '米制网格', map_default: '地图', scan_default: '激光扫描', global_path: '全局路径', local_path: '局部路径', tf_default: 'TF 坐标系', particle_cloud: '定位粒子云', local_costmap: '局部代价地图', global_costmap: '全局代价地图' })) {
    await child.getByRole('button', { name: `设置${label}`, exact: true }).click()
    const dialog = child.getByRole('dialog', { name: label, exact: true })
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('h3')).toHaveText(label)
    await expect(dialog.locator('.status')).toContainText('状态：正常')
    await dialog.getByRole('button', { name: '关闭 ×' }).click()
    await expect(dialog).toBeHidden()
  }
  await child.getByRole('button', { name: '设置米制网格', exact: true }).focus()
  await page.keyboard.press('Enter')
  await expect(child.locator('#grid_default_modal')).toBeVisible()
  await child.locator('#grid_default_autoscale').selectOption({ label: '细' })
  await expect(child.locator('#grid_default_autoscale')).toHaveValue('Fine')
  await expect.poll(() => child.evaluate(async () => (await import(`${base_url}/js/modules/persistent.js`)).settings.grid_default.autoscale)).toBe('Fine')
  await child.locator('#grid_default_autoscale').selectOption({ label: '关闭' })
  await page.keyboard.press('Escape')
  await expect(child.locator('#grid_default_modal')).toBeHidden()
  await child.getByRole('button', { name: '设置地图', exact: true }).click()
  await child.locator('#map_default_colour_scheme').selectOption({ label: '代价地图' })
  await expect(child.locator('#map_default_colour_scheme')).toHaveValue('costmap')
  await child.locator('#map_default_colour_scheme').selectOption({ label: '地图' })
  await expect(child.locator('#map_default_topic')).toHaveValue('/map')
  await expect(child.locator('#settings_default_fixedframe')).toHaveValue('map')
  await page.screenshot({ path: 'docs/releases/V-3.0.0/navigation-settings-zh.png' })
  await child.getByRole('button', { name: '关闭 ×' }).filter({ visible: true }).click()
  await child.getByRole('button', { name: '设置激光扫描', exact: true }).click()
  await expect(child.locator('#scan_default_modal')).toContainText('扫描坐标系：laser')
  await expect(child.locator('#scan_default_topic')).toHaveValue('/scan')
  // No remaining English prose in any served, visible settings surface; identifiers/units are expected.
  const untranslated = await child.evaluate(() => {
    const walker = document.createTreeWalker(document.getElementById('modal_container'), NodeFilter.SHOW_TEXT)
    const result = []
    while (walker.nextNode()) {
      const node = walker.currentNode, value = node.data.trim()
      if (node.parentElement.closest('[hidden],script,style,select,.live_data_display')) continue
      if (/[A-Za-z]{2,}\s+[A-Za-z]{2,}/.test(value) && !/[\u4e00-\u9fff]/.test(value)) result.push(value)
    }
    return result
  })
  expect(untranslated).toEqual([])
  await button(page, '设备概况').click()
})

test('my.rviz defaults override the old demo profile and all added layers render and reconnect', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('cleanscout-v3-nav-sim-v1', JSON.stringify({
    settings_default: { background_color: '#ff0000', fixed_frame: 'wrong' }, map_default: { opacity: 0.1 },
  })))
  await login(page)
  await expect(page.getByTestId('nav-profile')).toContainText('my.rviz · 9 个图层')
  let child = await iframe(page)
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  const settings = await child.evaluate(async () => JSON.parse(JSON.stringify((await import(`${base_url}/js/modules/persistent.js`)).settings)))
  expect(settings.navbar).toHaveLength(10)
  expect(settings.settings_default).toMatchObject({ fixed_frame: 'map', background_color: '#303030' })
  expect(settings.map_default.topic).toBe('/map'); expect(Number(settings.map_default.opacity)).toBeCloseTo(0.7)
  expect(Number(settings.scan_default.thickness)).toBeCloseTo(0.08)
  expect(settings.scan_default.color).toBe('#ffffff')
  expect(settings.global_path.color).toBe('#19ff00'); expect(settings.local_path.color).toBe('#19ff00')
  expect(settings.particle_cloud).toMatchObject({ topic: '/particlecloud', color: '#ff1900' })
  expect(settings.tf_default).toMatchObject({ show_names: true, show_axes: true, show_lines: true })
  expect(settings.view.center.x).toBeCloseTo(1.98984)
  expect(settings.view.center.y).toBeCloseTo(1.254748)
  await button(page, '显示全图').click()
  for (const [id, label] of [['particle_cloud', '定位粒子云'], ['local_costmap', '局部代价地图'], ['global_costmap', '全局代价地图']]) {
    await expect(child.locator(`#${id}_status`)).toContainText('正常')
    await expect.poll(() => child.evaluate(id => {
      const canvas = document.getElementById(`${id}_canvas`)
      const data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data
      let painted = 0
      for (let i = 3; i < data.length; i += 4) if (data[i] > 0) painted++
      return painted
    }, id)).toBeGreaterThan(50)
    await button(page, label).click()
    await expect(child.locator(`#${id}_canvas`)).toHaveCSS('visibility', 'hidden')
    await button(page, label).click()
  }
  await expect.poll(() => child.evaluate(async () => Object.keys((await import(`${base_url}/js/modules/tf.js`)).tf.absoluteTransforms).includes('wheel_rr'))).toBe(true)
  await page.screenshot({ path: 'docs/releases/V-3.0.0/navigation-my-rviz.png' })
  await button(page, '重新连接').click()
  await expect(page.getByTestId('nav-status')).toContainText('模拟数据在线')
  child = await iframe(page)
  for (const id of ['map_default', 'local_costmap', 'global_costmap', 'particle_cloud']) await expect(child.locator(`#${id}_status`)).toContainText('正常')
  await button(page, '设备概况').click()
})

test('disabled catalog and broken network are explicit, never fake-online fallbacks', async ({ page }) => {
  await page.route('**/api/navigation/devices', route => route.fulfill({ json: { success: true, data: [] } }))
  await login(page)
  await expect(page.getByTestId('nav-status')).toContainText('没有可用设备')
  await expect(page.locator('iframe')).toHaveCount(0)
  await page.unroute('**/api/navigation/devices')
  await page.route('**/api/navigation/devices', route => route.abort('internetdisconnected'))
  await button(page, '重新连接').click()
  await expect(page.getByTestId('nav-status')).toContainText('连接已中断')
  await expect(page.locator('iframe')).toHaveCount(0)
})
test('no grant has an explicit denied state and no iframe/socket', async ({ page }) => {
  await login(page, 'nav-denied')
  await expect(page.getByTestId('nav-status')).toContainText('没有设备权限')
  await expect(page.locator('iframe')).toHaveCount(0)
})
