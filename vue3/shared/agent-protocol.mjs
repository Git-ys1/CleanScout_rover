export const emptyAgentState = () => ({ session: '', seq: -1, messages: [], busy: null, notice: '', conversation:null, hasMore:false, before:null })
export function applyAgentEvent(state, event) {
  if (event.version !== 1 || !Number.isInteger(event.seq) || !event.payload || typeof event.session_id !== 'string') throw new Error('Agent 消息版本或格式不正确')
  const p = event.payload
  if (event.type === 'snapshot') {
    state.session = event.session_id; state.seq = event.seq
    state.messages = p.messages.map(m => ({ ...m })); state.busy = p.busy
    state.conversation = p.conversation || null; state.hasMore = !!p.has_more; state.before = p.before; state.notice = ''
    return
  }
  if (event.session_id !== state.session) throw new Error('会话已更换，请重新连接')
  if (event.seq <= state.seq) return
  if (event.seq !== state.seq + 1) throw new Error('消息序列中断，请重新连接')
  state.seq = event.seq
  if (event.type === 'message') {
    state.messages.push(...p.messages.map(m => ({ ...m })))
    state.busy = event.request_id; state.notice = ''
  } else if (event.type === 'text_delta') {
    const message = state.messages.find(m => m.id === p.message_id)
    if (!message) throw new Error('回复对应的消息不存在')
    message.content += p.text
  } else if (['done', 'error', 'cancelled'].includes(event.type)) {
    const message = state.messages.find(m => m.id === p.message_id)
    if (message) { message.status = event.type === 'done' ? 'complete' : event.type; message.notice = p.message || '' }
    state.busy = null
  } else if (event.type === 'reset') {
    state.messages = []; state.busy = null; state.notice = ''
  } else if (event.type === 'context_reset') state.notice = p.message
  else if (event.type === 'memory_changed' && p.message) state.notice = p.message
}
