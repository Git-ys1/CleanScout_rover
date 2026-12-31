import { defineConfig } from '@playwright/test'
import config from './navigation.playwright.config.mjs'
const development = process.env.WORKBENCH_TEST_DEV === 'true'
export default defineConfig({ ...config, testMatch: 'workbench.browser.spec.mjs',
  outputDir: '../.test-tmp/workbench-browser',
  webServer: development ? undefined : config.webServer,
  use: { ...config.use, baseURL: development ? 'http://127.0.0.1:5178' : config.use.baseURL },
})
