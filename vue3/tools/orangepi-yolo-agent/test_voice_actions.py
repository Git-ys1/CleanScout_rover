import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import voice_actions as actions
import voice_scene as scene


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.router = actions.VoiceActions()

    def test_onboard_speaker_volume_commands(self):
        router = actions.VoiceActions(speaker_volume_control=True)
        with patch.object(actions, 'set_speaker_volume', return_value=88) as set_volume, patch.object(
                actions, 'speaker_volume', return_value=77):
            self.assertIn('88', router.handle('爱丽丝01，大点声！'))
            set_volume.assert_called_once_with(20, relative=True)
            set_volume.reset_mock(return_value=True)
            router.handle('再小点声')
            set_volume.assert_called_once_with(-20, relative=True)
            for text, value in [('音量调到68', 68), ('音量设为七十七', 77),
                                ('音量雕到六十八', 68), ('营量到六十八', 68), ('音亮掉到零', 0),
                                ('爱丽丝，你能把扬声器的音量调到四十吗', 40), ('调节车载音量到五十', 50),
                                ('把扬声器的音量调到百分之六十八', 68), ('音量设定为一百', 100),
                                ('音量调到０。', 0), ('声音调到七七', 77)]:
                set_volume.return_value = value
                self.assertIn(str(value), router.handle(text))
                self.assertEqual(set_volume.call_args.args, (value,))
            set_volume.reset_mock()
            self.assertIn('零到一百', router.handle('音量调到101'))
            self.assertIn('当前音量是 77', router.handle('音量调到6.8'))
            self.assertIn('当前音量是 77', router.handle('帮我把音量调到舒服一些'))
            self.assertIn('现在的音量是 77', router.handle('现在音量是多少'))
            self.assertIsNone(router.handle('不要把音量调到68'))
            self.assertIsNone(self.router.handle('音量调到68'))
            set_volume.assert_not_called()
            set_volume.return_value = 100
            self.assertIn('已到最大', router.handle('大点声'))
            router.handle('给我把音量调小一点')
            self.assertEqual(set_volume.call_args.args, (-20,))
            router.handle('说话小电声')
            self.assertEqual(set_volume.call_args.args, (-20,))

    def test_volume_query_reads_current_setting_and_does_not_set_it(self):
        router = actions.VoiceActions(speaker_volume_control=True)
        with patch.object(actions, 'speaker_volume', return_value=60), patch.object(
                actions, 'set_speaker_volume') as write:
            for text in ('现在的音量是多少', '现在饮料是多少', '现在应量是多少',
                         '查询音量', '音量查询', '你的声音多大', '告诉我当前的扬声器音量有多少格'):
                self.assertEqual(router.handle(text), '现在的音量是 60 格。', text)
            for text in ('这个瓶子里有多少饮料', '一瓶饮料是多少毫升', '饮料调到一百',
                         '现在温度是多少', '不要调大音量', '说小点声是什么意思'):
                self.assertIsNone(router.handle(text), text)
            write.assert_not_called()

    def test_spoken_volume_roundtrip(self):
        from voice_local import device_audio
        router = actions.VoiceActions(speaker_volume_control=True)
        with tempfile.TemporaryDirectory() as directory, patch.object(
                device_audio, 'SPEAKER_VOLUME', Path(directory)/'volume'):
            for utterance, expected in [('音两调到六十', 60), ('说小点声', 40), ('说大点声', 60),
                                        ('说话小电声', 40), ('说话大点声', 60), ('焦点声', 40),
                                        ('他点声', 60), ('音量到六十八', 68)]:
                self.assertIn(str(expected), router.handle(utterance))
                self.assertEqual(device_audio.speaker_volume(), expected)
                self.assertEqual(router.handle('查询音量'), f'现在的音量是 {expected} 格。')

    def test_normal_chat_and_hypotheticals(self):
        for text in ('我今天有点累', '温度多少', '我的水瓶在哪里', '别向左转', '如果我说左转会怎样',
                     '左转然后右转', '上次看到了什么', '我说确认抓取你会做什么'):
            self.assertIsNone(self.router.handle(text))
            self.assertIsNone(self.router.pending)

    def test_confirmation_is_scoped_to_one_turn_and_one_session(self):
        with patch.object(actions.subprocess, 'Popen') as launch:
            self.assertIn('15度', self.router.handle('爱丽丝01，请机械臂向右转十五度。'))
            self.assertIn('没有匹配', self.router.handle('确认抓取'))
            self.router.handle('向左转十度')
            self.router.handle('今天过得如何')
            self.assertIn('没有匹配', self.router.handle('确认转动'))
            self.assertIn('没有匹配', actions.VoiceActions().handle('确认抓取'))
            self.router.handle('取消')
            self.assertIn('没有匹配', self.router.handle('确认抓取'))
            launch.assert_not_called()

    def test_one_process_for_one_confirmed_action(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(actions, 'ROOT', Path(folder)), \
                patch.object(actions.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            self.router.handle('机械臂向右转二十五度')
            self.router.handle('确认转动')
            self.assertEqual(launch.call_args.args[0][-2:], ['turn', '-25'])
            self.router.handle('确认转动')
            self.router.handle('机械臂向右转')
            self.assertEqual(launch.call_count, 1)
            launch.return_value.stdin.closed = False
            self.router.handle('停止机械臂')
            launch.return_value.stdin.close.assert_called_once()

    def test_recognized_phrases_and_expiry(self):
        for text, expected in [('机械臂向左转', ('turn', 10)), ('低头一点', ('tilt', -1)),
                               ('转向左边十五度', ('turn', 15)), ('转到右边', ('turn', -10)),
                               ('镜头向上转一点', ('tilt', 1))]:
            self.router.handle(text)
            self.assertEqual(self.router.pending[:2], expected)
        with patch.object(actions.time, 'monotonic', return_value=time.monotonic()+31):
            self.assertIn('没有匹配', self.router.handle('确认转动'))
        self.assertIn('整数', self.router.handle('机械臂右转91度'))
        self.assertIsNone(self.router.pending)
        self.assertIn('单个瓶子', self.router.handle('抓取前面的手机'))

    def test_confirmation_alias_requires_matching_pending_action(self):
        with patch.object(actions.subprocess, 'Popen') as launch:
            self.assertIn('没有匹配', self.router.handle('确认抓瓶子'))
            self.router.handle('转向左边十五度')
            self.assertIn('没有匹配', self.router.handle('确认抓瓶子'))
            launch.assert_not_called()

    def prepare_search(self, launch, phrase):
        child = launch.return_value
        child.stdin = io.StringIO()
        child.stdout = io.StringIO(json.dumps(dict(mode='startup', pose=[1500,1495,1500,1500,1500,1500])))
        child.returncode = 0
        child.poll.return_value = None
        self.assertIn('检查', self.router.handle(phrase))
        self.assertEqual(launch.call_args.args[0][-1], 'check-search')
        self.assertIsNone(self.router.pending)
        child.poll.return_value = 0
        prompt = self.router.collect()
        self.assertIn('确认回到原位', prompt)
        self.assertIn('会开爪', prompt)
        launch.reset_mock()

    def test_search_needs_its_own_unexpired_confirmation(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(actions, 'ROOT', Path(folder)), \
                patch.object(actions.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = None
            self.assertIn('没有匹配', self.router.handle('确认回检索位'))
            self.prepare_search(launch, '爱丽丝01，让机械臂回到检索姿态')
            self.assertIn('没有匹配', self.router.handle('确认转动'))
            launch.assert_not_called()
            self.prepare_search(launch, '回检索位')
            with patch.object(actions.time, 'monotonic', return_value=time.monotonic()+31):
                self.assertIn('没有匹配', self.router.handle('确认回检索位'))
            launch.assert_not_called()
            self.prepare_search(launch, '恢复到日常检索位置')
            self.router.handle('确认回检索位')
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0][-3:-1], ['search', '--approval'])

    def test_search_spoken_aliases_never_confirm_other_actions(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(actions, 'ROOT', Path(folder)), \
                patch.object(actions.subprocess, 'Popen') as launch:
            for text in ('回到检索态', '手臂归位', '手臂回到原位', '回到新检索状态', '回到原位'):
                self.prepare_search(launch, text)
                self.assertIn('没有匹配', self.router.handle('确认抓取'))
                launch.assert_not_called()
            for text in ('不要手臂归位', '手臂归位了吗', '确认贵位', '不要回到原位', '回到原位了吗'):
                self.assertIsNone(self.router.handle(text))
            self.router.handle('向左转')
            self.assertIn('没有匹配', self.router.handle('确认回到原位'))
            launch.assert_not_called()
            self.prepare_search(launch, '回到原位')
            self.router.handle('取消')
            self.assertIn('没有匹配', self.router.handle('确认回到原位'))
            launch.assert_not_called()
            self.prepare_search(launch, '回到原位')
            self.router.handle('确认回到原位')
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0][-3:-1], ['search', '--approval'])
            self.assertEqual(json.loads(launch.call_args.args[0][-1])['mode'], 'startup')

    def test_automatic_bottle_only_after_onsite_warning(self):
        for phrase in ('抓住你面前的瓶子', '爱丽丝01，抓住你面前的这个瓶子。', '开始抓瓶子',
                       '抓住你前面的这个瓶子', '抓住面前的瓶子', '抓住你前面的瓶子'):
            with self.subTest(phrase=phrase), tempfile.TemporaryDirectory() as folder, \
                    patch.object(actions, 'ROOT', Path(folder)), patch.object(actions.subprocess, 'Popen') as launch:
                router = actions.VoiceActions(announce_grasp=lambda start: False)
                self.assertIn('已取消', router.handle(phrase))
                launch.assert_not_called()
                router.announce_grasp = lambda start: True
                for negative in ('别抓住你面前的瓶子', '你能抓住你面前的瓶子吗', '如果我说抓住你面前的瓶子呢'):
                    self.assertIsNone(router.handle(negative))
                launch.assert_not_called()
                launch.return_value.stdin = io.StringIO()
                launch.return_value.poll.return_value = None
                self.assertEqual(router.handle(phrase), '')
                self.assertEqual(launch.call_args.args[0][-1], 'auto-grasp')
                self.assertEqual(launch.return_value.stdin.getvalue(), '')
                self.assertIsNone(router.pending)
                if phrase == actions.PRIORITY_BOTTLE:
                    self.assertEqual(router.handle(phrase), '')
                    self.assertTrue(router.child.stdin.closed)
                    self.assertIsNotNone(router.replace_until)
                else:
                    self.assertIn('上一个动作', router.handle(phrase))
                launch.assert_called_once()
                self.assertIn('停止', router.handle('停止抓取'))
                self.assertTrue(launch.return_value.stdin.closed)

    def test_priority_invalidates_pending_and_replaces_only_after_exit(self):
        for job in ('check-grasp','search','turn','grasp','preset','wait','just-finished'):
            with self.subTest(job=job):
                router = actions.VoiceActions(announce_grasp=lambda start: True)
                old = router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO('stale result\n'))
                old.poll.return_value = 0 if job == 'just-finished' else None
                router.checking = 'grasp' if job == 'check-grasp' else None
                router.preset = job in ('preset','wait','just-finished')
                if job == 'wait':
                    router.pending = ('preset', actions.PRESET_REQUEST, time.monotonic()+20)
                router.preset_reply = 'stale success'
                new = Mock(stdin=io.StringIO(),stdout=io.StringIO())
                new.poll.return_value = None
                def launch(action):
                    self.assertEqual(action, 'auto-grasp')
                    self.assertEqual(old.poll(), 0)
                    self.assertTrue(old.stdin.closed and old.stdout.closed)
                    self.assertIsNone(router.child)
                    router.child, router.preset = new, True
                    return ''
                with patch.object(router,'start_worker',side_effect=launch) as start:
                    self.assertEqual(router.handle('爱丽丝01，抓住你面前的瓶子。'), '')
                    self.assertIsNone(router.pending)
                    self.assertTrue(old.stdin.closed)
                    if job != 'just-finished':
                        start.assert_not_called()
                        self.assertEqual(router.handle(actions.PRIORITY_BOTTLE), '')
                        self.assertEqual(router.handle('我确认安全抓取'), '')
                        self.assertIsNone(router.collect())
                        old.poll.return_value = 0
                        self.assertTrue(router.finished())
                        self.assertEqual(router.collect(), '')
                    start.assert_called_once_with('auto-grasp')
                    self.assertIsNone(router.preset_reply)
                    self.assertIsNone(router.checking)
                    self.assertIsNone(router.replace_until)
                    self.assertIn('没有匹配',router.handle('我确认安全抓取'))
                    self.assertEqual(new.stdin.getvalue(), '')

    def test_priority_clears_turn_and_is_not_triggered_by_questions(self):
        router = actions.VoiceActions(announce_grasp=lambda start:True)
        with patch.object(router,'start_worker',return_value='') as launch:
            router.handle('向左转十度')
            self.assertIsNotNone(router.pending)
            router.handle(actions.PRIORITY_BOTTLE)
            self.assertIsNone(router.pending)
            self.assertIn('没有匹配', router.handle('确认转动'))
            launch.assert_called_once_with('auto-grasp')
        for phrase in ('抓住你面前的瓶子？','请问抓住你面前的瓶子','别抓住你面前的瓶子',
                       '抓住你面前的瓶子，然后我确认安全抓取','我说抓住你面前的瓶子会怎样'):
            old = router.child = Mock(stdin=io.StringIO())
            old.poll.return_value = None
            router.handle(phrase)
            self.assertFalse(old.stdin.closed)

    def test_stop_timeout_and_bad_exit_suppress_replacement(self):
        for mode in ('stop','timeout','abnormal','cancel'):
            router = actions.VoiceActions(announce_grasp=lambda start:True)
            old = router.child = Mock(stdin=io.StringIO(),stdout=io.StringIO())
            old.poll.return_value = None
            with patch.object(router,'start_worker') as launch:
                router.handle(actions.PRIORITY_BOTTLE)
                self.assertIsNotNone(router.replace_until)
                if mode=='stop':
                    old.poll.return_value = 0
                    self.assertIn('取消',router.handle('停止抓取'))
                elif mode=='cancel':
                    router.cancel()
                elif mode=='timeout':
                    router.replace_until = time.monotonic()-1
                    self.assertIn('未启动', router.collect())
                else:
                    old.poll.return_value = -9
                    self.assertIn('异常', router.collect())
                self.assertIsNone(router.replace_until)
                old.poll.return_value = 0
                router.collect()
                launch.assert_not_called()

    def test_grasp_fragments_do_not_enter_chat_or_authorize_motion(self):
        router = actions.VoiceActions(announce_grasp=lambda start: self.fail('unexpected notice'))
        with patch.object(router, 'start_worker') as launch:
            for text in ('抓住你面前的平子', '你面前的瓶子', '太始抓取瓶子', '开始抓取',
                         '抓住你面前的子', '执行追踪抓取脚', '开始坠躵抓取瓶子', '执行至讗抓取脚本',
                         '抓住你面前的瓶子？', '请问抓住你面前的瓶子'):
                self.assertIn('启动', router.handle(text), text)
            for status in ('抓取进度', '抓取京都', '抓取精度'):
                self.assertIn('没听清', router.handle(status))
            for text in ('看看这个瓶子好不好看', '你知道夹克怎么洗吗', '抓娃娃机是什么'):
                self.assertIsNone(router.handle(text))
            launch.assert_not_called()

    def test_other_bottle_commands_still_need_confirmation(self):
        for router, phrase in ((self.router, '抓住你面前的瓶子'),
                               (actions.VoiceActions(announce_grasp=lambda start: True), '抓取前方的瓶子')):
            with patch.object(router, 'start_worker', return_value='check') as launch:
                self.assertEqual(router.handle(phrase), 'check')
                launch.assert_called_once_with('check-grasp')

    def test_grasp_precheck_gates_confirmation(self):
        approval = dict(pose=[1500, 1909, 1968, 620, 1500, 1112], box=[278, 120, 362, 370], z=.25)
        for phrase, output, approved in (
                ('爱丽丝01，抓住你前面的这个瓶子', json.dumps(approval), True),
                ('把前面的那个瓶子抓起来', '瓶子超出了抓取范围。', False),
                ('抓取前方的瓶子', '瓶子超出了抓取范围。', False)):
            with self.subTest(phrase=phrase), tempfile.TemporaryDirectory() as folder, \
                    patch.object(actions, 'ROOT', Path(folder)), patch.object(actions.subprocess, 'Popen') as launch:
                child = launch.return_value
                child.stdin = io.StringIO()
                child.stdout = io.StringIO(output)
                child.returncode = 0
                child.poll.return_value = None
                self.assertIn('先看一下', self.router.handle(phrase))
                self.assertEqual(launch.call_args.args[0][-1], 'check-grasp')
                self.assertIsNone(self.router.pending)
                self.assertIn('没有匹配', self.router.handle('确认抓瓶子'))
                child.poll.return_value = 0
                if approved:
                    # A confirmation received as the check finishes cannot start motion unseen.
                    self.assertIn('瓶子在抓取范围内', self.router.handle('确认抓瓶子'))
                    self.assertEqual(launch.call_count, 1)
                    self.router.handle('确认抓瓶子')
                    self.assertEqual(launch.call_args.args[0][-3:-1], ['grasp', '--approval'])
                    self.assertEqual(json.loads(launch.call_args.args[0][-1]), approval)
                    self.router.child = None
                else:
                    self.assertIn('超出了', self.router.collect())
                    self.assertIn('没有匹配', self.router.handle('确认抓瓶子'))
                    self.assertEqual(launch.call_count, 1)

    def test_describe_current_empty_and_expired(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'s.json'
            row = dict(stamp=time.monotonic(), wall=time.time(), width=640, height=480, boxes=[
                dict(label='bottle', score=.9, xy=(10,180,80,230))])
            path.write_text(json.dumps(row))
            read = scene.current
            with patch.object(scene, 'ensure_preview'), patch.object(scene, 'current', side_effect=lambda: read(path=path)):
                self.assertIn('左侧有瓶子', self.router.handle('你现在看见了什么？'))
                row.update(boxes=[])
                path.write_text(json.dumps(row))
                self.assertIn('没认出', scene.describe())
                row['stamp'] -= 10
                path.write_text(json.dumps(row))
                self.assertIn('没有读到新画面', scene.describe())


class PreviewPriorityTests(unittest.TestCase):
    def test_detect_camera_program_not_a_name_in_other_arguments(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)/'123'
            proc.mkdir()
            for argv, owner in (
                (['bash', '/home/orangepi/rk3588_ai/scripts/run_depth_preset_grasp.sh'], 'run_depth_preset_grasp.sh'),
                (['/opt/bin/python3', '-u', 'tools/visual_manual_grasp.py', '--execute'], 'visual_manual_grasp.py'),
                (['python3', 'tools/d435_yolo_grasp.py'], 'd435_yolo_grasp.py'),
                (['/usr/bin/realsense-viewer'], 'realsense-viewer'),
                (['python3', '-u', 'tools/visual_manual_grasp.py', '--check_config'], None),
                (['python3', '-B', 'voice_arm_worker.py', 'auto-grasp'], None),
                (['python3', '-u', 'yolo_preview.py'], None),
                (['grep', 'visual_manual_grasp.py'], None),
                (['bash', '-c', 'visual_manual_grasp.py'], None)):
                (proc/'cmdline').write_bytes(('\0'.join(argv)+'\0').encode())
                self.assertEqual(scene.camera_owner(folder), owner, argv)

    def test_preview_closes_before_wait_and_uses_new_pipeline_afterward(self):
        events = []
        class FakeCamera:
            def start(self):
                events.append('open')
            def read(self):
                return len(events)
            def stop(self):
                events.append('close')
        owner = 'visual_manual_grasp.py'
        with patch.object(scene, 'camera_owner', side_effect=[None, None, owner, owner, owner, None, None, None]), \
                patch.object(scene.time, 'sleep', side_effect=lambda _: events.append('wait')):
            frames = scene.preview_frames(FakeCamera, lambda: True)
            self.assertEqual(next(frames), 1)
            self.assertEqual(next(frames), 5)
            frames.close()
        self.assertEqual(events, ['open', 'close', 'wait', 'wait', 'open', 'close'])

    def test_stop_while_manual_camera_is_active_does_not_reopen(self):
        active = [True]
        with patch.object(scene, 'camera_owner', return_value='visual_manual_grasp.py'), \
                patch.object(scene.time, 'sleep', side_effect=lambda _: active.clear()):
            frames = scene.preview_frames(lambda: self.fail('unexpected camera open'), lambda: bool(active))
            self.assertEqual(list(frames), [])


MOTION_ROOT = Path(__file__).resolve().parents[3]/'OrangePi/rk3588_ai'
if not MOTION_ROOT.is_dir():
    MOTION_ROOT = Path.home()/'rk3588_ai'


@unittest.skipUnless(MOTION_ROOT.is_dir(), 'requires the motion libraries')
class ArmDryRunTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, 'path', [str(MOTION_ROOT), *sys.path]):
            import voice_arm_worker as worker
        self.w = worker
        motion_root = patch.object(worker, 'ROVER', MOTION_ROOT)
        motion_root.start()
        self.addCleanup(motion_root.stop)
        self.arm = worker.presets.SpeedArmAdapter(dry_run=True, initial_pwms=worker.presets.OBSERVATION)
        self.events = []
        self.trace = patch.object(worker, 'emit', self.events.append)
        self.trace.start()
        self.addCleanup(self.trace.stop)

    def test_single_axis_and_direction(self):
        self.assertIn('左', self.w.turn(self.arm, 30, lambda: False))
        self.assertGreater(self.arm.read_required_pwms(range(6)).ordered()[0], 1500)
        self.assertIn('下', self.w.tilt(self.arm, -1, lambda: False))
        self.assertIn('右', self.w.turn(self.arm, -15, lambda: False))
        for event in self.events:
            if event['event'] == 'STEP_START':
                self.assertIn(tuple(event['command_axes']), ((0,), (3,)))

    def test_stop_no_motion_and_limit(self):
        with self.assertRaises(RuntimeError):
            self.w.turn(self.arm, 10, lambda: True)
        self.arm._dry_run_pwms[0] = 2300
        with self.assertRaises(self.w.Refused):
            self.w.turn(self.arm, 30, lambda: False)
        self.assertEqual(self.events, [])

    def test_return_to_search_folds_before_turning_base_and_preserves_claw(self):
        for start, gripper, expected_first_axes in (
                (self.w.presets.observation_pose(1680), self.w.manual.OPEN, (1, 2, 3)),
                (self.w.manual.with_base(self.w.manual.SEARCH, 1680)[:5]+(1653,), self.w.manual.CLOSED, (0,))):
            with self.subTest(start=start):
                self.events.clear()
                arm = self.w.manual.ManualDistanceArmAdapter(dry_run=True, initial_pwms=start)
                approved = self.w.check_search(arm)
                self.assertIn('已回到', self.w.return_to_search(arm, lambda: False, approval=approved))
                axes = [tuple(event['command_axes']) for event in self.events if event['event']=='STEP_START']
                self.assertEqual(axes[0], expected_first_axes)
                self.assertTrue(all(assignment == (0,) for assignment in axes[1:]))
                final = arm.read_required_pwms(range(6)).ordered()
                self.assertEqual(final[:5], self.w.manual.SEARCH[:5])
                self.assertEqual(final[5], start[5])
                self.assertTrue(self.w.manual.readback_matches(5, final[5], gripper))

    def test_return_to_search_no_move_when_unsafe_cancelled_or_already_there(self):
        for start, stopped, reason in (
                (self.w.manual.SEARCH, False, '已经在'),
                ((1500, 1500, 1500, 1500, 1500, 1700), False, '不在已知'),
                (self.w.presets.OBSERVATION, True, '取消')):
            with self.subTest(start=start, stopped=stopped):
                arm = self.w.manual.ManualDistanceArmAdapter(dry_run=True, initial_pwms=start)
                with patch.object(arm, 'send_and_wait_readback') as move:
                    if start == self.w.manual.SEARCH:
                        approved = self.w.check_search(arm)
                        self.assertIn(reason, self.w.return_to_search(arm, lambda: stopped, approval=approved))
                    else:
                        with self.assertRaisesRegex(self.w.Refused, reason):
                            self.w.return_to_search(arm, lambda: stopped, approval=None)
                    move.assert_not_called()

    def test_search_from_measured_startup_and_changes_before_confirmation(self):
        start = (1500, 1495, 1500, 1500, 1500, 1500)
        arm = self.w.manual.ManualDistanceArmAdapter(dry_run=True, initial_pwms=start)
        approved = self.w.check_search(arm)
        self.assertEqual(approved, dict(mode='startup', pose=list(start)))
        with patch.object(arm, 'send_and_wait_readback') as move:
            for bad in (None, {}, dict(mode='observation', pose=list(start))):
                with self.assertRaises(self.w.Refused):
                    self.w.return_to_search(arm, lambda: False, approval=bad)
            arm._dry_run_pwms[1] = 1520
            with self.assertRaises(self.w.Refused):
                self.w.return_to_search(arm, lambda: False, approval=approved)
            arm._dry_run_pwms[1] = 1495
            def changed():
                arm._dry_run_pwms[1] = 1520
                return False
            with patch.object(self.w, 'check_search', return_value=approved), self.assertRaises(self.w.Refused):
                self.w.return_to_search(arm, changed, approval=approved)
            move.assert_not_called()
        arm._dry_run_pwms[1] = 1495
        self.assertIn('夹爪已打开', self.w.return_to_search(arm, lambda: False, approval=approved))
        self.assertEqual(arm.read_required_pwms(range(6)).ordered(), self.w.manual.SEARCH)
        self.assertEqual([e['stage'] for e in self.events if e['event']=='STEP_START'],
                         ['VOICE_RESTORE_SEARCH_OPEN'])

    def observation(self, _age):
        return dict(stamp=time.monotonic(), width=640, height=480, cx=320, bottle_point=(0,0,.25),
                    boxes=[dict(xy=[278,120,362,370], score=.96, label='bottle')])

    def test_reject_many_bottles_and_closed_grip(self):
        row = self.observation(0)
        row['boxes'] *= 2
        with self.assertRaises(self.w.Refused):
            self.w.grasp(self.arm, lambda: False, observe=lambda _: row)
        self.arm._dry_run_pwms[5] = self.w.manual.CLOSED
        with self.assertRaises(self.w.Refused):
            self.w.grasp(self.arm, lambda: False, observe=self.observation)
        self.assertEqual(self.events, [])

    def test_out_of_reach_never_closes_and_stale_camera_never_moves(self):
        def stale(_):
            raise ValueError('stale')
        with self.assertRaisesRegex(self.w.Refused, '画面'):
            self.w.grasp(self.arm, lambda: False, observe=stale)
        clock = [time.monotonic()]
        def far(_):
            clock[0] += .2
            row = self.observation(0)
            row['bottle_point'] = (0, 0, .40)
            return row
        with patch.object(time, 'monotonic', side_effect=lambda: clock[0]):
            with self.assertRaisesRegex(self.w.Refused, '二十六'):
                self.w.grasp(self.arm, lambda: False, observe=far)
        self.assertEqual(self.events, [])

    def test_precheck_and_confirmation_reject_unsafe_changes_without_motion(self):
        def at_depth(depth):
            row = self.observation(0)
            row['bottle_point'] = (0, 0, depth)
            return row

        with patch.object(self.arm, 'send_and_wait_readback', wraps=self.arm.send_and_wait_readback) as move:
            for depth in (.22, .28):
                with self.assertRaisesRegex(self.w.Refused, '超出了'):
                    self.w.check_grasp(self.arm, lambda: False, observe=lambda _: at_depth(depth))
            approval = self.w.check_grasp(self.arm, lambda: False, observe=self.observation)
            self.assertEqual(approval['z'], .25)
            with self.assertRaisesRegex(self.w.Refused, '超出了'):
                self.w.grasp(self.arm, lambda: False, approval=approval, observe=lambda _: at_depth(.30))
            with self.assertRaisesRegex(self.w.Refused, '位置变了'):
                self.w.grasp(self.arm, lambda: False, approval=approval, observe=lambda _: at_depth(.235))
            self.arm._dry_run_pwms[5] = self.w.manual.CLOSED
            with self.assertRaisesRegex(self.w.Refused, '开爪观察姿态'):
                self.w.check_grasp(self.arm, lambda: False, observe=self.observation)
            move.assert_not_called()
        self.assertEqual(self.events, [])

    def test_preset_validates_start_without_granting_permission(self):
        w = self.w
        for pose in (w.manual.SEARCH, w.presets.observation_pose(1610), w.presets.OBSERVATION,
                     (1500,)*6, (1500, 2299, 2450, 910, 1500, 1644)):
            self.assertIsNone(w.validate_preset_start(pose))
        for pose in ((*w.presets.OBSERVATION[:5], 1420), w.presets.OBSERVATION[:-1]):
            with self.assertRaises(w.Refused):
                w.validate_preset_start(pose)
        with self.assertRaisesRegex(w.Refused, '1号关节'):
            w.validate_preset_start((1515, 1397, 1968, 620, 1500, 1112))
        with self.assertRaises(w.Refused):
            w.validate_preset_start((1363, 684, 1700, 1850, 1500, 1607))
        with self.assertRaises(ValueError):
            w.validate_preset_start((2450,) + w.manual.SEARCH[1:])


    def test_stable_bottle_full_plan(self):
        def fresh(age):
            time.sleep(.04)
            row = self.observation(age)
            if self.arm.read_required_pwms(range(6)).ordered()[0] == 1500:
                row['boxes'][0]['xy'] = [308, 120, 392, 370]
            return row
        approval = self.w.check_grasp(self.arm, lambda: False, observe=fresh)
        result = self.w.grasp(self.arm, lambda: False, observe=fresh, approval=approval)
        self.assertIn('夹爪保持夹紧', result)
        self.assertTrue(any(row.get('stage')=='VOICE_AIM' for row in self.events))
        self.assertTrue(any(row['event']=='BLIND_GRASP_LATCHED' for row in self.events))
        self.assertEqual(self.arm.read_required_pwms(range(6)).ordered()[5], self.w.manual.CLOSED)


if __name__ == '__main__':
    unittest.main()
