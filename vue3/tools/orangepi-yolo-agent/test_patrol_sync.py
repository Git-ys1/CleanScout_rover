import sqlite3
import tempfile
import unittest
from pathlib import Path

from patrol import Journal
from patrol_sync import patrol_batch


class PatrolSyncTests(unittest.TestCase):
    def test_resume_replays_finished_round_and_late_answers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'patrol.sqlite3'
            journal = Journal(path)
            try:
                start = 1797200000000
                journal.command('start', start, 1)
                with journal.db:
                    journal.db.executemany(
                        "INSERT INTO readings(rid,point,captured,max_c,warning,danger,level,zone,kind,suspect) "
                        "VALUES(1,1,?,25,30,45,'normal','','sample',0)",
                        [(start+n,) for n in range(1,515)])
                cursor = dict(round=0, reading=0, answer=0)
                batch = patrol_batch(cursor, path)
                self.assertTrue(batch['more'])
                self.assertEqual(len(batch['readings']),512)
                self.assertIsNone(batch['rounds'][0]['ended'])
                journal.command('start', start+700, 2)
                journal.log_answer(1, start+800, 'latest', 1, [{'id':513}], '末次25摄氏度。')
                batch = patrol_batch(dict(round=1,reading=512,answer=0), path)
                self.assertEqual(batch['rounds'][0]['ended'], start+700)
                self.assertEqual([x['id'] for x in batch['readings']], [513,514])
                self.assertEqual(batch['answers'][0]['evidence'], '513')
                self.assertFalse(batch['more'])
                latest = patrol_batch(dict(round=2,reading=514,answer=1), path)
                self.assertEqual(latest['readings']+latest['answers'], [])
                self.assertEqual(latest['rounds'][0]['point'], 2)
                with self.assertRaises(ValueError):
                    patrol_batch(dict(round=0,reading=-1,answer=0), path)
            finally:
                journal.db.close()

    def test_never_creates_missing_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp)/'missing.sqlite3'
            with self.assertRaises(sqlite3.OperationalError):
                patrol_batch(dict(round=0, reading=0, answer=0), missing)
            self.assertFalse(missing.exists())
