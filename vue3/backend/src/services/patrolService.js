import fs from 'node:fs'
import path from 'node:path'
import { createRequire } from 'node:module'
import { agentRegistry } from '../agents/agentRegistry.js'
import { createHttpError } from '../utils/response.js'

const require = createRequire(import.meta.url)
const HISTORY = 'patrol.history'
const DEVICE = 'cleanscout-001'
const PAGE_SIZE = 10
const lastSync = new Map()
let db

function database() {
  if (db) return db
  // Loaded only for the inspection service, so older runtimes can still use chat.
  const { DatabaseSync } = require('node:sqlite')
  const dir = process.env.PATROL_DATA_DIR || 'data/patrol'
  if (dir !== ':memory:') fs.mkdirSync(dir, { recursive: true })
  const store = new DatabaseSync(dir === ':memory:' ? dir : path.join(dir, 'history.sqlite3'))
  store.exec(`
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS rounds (
      device TEXT, id INTEGER, started INTEGER, ended INTEGER, point INTEGER,
      PRIMARY KEY(device,id));
    CREATE TABLE IF NOT EXISTS readings (
      device TEXT, id INTEGER, rid INTEGER, point INTEGER, captured INTEGER,
      maxC REAL, warning REAL, danger REAL, level TEXT, zone TEXT, kind TEXT, suspect INTEGER,
      PRIMARY KEY(device,id), FOREIGN KEY(device,rid) REFERENCES rounds(device,id));
    CREATE INDEX IF NOT EXISTS by_round ON readings(device,rid,id);
    CREATE INDEX IF NOT EXISTS by_point ON readings(device,rid,point,id);
    CREATE TABLE IF NOT EXISTS answers (
      device TEXT, id INTEGER, rid INTEGER, asked INTEGER, intent TEXT,
      point INTEGER, evidence TEXT, reply TEXT, PRIMARY KEY(device,id),
      FOREIGN KEY(device,rid) REFERENCES rounds(device,id));
    CREATE INDEX IF NOT EXISTS answers_by_round ON answers(device,rid,id);
    CREATE TABLE IF NOT EXISTS patrol_removed (
      device TEXT, kind TEXT, id INTEGER, PRIMARY KEY(device,kind,id));
    CREATE TABLE IF NOT EXISTS patrol_offsets (
      device TEXT PRIMARY KEY, round INTEGER, reading INTEGER, answer INTEGER);
    -- Bootstrap already-synced databases. Deleting local data must never rewind a pull.
    INSERT OR IGNORE INTO patrol_offsets
      SELECT device,max(id),
        coalesce((SELECT max(id) FROM readings WHERE device=r.device),0),
        coalesce((SELECT max(id) FROM answers WHERE device=r.device),0)
      FROM rounds r GROUP BY device;
  `)
  db = store
  return db
}

function registered(socket) {
  const agent = agentRegistry.getBySocket(socket)
  if (agent?.agentType !== 'orangepi-yolo-agent' || !agent.capabilities.includes(HISTORY)) {
    throw new Error('Unregistered patrol source')
  }
  return agent.deviceId
}

export function patrolCursor(socket) {
  const device = registered(socket)
  const row = database().prepare('SELECT round,reading,answer FROM patrol_offsets WHERE device=?').get(device)
  return row ? { ...row } : { round: 0, reading: 0, answer: 0 }
}

const id = n => Number.isSafeInteger(n) && n > 0
const point = n => Number.isInteger(n) && n >= 0 && n <= 99
const temperature = n => Number.isFinite(n) && n >= -40 && n <= 300
const validReading = r => r && id(r.id) && id(r.rid) && point(r.point) && id(r.captured)
  && temperature(r.max_c) && temperature(r.warning) && temperature(r.danger) && r.danger > r.warning
  && ['normal','warning','danger'].includes(r.level) && ['first','sample','retest','alert','clear'].includes(r.kind)
  && typeof r.zone === 'string' && r.zone.length <= 16 && [0,1].includes(r.suspect)
const validRound = r => r && id(r.id) && id(r.started) && (r.ended === null || id(r.ended) && r.ended >= r.started) && point(r.point)
const validAnswer = a => a && id(a.id) && id(a.rid) && id(a.asked) && point(a.point)
  && ['overview','first','retest','trend','others','summary','latest','times'].includes(a.intent)
  && typeof a.evidence === 'string' && a.evidence.length <= 64000 && /^[0-9,]*$/.test(a.evidence)
  && typeof a.reply === 'string' && a.reply.length <= 2000

