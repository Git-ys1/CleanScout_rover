import { defineConfig } from 'vite'
import uni from '@dcloudio/vite-plugin-uni'
// https://vitejs.dev/config/
export default defineConfig({
  server: {
    proxy: {
      '/api': { target: process.env.VITE_LOCAL_BACKEND_URL || 'http://127.0.0.1:3000' },
      '/navigation': { target: process.env.VITE_LOCAL_BACKEND_URL || 'http://127.0.0.1:3000', ws: true },
    },
  },
  plugins: [
    uni(),
  ],
})
