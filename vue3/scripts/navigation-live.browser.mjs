// Explicit read-only validation against the currently connected robot; no ROS publishes.
import {chromium,expect} from '@playwright/test'
import assert from 'node:assert/strict'
import {mkdir} from 'node:fs/promises'
import path from 'node:path'
if(!process.env.WORKBENCH_ADMIN_PASSWORD)throw new Error('WORKBENCH_ADMIN_PASSWORD required')
const temporary=path.resolve('.test-tmp/navigation-live-browser');await mkdir(temporary,{recursive:true});process.env.TEMP=temporary;process.env.TMP=temporary
const browser=await chromium.launch({channel:'msedge',headless:true}),errors=[]
try{
  const page=await browser.newPage({viewport:{width:1440,height:940}})
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto('http://127.0.0.1:5178/#/pages/auth/login')
  await page.locator('input').nth(0).fill('admin');await page.locator('input').nth(1).fill(process.env.WORKBENCH_ADMIN_PASSWORD)
  await page.locator('uni-button,button').filter({hasText:/^登录$/}).click()
  await page.locator('.workspace-brand').waitFor();await page.getByText('登录成功',{exact:true}).waitFor({state:'hidden'});await page.goto('http://127.0.0.1:5178/#/pages/navigation/index')
  await expect(page.getByTestId('nav-status')).toContainText('实车数据在线',{timeout:40000})
  const frame=page.frames().find(f=>f.parentFrame()&&f.url().includes('/navigation/'))
  assert.ok(frame)
  const summary=await frame.evaluate(async()=>{
    const {rosbridge}=await import(location.pathname+'js/modules/rosbridge.js'),{tf}=await import(location.pathname+'js/modules/tf.js')
    const n=rosbridge.navigationState
    return {connected:n.connected,dimensions:[n.map.info.width,n.map.info.height],scanAgeMs:n.scanAgeMs,tfReady:n.tfReady,points:n.points.map(p=>({name:p.name,valid:p.valid})),frames:Object.keys(tf.absoluteTransforms),canvases:document.querySelectorAll('canvas').length}
  })
  assert.equal(summary.connected,true);assert.equal(summary.tfReady,true);assert.ok(summary.points.some(p=>p.name==='A'&&p.valid));assert.ok(summary.points.some(p=>p.name==='B'&&p.valid));assert.ok(summary.frames.includes('laser'))
  // Wait for the map worker to paint; measure alpha without exporting the private map.
  await expect.poll(()=>frame.evaluate(()=>{
    const c=document.getElementById('map_default_canvas'),ctx=c?.getContext('2d');if(!ctx)return 0
    const pixels=ctx.getImageData(0,0,c.width,c.height).data;let n=0;for(let i=3;i<pixels.length;i+=4)if(pixels[i])n++;return n
  })).toBeGreaterThan(1000)
  await expect.poll(()=>frame.evaluate(()=>{
    const c=document.getElementById('scan_default_canvas'),ctx=c?.getContext('2d');if(!ctx)return 0
    const pixels=ctx.getImageData(0,0,c.width,c.height).data;let n=0;for(let i=3;i<pixels.length;i+=4)if(pixels[i])n++;return n
  })).toBeGreaterThan(20)
  await mkdir('.runtime.local/navigation-live',{recursive:true})
  await page.screenshot({path:'.runtime.local/navigation-live/desktop.png'})
  assert.deepEqual(errors,[])
  console.log('PASS: real authenticated map painted, live scan/TF, A/B markers, no browser errors; '+JSON.stringify(summary))
}finally{await browser.close()}
