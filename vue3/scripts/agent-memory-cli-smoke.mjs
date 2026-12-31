// Exercises the real shared CLI against the running local backend, without a model call.
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'

if(!process.env.WORKBENCH_ADMIN_PASSWORD)throw new Error('WORKBENCH_ADMIN_PASSWORD required')
async function api(route,token,body,method=body===undefined?'GET':'POST'){
  const response=await fetch('http://127.0.0.1:3013/api/'+route,{method,headers:{'Content-Type':'application/json',...(token?{Authorization:'Bearer '+token}:{})},body:body===undefined?undefined:JSON.stringify(body)})
  if(!response.ok)throw new Error('CLI fixture HTTP '+response.status)
  return (await response.json()).data
}
const admin=await api('auth/login',null,{username:'admin',password:process.env.WORKBENCH_ADMIN_PASSWORD})
const username='memory-cli-'+Date.now(),password='temporary-cli-fixture'
const user=await api('admin/users',admin.token,{username,password,role:'user'})
try{
  const account=await api('auth/login',null,{username,password})
  const before=(await api('agent-local/snapshot',account.token)).payload.conversation.id
  await api('agent-local/memories',account.token,{content:'CLI-302 测试偏好'})
  const program=`import builtins, getpass, os, sys, threading
import chat_local
ready = threading.Event()
class Output:
    def write(self, value):
        sys.__stdout__.write(value)
        if value.startswith("\\n会话："): ready.set()
    def flush(self): sys.__stdout__.flush()
sys.stdout = Output()
commands = iter(["/sessions", "/memory", "/new", "/status", "/exit"])
def read(prompt=""):
    if not ready.wait(10): raise RuntimeError("CLI did not receive snapshot")
    command = next(commands)
    if command == "/new": ready.clear()
    return command
builtins.input = read
getpass.getpass = lambda prompt: os.environ["CLI_TEST_PASSWORD"]
sys.argv = ["chat_local.py", "--user", os.environ["CLI_TEST_USER"]]
chat_local.main()
`
  const {stdout}=await promisify(execFile)(process.env.CLEANSCOUT_PYTHON||'python',['-B','-u','-c',program],{
    cwd:fileURLToPath(new URL('../../OrangePi/agent/',import.meta.url)),windowsHide:true,timeout:30000,
    env:{...process.env,PYTHONIOENCODING:'utf-8',CLI_TEST_USER:username,CLI_TEST_PASSWORD:password},
  })
  assert.ok(stdout.includes('CLI-302'))
  assert.ok(stdout.includes(before))
  const after=(await api('agent-local/snapshot',account.token)).payload.conversation.id
  assert.notEqual(before,after)
  assert.equal((await api('agent-local/conversations',account.token)).items.length,2)
  console.log('PASS: actual shared CLI lists saved memory and sessions, creates a new session visible to HTTP/web, preserves old session')
}finally{await api('admin/users/'+user.id,admin.token,undefined,'DELETE')}
