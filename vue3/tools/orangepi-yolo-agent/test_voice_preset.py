"""No physical drivers: exercise the real entry points with in-memory hardware."""
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, Mock

import voice_actions as actions
import voice_preset as preset

HERE = Path(__file__).resolve().parent
MOTION = HERE.parents[2]/'OrangePi/rk3588_ai'
if not MOTION.is_dir():
    MOTION = Path.home()/'rk3588_ai'


def initial_pose(depth):
    if float(depth) == .232:
        return (1267,1373,2015,1200,1500,1645)  # held return waypoint
    if float(depth) > .268:
        return (1500,2299,2450,910,1500,1644)  # folded, closed
    if float(depth) == .26:
        return (1500,1909,1968,620,1500,1112)  # already ready
    return (1500,)*6  # power-on pose


def fake_arm(depth):
    """Only the temporary copy of the real launcher gets this adapter."""
    from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot

    class Arm:
        dry_run = False
        joint_maps = [NS(min_us=500, max_us=2490, servo_id=i) for i in range(6)]

        def __init__(self, **kw):
            self.pwms = dict(enumerate(initial_pose(depth)))

        def connect(self): pass
        def close(self): pass
        def set_motion_reference(self, *args): pass

        def read_required_pwms(self, ids):
            return PWMReadbackSnapshot(self.pwms.copy(), time.monotonic(), 1, False)

        def send_and_wait_readback(self, values, *args, **kwargs):
            self.pwms.update(values)
            return NS(ok=True, command='test', command_written=False, reason='',
                      snapshot=self.read_required_pwms(range(6)))
    return Arm


def simulate(directory, depth):
    """Only run as the test child's private Python entry point."""
    import numpy as np
    sys.path.insert(0, str(MOTION))
    from arm_grasp_pipeline.tools import visual_manual_grasp as tool
    from arm_grasp_pipeline import realsense_source, rknn_yolo_detector, near_bottle_detection, target_depth
    # No real serial object or USB camera is created, even on an unexpected path.
    sys.modules['serial'] = NS(Serial=NS(write=None))
    sys.modules['cv2'] = Mock(WINDOW_NORMAL=0, waitKey=lambda ms: -1,
                              getWindowProperty=lambda *a: 1)

    class Camera:
        def start(self): pass
        def stop(self): pass

        def read(self):
            time.sleep(.055)
            return NS(monotonic_timestamp=time.monotonic(), color_bgr=np.zeros((480,640,3), np.uint8),
                      require_aligned_rgbd=lambda: None, intrinsics_for_detection=NS(cx=320,cy=240,fx=600,fy=600))

    box = target_depth.BBox(280,100,360,380,.9,'bottle')
    tool.manual.require_free_port = lambda port: None
    tool.presets.SpeedArmAdapter = fake_arm(depth)
    tool.vision.camera_identity = lambda *args: {}
    realsense_source.D435Source = Camera
    rknn_yolo_detector.RknnYolo11Detector = lambda *a, **kw: None
    near_bottle_detection.ContextDetector = lambda *a: NS(
        start=lambda: None, close=lambda: None, infer=lambda image: ([box], 1.0))
    # Reproduce the field failure: a transient outside reading lasting longer
    # than the old voice timeout, followed by stable in-range measurements.
    initial = None
    def observation(*args):
        nonlocal initial
        now = time.monotonic()
        if initial is None:
            initial = now
        z = .277 if float(depth) == .25 and now-initial < 6 else float(depth)
        return NS(ok=True, require_quality=lambda: None, pixel_xy=(320,200), depth_m=z)
    target_depth.observe_depth_from_frame = observation
    assert sys.argv[4:]==['--depth_preset','--transform_ms','5000','--execute'], sys.argv
    # The real tool takes exclusive ownership of a fresh log directory per run.
    output = Path(directory)/'simulated'
    if output.exists():
        output = Path(directory)/f'simulated-{os.getpid()}'
    return tool.main([*sys.argv[4:], '--save_dir', str(output)])