export function ingestPatrol(socket, { rounds, readings, answers, more }) {
  const device = registered(socket)
  if (!(Array.isArray(rounds) && rounds.length <= 64 && rounds.every(validRound)
    && Array.isArray(readings) && readings.length <= 512 && readings.every(validReading)
    && Array.isArray(answers) && answers.length <= 32 && answers.every(validAnswer))) {
    throw new Error('Invalid patrol batch')
  }
  const store = database()
  store.exec('BEGIN IMMEDIATE')
  try {
    const round = store.prepare(`INSERT INTO rounds VALUES (?,?,?,?,?) ON CONFLICT(device,id)
      DO UPDATE SET ended=excluded.ended,point=excluded.point
      WHERE rounds.ended IS NOT excluded.ended OR rounds.point!=excluded.point`)
    const sample = store.prepare('INSERT OR IGNORE INTO readings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)')
    const answer = store.prepare('INSERT OR IGNORE INTO answers VALUES (?,?,?,?,?,?,?,?)')
    const removed = store.prepare('SELECT 1 FROM patrol_removed WHERE device=? AND kind=? AND id=?')
    const skipped = new Map()
    function skipRound(rid) {
      if (!skipped.has(rid)) skipped.set(rid, Boolean(removed.get(device,'round',rid)))
      return skipped.get(rid)
    }
    for (const r of rounds) {
      if (!skipRound(r.id)) round.run(device,r.id,r.started,r.ended,r.point)
    }
    for (const r of readings) {
      if (skipRound(r.rid) || removed.get(device,'reading',r.id)) continue
      sample.run(device,r.id,r.rid,r.point,r.captured,r.max_c,r.warning,r.danger,r.level,r.zone,r.kind,r.suspect)
    }
    for (const r of answers) {
      if (!skipRound(r.rid)) answer.run(device,r.id,r.rid,r.asked,r.intent,r.point,r.evidence,r.reply)
    }
    // The board can resend the latest round or add a later answer about a deleted round.
    const highest = rows => rows.reduce((n,r) => Math.max(n,r.id),0)
    store.prepare(`INSERT INTO patrol_offsets VALUES (?,?,?,?) ON CONFLICT(device) DO UPDATE SET
      round=max(round,excluded.round),reading=max(reading,excluded.reading),answer=max(answer,excluded.answer)
      WHERE round<excluded.round OR reading<excluded.reading OR answer<excluded.answer`)
      .run(device,highest(rounds),highest(readings),highest(answers))
    store.exec('COMMIT')
  } catch (error) {
    store.exec('ROLLBACK')
    throw error
  }
  lastSync.set(device, { at: Date.now(), pending: more === true })
}

function invalid() {
  throw Object.assign(new Error('巡检记录查询参数无效'), { status: 400, code: 'PATROL_INVALID_QUERY' })
}
function positive(value, fallback) {
  if (value === undefined) return fallback
  if (typeof value !== 'string' || !id(Number(value)) || Number(value) > 2147483647) invalid()
  return Number(value)
}

export function deletePatrol(roundId, readingId) {
  if (!/^[1-9]\d*$/.test(roundId) || (readingId !== undefined && !/^[1-9]\d*$/.test(readingId))) invalid()
  const rid = positive(roundId)
  const reading = positive(readingId, null)
  const store = database()
  store.exec('BEGIN IMMEDIATE')
  try {
    const round = store.prepare('SELECT ended FROM rounds WHERE device=? AND id=?').get(DEVICE,rid)
    if (!round) throw createHttpError(404,'该轮巡检已不存在','PATROL_ROUND_GONE')
    if (reading !== null) {
      const result = store.prepare('DELETE FROM readings WHERE device=? AND rid=? AND id=?').run(DEVICE,rid,reading)
      if (!result.changes) throw createHttpError(404,'该条测温记录已不存在','PATROL_READING_GONE')
    } else {
      if (round.ended === null) throw createHttpError(409,'巡检仍在进行，不能删除整轮','PATROL_ROUND_ACTIVE')
      store.prepare('DELETE FROM answers WHERE device=? AND rid=?').run(DEVICE,rid)
      store.prepare('DELETE FROM readings WHERE device=? AND rid=?').run(DEVICE,rid)
      store.prepare('DELETE FROM rounds WHERE device=? AND id=?').run(DEVICE,rid)
    }
    store.prepare('INSERT INTO patrol_removed VALUES (?,?,?)')
      .run(DEVICE,reading === null ? 'round' : 'reading',reading ?? rid)
    store.exec('COMMIT')
    return { round: rid, reading }
  } catch (error) {
    store.exec('ROLLBACK')
    throw error
  }
}

