<template>
  <WorkbenchShell current="chat">
    <view class="agent-layout">
      <view v-if="showHistory&&compact" class="history-backdrop" @tap="showHistory=false" />
      <view v-if="showHistory" class="conversation-rail">
        <view class="rail-heading"><text>你的会话</text><button :disabled="!!state.busy" @tap="newConversation">＋ 新建</button></view>
        <view class="rail-tabs"><button :class="{selected:!archived}" @tap="setArchive(false)">最近</button><button :class="{selected:archived}" @tap="setArchive(true)">已归档</button></view>
        <view class="conversation-list">
          <text v-if="!conversations.length" class="muted">{{ archived ? '没有归档会话' : '还没有会话' }}</text>
          <view v-for="item in conversations" :key="item.id" :class="['conversation-item',{active:item.id===state.conversation?.id}]">
            <button class="conversation-title" :disabled="!!state.busy" @tap="selectConversation(item)">{{ item.title }}</button>
            <view class="conversation-actions"><button :disabled="!!state.busy" @tap="rename(item)">改名</button><button :disabled="!!state.busy" @tap="archiveConversation(item)">{{ item.archived ? '恢复' : '归档' }}</button><button :disabled="!!state.busy" @tap="deleteConversation(item)">删除</button></view>
          </view>
          <button v-if="nextOffset!==null" class="small-button" @tap="loadConversations(true)">更多会话</button>
        </view>
        <button class="memory-entry" @tap="openMemories">◇ 你的长期记忆</button>
        <text class="rail-note">仅当前账号可见<br/>保存在本机，重启后仍保留</text>
      </view>
      <view class="agent-page">
        <view class="agent-heading">
          <view><text class="eyebrow">CLEANSCOUT / V3.0.2</text><text class="title">{{ state.conversation?.title || '和小车聊聊' }}</text><text class="subtitle">DeepSeek Flash · {{ state.conversation?.archived ? '归档会话 · 只读' : '文字助手' }}</text></view>
          <view class="heading-actions"><text :class="['connection',{online:connected}]">{{ connected ? '终端与网页已同步' : '连接已断开' }}</text><view class="heading-buttons"><button @tap="showHistory=!showHistory">会话</button><button @tap="openMemories">记忆</button><button :disabled="!!state.busy||!connected" @tap="newConversation">新对话</button></view></view>
        </view>
        <view class="scope-note">只交流和读取资料，运动、语音与相机尚未接入。</view>
        <view v-if="error" class="error-banner" role="alert">{{ error }} <button v-if="!connected" @tap="connect">重新连接</button></view>
        <view v-if="state.notice" class="scope-note">{{ state.notice }}</view>
        <view ref="streamPane" class="agent-messages" @scroll="trackScroll">
          <view ref="streamContent" class="stream-content">
            <button v-if="state.hasMore" class="load-older" :disabled="loadingOlder" @tap="loadOlder">{{ loadingOlder ? '加载中…' : '加载更早的消息' }}</button>
            <view v-if="!state.messages.length" class="agent-empty"><view class="agent-symbol">C</view><text class="empty-title">从一个想法开始</text><text class="empty-note">新的会话，依然记得你的长期偏好。</text><view class="starters"><button v-for="item in starters" :key="item" @tap="draft=item">{{ item }} ↗</button></view></view>
            <view v-for="message in state.messages" :key="message.id" :class="['agent-message',message.role]" :data-source="message.source">
              <text class="message-label">{{ message.role==='assistant' ? 'CleanScout' : message.source==='cli' ? '你 · 终端' : '你 · 网页' }}</text>
              <MessageContent :content="message.content" />
              <text v-if="message.status==='streaming'" class="streaming">● 正在回复</text>
              <text v-if="message.notice" class="message-error">{{ message.notice }}</text>
            </view>
            <view class="bottom-anchor" />
          </view>
        </view>
        <button v-if="!following" class="back-latest" @tap="scrollBottom(true)">↓ 回到最新</button>
        <view class="agent-composer">
          <textarea v-model="draft" maxlength="8000" :placeholder="state.conversation?.archived ? '恢复会话后可以继续交流' : '输入想法；以「记住」开头保存长期偏好'" :disabled="submitting||!!state.conversation?.archived" @keydown="keydown" />
          <button v-if="state.busy" class="send-button" @tap="cancel">停止生成</button>
          <button v-else class="send-button" :disabled="submitting||!connected||!draft.trim()||!!state.conversation?.archived" @tap="send">发送 ↑</button>
          <text class="composer-note">对话发送至 DeepSeek · 本机按账号保存 · 新对话保留旧记录</text>
        </view>
      </view>
    </view>
    <view v-if="showMemories" class="memory-backdrop" @tap.self="showMemories=false">
      <view class="memory-dialog" role="dialog" aria-label="长期记忆">
        <view class="rail-heading"><text>你的长期记忆</text><button @tap="showMemories=false">关闭</button></view>
        <text class="scope-note">核心记忆每轮携带；资料记忆按需检索。删除记忆不会删除聊天原文。</text>
        <textarea v-model="memoryDraft" maxlength="1000" placeholder="例如：我希望回答简短，使用中文" />
        <view class="memory-editor-actions"><button :class="{selected:memoryKind==='core'}" @tap="memoryKind='core'">核心偏好</button><button :class="{selected:memoryKind==='archive'}" @tap="memoryKind='archive'">资料记忆</button><button :disabled="!!state.busy||!memoryDraft.trim()" @tap="saveMemory">{{ editingMemory ? '保存修改' : '添加记忆' }}</button><button v-if="editingMemory" @tap="editingMemory=null;memoryDraft=''">取消修改</button></view>
        <text v-if="memoryError" class="message-error" role="alert">{{ memoryError }}</text>
        <view class="memory-list"><text v-if="!memories.length" class="muted">还没有长期记忆。可以在这里添加，也可以在聊天中说“记住……”。</text>
          <view v-for="item in memories" :key="item.id" class="memory-card"><text class="message-label">{{ item.kind==='core' ? '核心偏好' : '资料记忆' }} · {{ item.source_conversation ? '来自你的明确记忆请求' : '手动添加' }}</text><text class="memory-text">{{ item.content }}</text><view class="conversation-actions"><button :disabled="!!state.busy" @tap="editMemory(item)">编辑</button><button :disabled="!!state.busy" @tap="forgetMemory(item)">删除</button></view></view>
        </view>
      </view>
    </view>
  </WorkbenchShell>
