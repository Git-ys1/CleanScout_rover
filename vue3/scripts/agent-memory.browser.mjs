import { chromium,expect } from '@playwright/test'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import path from 'node:path'

if(!process.env.WORKBENCH_ADMIN_PASSWORD)throw new Error('WORKBENCH_ADMIN_PASSWORD required')
const base='http://127.0.0.1:3013',web='http://127.0.0.1:5178'
async function api(route,token,body,method=body===undefined?'GET':'POST'){
  const response=await fetch(base+'/api/'+route,{method,headers:{'Content-Type':'application/json',...(token?{Authorization:'Bearer '+token}:{})},body:body===undefined?undefined:JSON.stringify(body)})
  const value=await response.json()
  if(!response.ok)throw new Error(`HTTP ${response.status} at ${route}`)
  return value.data
}
const admin=await api('auth/login',null,{username:'admin',password:process.env.WORKBENCH_ADMIN_PASSWORD})
const username='memory-ui-'+Date.now(),password='test-memory-browser-only'
const user=await api('admin/users',admin.token,{username,password,role:'user'})
const account=await api('auth/login',null,{username,password})
const temporary=path.resolve('.test-tmp/memory-browser');await mkdir(temporary,{recursive:true})
process.env.TEMP=temporary;process.env.TMP=temporary
const browser=await chromium.launch({channel:'msedge',headless:true})
const button=(scope,text)=>scope.locator('uni-button,button').filter({hasText:text})
const errors=[]
async function login(page){
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto(web+'/#/pages/auth/login')
  await page.locator('input').nth(0).fill(username);await page.locator('input').nth(1).fill(password)
  await button(page,/^登录$/).click();await page.locator('.workspace-brand').waitFor()
  await page.getByText('登录成功',{exact:true}).waitFor({state:'hidden'})
  await button(page,/智能助手/).click();await page.locator('.connection.online').waitFor()
}
async function send(page,text){
  const count=await page.locator('.agent-message.assistant').count()
  await page.locator('.agent-composer textarea').fill(text);await button(page,/^发送 ↑$/).click()
  await expect(page.locator('.agent-message.assistant')).toHaveCount(count+1)
  await expect(page.locator('.streaming')).toHaveCount(0,{timeout:60000})
  await expect(page.locator('.message-error')).toHaveCount(0)
}
try{
  const context=await browser.newContext({viewport:{width:1440,height:920}}),page=await context.newPage()
  await login(page)
  await button(page,/^记忆$/).click()
  const dialog=page.getByRole('dialog',{name:'长期记忆'})
  await dialog.locator('textarea').fill('联调偏好：使用简洁中文')
  await button(dialog,/^添加记忆$/).click();await expect(dialog.locator('.memory-card')).toHaveCount(1)
  await button(dialog,/^编辑$/).click();await dialog.locator('textarea').fill('联调偏好：先结论，后说明')
  await button(dialog,/^保存修改$/).click();await expect(dialog.locator('.memory-card')).toContainText('先结论')
  await button(dialog,/^关闭$/).click()
  const old=(await api('agent-local/snapshot',account.token)).payload.conversation.id
  if(process.argv.includes('--live')){
    await send(page,'记住：我的测试代号是 MEM-302。请简短确认。')
  }
  await button(page.locator('.heading-buttons'),/^新对话$/).click()
  await expect(page.locator('.agent-message')).toHaveCount(0)
  assert.equal((await api('agent-local/conversations',account.token)).items.length,2)
  if(process.argv.includes('--live')){
    await send(page,'我在上一个会话要求记住的测试代号是什么？只回复代号。')
    await expect(page.locator('.agent-message.assistant').last()).toContainText('MEM-302')
    await api('agent-local/memories',account.token,{content:'月光柜的位置是东侧实验台',kind:'archive'})
    await send(page,'请调用 memory_search 查一下“月光柜”，然后告诉我它的位置。')
    await expect(page.locator('.agent-message.assistant').last()).toContainText('东侧')
  }
  await page.reload();await page.locator('.connection.online').waitFor()
  if(process.argv.includes('--live'))await expect(page.locator('.agent-message.assistant')).toHaveCount(2)
  const oldTitle=(await api('agent-local/conversations',account.token)).items.find(c=>c.id===old).title
  const row=page.locator('.conversation-item').filter({has:page.locator('.conversation-title').filter({hasText:oldTitle})}).last()
  await button(row,/^归档$/).click();await button(page,/^已归档$/).click()
  await expect(page.locator('.conversation-item')).toHaveCount(1)
  await button(page.locator('.conversation-item'),/^恢复$/).click()
  await expect(page.locator('.conversation-item')).toHaveCount(0)
  await button(page,/^最近$/).click();await expect(page.locator('.conversation-item')).toHaveCount(2)
  const target=page.locator('.conversation-item').filter({has:page.locator('.conversation-title').filter({hasText:oldTitle})}).last()
  page.once('dialog',d=>d.accept());await button(target,/^删除$/).click()
  await expect(page.locator('.conversation-item')).toHaveCount(1)
  assert.ok(!(await api('agent-local/memories',account.token)).some(m=>m.content.includes('MEM-302')))
  await button(page,/^记忆$/).click()
  const memoryRow=dialog.locator('.memory-card').filter({hasText:'先结论'})
  page.once('dialog',d=>d.accept());await button(memoryRow,/^删除$/).click()
  await expect(memoryRow).toHaveCount(0);await button(dialog,/^关闭$/).click()
  await mkdir('docs/releases/V-3.0.2',{recursive:true})
  await page.screenshot({path:'docs/releases/V-3.0.2/sessions.png'})

  const scrollContext=await browser.newContext({viewport:{width:1366,height:800}})
  await scrollContext.addInitScript(()=>{
    const original=window.fetch.bind(window)
    window.fetch=async(url,options)=>{
      if(!String(url).endsWith('/agent-local/events'))return original(url,options)
      let seq=0
      return new Response(new ReadableStream({start(controller){
        const write=(type,payload)=>controller.enqueue(new TextEncoder().encode(`event: agent\ndata: ${JSON.stringify({version:1,session_id:'scroll-test',seq:seq++,type,payload,request_id:'scroll-request'})}\n\n`))
        write('snapshot',{conversation:{id:'scroll-conversation',title:'流式滚动验证'},messages:[{id:'reply',role:'assistant',source:'agent',content:'',status:'streaming'}],busy:'scroll-request'})
        window.emitScrollTest=text=>write('text_delta',{message_id:'reply',text})
      }}),{headers:{'Content-Type':'text/event-stream'}})
    }
  })
  const scrollPage=await scrollContext.newPage();await login(scrollPage)
  await scrollPage.evaluate(async()=>{for(let i=0;i<24;i++){window.emitScrollTest(`第 ${i} 段：这是持续增长的流式回复，用于验证阅读位置。\n\n`);await new Promise(r=>setTimeout(r,35))}})
  const pane=scrollPage.locator('.agent-messages')
  await expect.poll(()=>pane.evaluate(e=>e.scrollHeight-e.scrollTop-e.clientHeight)).toBeLessThan(5)
  await pane.evaluate(e=>{e.scrollTop=0;e.dispatchEvent(new Event('scroll'))})
  await expect(scrollPage.locator('.back-latest')).toBeVisible()
  await scrollPage.evaluate(async()=>{for(let i=0;i<5;i++){window.emitScrollTest('继续输出，但用户在查看上文，不应强制滚动。\n\n');await new Promise(r=>setTimeout(r,35))}})
  assert.ok(await pane.evaluate(e=>e.scrollTop<5))
  await scrollPage.locator('.back-latest').click()
  await expect.poll(()=>pane.evaluate(e=>e.scrollHeight-e.scrollTop-e.clientHeight)).toBeLessThan(5)
  await scrollPage.screenshot({path:'docs/releases/V-3.0.2/stream-follow.png'})
  await scrollPage.setViewportSize({width:390,height:844})
  await expect(scrollPage.locator('.conversation-rail')).toHaveCount(0)
  const box=await scrollPage.locator('.agent-composer').boundingBox()
  assert.ok(box.y+box.height<=845)
  assert.ok(await scrollPage.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  await scrollPage.screenshot({path:'docs/releases/V-3.0.2/stream-follow-mobile.png'})
  assert.deepEqual(errors,[])
  console.log('PASS: memory CRUD, sessions create/archive/restore/delete, reload history, incremental follow, pause on user scroll, return to latest, mobile layout'+(process.argv.includes('--live')?', real cross-session core and archive recall':''))
}finally{
  await browser.close()
  await api('admin/users/'+user.id,admin.token,undefined,'DELETE')
}
