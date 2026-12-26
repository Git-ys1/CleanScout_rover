"""Keep the most recent camera evidence for each detected or user-marked item."""

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATABASE = Path(__file__).resolve().parent / 'data' / 'yolo' / 'item-memory.sqlite3'
ZONES = ('左上方', '上方', '右上方', '左侧', '中央', '右侧', '左下方', '下方', '右下方')
ALIASES = {
    '瓶子': 'bottle', '水瓶': 'bottle', '矿泉水瓶': 'bottle', '饮料瓶': 'bottle',
    '杯子': 'cup', '水杯': 'cup', '茶杯': 'cup', '手机': 'cell phone',
    '笔记本电脑': 'laptop', '电脑': 'laptop', '键盘': 'keyboard', '鼠标': 'mouse',
    '剪刀': 'scissors', '背包': 'backpack', '双肩包': 'backpack', '雨伞': 'umbrella',
    '手提包': 'handbag', '书': 'book', '书本': 'book', '遥控器': 'remote',
    '碗': 'bowl', '钟': 'clock', '时钟': 'clock', '花瓶': 'vase',
}
RECORD = re.compile(r'记住[：:\s]*(.{1,48}?)在(?:当前)?画面(' + '|'.join(ZONES) + r')')
EXPLICIT_FIND = re.compile(r'(?:找物品[：:\s]*|(?:你)?(?:最后一次|上次)(?:看见|看到))(.{1,48}?)(?:是什么时候|是在?哪里|在哪[里儿]?)?$')
FIND = re.compile(r'(我的)?(.{1,48}?)在哪(?:里|儿)?$')


def command(text):
    text = text.strip(' \t\r\n？！。?!')
    text = re.sub(r'^(?:爱丽丝(?:01)?[，, ]*|请问[，, ]*)+', '', text)
    recorded = RECORD.fullmatch(text)
    if recorded:
        name, zone = recorded.groups()
        return 'record', name, zone
    explicit = EXPLICIT_FIND.fullmatch(text)
    if explicit:
        return 'find', re.sub(r'^我的', '', explicit[1]), None
    query = FIND.fullmatch(text)
    if query:
        personal, name = query.groups()
        if personal or name in ALIASES:
            return 'find', name, None
    return None


class ItemMemory:
    def __init__(self, database=DATABASE):
        self.database = database
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS frames (
                    id INTEGER PRIMARY KEY, jpeg BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sightings (
                    owner TEXT NOT NULL, item TEXT NOT NULL, frame_id INTEGER NOT NULL REFERENCES frames(id),
                    zone TEXT NOT NULL, confidence REAL, count INTEGER NOT NULL,
                    captured_at REAL NOT NULL, PRIMARY KEY (owner, item)
                );
            ''')

    def connect(self):
        db = sqlite3.connect(str(self.database), timeout=0.5)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        return db

    def save(self, owner, records, captured_at, image):
        if not records:
            return
        with closing(self.connect()) as db, db:
            frame = db.execute('INSERT INTO frames (jpeg) VALUES (?)', (image,)).lastrowid
            db.executemany('''
                INSERT INTO sightings (owner, item, frame_id, zone, confidence, count, captured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (owner, item) DO UPDATE SET frame_id=excluded.frame_id, zone=excluded.zone,
                    confidence=excluded.confidence, count=excluded.count, captured_at=excluded.captured_at
                WHERE excluded.captured_at >= sightings.captured_at
            ''', ((owner, item, frame, zone, score, count, captured_at) for item, zone, score, count in records))
            db.execute('DELETE FROM frames WHERE id NOT IN (SELECT frame_id FROM sightings)')

    def find(self, owner, name):
        name = re.sub(r'^我的', '', name.strip()).lower()
        with closing(self.connect()) as db:
            if owner:
                manual = self._find(db, owner, name)
                if manual:
                    return manual
            return self._find(db, '', ALIASES.get(name, name))

    @staticmethod
    def _find(db, owner, name):
        return db.execute('''
            SELECT sightings.owner, sightings.zone, sightings.confidence, sightings.count,
                   sightings.captured_at, frames.jpeg
            FROM sightings JOIN frames ON sightings.frame_id=frames.id
            WHERE sightings.owner=? AND sightings.item=?
        ''', (owner, name)).fetchone()


def detection_records(detections, width, height):
    grouped = {}
    for box in detections:
        name = box.cls.strip().lower()
        if not name or name == 'person' or not 0.55 <= box.score <= 1:
            continue
        best, count = grouped.get(name, (box, 0))
        grouped[name] = (box if box.score > best.score else best, count + 1)
    for name, (box, count) in grouped.items():
        col = min(2, max(0, int((box.x1 + box.x2) * 1.5 / width)))
        row = min(2, max(0, int((box.y1 + box.y2) * 1.5 / height)))
        yield name, ZONES[row * 3 + col], float(box.score), count


def capture_time(timestamp):
    return datetime.fromtimestamp(timestamp, timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')


def describe(name, sighting):
    when = capture_time(sighting['captured_at'])
    if sighting['owner']:
        return f'你上次标记「{name}」是在 {when}（北京时间），位于当时画面的{sighting["zone"]}。附上当时的截图。'
    text = f'最后一次识别到疑似「{name}」是在 {when}（北京时间），位于当时画面的{sighting["zone"]}。'
    if sighting['count'] > 1:
        text += f'这帧有 {sighting["count"]} 个同类目标，方位对应识别置信度最高的一个。'
    return text + '附上历史截图，同类识别可以用于查找线索。'
