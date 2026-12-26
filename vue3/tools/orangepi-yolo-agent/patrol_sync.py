"""Read a consistent, bounded delta for the authenticated Cloud Agent connection."""
import sqlite3
from contextlib import closing

from patrol import DATABASE


def patrol_batch(cursor, path=DATABASE):
    if not isinstance(cursor, dict) or any(type(cursor.get(k)) is not int or
                                           not 0 <= cursor[k] <= 2**53-1
                                           for k in ('round', 'reading', 'answer')):
        raise ValueError('Invalid patrol cursor')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=.3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        def read(sql, *args):
            return [dict(row) for row in db.execute(sql, args)]
        # Re-send the last known round: it may have changed point or closed offline.
        rounds = read('SELECT id, started, ended, point FROM rounds WHERE id>=? ORDER BY id LIMIT 64',
                      cursor['round'])
        last = rounds[-1]['id'] if rounds else cursor['round']
        readings = read('SELECT id,rid,point,captured,max_c,warning,danger,level,zone,kind,suspect '
                        'FROM readings WHERE id>? AND rid<=? ORDER BY id LIMIT 512',
                        cursor['reading'], last)
        answers = read('SELECT id,rid,asked,intent,point,evidence,reply FROM answers '
                       'WHERE id>? AND rid<=? ORDER BY id LIMIT 32', cursor['answer'], last)
        return dict(type='PATROL_BATCH', rounds=rounds, readings=readings, answers=answers,
                    more=len(rounds)==64 or len(readings)==512 or len(answers)==32)
