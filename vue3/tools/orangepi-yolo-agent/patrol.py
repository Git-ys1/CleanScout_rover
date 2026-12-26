"""Onboard MLX90640 journal. Run python -m patrol --watch for the field handover."""
import argparse
import math
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATABASE = Path(__file__).resolve().parent / 'thermal' / 'patrol.sqlite3'
LOCAL = timezone(timedelta(hours=8))
FRESH_MS = 15000
RECHECK_MS = 60000
KINDS = {'first': '首测', 'alert': '越线', 'retest': '复测', 'sample': '采样', 'clear': '回落'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS rounds(
    id INTEGER PRIMARY KEY, started INTEGER NOT NULL, ended INTEGER,
    point INTEGER NOT NULL DEFAULT 0, since INTEGER NOT NULL, requested INTEGER);
CREATE TABLE IF NOT EXISTS readings(
    id INTEGER PRIMARY KEY, rid INTEGER NOT NULL REFERENCES rounds(id),
    point INTEGER NOT NULL, captured INTEGER UNIQUE NOT NULL,
    max_c REAL NOT NULL, warning REAL NOT NULL, danger REAL NOT NULL,
    level TEXT NOT NULL, zone TEXT NOT NULL, kind TEXT NOT NULL, suspect INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS by_point ON readings(rid,point,captured);
CREATE INDEX IF NOT EXISTS milestones ON readings(rid,point,kind,captured);
CREATE TABLE IF NOT EXISTS answers(
    id INTEGER PRIMARY KEY, rid INTEGER, asked INTEGER, intent TEXT,
    point INTEGER, evidence TEXT, reply TEXT);
"""

def stamp(ms, fmt='%H:%M:%S'):
    return datetime.fromtimestamp(ms/1000, LOCAL).strftime(fmt)


def label(point):
    return f'{point}号测点' if point else '当前视野'


def valid(frame, now):
    def number(v):
        return type(v) in (int, float) and math.isfinite(v)
    return (frame.get('sensor') == 'MLX90640' and frame.get('level') in ('normal', 'warning', 'danger')
            and all(number(frame.get(k)) for k in ('capturedAtMs', 'maxC', 'warningC', 'dangerC'))
            and 0 <= now-frame['capturedAtMs'] <= FRESH_MS and -40 <= frame['maxC'] <= 300
            and -40 < frame['warningC'] < frame['dangerC'] <= 300)


class Journal:
    """One writer, shared by acquisition and the local command loop."""
    def __init__(self, path=DATABASE):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), timeout=.5, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript(SCHEMA)

    def latest_round(self, previous=False):
        return self.db.execute('SELECT * FROM rounds ORDER BY id DESC LIMIT 1 OFFSET ?',
                               (int(previous),)).fetchone()

    def _start(self, ms, point=0):
        self.db.execute('UPDATE rounds SET ended=? WHERE ended IS NULL', (ms,))
        self.db.execute('INSERT INTO rounds(started,since,point,requested) VALUES (?,?,?,?)',
                        (ms, ms, point, ms if point else None))
        return self.latest_round()

    def command(self, action, now, point=None):
        with self.lock, self.db:
            current = self.latest_round()
            if action == 'start':
                return self._start(now, point or 0)
            if action == 'end':
                if current and not current['ended']:
                    self.db.execute('UPDATE rounds SET ended=?, requested=NULL WHERE id=?',
                                    (now, current['id']))
                return self.latest_round()
            if not current or current['ended'] or not self._today(current, now):
                if action == 'retest':
                    return None
                current = self._start(now, point)
            if action == 'retest':
                if point is not None and point != current['point']:
                    return None
                point = current['point']
                if not self.db.execute('SELECT 1 FROM readings WHERE rid=? AND point=? LIMIT 1',
                                       (current['id'], point)).fetchone():
                    return None
            self.db.execute('UPDATE rounds SET point=?,since=?,requested=? WHERE id=?',
                            (point, now, now, current['id']))
            return self.latest_round()

    @staticmethod
    def _today(current, ms):
        return stamp(current['started'], '%Y%m%d') == stamp(ms, '%Y%m%d')

    def record(self, frame, now):
        """Return metadata only for a newly committed frame. Never relabel cached pixels."""
        if not valid(frame, now):
            return {}
        at = int(frame['capturedAtMs'])
        with self.lock, self.db:
            last = self.db.execute('SELECT max(captured) FROM readings').fetchone()[0]
            if last is not None and at <= last:
                return {}
            current = self.latest_round()
            if not current or not self._today(current, at):
                if current and at < current['started']:
                    return {}
                current = self._start(at)
            elif current['ended'] or at < current['since'] or (
                    frame.get('startedAtMs', at) < current['since'] and current['started'] != at):
                return {}
            rid, point = current['id'], current['point']
            key = (rid, point)
            requested = current['requested']
            explicit = requested is not None and 0 <= at-requested <= FRESH_MS
            prev = self.db.execute('SELECT * FROM readings WHERE rid=? AND point=? '
                                   'ORDER BY captured DESC LIMIT 1', key).fetchone()
            maximum, threshold = frame['maxC'], frame['warningC']
            hot = maximum >= threshold
            alert = hot and (not prev or prev['max_c'] < prev['warning'] or
                             (maximum >= frame['dangerC'] and prev['max_c'] < prev['danger']))
            # Hysteresis in the alarm is retained separately from the numerical threshold.
            if not prev:
                kind = 'first'
            elif explicit:
                kind = 'retest'
            elif alert:
                kind = 'alert'
            elif prev['max_c'] >= prev['warning'] and not hot:
                kind = 'clear'
            else:
                kind = 'sample'
                if hot:
                    anchor = self.db.execute(
                        "SELECT max(captured) FROM readings WHERE rid=? AND point=? "
                        "AND kind IN ('first','alert','retest')", key).fetchone()[0]
                    if anchor is not None and at-anchor >= RECHECK_MS:
                        kind = 'retest'
            zone = (frame.get('hotspot') or {}).get('zone', '')
            suspect = frame.get('minC', -40) >= frame['dangerC']
            row = self.db.execute(
                'INSERT INTO readings(rid,point,captured,max_c,warning,danger,level,zone,kind,suspect) '
                'VALUES(?,?,?,?,?,?,?,?,?,?)',
                (*key, at, maximum, threshold, frame['dangerC'], frame['level'], zone, kind, int(suspect)))
            if requested is not None:
                self.db.execute('UPDATE rounds SET requested=NULL WHERE id=?', (rid,))
            return dict(point=point, kind=kind, explicit=explicit, alert=alert,
                        suspect=suspect, row=row.lastrowid)

    def points(self, rid):
        # Include every formal reading plus each point's newest continuous sample.
        rows = self.db.execute("""
            SELECT * FROM readings WHERE rid=? AND (kind!='sample' OR id IN
                (SELECT max(id) FROM readings WHERE rid=? GROUP BY point))
            ORDER BY captured""", (rid, rid))
        points = {}
        for row in rows:
            points.setdefault(row['point'], []).append(row)
        return points

    def log_answer(self, rid, now, intent, point, evidence, reply):
        # No audio, transcript, cloud IDs or free-form model output in the journal.
        ids = ','.join(str(row['id']) for row in evidence)
        with self.db:
            self.db.execute('INSERT INTO answers(rid,asked,intent,point,evidence,reply) VALUES(?,?,?,?,?,?)',
                            (rid, now, intent, point, ids, reply))
        return reply


def display(db, rid=None):
    current = (db.execute('SELECT * FROM rounds WHERE id=?', (rid,)).fetchone() if rid is not None
               else db.execute('SELECT * FROM rounds ORDER BY id DESC LIMIT 1').fetchone())
    if not current:
        return '尚无本轮实测记录。'
    rid = current['id']
    lines = [f"巡检 #{rid}   {stamp(current['started'], '%Y-%m-%d %H:%M:%S')}   " +
             ('已结束' if current['ended'] else '记录中 · ' + label(current['point']))]
    last = db.execute('SELECT * FROM readings WHERE rid=? ORDER BY captured DESC LIMIT 1',
                      (rid,)).fetchone()
    if last:
        stale = not 0 <= time.time()*1000-last['captured'] <= FRESH_MS
        lines.append(f"末次 #{last['id']}  {stamp(last['captured'])}  {label(last['point'])}  "
                     f"{last['max_c']:.2f}℃" + ('  历史读数' if stale or current['ended'] else ''))
    lines.append('记录号   时间      测点      类型    最高温   预警线    状态    热像方位')
    for r in reversed(db.execute(
            "SELECT * FROM readings WHERE rid=? AND kind!='sample' ORDER BY id DESC LIMIT 18",
            (rid,)).fetchall()):
        state = '高温' if r['max_c'] >= r['danger'] else '达到预警线' if r['max_c'] >= r['warning'] else '低于预警线'
        lines.append(f"#{r['id']:<6} {stamp(r['captured'])}  {label(r['point'])}  {KINDS[r['kind']]}  "
                     f"{r['max_c']:6.2f}℃  {r['warning']:4.1f}℃  {state}  {r['zone']}" +
                     ('  整帧偏高，待核验' if r['suspect'] else ''))
    for a in reversed(db.execute('SELECT * FROM answers WHERE rid=? ORDER BY id DESC LIMIT 4',
                                (rid,)).fetchall()):
        lines.append(f"\n{stamp(a['asked'])}  {a['reply']}\n依据记录号  {a['evidence'] or '无'}")
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='本地巡检记录与回答依据')
    parser.add_argument('--watch', action='store_true')
    parser.add_argument('--round', type=int)
    args = parser.parse_args()
    if not DATABASE.exists():
        raise SystemExit('尚无数据库，请检查车载语音服务和温度采集。')
    connection = sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        while True:
            print(('\033[2J\033[H' if args.watch else '') + display(connection, args.round), flush=True)
            if not args.watch:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        connection.close()
