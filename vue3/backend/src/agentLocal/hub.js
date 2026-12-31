import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createInterface } from 'node:readline'
import { AgentStore, fail } from './store.js'

const root = fileURLToPath(new URL('../../../../OrangePi/agent/', import.meta.url))
const defaultDatabase = fileURLToPath(new URL('../../../.runtime.local/workbench/agent.sqlite', import.meta.url))
const terminal = new Set(['done', 'error', 'cancelled'])
export function createAgentHub({ launch, store: suppliedStore } = {}) {
  const sessions = new Map()
  let database = suppliedStore
  const store = () => database || (database = new AgentStore(process.env.LOCAL_AGENT_DB || defaultDatabase))
  const startWorker = launch || (() => spawn(process.env.CLEANSCOUT_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
    ['-B', '-u', '-m', 'cleanscout_agent.worker'], { cwd: root, windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, stdio: ['pipe', 'pipe', 'pipe'] }))
  function session(user) {
    const key = String(user)
    if (!sessions.has(key)) {
      if (sessions.size >= 32) throw fail(503, '在线会话数量已达上限。')
      sessions.set(key, { owner:key, id:randomUUID(), seq:0, listeners:new Set(), busy:null, child:null })
    }
    return sessions.get(key)
  }
  function publish(s, type, payload = {}, requestId = null, source = 'agent') {
    const event = { version:1, session_id:s.id, request_id:requestId, seq:++s.seq,
      timestamp:new Date().toISOString(), source, type, payload }
    for (const listener of s.listeners) listener(event)
    return event
  }
  function snapshot(s) {
    const conversation = store().active(s.owner)
    return { version:1, session_id:s.id, request_id:null, seq:s.seq,
      timestamp:new Date().toISOString(), source:'server', type:'snapshot',
      payload:{ model:'deepseek-flash', conversation, ...store().page(s.owner,conversation.id), busy:s.busy?.id || null } }
  }
  function refresh(s) { const frame = snapshot(s); publish(s,'snapshot',frame.payload) }
  function idle(s) { if (s.busy) throw fail(409,'当前会话正在回复，请等待完成或先停止生成。') }
  function end(s, type, message) {
    const active = s.busy
    if (!active) return
    clearTimeout(active.timer); clearTimeout(active.flushTimer)
    store().finish(active.assistantId,active.content,type === 'done' ? 'complete' : type,message || '')
    s.busy = null
    publish(s,type,{ message_id:active.assistantId,...(message ? {message} : {}) },active.id)
    publish(s,'conversations_changed')
  }
  function stop(s, type, message) {
    const child = s.child; s.child = null; child?.kill()
    end(s,type,message)
    publish(s,'context_reset',{ message:'已停止本轮；已完成历史保存在数据库，下一轮自动恢复。' })
  }
  function worker(s) {
    if (s.child) return s.child
    const child = s.child = startWorker()
    child.stderr?.resume()
    const lines = createInterface({ input:child.stdout, crlfDelay:Infinity })
    lines.on('line', line => {
      if (s.child !== child || !s.busy) return
      try {
        if (line.length > 65536) throw new Error()
        const e = JSON.parse(line), active = s.busy
        if (e.request_id !== active.id) throw new Error()
        if (e.type === 'memory_request') {
          if (typeof e.call_id !== 'string' || e.call_id.length > 100 || ++active.reads > 12) throw new Error()
          const result = store().search(s.owner,e.name,e.arguments)
          child.stdin.write(JSON.stringify({ type:'memory_result', call_id:e.call_id, result })+'\n')
        } else if (e.type === 'text_delta') {
          if (typeof e.text !== 'string' || active.content.length+e.text.length > 64000) throw new Error()
          active.content += e.text
          if (!active.flushTimer) active.flushTimer = setTimeout(() => {
            active.flushTimer = null
            try { store().flush(active.assistantId,active.content) } catch { stop(s,'error','保存回复失败，请检查本地磁盘。') }
          },300)
          publish(s,'text_delta',{message_id:active.assistantId,text:e.text},active.id)
        } else if (terminal.has(e.type)) end(s,e.type,e.message)
        else if (['started','tool_started','tool_finished'].includes(e.type)) publish(s,e.type,{ ...(e.name ? {name:e.name} : {}),...(typeof e.ok === 'boolean' ? {ok:e.ok} : {}) },active.id)
        else throw new Error()
      } catch { stop(s,'error','Agent 协议或存储异常，本轮已停止。') }
    })
    const failed = () => {
      if (s.child !== child) return
      s.child = null; end(s,'error','模型进程退出；已完成历史仍保存在数据库。')
    }
    child.on('error',failed); child.on('exit',failed); child.stdin.on('error',failed)
    return child
  }
  return {
    snapshot(user) { return snapshot(session(user)) },
    subscribe(user, listener) { const s=session(user); s.listeners.add(listener); listener(snapshot(s)); return () => s.listeners.delete(listener) },
    list(user, archived, offset) { return store().list(user,archived,offset) },
    history(user,id,before) { return store().page(user,id,before) },
    create(user) { const s=session(user); idle(s); const row=store().create(user); refresh(s); return row },
    select(user,id) { const s=session(user); idle(s); const row=store().select(user,id); refresh(s); return row },
    update(user,id,patch) { const s=session(user); idle(s); const row=store().update(user,id,patch); refresh(s); return row },
    remove(user,id) { const s=session(user); idle(s); store().remove(user,id); refresh(s) },
    memories(user) { return store().memories(user) },
    remember(user,body,id) { const s=session(user); idle(s); const result=store().saveMemory(user,body,id); publish(s,'memory_changed'); return result },
    forget(user,id) { const s=session(user); idle(s); store().forget(user,id); publish(s,'memory_changed') },
    submit(user,body) {
      if (!body || body.version !== 1 || typeof body.content !== 'string' || !body.content.trim() || body.content.length > 8000 ||
        Object.keys(body).some(k => !['version','request_id','source','content','conversation_id'].includes(k)) ||
        typeof body.request_id !== 'string' || !/^[a-zA-Z0-9_-]{8,80}$/.test(body.request_id) || !['cli','web'].includes(body.source)) throw fail(400,'消息格式不正确。')
      const s=session(user), conversation=store().active(user)
      if (body.conversation_id !== undefined && body.conversation_id !== conversation.id) throw fail(409,'当前会话已切换，请刷新后发送。')
      const existing=store().request(user,conversation.id,body.request_id)
      if (existing) {
        if (existing.content !== body.content || existing.source !== body.source) throw fail(409,'相同请求 ID 不能用于不同消息。')
        return {request_id:body.request_id,duplicate:true}
      }
      idle(s)
      const messages=store().addTurn(user,conversation.id,body.request_id,body.content,body.source)
      const explicit = /^(?:请)?(?:帮我)?(?:记住|记下|remember)\s*[:：，,]?\s*(.+)$/is.exec(body.content.trim())
      let memoryNotice
      if (explicit) {
        try { store().saveMemory(user,{content:explicit[1],kind:'core',source_conversation:conversation.id}); memoryNotice='已保存到你的核心记忆，可在“记忆”中查看或删除。' }
        catch { memoryNotice='本句未保存为长期记忆，请到“记忆”面板检查长度、预算或敏感内容。' }
      }
      s.busy={id:body.request_id,assistantId:messages[1].id,content:'',reads:0,flushTimer:null,
        timer:setTimeout(() => stop(s,'error','本轮超过 120 秒，已中止；没有自动重试。'),120000)}
      publish(s,'message',{messages,conversation_id:conversation.id},body.request_id,body.source)
      if (memoryNotice) publish(s,'memory_changed',{message:memoryNotice},body.request_id)
      try {
        const context=store().context(user,conversation.id), child=worker(s)
        child.stdin.write(JSON.stringify({type:'submit',request_id:body.request_id,content:body.content,...context})+'\n')
      } catch { stop(s,'error','本轮启动失败；请求已保存，可检查服务后重新发送新消息。') }
      return {request_id:body.request_id,duplicate:false}
    },
    cancel(user,id) { const s=session(user); if (!s.busy || s.busy.id !== id) throw fail(409,'该请求已结束或不是当前请求。'); stop(s,'cancelled','本轮已停止，未完成回复不进入模型上下文。') },
    reset(user) { return this.create(user) },
    purge(user) {
      const s=sessions.get(String(user))
      if (s) { const child=s.child;s.child=null;child?.kill();clearTimeout(s.busy?.timer);clearTimeout(s.busy?.flushTimer);s.listeners.clear();sessions.delete(String(user)) }
      if (database || existsSync(process.env.LOCAL_AGENT_DB || defaultDatabase)) store().purge(user)
    },
    close() {
      for (const s of sessions.values()) { if (s.busy) end(s,'cancelled','本地服务停止；已保存部分回复。'); const child=s.child;s.child=null;child?.kill();s.listeners.clear() }
      sessions.clear(); database?.close(); database=null
    },
  }
}
export const agentHub=createAgentHub()
