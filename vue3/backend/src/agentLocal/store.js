import { DatabaseSync } from 'node:sqlite'
import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { randomUUID } from 'node:crypto'

export const fail = (status, message) => Object.assign(new Error(message), { status, code: 'LOCAL_AGENT_ERROR' })
const now = () => new Date().toISOString()
const clean = row => row ? { ...row } : null
const escapeLike = text => '%' + text.replace(/[!%_]/g, '!$&') + '%'

export class AgentStore {
  constructor(filename) {
    if (filename !== ':memory:') mkdirSync(path.dirname(filename), { recursive: true })
    this.db = new DatabaseSync(filename)
    this.db.exec(`PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;
      CREATE TABLE IF NOT EXISTS agent_conversations (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
        summary TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS agent_conversations_owner ON agent_conversations(owner, archived, updated_at);
      CREATE TABLE IF NOT EXISTS agent_messages (
        ordinal INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
        conversation_id TEXT NOT NULL REFERENCES agent_conversations(id) ON DELETE CASCADE,
        request_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
        source TEXT NOT NULL, notice TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
        UNIQUE(conversation_id, request_id, role));
      CREATE INDEX IF NOT EXISTS agent_messages_page ON agent_messages(conversation_id, ordinal);
      CREATE TABLE IF NOT EXISTS agent_memory (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL,
        source_conversation TEXT REFERENCES agent_conversations(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS agent_memory_owner ON agent_memory(owner, kind);
      CREATE TABLE IF NOT EXISTS agent_preferences (owner TEXT PRIMARY KEY, active_id TEXT);
      PRAGMA user_version=1;`)
    this.db.prepare("UPDATE agent_messages SET status='error', notice='服务重启中断了本轮；部分内容未进入模型上下文。' WHERE status='streaming'").run()
  }
  own(owner, id) {
    const row = this.db.prepare('SELECT * FROM agent_conversations WHERE owner=? AND id=?').get(String(owner), id)
    if (!row) throw fail(404, '会话不存在。')
    return clean(row)
  }
  active(owner) {
    owner = String(owner)
    const pref = this.db.prepare('SELECT active_id FROM agent_preferences WHERE owner=?').get(owner)
    const current = pref && this.db.prepare('SELECT * FROM agent_conversations WHERE owner=? AND id=?').get(owner, pref.active_id)
    if (current) return clean(current)
    const latest = this.db.prepare('SELECT * FROM agent_conversations WHERE owner=? AND archived=0 ORDER BY updated_at DESC, rowid DESC LIMIT 1').get(owner)
    if (latest) { this.select(owner, latest.id); return clean(latest) }
    return this.create(owner)
  }
  create(owner, title = '新对话') {
    const row = { id: randomUUID(), owner: String(owner), title, created_at: now() }
    this.db.prepare('INSERT INTO agent_conversations(id,owner,title,created_at,updated_at) VALUES(?,?,?,?,?)').run(row.id, row.owner, title, row.created_at, row.created_at)
    this.select(owner, row.id)
    return this.own(owner, row.id)
  }
  select(owner, id) {
    const row = this.own(owner, id)
    this.db.prepare('INSERT INTO agent_preferences(owner,active_id) VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET active_id=excluded.active_id').run(String(owner), id)
    return row
  }
  list(owner, archived = false, offset = 0) {
    const items = this.db.prepare('SELECT * FROM agent_conversations WHERE owner=? AND archived=? ORDER BY updated_at DESC, rowid DESC LIMIT 41').all(String(owner), archived ? 1 : 0)
    // Keyed list is bounded on the wire; OFFSET queries are separately parameterized.
    const page = offset ? this.db.prepare('SELECT * FROM agent_conversations WHERE owner=? AND archived=? ORDER BY updated_at DESC, rowid DESC LIMIT 41 OFFSET ?').all(String(owner), archived ? 1 : 0, offset) : items
    return { items: page.slice(0, 40).map(clean), next_offset: page.length > 40 ? offset + 40 : null }
  }
  update(owner, id, patch) {
    const row = this.own(owner, id)
    const title = patch.title === undefined ? row.title : String(patch.title).trim()
    if (!title || title.length > 80 || (patch.archived !== undefined && typeof patch.archived !== 'boolean')) throw fail(400, '会话名称或归档状态不正确。')
    this.db.prepare('UPDATE agent_conversations SET title=?, archived=?, updated_at=? WHERE id=?').run(title, patch.archived === undefined ? row.archived : Number(patch.archived), now(), id)
    return this.own(owner, id)
  }
  remove(owner, id) { this.own(owner, id); this.db.prepare('DELETE FROM agent_conversations WHERE id=?').run(id) }
  purge(owner) {
    this.db.prepare('DELETE FROM agent_conversations WHERE owner=?').run(String(owner))
    this.db.prepare('DELETE FROM agent_memory WHERE owner=?').run(String(owner))
    this.db.prepare('DELETE FROM agent_preferences WHERE owner=?').run(String(owner))
  }
  page(owner, id, before = null) {
    this.own(owner, id)
    const rows = this.db.prepare('SELECT * FROM agent_messages WHERE conversation_id=? AND ordinal<? ORDER BY ordinal DESC LIMIT 51').all(id, before || Number.MAX_SAFE_INTEGER)
    const messages = rows.slice(0, 50).reverse().map(clean)
    return { messages, before: messages[0]?.ordinal || null, has_more: rows.length > 50 }
  }
  request(owner, id, requestId) {
    this.own(owner, id)
    return clean(this.db.prepare("SELECT * FROM agent_messages WHERE conversation_id=? AND request_id=? AND role='user'").get(id, requestId))
  }
  addTurn(owner, id, requestId, content, source) {
    const row = this.own(owner, id)
    if (row.archived) throw fail(409, '请先恢复已归档会话。')
    const user = { id: randomUUID(), request_id: requestId, role: 'user', content, status: 'complete', source }
    const assistant = { id: randomUUID(), request_id: requestId, role: 'assistant', content: '', status: 'streaming', source: 'agent' }
    this.db.exec('BEGIN IMMEDIATE')
    try {
      for (const m of [user, assistant]) this.db.prepare('INSERT INTO agent_messages(id,conversation_id,request_id,role,content,status,source,created_at) VALUES(?,?,?,?,?,?,?,?)').run(m.id, id, requestId, m.role, m.content, m.status, m.source, now())
      this.db.prepare('UPDATE agent_conversations SET title=?,updated_at=? WHERE id=?').run(row.title === '新对话' ? content.replace(/\s+/g, ' ').slice(0, 32) : row.title, now(), id)
      this.db.exec('COMMIT')
    } catch (e) { this.db.exec('ROLLBACK'); throw e }
    return [user, assistant]
  }
  flush(id, content) { this.db.prepare("UPDATE agent_messages SET content=? WHERE id=? AND status='streaming'").run(content, id) }
  finish(id, content, status, notice = '') {
    this.db.prepare('UPDATE agent_messages SET content=?,status=?,notice=? WHERE id=?').run(content, status, notice, id)
  }
  context(owner, id) {
    this.own(owner, id)
    const rows = this.db.prepare(`SELECT u.content AS question,a.content AS answer,u.ordinal FROM agent_messages u JOIN agent_messages a
      ON a.conversation_id=u.conversation_id AND a.request_id=u.request_id AND a.role='assistant'
      WHERE u.conversation_id=? AND u.role='user' AND a.status='complete' ORDER BY u.ordinal DESC LIMIT 22`).all(id).reverse()
    let recent = rows.slice(-10)
    while (recent.length && recent.reduce((n,r) => n+r.question.length+r.answer.length,0) > 20000) recent.shift()
    const older = rows.filter(r => !recent.includes(r))
    const summary = older.map(r => '用户：'+r.question.slice(0,180)+'\n助手：'+r.answer.slice(0,180)).join('\n').slice(-5000)
    this.db.prepare('UPDATE agent_conversations SET summary=? WHERE id=?').run(summary, id)
    return { history: recent.flatMap(r => [{ role:'user', content:r.question }, { role:'assistant', content:r.answer }]),
      memory: { core: this.memories(owner).filter(m => m.kind === 'core').map(m => ({ id:m.id, content:m.content })), summary } }
  }
  memories(owner) { return this.db.prepare('SELECT * FROM agent_memory WHERE owner=? ORDER BY updated_at DESC,rowid DESC LIMIT 1000').all(String(owner)).map(clean) }
  saveMemory(owner, body, id = null) {
    if (!body || typeof body !== 'object' || Array.isArray(body) || Object.keys(body).some(k => !['content','kind','source_conversation'].includes(k))) throw fail(400, '记忆字段不正确。')
    const { content: rawContent, kind = 'core', source_conversation = null } = body
    let content = rawContent
    owner = String(owner)
    if (typeof content !== 'string' || !content.trim() || content.length > 1000 || !['core','archive'].includes(kind)) throw fail(400, '记忆需为 1–1000 字，类型为 core 或 archive。')
    content = content.trim()
    if (/sk-[\w-]{16,}|-----BEGIN .*PRIVATE KEY|(?:密码|api.?key|token)\s*[:：=]\s*\S+/i.test(content)) throw fail(400, '请勿把密钥或密码保存为长期记忆。')
    if (id && !this.db.prepare('SELECT id FROM agent_memory WHERE owner=? AND id=?').get(owner,id)) throw fail(404, '记忆不存在。')
    if (source_conversation) this.own(owner, source_conversation)
    const all = this.memories(owner)
    if (!id && all.some(m => m.kind === kind && m.content === content)) return all.find(m => m.kind === kind && m.content === content)
    if (all.length >= 1000 && !id) throw fail(409, '记忆数量已达上限。')
    if (kind === 'core' && all.filter(m => m.kind === 'core' && m.id !== id).length >= 50) throw fail(409, '核心记忆最多 50 条，请合并整理或改存资料记忆。')
    if (kind === 'core' && all.filter(m => m.kind === 'core' && m.id !== id).reduce((n,m) => n+m.content.length,0)+content.length > 6000) throw fail(409, '核心记忆预算为 6000 字，请整理或改存资料记忆。')
    const memoryId = id || randomUUID()
    if (id) this.db.prepare('UPDATE agent_memory SET content=?,kind=?,updated_at=? WHERE id=? AND owner=?').run(content,kind,now(),id,owner)
    else this.db.prepare('INSERT INTO agent_memory(id,owner,kind,content,source_conversation,created_at,updated_at) VALUES(?,?,?,?,?,?,?)').run(memoryId,owner,kind,content,source_conversation,now(),now())
    return clean(this.db.prepare('SELECT * FROM agent_memory WHERE id=?').get(memoryId))
  }
  forget(owner, id) {
    const result = this.db.prepare('DELETE FROM agent_memory WHERE owner=? AND id=?').run(String(owner),id)
    if (!result.changes) throw fail(404, '记忆不存在。')
  }
  search(owner, name, args) {
    if (!args || Object.keys(args).some(k => k !== 'query') || typeof args.query !== 'string' || !args.query.trim() || args.query.length > 80) return { ok:false, error:'请输入 1–80 字的检索词。' }
    const query = escapeLike(args.query.trim())
    if (name === 'memory_search') return { ok:true, results:this.db.prepare("SELECT id,kind,content FROM agent_memory WHERE owner=? AND content LIKE ? ESCAPE '!' ORDER BY updated_at DESC LIMIT 6").all(String(owner),query).map(clean) }
    if (name === 'conversation_search') return { ok:true, results:this.db.prepare(`SELECT m.id,m.conversation_id,m.role,substr(m.content,1,1000) AS content,c.title FROM agent_messages m JOIN agent_conversations c ON c.id=m.conversation_id
      WHERE c.owner=? AND m.status='complete' AND m.content LIKE ? ESCAPE '!' ORDER BY m.ordinal DESC LIMIT 6`).all(String(owner),query).map(clean) }
    return { ok:false, error:'工具不存在。' }
  }
  close() { this.db.close() }
}
