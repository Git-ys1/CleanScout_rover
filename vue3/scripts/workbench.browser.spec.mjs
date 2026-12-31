import { test, expect } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
const button = (page, text) => page.locator('uni-button').filter({ hasText: text })
const adminPassword = process.env.WORKBENCH_TEST_ADMIN_PASSWORD || 'navigation-demo'
test.afterEach(async ({ page }, testInfo) => {
  const username = testInfo.annotations.find(item => item.type === 'created-user')?.description
  if (!username) return
  const response = await page.request.post('/api/auth/login', { data: { username: 'admin', password: adminPassword } })
  if (!response.ok()) throw new Error('Test account cleanup login failed')
  const { data } = await response.json(), headers = { Authorization: `Bearer ${data.token}` }
  const users = await page.request.get('/api/admin/users', { headers })
  const target = (await users.json()).data.find(user => user.username === username)
  if (target) expect((await page.request.delete(`/api/admin/users/${target.id}`, { headers })).ok()).toBe(true)
})
async function login(page) {
  await page.goto('/#/pages/auth/login')
  await page.locator('input').nth(0).fill('admin'); await page.locator('input').nth(1).fill(adminPassword)
  await button(page, /^登录$/).click(); await expect(page.locator('.workspace-brand')).toBeVisible()
  await expect(page.getByText('登录成功', { exact: true })).toBeHidden()
}
test('desktop and mobile workspaces, account lifecycle and mock chat through the real backend', async ({ page }, testInfo) => {
  const errors = []; page.on('pageerror', e => errors.push(e.stack || e.message))
  await page.addInitScript(() => { window.testRejections = []; window.addEventListener('unhandledrejection', e => window.testRejections.push(e.reason?.errMsg || e.reason?.message || String(e.reason))) })
  await mkdir('docs/releases/V-3.0.1', { recursive: true })
  await page.goto('/#/pages/auth/login'); await page.screenshot({ path: 'docs/releases/V-3.0.1/login.png' })
  await login(page)
  await page.screenshot({ path: 'docs/releases/V-3.0.1/overview.png' })
  await button(page, /^♙账号管理/).click()
  await expect(page.locator('.user-table-row[data-username="admin"]')).toBeVisible()
  const own = page.locator('.user-table-row[data-username="admin"]')
  await expect(button(own, /^删除$/)).toHaveAttribute('disabled', 'true')
  await button(page, '＋ 创建用户').click()
  const dialog = page.getByRole('dialog')
  const username = `ui-${Date.now()}`
  testInfo.annotations.push({ type: 'created-user', description: username })
  await dialog.locator('input').nth(0).fill(username); await dialog.locator('input').nth(1).fill('ui-test-password')
  await button(dialog, '保存账号').click(); await expect(dialog).toBeHidden()
  await page.locator('.search-field input').fill(username)
  const row = page.locator('.user-table-row').filter({ hasText: username })
  await expect(row).toBeVisible(); await page.screenshot({ path: 'docs/releases/V-3.0.1/accounts.png' })
  await button(row, /^编辑$/).click(); await dialog.locator('input').nth(1).fill('ui-reset-password')
  await button(dialog, '保存账号').click(); await expect(dialog).toBeHidden()
  const signIn = await page.request.post('/api/auth/login', { data: { username, password: 'ui-reset-password' } })
  expect(signIn.status()).toBe(200)
  await button(row, /^停用$/).click(); await expect(row).toContainText('已停用')
  expect((await page.request.post('/api/auth/login', { data: { username, password: 'ui-reset-password' } })).status()).toBe(403)
  await button(row, /^启用$/).click(); await expect(row).toContainText('已启用')
  await button(row, /^删除$/).click(); await expect(button(dialog, '确认删除')).toHaveAttribute('disabled', 'true')
  await dialog.locator('input').fill(username); await button(dialog, '确认删除').click()
  await expect(dialog).toBeHidden(); await expect(row).toHaveCount(0)
  expect((await page.request.post('/api/auth/login', { data: { username, password: 'ui-reset-password' } })).status()).toBe(401)
  await button(page, /^◌智能助手/).click(); await expect(page.locator('.composer-input')).toBeVisible()
  await expect(page.getByText('用户已启用', { exact: true })).toBeHidden()
  await page.screenshot({ path: 'docs/releases/V-3.0.1/chat-empty.png' })
  const replyCount = await page.locator('.bubble-card.assistant').count()
  await page.locator('textarea').fill('请说明你的工作方式'); await button(page, /^发送 ↑$/).click()
  await expect(page.locator('.bubble-card.assistant')).toHaveCount(replyCount + 1)
  await expect(page.locator('.bubble-card.assistant').last()).toContainText('模拟回复')
  await expect(page.locator('textarea')).toHaveValue('')
  await expect(button(page, '停止等待')).toHaveCount(0)
  await expect(page.locator('.chat-error')).toHaveCount(0)
  await page.screenshot({ path: 'docs/releases/V-3.0.1/chat.png' })
  for (const size of [{ width: 1366, height: 600 }, { width: 800, height: 600 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(size)
    const composer = await page.locator('.composer-card').boundingBox()
    expect(composer.y + composer.height).toBeLessThanOrEqual(size.height + 1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(size.width)
    await expect(button(page, /^发送 ↑$/)).toBeVisible()
  }
  await page.screenshot({ path: 'docs/releases/V-3.0.1/chat-mobile.png' })
  await page.getByLabel('我的账号', { exact: true }).click()
  await expect(button(page, /^退出登录$/)).toBeVisible()
  expect(await page.evaluate(() => window.testRejections)).toEqual([])
  expect(errors).toEqual([])
})

test('streaming frontend shows fragments before completion and marks cancellation as incomplete', async ({ page }) => {
  await login(page)
  await button(page, /^◌智能助手/).click()
  await page.evaluate(() => {
    const original = window.fetch.bind(window)
    window.fetch = async (url, options) => {
      if (!String(url).endsWith('/chat/stream')) return original(url, options)
      let timer
      return new Response(new ReadableStream({
        start(controller) {
          const write = (event, data) => controller.enqueue(new TextEncoder().encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`))
          write('status', { message: '浏览器流式测试桩', transport: { mode: 'agnes', realtimeStreaming: true } })
          write('delta', { text: '第一段已显示。' })
          timer = setTimeout(() => { write('delta', { text: '第二段。' }); controller.close() }, 10000)
          options.signal.addEventListener('abort', () => { clearTimeout(timer); controller.error(new DOMException('Aborted', 'AbortError')) }, { once: true })
        }, cancel() { clearTimeout(timer) },
      }), { headers: { 'Content-Type': 'text/event-stream' } })
    }
  })
  await page.locator('textarea').fill('test streaming'); await button(page, /^发送 ↑$/).click()
  await expect(page.locator('.bubble-card.assistant').last()).toContainText('第一段已显示。')
  await expect(page.locator('.bubble-streaming')).toContainText('正在输出')
  await button(page, '停止等待').click()
  await expect(page.locator('.bubble-card.assistant').last()).toContainText('回复未完成')
  await expect(page.locator('textarea')).toHaveValue('test streaming')
  await expect(page.locator('.bubble-streaming')).toHaveCount(0)
})