</template>
<script setup>
import { reactive,ref,watch,onUnmounted,nextTick } from 'vue'
import { onShow,onHide } from '@dcloudio/uni-app'
import WorkbenchShell from './WorkbenchShell.vue'
import MessageContent from './MessageContent.vue'
import { useAuthStore } from '../stores/auth.js'
import { ensureLoggedIn } from '../utils/auth-guard.js'
import { agentPost,agentGet,agentPatch,agentDelete,followAgent } from '../api/agentLocal.js'
import { emptyAgentState,applyAgentEvent } from '../../shared/agent-protocol.mjs'
const state=reactive(emptyAgentState()),auth=useAuthStore()
const draft=ref(''),error=ref(''),connected=ref(false),submitting=ref(false),following=ref(true)
const compact=ref(typeof innerWidth!=='undefined'&&innerWidth<=1000)
const streamPane=ref(null),streamContent=ref(null),showHistory=ref(!compact.value)
function resizeLayout(){const next=window.innerWidth<=1000;if(next!==compact.value){compact.value=next;showHistory.value=!next}}
window.addEventListener('resize',resizeLayout)
const conversations=ref([]),archived=ref(false),nextOffset=ref(null),loadingOlder=ref(false)
const showMemories=ref(false),memories=ref([]),memoryDraft=ref(''),memoryKind=ref('core'),editingMemory=ref(null),memoryError=ref('')
const starters=['你记得我的哪些偏好？','记住：我希望回答简洁、使用中文','介绍一下当前项目']
let controller,visible=false,generation=0,resizeObserver,scrollFrame=0,programmatic=false
const element=ref => ref.value?.$el || ref.value
function disconnect(){generation++;controller?.abort();controller=null;connected.value=false;resizeObserver?.disconnect();cancelAnimationFrame(scrollFrame)}
function scrollBottom(force=false){
  if(force)following.value=true
  if(!following.value)return
  nextTick(()=>{
    cancelAnimationFrame(scrollFrame)
    scrollFrame=requestAnimationFrame(()=>{
      const pane=element(streamPane)
      if(!pane||!following.value)return
      programmatic=true;pane.scrollTop=pane.scrollHeight
      requestAnimationFrame(()=>{programmatic=false})
    })
  })
}
function trackScroll(){
  if(programmatic||loadingOlder.value)return
  const pane=element(streamPane)
  if(pane)following.value=pane.scrollHeight-pane.scrollTop-pane.clientHeight<=96
}
async function loadConversations(more=false){
  const token=auth.token,filter=archived.value
  const result=await agentGet(`conversations?archived=${filter}&offset=${more?(nextOffset.value||0):0}`)
  if(auth.token!==token||filter!==archived.value)return
  conversations.value=more?[...conversations.value,...result.items]:result.items;nextOffset.value=result.next_offset
}
async function loadMemories(){const token=auth.token,result=await agentGet('memories');if(token===auth.token)memories.value=result}
async function connect(){
  disconnect();error.value='';controller=new AbortController()
  const current=generation,signal=controller.signal
  try{
    await nextTick()
    if(typeof ResizeObserver!=='undefined'&&element(streamContent)){
      resizeObserver=new ResizeObserver(()=>scrollBottom());resizeObserver.observe(element(streamContent))
    }
    await followAgent(event=>{
      if(generation!==current)return
      const previous=state.conversation?.id
      applyAgentEvent(state,event)
      if(event.type==='snapshot'&&previous!==state.conversation?.id){draft.value='';scrollBottom(true)}else scrollBottom()
      if(['snapshot','conversations_changed'].includes(event.type))loadConversations().catch(e=>{error.value=e.message})
      if(event.type==='memory_changed'&&showMemories.value)loadMemories().catch(e=>{memoryError.value=e.message})
    },signal,()=>{if(generation===current)connected.value=true})
  }catch(e){if(!signal.aborted&&generation===current)error.value=e.message}
  finally{if(generation===current)connected.value=false}
}
async function send(){
  if(!draft.value.trim()||state.busy||submitting.value||!connected.value)return
  submitting.value=true;error.value='';scrollBottom(true)
  const content=draft.value
  try{await agentPost('messages',{version:1,request_id:crypto.randomUUID(),source:'web',conversation_id:state.conversation.id,content});if(draft.value===content)draft.value=''}
  catch(e){error.value=e.message}finally{submitting.value=false}
}
async function action(fn){try{error.value='';await fn()}catch(e){error.value=e.message}}
const cancel=()=>action(()=>agentPost('cancel',{request_id:state.busy}))
const newConversation=()=>action(async()=>{await agentPost('conversations');if(compact.value)showHistory.value=false})
const selectConversation=item=>action(async()=>{await agentPost(`conversations/${item.id}/select`);if(compact.value)showHistory.value=false})
const archiveConversation=item=>action(()=>agentPatch(`conversations/${item.id}`,{archived:!item.archived}))
function rename(item){const title=window.prompt('会话名称',item.title);if(title!==null)action(()=>agentPatch(`conversations/${item.id}`,{title}))}
function deleteConversation(item){if(window.confirm('删除这个会话及从该会话保存的记忆？此操作不可撤销。'))action(()=>agentDelete(`conversations/${item.id}`))}
function setArchive(value){archived.value=value;loadConversations().catch(e=>{error.value=e.message})}
async function loadOlder(){
  if(loadingOlder.value||!state.hasMore)return
  loadingOlder.value=true;following.value=false
  const pane=element(streamPane),height=pane.scrollHeight,top=pane.scrollTop,id=state.conversation.id
  try{
    const result=await agentGet(`conversations/${id}/messages?before=${state.before}`)
    if(state.conversation.id!==id)return
    const known=new Set(state.messages.map(m=>m.id))
    state.messages.unshift(...result.messages.filter(m=>!known.has(m.id)));state.before=result.before;state.hasMore=result.has_more
    await nextTick();pane.scrollTop=top+pane.scrollHeight-height
  }catch(e){error.value=e.message}finally{loadingOlder.value=false}
}
async function openMemories(){showMemories.value=true;memoryError.value='';try{await loadMemories()}catch(e){memoryError.value=e.message}}
function editMemory(item){editingMemory.value=item.id;memoryDraft.value=item.content;memoryKind.value=item.kind}
async function saveMemory(){
  try{memoryError.value='';const body={content:memoryDraft.value,kind:memoryKind.value};if(editingMemory.value)await agentPatch(`memories/${editingMemory.value}`,body);else await agentPost('memories',body);editingMemory.value=null;memoryDraft.value='';await loadMemories()}
  catch(e){memoryError.value=e.message}
}
async function forgetMemory(item){if(!window.confirm('删除这条长期记忆？原聊天记录仍保留。'))return;try{await agentDelete(`memories/${item.id}`);await loadMemories()}catch(e){memoryError.value=e.message}}
function keydown(e){if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();send()}}
onShow(async()=>{visible=true;if(await ensureLoggedIn()&&visible)connect()})
onHide(()=>{visible=false;disconnect()});onUnmounted(()=>{disconnect();window.removeEventListener('resize',resizeLayout)})
watch(()=>auth.token,()=>{disconnect();Object.assign(state,emptyAgentState());draft.value='';conversations.value=[];memories.value=[];showMemories.value=false;memoryDraft.value='';editingMemory.value=null})
</script>
<style scoped>
.history-backdrop{position:fixed;inset:60px 0 0;z-index:19;background:#20382e33}
.agent-layout{height:100%;display:flex;min-height:0;color:#243c36}.conversation-rail{width:205px;flex-shrink:0;border-right:1px solid #e2e9e4;background:#f0f5f2;padding:24px 14px;box-sizing:border-box;display:flex;flex-direction:column;gap:16px}.rail-heading{display:flex;align-items:center;justify-content:space-between;font-size:15px;font-weight:600;gap:8px}.rail-heading button,.heading-buttons button,.memory-entry,.small-button,.load-older,.memory-editor-actions button{padding:0 12px;font-size:11px;line-height:32px;margin:0;background:white;border:1px solid #dce6df;border-radius:7px;color:#426750}.rail-tabs{display:flex;gap:6px}.rail-tabs button{flex:1;margin:0;padding:0;line-height:30px;font-size:11px;background:transparent;color:#758a7c}.selected{background:#dcece1!important;color:#25633f!important}.conversation-list{flex:1;overflow:auto;min-height:0}.conversation-item{padding:8px;border-radius:8px;margin-bottom:5px}.conversation-item.active{background:#e0ece3}.conversation-title{padding:0;background:transparent;line-height:22px;font-size:12px;text-align:left;color:#3e5a48;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.conversation-actions{display:flex;gap:10px;margin-top:6px}.conversation-actions button{font-size:10px;line-height:22px;padding:0;margin:0;background:transparent;color:#829586}.conversation-actions button:last-child{color:#a47669}.rail-note,.muted{font-size:10px;color:#8a9a90;line-height:1.7}.agent-page{height:100%;display:flex;flex:1;min-width:0;flex-direction:column;box-sizing:border-box;max-width:1100px;margin:auto;padding:30px 32px 20px;position:relative}.agent-heading{display:flex;justify-content:space-between;align-items:center;gap:16px;padding-bottom:18px}.eyebrow{display:block;font-size:10px;letter-spacing:1.5px;color:#83948e}.title{display:block;font-size:23px;font-weight:600;margin:8px 0;max-width:360px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}.subtitle{font-size:12px;color:#71867e}.heading-actions{display:flex;flex-direction:column;align-items:flex-end;gap:10px}.heading-buttons{display:flex;gap:6px}.connection{font-size:10px;color:#9a6551}.connection.online{color:#46816a}.scope-note{display:block;font-size:11px;color:#798b83;line-height:1.6;padding-bottom:10px}.agent-messages{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;overflow-anchor:none;box-sizing:border-box}.stream-content{min-height:100%}.agent-empty{min-height:300px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;padding-top:5vh}.agent-symbol{width:52px;height:52px;border-radius:18px;background:#e3eee8;color:#41785d;font-size:28px;line-height:52px;text-align:center}.empty-title{font-size:22px}.empty-note{font-size:12px;color:#7d8e85}.starters{display:flex;gap:10px;margin-top:12px;flex-wrap:wrap;justify-content:center}.starters button{font-size:11px;line-height:34px;margin:0;padding:0 12px;background:white;color:#567266;border:1px solid #e1e9e4;border-radius:8px}.agent-message{margin:18px 0 26px;max-width:88%;padding:0 6px;font-size:14px;line-height:1.8;overflow-wrap:anywhere}.agent-message.user{margin-left:auto;background:#e8f0eb;border-radius:12px;padding:14px 18px;width:fit-content}.message-label{display:block;font-size:10px;color:#7a9185;margin-bottom:6px}.streaming{display:block;font-size:11px;color:#519474;margin-top:8px}.message-error,.error-banner{font-size:12px;color:#a4483a;display:block}.error-banner{padding:8px;background:#fff2ee;border-radius:8px}.agent-composer{position:relative;flex-shrink:0;background:white;border:1px solid #dae5de;border-radius:14px;padding:16px 108px 32px 18px;margin-top:10px}.agent-composer textarea{height:66px;width:100%;font-size:14px;line-height:1.7;color:#304b3e}.send-button{position:absolute;right:14px;bottom:34px;background:#246a50;color:white;font-size:12px;border-radius:9px;line-height:36px;padding:0 16px}button[disabled]{opacity:.4}.composer-note{position:absolute;bottom:10px;left:18px;font-size:9px;color:#9aa89f}.bottom-anchor{height:8px}.back-latest{position:absolute;bottom:157px;left:50%;transform:translateX(-50%);font-size:11px;line-height:30px;border-radius:20px;background:#e0ece4;color:#376a4b;padding:0 15px;box-shadow:0 2px 8px #0001}.load-older{margin:4px auto}.memory-backdrop{position:fixed;inset:0;background:#23382e55;z-index:1000;display:flex;align-items:center;justify-content:center;padding:20px}.memory-dialog{width:570px;max-width:100%;max-height:80vh;background:#fafcfb;border-radius:16px;padding:24px;display:flex;flex-direction:column;gap:14px;box-sizing:border-box}.memory-dialog textarea{background:white;border:1px solid #d9e4dc;border-radius:8px;padding:10px;width:100%;height:76px;box-sizing:border-box;font-size:13px;flex-shrink:0}.memory-editor-actions{display:flex;gap:6px;flex-wrap:wrap}.memory-list{overflow:auto;min-height:0}.memory-card{border-top:1px solid #e2eae5;padding:13px 0}.memory-text{font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere}button:after{border:0}@media(max-width:1000px){.conversation-rail{position:absolute;top:60px;bottom:0;left:0;z-index:20;box-shadow:5px 0 15px #0001;width:230px}.agent-page{padding:22px 20px 14px}}@media(max-width:600px){.agent-page{padding:18px 14px 12px}.agent-heading{align-items:flex-start;padding-bottom:12px}.title{font-size:19px;max-width:160px}.heading-buttons button{padding:0 7px;font-size:10px;line-height:28px}.connection{font-size:9px}.agent-message{max-width:95%}.agent-composer{padding-right:98px}.composer-note{font-size:8px}.empty-title{font-size:21px}.memory-dialog{padding:18px}.memory-backdrop{padding:12px}}
</style>
