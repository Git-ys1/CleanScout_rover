// Opt-in real API check. Requires a CLI message containing LOCAL-301 in this account.
// No key or account password is embedded or printed.
import { chromium } from '@playwright/test'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import path from 'node:path'

if (!process.env.WORKBENCH_ADMIN_PASSWORD) throw new Error('Set WORKBENCH_ADMIN_PASSWORD for this explicit live test')
const temporary = path.resolve('.test-tmp/agent-browser')
await mkdir(temporary, { recursive: true })
process.env.TEMP = temporary; process.env.TMP = temporary
const browser = await chromium.launch({ channel: 'msedge', headless: true })
const button = (page, name) => page.locator('button, uni-button').filter({ hasText: name })
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 900 } })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.goto('http://127.0.0.1:5178/#/pages/auth/login')
  await page.locator('input').nth(0).fill('admin')
  await page.locator('input').nth(1).fill(process.env.WORKBENCH_ADMIN_PASSWORD)
  await button(page, /^登录$/).click()
  await page.locator('.workspace-brand').waitFor()
  await page.getByText('登录成功', { exact: true }).waitFor({ state: 'hidden' })
  await button(page, /智能助手/).click()
  await page.locator('.connection.online').waitFor({ timeout: 15000 })
  assert.match(await page.locator('.agent-message.user').first().innerText(), /终端[\s\S]*LOCAL-301/)
  if (!process.argv.includes('--capture-only')) {
    const count = await page.locator('.agent-message.assistant').count()
    await page.locator('.agent-composer textarea').fill('刚才我在终端给你的联调代号是什么？只回复代号。')
    await button(page, /^发送 ↑$/).click()
    await page.waitForFunction(n => document.querySelectorAll('.agent-message.assistant').length > n, count)
    await page.waitForFunction(() => !document.querySelector('.agent-message .streaming'), null, { timeout: 60000 })
  }
  assert.match(await page.locator('.agent-message.assistant').last().innerText(), /LOCAL-301/)
  assert.equal(await page.locator('.message-error,.error-banner').count(), 0)
  await mkdir('docs/releases/V-3.0.1', { recursive: true })
  await page.screenshot({ path: 'docs/releases/V-3.0.1/agent-local-desktop.png', fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  const box = await page.locator('.agent-composer').boundingBox()
  assert.ok(box.y + box.height <= 845)
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await page.screenshot({ path: 'docs/releases/V-3.0.1/agent-local-mobile.png', fullPage: true })
  assert.deepEqual(errors, [])
  console.log(process.argv.includes('--capture-only') ? 'PASS: existing conversation captured at desktop and mobile sizes; no API request' : 'PASS: CLI message visible in web; web reply retains CLI context; mobile composer visible; no browser errors')
} finally { await browser.close() }
