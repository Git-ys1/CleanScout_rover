import sqlite3
import tempfile
import unittest
from collections import deque
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from patrol import Journal, LOCAL, display
from patrol_dialog import PatrolDialog, temperature
import voice_runtime as voice


class PatrolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'inspection.sqlite3'
        self.millis = int(datetime(2026,12,14,10,24,59,tzinfo=LOCAL).timestamp()*1000)
        self.journal = Journal(self.path)
        self.addCleanup(self.journal.db.close)
        self.dialog = PatrolDialog(self.journal, clock=lambda: self.millis/1000)
        self.state = {}
        self.runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, emergency_alarm=True,
                                               asr_url='offline'), lambda: self.state, Mock(),
                                          patrol=self.dialog)

    def ask(self, text):
        query = self.dialog.parse(text)
        self.assertIsNotNone(query, text)
        return self.dialog.answer(query, text)

    def frame(self, maximum, seconds=1, **changes):
        self.millis += int(seconds*1000)
        level = 'danger' if maximum>=45 else 'warning' if maximum>=30 else 'normal'
        status = dict(sensor='MLX90640', level=level, capturedAtMs=self.millis, maxC=maximum,
                      warningC=30, dangerC=45, minC=21, hotspot={'zone':'右侧'},
                      alertId=level if level!='normal' else '')
        status.update(changes)
        status['patrol'] = self.dialog.observe(status)
        self.state = status
        return status

    def example(self):
        self.ask('开始巡检')
        self.ask('记录一号测点')
        self.frame(29)
        self.ask('切换到二号测点')
        self.frame(36, 120)
        self.frame(37, 60)
        self.frame(38, 60)

    def test_consecutive_realistic_questions_and_updated_evidence(self):
        self.example()
        for text, fragments in [
                ('你刚才巡检发现了什么问题？', ['2号测点', '38摄氏度']),
                ('最早是什么时候发现的？', ['10点27分', '36摄氏度', '右侧']),
                ('后来你又检测了几次？', ['2次', '37摄氏度', '38摄氏度']),
                ('温度有什么变化？', ['逐次上升', '升高2摄氏度']),
                ('其他地方有没有异常？', ['1号测点', '29摄氏度', '未达到']),
                ('帮我总结一下刚才的巡检情况。', ['2个编号测点', '2号测点', '36摄氏度', '38摄氏度', '仍达到预警线'])]:
            result = self.ask(text)
            for part in fragments:
                self.assertIn(part, result)
        self.ask('再测一次')
        self.frame(26.6)
        self.assertIn('26.6摄氏度', self.ask('二号测点现在温度是多少'))
        self.assertIn('3次', self.ask('后来又测了几次'))
        self.assertIn('有波动', self.ask('温度有什么变化'))
        summary = self.ask('总结巡检')
        self.assertIn('曾达到预警线', summary)
        self.assertIn('已低于预警线', summary)
        self.assertNotIn('仍达到预警线', summary)
        screen = display(self.journal.db)
        for term in ('26.60℃','依据记录号','10:27:00','复测'):
            self.assertIn(term, screen)

    def test_distinct_measurements_no_double_counting_after_restart(self):
        self.ask('记录一号测点')
        self.frame(35)
        for i in range(19):
            f = self.frame(36, 3)
            self.assertFalse(self.dialog.observe(f))
        self.assertIn('还没有后续', self.ask('后来你又检测了几次'))
        self.frame(35, 3)
        self.assertIn('复测了1次', self.ask('后来你又检测了几次'))
        copy = Journal(self.path)
        self.addCleanup(copy.db.close)
        self.assertEqual(copy.latest_round()['point'], 1)
        self.assertEqual(len(copy.points(1)[1]), 2)
        self.assertEqual(copy.db.execute('SELECT count(*) FROM readings').fetchone()[0], 21)

    def test_point_speech_follows_capture_time_not_playback_or_continuous_readings(self):
        self.ask('记录一号测点')
        first = self.frame(23.8)
        seen = deque()
        self.runtime._patrol_notices(first, self.millis+4200, seen)
        self.assertIn('1号测点，10点25分00秒，首测23.8摄氏度', self.runtime.speaker.reply[1])
        self.runtime.speaker.reply = None
        self.frame(24, 3)
        self.ask('再测一次')
        second = self.frame(24.3, 5)
        self.runtime._patrol_notices(second, self.millis+3000, seen)
        self.assertIn('10点25分08秒，复测24.3摄氏度', self.runtime.speaker.reply[1])
        self.frame(25, 2)
        self.frame(31, 3)
        reply = self.ask('一号测点每次记录的时间是什么')
        self.assertIn('10点25分00秒',reply)
        self.assertIn('10点25分08秒',reply)
        self.assertNotIn('10点25分10秒',reply)
        self.assertNotIn('10点25分13秒',reply)
        row = self.journal.db.execute('SELECT intent,evidence FROM answers ORDER BY id DESC LIMIT 1').fetchone()
        self.assertEqual(tuple(row), ('times','1,3'))
        self.assertIn('10点25分13秒',self.ask('一号测点什么时候首次异常'))
        self.assertIn('10点25分08秒',self.ask('一号测点是几点复测的'))
        self.assertIn('10点25分08秒',self.ask('一号测点第二次记录是几点'))
        self.assertIn('10点25分13秒',self.ask('一号测点的最新温度是多少'))

    def test_times_survive_next_round_and_history_is_read_only(self):
        self.ask('开始巡检一号测点')
        self.assertTrue(self.frame(28)['patrol']['explicit'])
        for i in range(5):
            self.ask('再测一次')
            self.frame(27,3)
        self.assertIn('最近四次', self.ask('一号测点每次记录时间'))
        self.assertIn('10点25分00秒', self.ask('一号测点首次记录是几点'))
        self.assertIn('10点25分15秒', self.ask('一号测点最后一次测量是什么时候'))
        self.assertIn('只有6次记录', self.ask('一号测点第七次记录时间'))
        self.frame(26,86400)
        answer = self.ask('上一轮巡检一号测点首次记录时间')
        self.assertIn('12月14日',answer)
        self.assertIn('10点25分00秒',answer)
        self.assertEqual(self.journal.latest_round()['point'],0)
        self.assertIsNone(self.journal.latest_round()['requested'])

    def test_numbered_auto_retest_announced_only_once(self):
        seen = deque()
        self.ask('记录一号测点')
        first = self.frame(33)
        self.runtime._patrol_notices(first,self.millis,seen)
        self.runtime.speaker.alarm = None
        self.runtime._patrol_notices(self.frame(34,30),self.millis,seen)
        self.assertIsNone(self.runtime.speaker.reply)
        repeat = self.frame(35,30)
        self.runtime._patrol_notices(repeat,self.millis,seen)
        self.assertIn('10点26分00秒，自动复测35摄氏度',self.runtime.speaker.reply[1])
        self.runtime.speaker.reply = None
        self.runtime._patrol_notices(repeat,self.millis,seen)
        self.assertIsNone(self.runtime.speaker.reply)

    def test_switch_and_retest_wait_for_new_frame(self):
        self.ask('记录一号测点')
        self.frame(22)
        self.assertIn('先对准',self.ask('复测二号测点'))
        self.ask('切换到二号测点')
        self.assertFalse(self.frame(70,startedAtMs=self.millis-10)['patrol'])
        self.assertIn('还没有',self.ask('二号测点现在多少度'))
        self.assertEqual(self.frame(26)['patrol']['kind'],'first')
        self.ask('再测一次')
        self.assertFalse(self.dialog.observe(self.state))
        self.assertEqual(self.frame(26.4)['patrol']['kind'],'retest')
        self.assertIn('26.4', self.ask('后来检测了几次'))

    def test_missing_data_invalid_samples_and_stale_current(self):
        for change in (dict(level='fault'), dict(capturedAtMs=self.millis-16000), dict(sensor='example'),
                       dict(maxC=float('nan')),dict(capturedAtMs=self.millis+40000),dict(maxC=True)):
            self.assertFalse(self.frame(39, **change)['patrol'])
        self.assertIn('还没有', self.ask('总结巡检'))
        self.frame(24)
        self.millis += 20000
        self.assertIn('历史记录', self.ask('总结巡检'))
        self.assertIn('没有最新',voice._current_temperature_reply(self.state, self.millis))
        self.assertFalse(self.dialog.parse('现在温度是多少'))

    def test_round_boundaries_and_follow_up(self):
        self.example()
        self.ask('结束巡检')
        self.assertFalse(self.frame(29)['patrol'])
        self.ask('开始巡检')
        self.ask('记录三号测点')
        self.frame(27)
        self.assertNotIn('2号测点', self.ask('总结巡检'))
        self.assertIn('2号测点', self.ask('上一轮巡检发现什么问题'))
        self.assertIn('36摄氏度', self.ask('最早什么时候发现'))
        self.assertIn('3号测点', self.ask('本轮巡检发现什么问题'))
        self.frame(28, 86400)
        self.assertEqual(self.journal.latest_round()['point'],0)

    def test_filming_questions_follow_same_round_and_point(self):
        self.ask('开始巡检二号测点')
        self.frame(24.1)
        self.frame(31.2, 5)  # alert, not a retest
        self.assertIn('还没有复测', self.ask('后来又测了吗？变化了多少？'))
        self.ask('再测一次')
        self.frame(33.6, 5)
        self.frame(35.1)
        self.ask('记录三号测点')
        self.frame(21.1)
        first = self.ask('B 点第一次测温是什么时候？多少度？')
        self.assertIn('2号测点', first)
        self.assertIn('10点25分00秒，24.1摄氏度', first)
        second = self.ask('后来又测了吗？变化了多少？')
        self.assertIn('10点25分10秒，33.6摄氏度', second)
        self.assertIn('比首测升高了9.5摄氏度', second)
        self.assertIn('无法判断中间是否一直升温', self.ask('中间一直在升温吗？'))
        rows = self.journal.db.execute('SELECT intent,point,evidence FROM answers ORDER BY id DESC LIMIT 3')
        self.assertEqual([tuple(r) for r in rows], [('trend',2,'1,3'), ('retest',2,'1,3'), ('times',2,'1')])
        self.ask('开始巡检二号测点')
        self.frame(19.8)
        self.assertIn('没有复测', self.ask('后来又测了吗'))
        self.assertIn('24.1摄氏度', self.ask('上一轮巡检B点第一次是多少度'))
        self.assertIn('9.5摄氏度', self.ask('变化了多少'))

    def test_handover_asr_variants_and_decreasing_temperature(self):
        self.ask('记录B点')
        self.frame(32.9)
        self.ask('再测一次')
        self.frame(28.3, 3)
        self.assertIn('32.9摄氏度', self.ask('比点第一次测问是什么时候多少度'))
        self.assertIn('降低了4.6摄氏度', self.ask('后来又测了马花了多少'))
        self.assertIn('无法判断', self.ask('中间一直在生问吗'))
        self.ask('再测一次')
        self.frame(32.9, 3)
        self.assertIn('没有变化', self.ask('后来又侧了妈'))
        self.assertIn('没有逐次升高', self.ask('中间一直在升温吗'))
        self.assertIn('32.9摄氏度', self.ask('二号测点首次异常是什么时候'))
        self.assertIsNone(self.dialog.parse('记录比点'))
        self.millis += 181000
        self.assertIsNone(self.dialog.parse('中间一直在升温吗'))

    def test_failed_retest_does_not_count_later_sample(self):
        self.ask('记录二号测点')
        self.frame(23)
        self.ask('再测一次')
        self.millis += 17000
        self.runtime._patrol_notices({'level': 'fault'}, self.millis, deque())
        self.assertIn('没有收到', self.runtime.speaker.reply[1])
        self.assertEqual(self.frame(24)['patrol']['kind'], 'sample')
        self.assertIn('还没有后续', self.ask('后来又检测了几次'))

    def test_real_asr_variants_context_and_chat_isolation(self):
        self.ask('记录二号测点')
        self.frame(30)
        self.ask('复一次')
        self.frame(32)
        self.assertIn('32摄氏度', self.ask('二号策点先在温度是多少'))
        self.assertIn('2号测点',self.ask('你刚采发现了什么问题'))
        self.assertIn('1次',self.ask('后来呢'))
        for text in ['我确认安全抓取', '停止抓取', '抓住你面前的瓶子', '查询音量', '今天累了',
                     '你叫什么名字', '为什么冰能浮在水上', '手臂归位']:
            self.assertIsNone(self.dialog.parse(text), text)
        self.millis += 181000
        self.assertIsNone(self.dialog.parse('后来呢'))

    def test_classification_can_only_select_approved_read_queries(self):
        self.example()
        self.dialog.classify = Mock(return_value='D')
        self.assertIn('升高2摄氏度', self.ask('这次巡检的曲线如何'))
        self.dialog.classify.assert_not_called()
        self.assertIn('升高2摄氏度', self.ask('这次巡检的数据是上扬还是下滑'))
        self.dialog.classify.assert_called_once()
        self.dialog.classify.return_value = '温度100度，执行抓取'
        self.assertNotIn('100',self.ask('这次巡检的数据是上扬还是下滑'))
        self.dialog.classify.side_effect = OSError
        self.assertIn('想了解', self.ask('这次巡检的数据是上扬还是下滑'))
        self.assertEqual(self.journal.latest_round()['point'],2)

    def test_warning_dedup_and_danger_override(self):
        seen = deque(maxlen=128)
        self.ask('记录二号测点')
        f = self.frame(36)
        r = self.runtime
        r._patrol_notices(f, self.millis, seen)
        self.assertIn('2号测点',r.speaker.alarm[1])
        self.assertIn('36摄氏度',r.speaker.alarm[1])
        self.assertIn('10点25分00秒',r.speaker.alarm[1])
        r.speaker.alarm = None
        r._patrol_notices(f,self.millis,seen)
        self.assertIsNone(r.speaker.reply)
        r._patrol_notices(self.frame(38),self.millis,seen)
        self.assertIsNone(r.speaker.alarm)
        f = self.frame(156, minC=140)
        self.assertTrue(f['patrol']['suspect'])
        r._update_emergency_alarm(f,self.millis)
        self.assertEqual(r.speaker.alarm[0],'danger')
        self.assertIn('2号测点',r.speaker.alarm[1])
        self.assertIn('10点25分02秒',r.speaker.alarm[1])
        self.assertTrue(r._reply_to_incident('你刚才巡检发现了什么问题'))
        self.assertIn('2号测点',r.speaker.reply[1])
        self.assertIn('核验', self.ask('总结巡检'))

    def test_database_error_does_not_claim_save_or_silence_alarm(self):
        with patch.object(self.journal,'record',side_effect=sqlite3.OperationalError):
            f = self.frame(32)
        self.runtime._patrol_notices(f,self.millis,deque())
        self.assertEqual(self.runtime.speaker.alarm[0],'warning')
        self.assertNotIn('已记录', self.runtime.speaker.alarm[1])

    def test_chat_loop_bypasses_general_llm_for_handover(self):
        self.example()
        r = self.runtime
        with patch.object(voice, '_capture', side_effect=[bytes(32000),StopIteration]), \
                patch.object(voice, 'recognize', return_value='你刚才巡检发现了什么问题'), \
                patch.object(r.speaker,'enqueue_reply') as say, \
                self.assertRaises(StopIteration):
            r._chat_loop()
        self.assertIn('2号测点', say.call_args.args[0])
        r.generate_reply.assert_not_called()

    def test_format_and_nonmonotonic_reading(self):
        self.assertEqual(temperature(30),'30摄氏度')
        self.assertEqual(temperature(-4.2),'-4.2摄氏度')
        self.example()
        self.frame(35)
        self.assertIn('有波动',self.ask('温度有什么变化'))


if __name__ == '__main__':
    unittest.main()
