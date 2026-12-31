// One-time, explicit migration of the logged-in account's old in-memory window.
// Never prints account tokens, message contents or memories.
import { AgentStore } from '../src/agentLocal/store.js'
import { fileURLToPath } from 'node:url'
if (!process.env.WORKBENCH_ADMIN_PASSWORD) throw new Error('WORKBENCH_ADMIN_PASSWORD required')
const base='http://127.0.0.1:3013'
const login=await fetch(base+'/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:process.env.WORKBENCH_ADMIN_PASSWORD})})
if(!login.ok)throw new Error('Migration login failed')
const {data:account}=await login.json()
const response=await fetch(base+'/api/agent-local/snapshot',{headers:{Authorization:'Bearer '+account.token}})
if(!response.ok)throw new Error('Snapshot unavailable')
const {data:frame}=await response.json()
if(frame.payload.busy)throw new Error('Old conversation is still generating; leave the running service intact')
const store=new AgentStore(fileURLToPath(new URL('../../.runtime.local/workbench/agent.sqlite',import.meta.url)))
try{
  if(store.list(account.user.id).items.length)throw new Error('Destination already has conversations; no overwrite performed')
  if(!frame.payload.messages.length){console.log('No in-memory messages to migrate');process.exitCode=0}
  else{
    const conversation=store.create(account.user.id,'V3.0.1 保留的会话')
    let count=0
    for(const user of frame.payload.messages.filter(m=>m.role==='user')){
      const answer=frame.payload.messages.find(m=>m.role==='assistant'&&m.request_id===user.request_id)
      const pair=store.addTurn(account.user.id,conversation.id,user.request_id,user.content,user.source)
      store.finish(pair[1].id,answer?.content||'',answer?.status==='complete'?'complete':'error',answer?.notice||'')
      count++
    }
    console.log(`Migrated ${count} turns; contents not logged`)
  }
}finally{store.close()}
