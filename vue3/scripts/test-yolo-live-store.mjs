import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import { pathToFileURL, fileURLToPath } from 'node:url'
import path from 'node:path'
import { build } from 'esbuild'
import { createPinia, setActivePinia } from 'pinia'

const root = fileURLToPath(new URL('../', import.meta.url))
const temporary = path.join(root, '.test-tmp')
await mkdir(temporary, { recursive: true })
const directory = await mkdtemp(path.join(temporary, 'yolo-store-'))
const output = path.join(directory, 'store.mjs')
await build({ stdin: { contents: "export { useYoloLiveStore } from './src/stores/yoloLive.js';", resolveDir: root },
  bundle: true, platform: 'node', format: 'esm', external: ['pinia', 'vue'], outfile: output,
  define: { 'import.meta.env': JSON.stringify({ VITE_API_BASE_URL: 'http://127.0.0.1:3000/api' }) } })
const { useYoloLiveStore } = await import(pathToFileURL(output).href)
const tick = () => new Promise(resolve => setImmediate(resolve))

await test('live switch is opt-in and discards late frames across close/reopen and page changes', async t => {
  t.after(async () => {
    if (!path.resolve(directory).startsWith(path.resolve(temporary) + path.sep)) throw new Error('Invalid test path')
    await rm(directory, { recursive: true, force: true })
  })
  const requests = []
  globalThis.uni = { getStorageSync: () => 'test-user-token', request: options => requests.push(options) }
  const respond = (request, name) => request.success({ statusCode: 200, data: { success: true,
    data: { fresh: true, revision: requests.length, capturedAtMs: Date.now(), imageBase64: name } } })
  setActivePinia(createPinia())
  const store = useYoloLiveStore()
  store.open('home')
  assert.equal(store.enabled, false)
  store.togglePause()
  assert.equal(store.paused, false)
  assert.equal(requests.length, 0)
  store.toggle()
  assert.equal(requests.length, 1)
  respond(requests[0], 'first-live-frame'); await tick()
  assert.equal(store.frame.imageBase64, 'first-live-frame')

  // Pause preserves the displayed frame and ignores in-flight updates.
  const beforePause = requests.at(-1)
  const countBeforePause = requests.length
  store.togglePause()
  assert.equal(store.paused, true)
  assert.equal(store.frame.imageBase64, 'first-live-frame')
  respond(beforePause, 'late-after-pause'); await tick()
  assert.equal(store.frame.imageBase64, 'first-live-frame')
  assert.equal(requests.length, countBeforePause)
  assert.equal(store.running, false)
  store.togglePause()
  assert.equal(store.paused, false)
  assert.equal(store.frame.imageBase64, undefined)
  respond(requests.at(-1), 'resumed-live-frame'); await tick()
  assert.equal(store.frame.imageBase64, 'resumed-live-frame')

  // Closing clears the picture immediately; a late response cannot restore it.
  const beforeClose = requests.at(-1)
  store.toggle()
  assert.equal(store.frame.imageBase64, undefined)
  respond(beforeClose, 'late-after-close'); await tick()
  assert.equal(store.frame.imageBase64, undefined)
  assert.equal(store.running, false)

  // Reopening during an old in-flight request must start a new generation.
  store.toggle()
  const oldRequest = requests.at(-1)
  store.toggle(); store.toggle()
  respond(oldRequest, 'old-generation'); await tick()
  assert.equal(store.frame.imageBase64, undefined)
  const freshRequest = requests.at(-1)
  assert.notEqual(freshRequest, oldRequest)
  respond(freshRequest, 'reopened-live-frame'); await tick()
  assert.equal(store.frame.imageBase64, 'reopened-live-frame')

  const hiddenRequest = requests.at(-1)
  store.close('home')
  respond(hiddenRequest, 'hidden-page-frame'); await tick()
  assert.equal(store.frame.imageBase64, undefined)
  assert.equal(store.running, false)
  store.open('chat')
  respond(requests.at(-1), 'chat-live-frame'); await tick()
  assert.equal(store.frame.imageBase64, 'chat-live-frame')
  store.togglePause()
  store.toggle()
  assert.equal(store.enabled, false)
  assert.equal(store.paused, false)
  assert.equal(store.frame.imageBase64, undefined)
  requests.at(-1).fail({ errMsg: 'late failure after close' }); await tick()
  assert.equal(store.error, '')
  assert.equal(store.running, false)
})
