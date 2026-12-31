// Isolated V regression harness only. No edits to Vue, no real device registration.
import fs from 'node:fs/promises'
import { syncBuiltinESMExports, createRequire } from 'node:module'
import { randomBytes } from 'node:crypto'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
const harness = new URL('../../../../../vue3/backend/scripts/navigation-local.mjs', import.meta.url)
const bcrypt = createRequire(harness)('bcrypt')
// Prisma on this Windows host fails if the SQLite file doesn't yet exist.
// Only create it in the fresh temporary test directory, after freshStore detection.
const write = fs.writeFile
fs.writeFile = async (file, ...args) => {
  if (typeof file === 'string' && /[\\/]\.test-tmp[\\/]navigation-[\w-]+[\\/]empty\.env$/.test(file))
    await write(file.slice(0,-9)+'workbench.db','',{flag:'wx'}).catch(e => { if (e.code !== 'EEXIST') throw e })
  return write(file,...args)
}
syncBuiltinESMExports()
if (process.argv[2] === '--regression') {
  await import(new URL('navigation.test.mjs',harness))
} else {
  const {startNavigationLocal} = await import(harness)
  const app = await startNavigationLocal({regression:true})
  fs.writeFile = write
  syncBuiltinESMExports()
  try {
    const token = randomBytes(24).toString('hex'), deviceId = 'nav-test-device'
    await app.prisma.edgeDevice.create({data:{deviceId,tokenHash:await bcrypt.hash(token,4)}})
    const {stdout} = await promisify(execFile)(process.argv[2] || 'python', ['-B',fileURLToPath(new URL('synthetic.py',import.meta.url)),new URL(app.base).port], {
      windowsHide:true,timeout:12000,env:{...process.env,EDGE_TEST_SECRET:token}
    })
    console.log(stdout.trim())
    const row = await app.prisma.deviceCache.findUnique({where:{deviceId}})
    assert.equal(JSON.parse(row.summaryJson).scanSummary.buckets.length,12)
    console.log('PASS: Express authenticated, stored 12 buckets; no navigation frames')
  } finally { await app.close() }
}
