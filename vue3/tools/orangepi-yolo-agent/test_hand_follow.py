import io
import json
import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import hand_follow as h
import hand_scene as scene
import voice_actions as va


CONFIG = dict(yaw_pwm_min=1000,yaw_pwm_max=2000,pitch_pwm_min=500,pitch_pwm_max=1100)
POSE = (1500,1909,1968,620,1500,1112)


def sample(seq, **kw):
    z=kw.get('z',.8)
    return dict(dict(seq=seq,number=seq*4,stamp=seq*.15,reason='',x=.25,y=.50,
                     z=z,low=z,high=z,view_only=z<scene.MIN_FOLLOW_DEPTH,size=.12,score=.95),**kw)


class TestTracking(unittest.TestCase):
    def test_old_prompts_only_explain_the_two_commands(self):
        actions=va.VoiceActions()
        with patch.object(actions,'start_worker',return_value='') as start:
            for phrase in ['检查手掌', '追踪你眼前的这只手', '至宪你眼前得知手', '追踪我的手']:
                hint = actions.handle(phrase)
                self.assertIn('跟踪我的手', hint)
                self.assertIn('停止追踪', hint)
                self.assertFalse(va.start_hand(hint))
            start.assert_not_called()

    def test_weak_candidate_before_lock_does_not_move(self):
        t=h.Track(0)
        self.assertIsNone(t.observe(sample(1,reason='uncertain'),.2))
        self.assertIsNone(t.observe(sample(2),.35))
        with self.assertRaises(h.End):
            t.observe(sample(3,reason='uncertain'),.5)

    def test_exact_commands(self):
        actions = va.VoiceActions()
        with patch.object(actions,'start_worker',return_value='') as start:
            for phrase in ['不要跟踪我的手','你能跟踪我的手吗','停止追踪','跟踪我的手？',
                           '如果我说跟踪我的手','请问跟踪我的手','跟踪我的手再抓瓶子',
                           '跟踪我得手？','跟踪我的手然后停止追踪','检测手掌','检查我的手',
                           '追踪你面前得这至手','追踪我得手','开始跟踪手掌','跟随我的手']:
                actions.handle(phrase)
            start.assert_not_called()
            for phrase in ['跟踪我的手','爱丽丝01，跟踪我的手！','跟踪我得手']:
                actions.handle(phrase)
                start.assert_called_once_with('hand')
                start.reset_mock()
            actions.pending=('turn',10,time.monotonic()+10)
            actions.handle('跟踪我的手')
            start.assert_not_called()

    def test_repeated_start_does_not_spawn_another_worker(self):
        actions=va.VoiceActions()
        actions.hand=True
        actions.child=SimpleNamespace(stdin=io.BytesIO())
        with patch.object(actions,'start_worker') as start:
            actions.handle('跟踪我的手')
            start.assert_not_called()
            self.assertFalse(actions.child.stdin.closed)
            actions.handle('停止追踪')
            self.assertTrue(actions.child.stdin.closed)

    def test_stop_closes_pipe(self):
        for phrase in ('停止追踪','停止跟踪','取消追踪'):
            a=va.VoiceActions()
            a.hand=True
            a.child=SimpleNamespace(stdin=io.BytesIO())
            self.assertIn('停止',a.handle(phrase))
            self.assertTrue(a.child.stdin.closed)

    def test_one_bad_frame_ends_session(self):
        for bad in [dict(reason=r) for r in h.REASONS]+[dict(x=.9),dict(z=.29),dict(z=1.001),dict(score=.5),
                     dict(number=12),dict(stamp=.01),dict(seq=6),dict(x=float('nan'))]:
            t=h.Track(0)
            self.assertIsNone(t.observe(sample(1),.2))
            self.assertIsNone(t.observe(sample(2),.35))
            self.assertTrue(t.observe(sample(3),.5))
            with self.assertRaises(h.End):
                t.observe(dict(sample(4),**bad),.66)

    def test_stale_or_missing(self):
        t=h.Track(0)
        self.assertIsNone(t.observe(sample(1),.2))
        self.assertIsNone(t.observe(sample(1),.3))
        with self.assertRaises(h.End): t.observe(None,.55)
        with self.assertRaises(h.End): h.Track(0).observe(sample(1),.9)

    def test_single_joint_limit_and_gripper(self):
        v=h.View(POSE,CONFIG,True)
        self.assertIsNone(v.correction(sample(1,x=.5),POSE))
        self.assertEqual(v.correction(sample(1),POSE),(0,1510))
        self.assertEqual(v.correction(sample(1,x=.75),POSE),(0,1490))
        self.assertEqual(v.correction(sample(1,x=.5,y=.2),POSE),(3,630))
        self.assertIsNone(h.View(POSE,CONFIG,False).correction(sample(1,x=.5,y=.2),POSE))
        with self.assertRaises(h.End): v.correction(sample(1),(1658,)+POSE[1:])
        with self.assertRaises(h.End): v.correction(sample(1),POSE[:-1]+(1700,))
        for _ in range(2):
            v.last=(0,1500,1510)
            if v.stalls:
                with self.assertRaises(h.End): v.correction(sample(1),POSE)
            else: v.correction(sample(1),POSE)

    @unittest.skipUnless(sys.platform=='linux','Linux pipe select')
    def test_audio_pause_and_parent_death(self):
        read,write=os.pipe()
        with os.fdopen(read,'rb') as source,os.fdopen(write,'wb',buffering=0) as dest:
            a=va.VoiceActions()
            a.hand=True
            a.child=SimpleNamespace(stdin=dest)
            gate=h.ListenGate(source)
            self.assertFalse(gate.ready())
            a.hand_audio(True)
            self.assertTrue(gate.ready())
            a.hand_audio(False)
            self.assertFalse(gate.ready())
            a.cancel()
            with self.assertRaises(h.End): gate.ready()

    def test_loss_or_stop_during_readback(self):
        for cause in ('lost','cancel','normal'):
            arm=Mock()
            view=h.View(POSE,CONFIG,False)
            rows=[dict(sample(i),id='test') for i in range(1,5)]
            rows[-1]['reason']='lost'
            gate=Mock()
            gate.ready.return_value=True
            def read():
                if cause=='cancel': gate.ready.side_effect=h.End('stop')
                return POSE
            frame=Mock()
            frame.exists.return_value=True
            frame.read_text.side_effect=[json.dumps(r) for r in rows[:3]+[rows[-1] if cause=='lost' else rows[2],rows[-1]]]
            with patch.object(h,'check_environment'),patch.object(h.voice_scene,'ensure_preview'), \
                    patch.object(h.uuid,'uuid4',return_value=SimpleNamespace(hex='test')), \
                    patch.object(h.time,'monotonic',side_effect=[0,.2,.35,.50,.51,.52,.65]), \
                    patch.object(h.time,'sleep'),patch.multiple(scene,REQUEST=Mock(),FRAME=frame,write=Mock()):
                with self.assertRaises(h.End): h.follow(arm,read,view,Mock(),gate)
            if cause=='normal': arm.send_partial_pwm_command.assert_called_once_with({0:1510},duration_ms=120)
            else: arm.send_partial_pwm_command.assert_not_called()
            arm.send_stop.assert_not_called()

    def test_close_hand_keeps_visual_tracking_without_motor_commands(self):
        for distances in [(0.30,0.30,0.31,0.32), (.6,.6,.7,.8), (.7,.7,.7,.6,.7,.7)]:
            with self.subTest(distances=distances):
                rows=[sample(i+1,z=z,id='test',view_only=False) for i,z in enumerate(distances)]
                # Simulate a close reading even when the preview flag is wrong.
                rows.append(sample(len(rows)+1,reason='lost',id='test'))
                arm=Mock()
                frame=Mock()
                frame.read_text.side_effect=[json.dumps(r) for r in rows]
                gate=Mock()
                gate.ready.return_value=True
                pose=Mock(return_value=POSE)
                view=Mock()
                view.correction.return_value=None
                with patch.object(h,'check_environment'),patch.object(h.voice_scene,'ensure_preview'), \
                        patch.object(h.uuid,'uuid4',return_value=SimpleNamespace(hex='test')), \
                        patch.object(h.time,'monotonic',side_effect=[0]+[r['stamp']+.01 for r in rows]), \
                        patch.object(h.time,'sleep'),patch.multiple(scene,REQUEST=Mock(),FRAME=frame,write=Mock()):
                    with self.assertRaisesRegex(h.End,'离开画面'):
                        h.follow(arm,pose,view,Mock(),gate)
                self.assertEqual(pose.call_count,1 if distances[0]==.7 else 0)
                arm.send_partial_pwm_command.assert_not_called()

    def test_motion_requires_reliable_depth_across_entire_patch(self):
        for z in (.65,1.0):
            track=h.Track(0)
            for i in range(1,4):
                ready=track.observe(sample(i,z=z),i*.15+.01)
            self.assertTrue(ready)
            self.assertFalse(track.view_only)
        track=h.Track(0)
        track.observe(sample(1,z=.67,low=.64,view_only=False),.16)
        self.assertTrue(track.view_only)
        for bad in [dict(low=.299),dict(z=.99,high=1.001),dict(low=float('nan')),dict(low=.9),dict(high=.96)]:
            with self.assertRaises(h.End):
                h.Track(0).observe(sample(1,**bad),.16)
        old=sample(1)
        del old['low']
        with self.assertRaises(h.End):
            h.Track(0).observe(old,.16)

    def test_preview_only_resets_with_new_session(self):
        pub=scene.Publisher()
        pub.detector=Mock()
        pub.detector.detect.side_effect=[sample(1,z=.60),sample(2,z=.70),sample(3,z=.70)]
        request=Mock()
        request.read_text.side_effect=[json.dumps(dict(id=k,start=1)) for k in ('a','a','b')]
        with patch.multiple(scene,REQUEST=request,write=Mock()),patch.object(scene.time,'monotonic',return_value=2):
            states=[pub.frame(SimpleNamespace(monotonic_timestamp=1.5,frame_number=i))['view_only']
                    for i in range(3)]
        self.assertEqual(states,[True,True,False])

    def test_depth_and_ambiguity(self):
        try: import numpy as np
        except ImportError: self.skipTest('D435 numpy required')
        fr=SimpleNamespace(depth_aligned_to_color=True,depth_m=np.ones((480,640),dtype=np.float32),
                           color_bgr=np.zeros((480,640,3)))
        row=[.92,.5,.5,.10,0,0,0,0]
        self.assertEqual(scene.locate(fr,[row])['x'],.5)
        self.assertEqual(scene.locate(fr,[row,row])['reason'],'multiple')
        self.assertEqual(scene.locate(fr,[])['reason'],'lost')
        for d in (0,np.nan):
            fr.depth_m.fill(d)
            self.assertEqual(scene.locate(fr,[row])['reason'],'depth')
        for mm in (300,450,600,649,650,800,999,1000):
            fr.depth_m.fill(np.float32(mm)*np.float32(.001))
            found=scene.locate(fr,[row])
            self.assertEqual(found['reason'],'')
            self.assertAlmostEqual(found['z'],mm/1000)
            self.assertEqual(found['view_only'],mm<650)
        for mm,issue in [(299,'too_close'),(1001,'too_far'),(1500,'too_far')]:
            fr.depth_m.fill(mm/1000)
            self.assertEqual(scene.locate(fr,[row])['reason'],issue)
        fr.depth_m.fill(.32)
        large=[.92,.50,.50,.50]
        self.assertTrue(scene.locate(fr,[large])['view_only'])
        fr.depth_m.fill(.85)
        self.assertEqual(scene.locate(fr,[large])['reason'],'uncertain')
        fr.depth_m[236:245,316:325]=.50
        self.assertEqual(scene.locate(fr,[row])['reason'],'depth')