// Match the fixed device scope of /thermal. Never accept a client-supplied device ID.
export function patrolHistory(query) {
  const store = database()
  const rounds = store.prepare('SELECT id,started,ended,point FROM rounds WHERE device=? ORDER BY id DESC LIMIT 366').all(DEVICE)
  const rid = positive(query.round, rounds[0]?.id)
  const p = query.point === undefined ? null : Number(query.point)
  const page = positive(query.page, 1)
  const through = positive(query.through, null)
  const mode = query.mode ?? 'key'
  const answer = positive(query.answer, null)
  const answerPage = positive(query.answerPage, 1)
  if ((p !== null && !point(p)) || !['key','points','all','hot'].includes(mode)) invalid()
  const sync = lastSync.get(DEVICE)
  const online = Boolean(agentRegistry.getOrangePiStatus(DEVICE).agentOnline && Date.now()-sync?.at < 15000)
  const state = { rounds, online, syncing: online && sync.pending, now: Date.now() }
  if (!rid) return state
  const round = rounds.find(r => r.id === rid) || store.prepare('SELECT id,started,ended,point FROM rounds WHERE device=? AND id=?').get(DEVICE,rid)
  if (!round) throw createHttpError(404,'该轮巡检已不存在','PATROL_ROUND_GONE')
  const args = [DEVICE, rid]
  // A round left open overnight is only closed on the next startup. Its last
  // capture is the useful end of the sampling interval, independent of filters.
  const lastCaptured = store.prepare('SELECT captured FROM readings WHERE device=? AND rid=? ORDER BY id DESC LIMIT 1').get(...args)?.captured ?? null
  const points = store.prepare('SELECT DISTINCT point FROM readings WHERE device=? AND rid=? ORDER BY point').all(...args).map(r => r.point)
  const answerCount = store.prepare('SELECT count(*) AS n FROM answers WHERE device=? AND rid=?').get(...args).n
  const answers = store.prepare(`SELECT id,asked,intent,point,evidence,reply FROM answers WHERE device=? AND rid=?
    ORDER BY id DESC LIMIT 5 OFFSET ?`).all(...args,(answerPage-1)*5)
  // Preserve the spoken words, but never offer deleted evidence, including in later replies.
  const missing = store.prepare(`SELECT id FROM patrol_removed WHERE device=? AND kind='reading'
    AND id IN (SELECT value FROM json_each(?))`)
  for (const a of answers) {
    if (!a.evidence) continue
    const ids = a.evidence.split(',').filter(Boolean).map(Number)
    const removed = new Set(missing.all(DEVICE,JSON.stringify(ids)).map(row => row.id))
    a.removedCount = removed.size
    a.evidence = ids.filter(id => !removed.has(id)).join(',')
  }
  let scope = 'device=? AND rid=?'
  if (p !== null) { scope += ' AND point=?'; args.push(p) }
  const stats = store.prepare(`SELECT count(*) AS samples, max(maxC) AS peak, min(captured) AS firstAt,
    min(CASE WHEN maxC>=warning THEN captured END) AS firstHot,
    count(CASE WHEN kind='retest' THEN 1 END) AS retests FROM readings WHERE ${scope}`).get(...args)
  const latest = store.prepare(`SELECT captured,maxC,warning,danger,point,suspect FROM readings WHERE ${scope} ORDER BY id DESC LIMIT 1`).get(...args) ?? null
  // Keep the peak of every time bucket so even a brief over-temperature remains visible.
  const span = Math.max(1,Math.ceil(((latest?.captured || 0)-stats.firstAt+1)/180))
  // With a single max aggregate SQLite takes the other columns from the peak row.
  const series = store.prepare(`SELECT captured AS at,max(maxC) AS value,warning FROM readings WHERE ${scope}
    GROUP BY CAST((captured-?)/? AS INTEGER) ORDER BY at`).all(...args,stats.firstAt,span)
  if (through) { scope += ' AND id<=?'; args.push(through) }
  if (answer !== null) {
    const result = store.prepare('SELECT evidence FROM answers WHERE device=? AND rid=? AND id=?').get(DEVICE,rid,answer)
    if (!result) invalid()
    const keys = result.evidence.split(',').filter(Boolean).map(Number)
    scope += ' AND id IN (SELECT value FROM json_each(?))'
    args.push(JSON.stringify(keys))
  } else if (mode === 'key') scope += " AND kind!='sample'"
  else if (mode === 'points') scope += " AND point>0 AND kind IN ('first','retest')"
  else if (mode === 'hot') scope += ' AND maxC>=warning'
  const count = store.prepare(`SELECT count(*) AS n FROM readings WHERE ${scope}`).get(...args).n
  const rows = store.prepare(`SELECT id,captured,point,kind,maxC,warning,danger,zone,level,suspect FROM readings
    WHERE ${scope} ORDER BY id DESC LIMIT ? OFFSET ?`).all(...args,PAGE_SIZE,(page-1)*PAGE_SIZE)
  return { ...state, round, lastCaptured, points, latest, stats, series, count, pageSize: PAGE_SIZE, rows, answers, answerCount }
}
