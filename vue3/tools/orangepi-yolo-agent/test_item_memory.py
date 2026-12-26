import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from item_memory import ItemMemory, command, describe, detection_records


class ItemMemoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'memory.sqlite3'
        self.memory = ItemMemory(self.path)

    def test_lookup_recovers_last_matching_frame_after_restart(self):
        self.memory.save('', [('bottle', '左侧', .7, 1), ('cup', '中央', .8, 1)], 100, b'frame-1')
        self.memory.save('', [('bottle', '右侧', .9, 2)], 103, b'frame-2')
        self.memory.save('', [('bottle', '左侧', .9, 1)], 102, b'out-of-order')
        self.memory.save('', [], 106, b'empty')
        memory = ItemMemory(self.path)
        bottle = memory.find('me', '我的水瓶')
        self.assertEqual(bottle['zone'], '右侧')
        self.assertEqual(bottle['jpeg'], b'frame-2')
        self.assertEqual(bottle['captured_at'], 103)
        self.assertIn('2 个同类目标', describe('水瓶', bottle))
        self.assertEqual(memory.find('me', '杯子')['jpeg'], b'frame-1')
        with closing(memory.connect()) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM frames').fetchone()[0], 2)

    def test_manual_mark_is_private_to_its_owner(self):
        self.memory.save('me', [('手表', '右上方', None, 1)], 100, b'marked')
        self.assertIsNone(self.memory.find('other', '我的手表'))
        mark = self.memory.find('me', '我的手表')
        self.assertEqual(mark['jpeg'], b'marked')
        self.assertIn('你上次标记', describe('手表', mark))

    def test_positions_and_queries(self):
        detection = lambda cls, score, x, y: SimpleNamespace(
            cls=cls, score=score, x1=x, y1=y, x2=x + 20, y2=y + 20)
        boxes = [detection('bottle', .8, 100, 180), detection('bottle', .9, 600, 440),
                 detection('person', .95, 100, 100), detection('cup', .2, 400, 300)]
        self.assertEqual(list(detection_records(boxes, 640, 480)), [('bottle', '右下方', .9, 2)])
        self.assertEqual(command('我的水瓶在哪？'), ('find', '水瓶', None))
        self.assertEqual(command('你最后一次看到我的手机是什么时候？'), ('find', '手机', None))
        self.assertEqual(command('找物品：手表'), ('find', '手表', None))
        self.assertEqual(command('记住我的手表在画面右侧'), ('record', '我的手表', '右侧'))
        self.assertIsNone(command('你在哪？'))
        self.assertIsNone(command('上海在哪？'))


if __name__ == '__main__':
    unittest.main()
