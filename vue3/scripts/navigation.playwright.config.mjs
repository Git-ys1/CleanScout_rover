import { defineConfig } from '@playwright/test'
import { fileURLToPath } from 'node:url'
export default defineConfig({
  testDir: '.', testMatch: 'navigation.browser.spec.mjs', workers: 1, retries: 0,
  timeout: 60000, expect: { timeout: 15000 },
  outputDir: '../.test-tmp/navigation-browser', reporter: 'list',
  use: { baseURL: 'http://127.0.0.1:5179', browserName: 'chromium', channel: 'msedge', headless: true,
    viewport: { width: 1440, height: 940 }, screenshot: 'only-on-failure', trace: 'off' },
  webServer: { command: 'node scripts/start-navigation.mjs --test', cwd: fileURLToPath(new URL('../', import.meta.url)), url: 'http://127.0.0.1:5179', reuseExistingServer: false, timeout: 120000, stdout: 'pipe' },
})
