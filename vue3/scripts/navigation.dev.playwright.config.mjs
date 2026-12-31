import { defineConfig } from '@playwright/test'
import config from './navigation.playwright.config.mjs'

// Explicitly exercise the running npm run dev:navigation service, including Vite's proxy.
// The default regression still owns a separate, freshly built server on 5179.
export default defineConfig({
  ...config,
  webServer: undefined,
  use: { ...config.use, baseURL: 'http://127.0.0.1:5178' },
})
