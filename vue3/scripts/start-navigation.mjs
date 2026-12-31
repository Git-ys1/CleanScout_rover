import { spawn, spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { startNavigationLocal } from '../backend/scripts/navigation-local.mjs'

const root = fileURLToPath(new URL('../', import.meta.url))
// Browser regression owns a fresh server; never silently exercise an older preview process.
const testing = process.argv.includes('--test'), uiPort = testing ? 5179 : 5178
const robot=process.argv.includes('--robot')
if(robot){
  process.env.NAV_LIVE_ENABLED='true'
  const index=process.argv.indexOf('--lan-host')
  if(index>=0)process.env.NAV_LAN_HOST=process.argv[index+1]
  if(!process.env.NAV_LAN_HOST)throw new Error('Use --lan-host <PC private IPv4> for the dedicated read-only Edge listener')
}
const textAgent = process.argv.includes('--agent')||robot
if (textAgent) process.env.LOCAL_TEXT_AGENT = 'true'
const uniCli = path.join(root, 'node_modules/@dcloudio/vite-plugin-uni/bin/uni.js')
if (testing) {
  // Exercise the actual H5 build. A second Vite watcher is unnecessary for browser regression.
  const build = spawnSync(process.execPath, [uniCli, 'build', '--mode', 'navigation'], {
    cwd: root, stdio: 'inherit', windowsHide: true,
    env: { ...process.env, CI: '1', VITE_AGENT_LOCAL: String(textAgent), VITE_API_BASE_URL: '/api', VITE_WS_BASE_URL: `ws://127.0.0.1:${uiPort}` },
  })
  if (build.error || build.status !== 0) process.exit(build.status || 1)
}
const app = await startNavigationLocal({ port: testing ? uiPort : 3013, frontendDirectory: testing ? path.join(root, 'dist/build/h5') : null, persistent: !testing })
const child = testing ? null : spawn(process.execPath, [uniCli,
  '--mode', 'navigation', '--host', '127.0.0.1', '--port', String(uiPort), '--strictPort'], {
  cwd: root, stdio: 'inherit', windowsHide: true,
  env: { ...process.env, VITE_AGENT_LOCAL: String(textAgent), ...(testing ? { CI: '1' } : {}), VITE_API_BASE_URL: '/api', VITE_WS_BASE_URL: app.base.replace('http:', 'ws:'), VITE_LOCAL_BACKEND_URL: app.base },
})
let closing = false
async function close(code = 0) {
  if (closing) return
  closing = true
  child?.kill()
  await app.close()
  process.exit(code)
}
child?.on('error', error => { console.error(error.message); close(1) })
child?.on('exit', code => close(code || 0))
process.on('SIGINT', () => close())
process.on('SIGTERM', () => close())
process.stdin.setEncoding('utf8')
process.stdin.on('data', value => { if (value.trim() === 'exit') close() })
console.log(`CleanScout workbench: http://127.0.0.1:${uiPort} · ${testing ? 'isolated test database' : 'persistent local database'} · Ctrl+C or type exit to stop`)