class Tests(unittest.TestCase):
    def test_cancel_during_preflight_blocks_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'scripts').mkdir()
            (root/'scripts/run_depth_preset_grasp.sh').touch()
            stopped = Mock(side_effect=[False, True])
            with patch.object(preset,'camera_owner',return_value=None), \
                    patch.object(preset,'script_environment',return_value={}), \
                    patch.object(preset.subprocess,'Popen') as launch, self.assertRaises(preset.PresetStopped):
                preset.run_preset(root,stopped,Mock(),Mock())
            launch.assert_not_called()

    def test_voice_launches_the_unmodified_terminal_command_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'scripts').mkdir()
            script = root/'scripts/run_depth_preset_grasp.sh'
            script.touch()
            with patch.object(preset,'camera_owner',return_value=None), \
                    patch.object(preset,'script_environment',return_value={}), \
                    patch.object(preset.subprocess,'Popen') as launch, \
                    patch.object(preset,'supervise',return_value='finished') as supervise:
                proc = launch.return_value.__enter__.return_value
                proc.poll.return_value = 0
                check, emit, stopped = Mock(), Mock(), Mock(return_value=False)
                self.assertEqual(preset.run_preset(root,stopped,emit,check),'finished')
                launch.assert_called_once()
                self.assertEqual(launch.call_args.args[0],
                                 ['setpriv','--pdeathsig','SIGINT','bash',str(script),'--execute'])
                supervise.assert_called_once_with(proc,stopped,emit,check,inspect_via=None)
                proc.stdin.write.assert_not_called()

    def test_restore_status_clears_after_script_reaches_observation(self):
        lines = ['STEP_START '+json.dumps(dict(event='STEP_START',stage='OBSERVE_RAISED_OPEN'))]
        self.assertIn('正在回到测距姿态',preset.tracking_message(lines))
        lines.append('STEP_CONFIRMED '+json.dumps(dict(event='STEP_CONFIRMED',stage='OBSERVE_RAISED_OPEN')))
        lines.append('STATE '+json.dumps(dict(event='STATE',status='NO BOTTLE')))
        self.assertIn('还没找到瓶子',preset.tracking_message(lines))

    def test_progress_follows_the_last_motion_and_stop(self):
        lines = []
        for name, stage, phrase in [
                ('GRASP_TRIGGER', '', '已锁定'),
                ('STEP_CONFIRMED', 'CLOSE', '夹爪已闭合'),
                ('STEP_START', 'RETURN_VIA_CLOSED', '收回位置'),
                ('STEP_START', 'RETURN_CLOSED', '收回位置'),
                ('STEP_START', 'BASE_RECENTER_CLOSED', '底座回中'),
                ('STOP', '', '正在结束')]:
            lines.append(name + ' ' + json.dumps(dict(event=name, stage=stage)))
            self.assertIn(phrase, preset.tracking_message(lines))

    def test_held_stop_distinguishes_folding_from_base_turn(self):
        for stage, phrase in [('RETURN_CLOSED', '折臂未确认'),
                              ('BASE_RECENTER_CLOSED', '底座回中未确认')]:
            reply = preset.return_interruption(stage, 'mismatch')
            self.assertIn(phrase, reply)
            self.assertNotIn('六轴回读中断', reply)

    @unittest.skipUnless(MOTION.is_dir(), 'requires the motion libraries')
    def test_held_via_readback_only(self):
        with patch.object(sys, 'path', [str(MOTION), *sys.path]):
            import voice_arm_worker as worker
            from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot
        target = [1267, 1386, 2000, 1200, 1500, 1700]
        via = [1267, 1374, 2000, 1200, 1500, 1636]
        self.assertIsNone(worker.validate_preset_start(tuple(via)))
        with self.assertRaises(worker.Refused):
            worker.validate_preset_start(tuple(via[:-1]+[1420]))
        with patch.object(worker, 'ROVER', MOTION), self.assertRaises(worker.Refused):
            worker.validate_preset_start((1267,1290,2000,1200,1500,1636))
        def snapshot(row, simulated=False, age=0):
            return PWMReadbackSnapshot(dict(enumerate(row)), time.monotonic()-age, attempts=1, simulated=simulated)
        for row, expected in [(via, True), (via[:-1], False), (via[:-1]+[1112], False),
                              ([1267, 1353]+via[2:], False), ([1267, 1320]+via[2:], False),
                              ('simulated', False), ('timeout', False)]:
            # The fake adapter does not even expose a movement method.
            arm = Mock(spec=['connect','close','read_required_pwms','dry_run'], dry_run=False)
            arm.read_required_pwms.side_effect = [
                snapshot(via, age=.35), RuntimeError('no reply') if row=='timeout' else
                snapshot(via, True) if row=='simulated' else snapshot(row)]
            with self.subTest(row=row), patch.object(worker.manual, 'require_free_port'), \
                    patch.object(worker.presets,'SpeedArmAdapter',return_value=arm), \
                    patch.object(worker, 'emit'), patch.object(worker.time, 'sleep'):
                self.assertIs(worker.inspect_held_via(target, lambda:False), expected)
                self.assertEqual(arm.read_required_pwms.call_count, 2)
                arm.close.assert_called_once()
        with patch.object(worker.manual, 'require_free_port', side_effect=RuntimeError('busy')), \
                patch.object(worker.presets,'SpeedArmAdapter') as adapter, patch.object(worker,'emit'):
            for invalid in (None, target[:-1], target[:-1]+[1112], [0]+target[1:], target):
                self.assertFalse(worker.inspect_held_via(invalid, lambda:False))
            self.assertFalse(worker.inspect_held_via(target, lambda:True))
            adapter.assert_not_called()

    @unittest.skipUnless(os.name == 'posix','POSIX pipes')
    def test_held_via_failure_never_resumes_or_reports_success(self):
        head = '新观察姿态深度候选规则 当前六轴：(1500, 1500, 1500, 1500, 1500, 1500)。本次将先用 2.5 秒恢复到 (1500, 1909, 1968, 620, 1500, 1112) 并开爪。可现场急停。'
        target = [1267, 1386, 2000, 1200, 1500, 1700]
        reason = preset.MISSING_ALL + ' after 3 attempt(s)'
        for sent, closed, found in [(6,True,True),(6,True,False),(5,True,True),(6,False,True)]:
            rows = [dict(event='GRASP_TRIGGER')]
            if closed:
                rows.append(dict(event='STEP_CONFIRMED',stage='CLOSE'))
            rows.extend([dict(event='STEP_START', stage='RETURN_VIA_CLOSED',pwms=target),
                         dict(event='STEP_RESULT',stage='RETURN_VIA_CLOSED',ok=False,
                              command_written=True, readback=None, reason=reason,
                              sent_frames=list(range(sent)),attempted_frames=list(range(6))),
                         dict(event='STOP',reason='RETURN_VIA_CLOSED: '+reason)])
            text = '\n'.join(r['event']+' '+json.dumps(r) for r in rows)
            code = 'import sys;print(sys.argv[1]);assert input(sys.argv[2])=="yes";print(sys.argv[3]);sys.exit(2)'
            with self.subTest(sent=sent, closed=closed, found=found), subprocess.Popen(
                    [sys.executable,'-u','-c',code,head,preset.PROMPT.decode(),text],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc, redirect_stderr(io.StringIO()):
                trace = []
                def inspect(target_pose, stopped):
                    self.assertEqual(proc.poll(), 2)
                    self.assertEqual(target_pose, target)
                    return found
                probe = Mock(side_effect=inspect)
                with self.assertRaises(preset.PresetStopped) as caught, patch.object(preset,'wait_confirmation') as ack:
                    preset.supervise(proc,lambda:False,trace.append,lambda pose:None,inspect_via=probe)
                ack.assert_called_once()
                self.assertEqual(probe.call_count, int(closed and sent==6))
                self.assertEqual('中间位' in str(caught.exception), closed and sent==6 and found)
                self.assertNotIn('动作已完成', str(caught.exception))
                self.assertEqual([e['event'] for e in trace],['VOICE_PRESET_WAIT_CONFIRM','VOICE_PRESET_AUTHORIZED','VOICE_PRESET_EXIT'])
                self.assertFalse(trace[-1]['returned'])

    def test_status_refers_to_this_invocation_only(self):
        def state(text):
            return 'STATE ' + json.dumps(dict(event='STATE',status=text)) + '\n'
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/'log'
            previous = b'GRASP_TRIGGER {"event":"GRASP_TRIGGER"}\n'
            log.write_bytes(previous+state('DEPTH 27.7 cm -> OUTSIDE 23..26.8 cm').encode())
            self.assertIn('27.7',preset.progress(log,len(previous)))
            with log.open('a') as stream:
                stream.write(state('DEPTH 25.7 cm -> EST 9.71'))
            self.assertIn('跳动',preset.progress(log,len(previous)))
            with log.open('a') as stream:
                stream.write('GRASP_TRIGGER {"event":"GRASP_TRIGGER"}\n')
            self.assertIn('已锁定',preset.progress(log,len(previous)))

    def test_outside_explains_which_side_without_changing_the_range(self):
        for depth, label in [('20.7','太近'), ('23.0','太近'), ('26.8','太远'), ('27.3','太远')]:
            message = preset.outside_message(depth)
            self.assertIn(label, message)
            self.assertIn(depth, message)
            self.assertIn('停稳', message)

    def test_two_threads_printed_on_one_line(self):
        line = 'STATE {"event": "STATE", "status": "READY"}BLIND_GRASP_LATCHED {}'
        line += 'STEP_START {"event":"STEP_START","stage":"CLOSE"}'
        self.assertEqual([e['event'] for e in preset.events(line)], ['STATE','STEP_START'])
        self.assertEqual(list(preset.events('STATE {partial')), [])

    def test_voice_routes_wait_for_onsite_notice_and_never_shell_out_text(self):
        router = actions.VoiceActions(announce_grasp=lambda start: True)
        with patch.object(router, 'start_worker') as start:
            for text in ('开始追踪抓取瓶子', '执行追踪抓取脚本', '爱丽丝零一，抓住你面前的瓶子'):
                router.handle(text)
                start.assert_called_once_with('auto-grasp')
                start.reset_mock()
            for text in ('不要抓住你面前的瓶子', '开始抓瓶子？', '执行追踪抓取脚本; echo 1', '确认安全抓取'):
                router.handle(text)
            start.assert_not_called()

    def test_occupied_and_missing_display_stop_before_launch(self):
        for owner in ('visual_manual_grasp.py', None):
            with patch.object(preset, 'camera_owner', return_value=owner), \
                    patch.object(preset.subprocess, 'run', side_effect=OSError), \
                    patch.object(preset.subprocess, 'Popen') as launch:
                with self.assertRaises(preset.PresetStopped):
                    preset.run_preset(MOTION, lambda: False, lambda e: None, lambda a: False)
                launch.assert_not_called()

    def test_single_pending_preset_ack(self):
        router = actions.VoiceActions(announce_grasp=lambda start: True)
        deadline = time.monotonic()+22
        router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO(f'{preset.PRESET_REQUEST} {deadline}\n'))
        router.child.poll.return_value = None
        router.preset = True
        with patch.object(actions.select, 'select', return_value=([1],[],[])):
            self.assertEqual(router.collect(), actions.PRESET_NOTICE)
        self.assertEqual(router.pending[2], deadline)
        self.assertEqual(router.child.stdin.getvalue(), '')
        self.assertIn('等待安全确认', router.handle('抓取进度'))
        self.assertEqual(router.handle('我确认没有东西'),actions.PRESET_RETRY)
        self.assertEqual(router.child.stdin.getvalue(), '')
        self.assertEqual(router.handle('我确认安全抓取。'), '')
        self.assertIn('没有匹配', router.handle('我确认安全抓取'))
        self.assertEqual(router.child.stdin.getvalue(), preset.PRESET_ACK)

    def test_help_cues_and_echo_never_authorize(self):
        router = actions.VoiceActions(announce_grasp=lambda start: self.fail('unexpected start'))
        with patch.object(router, 'start_worker') as launch:
            help_text = router.handle('抓取口令')
            self.assertIn('抓住你面前的瓶子',help_text)
            self.assertIn('我确认安全抓取',help_text)
            launch.assert_not_called()
        router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO())
        router.child.poll.return_value = None
        router.preset = True
        pending = router.pending = ('preset',preset.PRESET_REQUEST,time.monotonic()+30)
        with patch.object(router, 'finished',return_value=False):
            for cue in (actions.PRESET_NOTICE, actions.PRESET_RETRY, help_text, router.handle('抓取进度')):
                self.assertIn('我确认安全抓取',cue)
                self.assertEqual(router.handle(cue),actions.PRESET_RETRY)
                self.assertEqual(router.pending,pending)
                self.assertEqual(router.child.stdin.getvalue(), '')
            self.assertEqual(router.handle('我确认安全抓取'), '')
            self.assertEqual(router.child.stdin.getvalue(),preset.PRESET_ACK)

    def test_retired_confirmation_never_writes_yes(self):
        with patch.object(preset.select,'select',return_value=([1],[],[])), \
                patch.object(sys,'stdin',io.StringIO('confirm-empty-via\n')), patch.object(sys,'stdout',io.StringIO()):
            with self.assertRaises(preset.PresetStopped):
                preset.wait_confirmation(lambda:False)

    def test_unclear_reply_does_not_launch_chat_or_extend_deadline(self):
        router = actions.VoiceActions(announce_grasp=lambda start: True)
        router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO())
        router.child.poll.return_value = None
        router.preset = True
        pending = router.pending = ('preset', preset.PRESET_REQUEST, time.monotonic() + 25)
        with patch.object(router, 'finished', return_value=False):
            for phrase in ('任安全抓取', '我确认安全抓取？', '确认家找空者开始抓取', '好',
                           '确认安全抓取', '我确认安全抓去', '确认抓取', 'yes', '抓住你面前的瓶子？',
                           '请我确认安全抓取', '请问我确认安全抓取'):
                self.assertEqual(router.handle(phrase), actions.PRESET_RETRY)
                self.assertEqual(router.pending, pending)
                self.assertEqual(router.child.stdin.getvalue(), '')
            self.assertEqual(router.handle('我确认安全抓取'), '')
            self.assertEqual(router.child.stdin.getvalue(), preset.PRESET_ACK)
            self.assertIsNone(router.pending)

    def test_early_confirmation_is_not_saved_for_future_prompt(self):
        router = actions.VoiceActions(announce_grasp=lambda start: True)
        router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO(f'{preset.PRESET_REQUEST} {time.monotonic()+25}\n'))
        router.child.poll.return_value = None
        router.preset = True
        with patch.object(actions.select, 'select', side_effect=[([],[],[]),([1],[],[])]):
            self.assertIn('没有匹配', router.handle('我确认安全抓取'))
            self.assertEqual(router.handle('我确认安全抓取'), actions.PRESET_NOTICE)
        self.assertEqual(router.child.stdin.getvalue(), '')
        self.assertEqual(router.pending[0], 'preset')

    def test_bad_or_expired_prompt_never_arms(self):
        for stamp in ('', 'garbage', 'nan', 'inf', str(time.monotonic()-1), str(time.monotonic()+99)):
            router = actions.VoiceActions()
            router.preset = True
            router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO(f'{preset.PRESET_REQUEST} {stamp}\n'))
            router.child.poll.return_value = None
            with patch.object(router, 'finished',return_value=True):
                self.assertIn('取消',router.collect())
            self.assertIsNone(router.pending)
            self.assertTrue(router.child.stdin.closed)

    def test_near_deadline_no_new_cue_or_extension(self):
        router = actions.VoiceActions()
        router.preset = True
        router.child = Mock(stdin=io.StringIO())
        router.child.poll.return_value = None
        pending = router.pending = ('preset',preset.PRESET_REQUEST,time.monotonic()+4)
        with patch.object(router, 'finished',return_value=False):
            self.assertEqual(router.handle(''), '')
            self.assertEqual(router.handle('安全确认'), '')
            self.assertEqual(router.pending,pending)
            self.assertEqual(router.child.stdin.getvalue(), '')
            self.assertIn('取消',router.handle('停止抓取'))
            self.assertTrue(router.child.stdin.closed)

    def test_negative_or_expired_preset_reply_cancels(self):
        self.assertTrue(actions.short_command('取校'))
        for phrase, delta in [('不安全', 25), ('取消',25), ('我确认安全抓取', -1), ('', -1),
                              ('别',25), ('不',25), ('算了',25), ('等一下',25),
                              ('我不确认安全抓取',25), ('取校',25), ('取校抓取',25), ('机械凂停止',25)]:
            router = actions.VoiceActions(announce_grasp=lambda start: True)
            router.child = Mock(stdin=io.StringIO(), stdout=io.StringIO())
            router.child.poll.return_value = None
            router.preset = True
            router.pending = ('preset', None, time.monotonic() + delta)
            with patch.object(router, 'finished', return_value=False):
                self.assertTrue(router.handle(phrase))
                self.assertIsNone(router.pending)
                self.assertTrue(router.child.stdin.closed)

    def test_onsite_confirmation_homophone_cannot_initiate_a_grasp(self):
        router = actions.VoiceActions(announce_grasp=lambda start: self.fail('unexpected start'))
        with patch.object(router, 'start_worker') as launch:
            self.assertIn('没有匹配', router.handle('我确认安全抓去'))
            self.assertIn('没有匹配', router.handle('我确认安全抓取'))
            self.assertIn('没听清', router.handle('太始坠纵抓取瓶子'))
            self.assertIn('没听清', router.handle('执行至宗抓去叫奔'))
            launch.assert_not_called()

    @unittest.skipUnless(os.name == 'posix','POSIX pipes')
    def test_six_axes_offline_before_prompt(self):
        error = 'PRAD missing required servo IDs [0, 1, 2, 3, 4, 5] after 3 attempt(s)'
        line = 'STOP ' + json.dumps({'event':'STOP', 'reason':error})
        with subprocess.Popen([sys.executable,'-c', 'import sys; print(sys.argv[1]); sys.exit(2)', line],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            events = []
            with self.assertRaisesRegex(preset.PresetStopped, '机械臂电源'), redirect_stderr(io.StringIO()):
                preset.supervise(proc,lambda:False,events.append,lambda pose:self.fail('unexpected pose'))
            self.assertEqual([e['event'] for e in events], ['VOICE_PRESET_EXIT'])

    @unittest.skipUnless(os.name == 'posix','POSIX pipes')
    def test_prompt_and_stop(self):
        head = '新观察姿态深度候选规则 当前六轴：(1500, 1500, 1500, 1500, 1500, 1500)。本次将先用 2.5 秒恢复到 (1500, 1909, 1968, 620, 1500, 1112) 并开爪。可现场急停。'
        old = head.split('本次将')[0]+'本次将保持已恢复的观察主体姿态及当前000方向，不重复恢复。可现场急停。'
        for header, mode in ((head,'stop'), ('unknown','bad'), (old,'wrong-mode'), (head,'danger'), (head,'timeout')):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                marker = Path(tmp)/'unauthorized'
                code = ("import sys, pathlib, time; print(sys.argv[1]); "
                        "cmd=input(sys.argv[2]); pathlib.Path(sys.argv[3]).write_text(cmd); time.sleep(1)")
                with subprocess.Popen([sys.executable,'-u','-c', code, header, preset.PROMPT.decode(),str(marker)],
                                      stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
                    def check(pose):
                        if mode=='danger':
                            raise RuntimeError('danger')
                    events = []
                    try:
                        read_fd, write_fd = os.pipe()
                        with os.fdopen(read_fd, 'r') as idle, os.fdopen(write_fd, 'w'), \
                                self.assertRaises(RuntimeError), redirect_stderr(io.StringIO()), \
                                patch.object(preset,'CONFIRM_SECONDS',.12), \
                                patch.object(sys,'stdin',idle), patch.object(sys,'stdout',io.StringIO()):
                            preset.supervise(proc,lambda: mode=='stop',events.append,check)
                    finally:
                        preset.interrupt(proc)
                self.assertEqual([e['event'] for e in events],
                                 ['VOICE_PRESET_WAIT_CONFIRM'] if mode=='timeout' else [])
                self.assertFalse(marker.exists())

    def check_replacement_during_simulated_tracking(self, router, log):
        def await_state(condition):
            deadline = time.monotonic() + 25
            while not condition() and time.monotonic() < deadline:
                router.collect()
                time.sleep(.02)
            self.assertTrue(condition(), log.read_text()[-1200:])

        self.assertEqual(router.handle('抓住你面前的瓶子'), '')
        old = router.child
        try:
            await_state(lambda: router.pending is not None)
            self.assertEqual(router.handle('我确认安全抓取'), '')
            await_state(lambda: 'CAMERA_STARTED' in log.read_text())
            self.assertEqual(router.handle('抓住你面前的瓶子'), '')
            self.assertTrue(old.stdin.closed)
            self.assertIsNone(router.pending)
            # Stale yes while the old script releases the camera must go nowhere.
            router.handle('我确认安全抓取')
            await_state(lambda: router.pending is not None)
            self.assertEqual(old.poll(), 0)
            self.assertIsNot(router.child, old)
            self.assertFalse(router.child.stdin.closed)
            self.assertIn('取消', router.handle('停止抓取'))
            await_state(lambda: router.child is None)
            trace = log.read_text()
            self.assertEqual(trace.count('VOICE_PRESET_START'), 2)
            self.assertEqual(trace.count('VOICE_PRESET_WAIT_CONFIRM'), 2)
            self.assertEqual(trace.count('VOICE_PRESET_AUTHORIZED'), 1)
            self.assertNotIn('GRASP_TRIGGER', trace)
            self.assertNotIn('VOICE_ARM_BUSY', trace)
        finally:
            router.cancel()
            if router.child:
                router.child.wait(timeout=12)
                router.child.stdout.close()

    @unittest.skipUnless(os.name=='posix' and MOTION.is_dir(), 'Linux launcher and motion sources')
    def test_real_scripts_with_simulated_arm_camera_and_detector(self):
        for depth, replace in ((.25, True), (.25, False), (.273, False), (.232, False), (.26, False)):
            with self.subTest(depth=depth, replace=replace), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                scripts = root/'scripts'
                scripts.mkdir()
                config = Path('arm_grasp_pipeline/config/arm_grasp_default.json')
                (root/config.parent).mkdir(parents=True)
                shutil.copyfile(MOTION/config, root/config)
                for name in ('run_depth_preset_grasp.sh','run_visual_manual_grasp.sh'):
                    shutil.copyfile(MOTION/'scripts'/name, scripts/name)
                (scripts/'use_realsense_rsusb.sh').write_text('# No devices in test\n')
                interpreter = root/'rknn_lite_env/bin/python3'
                interpreter.parent.mkdir(parents=True)
                # Replace the runtime in the temporary copy, never in the actual robot tree.
                args = [sys.executable, '-B', '-u', str(Path(__file__).resolve()), 'mock', tmp, str(depth)]
                interpreter.write_text('#!/bin/bash\nshift 2\nexec '+shlex.join(args)+' "$@"\n')
                interpreter.chmod(0o700)
                # The worker's only launcher is the temporary copy, whose interpreter
                # is the in-memory simulation above. No real camera or arm is opened.
                (root/'voice_arm_worker.py').write_text(
                    'import os, sys, pathlib\n'
                    f'sys.path[:1] = [{str(HERE)!r}, {str(MOTION)!r}]\n'
                    'import voice_arm_worker as worker, voice_preset as preset\n'
                    'from test_voice_preset import NS, Mock\n'
                    'sys.modules["serial"] = NS(Serial=None)\n'
                    f'worker.ROOT = worker.ROVER = pathlib.Path({str(root)!r})\n'
                    'worker.presets.SpeedArmAdapter = Mock(side_effect=AssertionError("voice worker opened arm"))\n'
                    'worker.manual.require_free_port = lambda port: None\n'
                    'worker.inspect_held_via = lambda *args: False\n'
                    'preset.camera_owner = lambda: None\n'
                    'preset.script_environment = lambda: dict(os.environ)\n'
                    'assert sys.argv[1:] == ["auto-grasp"]\n'
                    'worker.main()\n')
                notice = Mock(return_value=True)
                router = actions.VoiceActions(announce_grasp=notice)
                log = root/'logs/voice-arm.log'
                with patch.object(actions, 'ROOT', root), patch.object(actions, 'WORKER_PYTHON', sys.executable):
                    if replace:
                        self.check_replacement_during_simulated_tracking(router, log)
                        continue
                    self.assertEqual(router.handle('抓住你面前的瓶子'), '')
                    notice.assert_called_once()
                    proc = router.child
                    asked = 0
                    deadline = time.monotonic() + 55
                    try:
                        while router.child and time.monotonic() < deadline:
                            result = router.collect()
                            if result == actions.PRESET_NOTICE:
                                asked += 1
                                before = log.read_text()
                                self.assertNotIn('VOICE_PRESET_AUTHORIZED', before)
                                self.assertNotIn('CAMERA_STARTED', before)
                                self.assertEqual(asked, 1)
                                self.assertIn('我确认安全抓取', result)
                                self.assertNotIn('STEP_START', before)
                                self.assertNotIn('VOICE_RESTORE_CHECK', before)
                                self.assertEqual(before.count('VOICE_PRESET_START'), 1)
                                self.assertIn('VOICE_PRESET_WAIT_CONFIRM', before)
                                self.assertEqual(router.handle('我确认安全抓取'), '')
                            time.sleep(.02)
                        self.assertIsNone(router.child, log.read_text()[-1200:])
                        self.assertIn('收回动作已完成' if depth < .268 else '27.3',
                                      router.result, log.read_text()[-1200:])
                        self.assertEqual(asked, 1)
                    finally:
                        router.cancel()
                        proc.wait(timeout=12)
                        proc.stdout.close()
                records = [json.loads(line) for line in log.read_text().splitlines()
                           if line.startswith('{"event": "VOICE_PRESET_')]
                expected = ['VOICE_PRESET_START','VOICE_PRESET_WAIT_CONFIRM','VOICE_PRESET_AUTHORIZED']
                if depth > .268:
                    # Outside timeout interrupts the launcher from the supervisor, before normal exit.
                    self.assertEqual(log.read_text().count('VOICE_OUTSIDE_STOP'), 1)
                else:
                    expected.append('VOICE_PRESET_EXIT')
                self.assertEqual([r['event'] for r in records], expected)
                self.assertEqual(len({r['pid'] for r in records[:3]}), 1)
                self.assertEqual(records[1]['initial'], list(initial_pose(depth)))
                self.assertEqual(records[0]['script'], str(scripts/'run_depth_preset_grasp.sh'))
                rows=[json.loads(line) for line in (root/'simulated/events.jsonl').read_text().splitlines()]
                stages=[event['stage'] for event in rows if event['event']=='STEP_START']
                events = [event['event'] for event in rows]
                self.assertEqual(stages.count('OBSERVE_RAISED_OPEN'), int(depth != .26))
                if depth == .26:
                    self.assertLess(events.index('RESTORE_SKIPPED'),events.index('CAMERA_STARTED'))
                else:
                    self.assertEqual(stages[0], 'OBSERVE_RAISED_OPEN')
                    self.assertLess(events.index('STEP_CONFIRMED'), events.index('CAMERA_STARTED'))
                trace = log.read_text()
                self.assertLess(trace.index('VOICE_PRESET_AUTHORIZED'),trace.index('CAMERA_STARTED'))
                self.assertLess(trace.index('VOICE_PRESET_AUTHORIZED'),trace.index('STEP_START'))
                self.assertEqual(stages.count('CLOSE'), int(depth < .268))
                if depth > .268:
                    self.assertNotIn('APPROACH',stages)
                else:
                    if depth == .25:
                        self.assertTrue(any(e.get('status','').startswith('DEPTH 27.7 cm -> OUTSIDE') for e in rows))
                    self.assertEqual(stages[-1],'BASE_RECENTER_CLOSED')


if __name__ == '__main__':
    if sys.argv[1:2]==['mock']:
        raise SystemExit(simulate(*sys.argv[2:4]))
    unittest.main()
