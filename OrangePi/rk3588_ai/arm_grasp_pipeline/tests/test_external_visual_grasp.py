import contextlib
import copy
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline import external_visual_grasp as external
from arm_grasp_pipeline import visual_manual_grasp as vision
from arm_grasp_pipeline.tools import manual_distance_grasp as manual
from arm_grasp_pipeline.tools import external_visual_grasp as entry
from arm_grasp_pipeline.external_plane_map import ExternalPlaneMap, plane_evidence, project
from arm_grasp_pipeline.external_bottle_validation import PLACEMENTS
from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot
from arm_grasp_pipeline.target_depth import BBox


def setup_data():
    p = plane_evidence([[100,400],[520,400],[520,100],[100,100]],
        [[-2,10.5],[-2,-10.5],[27.7,-10.5],[27.7,10.5]], [310,250],[12.85,0])
    p.update(schema_version=1,camera={'test':'fixed'},dependencies={'manual':'frozen'},
             near_radius_cm=10.5,yaw_zero_pwm=1500,yaw_pwm_per_deg=8.148148148,yaw_sign=1)
    return p


def snapshot(base=1500):
    return PWMReadbackSnapshot(dict(enumerate(vision.near_pose(base))),time.monotonic(),1,True)


class Recorder(manual.ManualDistanceArmAdapter):
    def __init__(self, base=1500, fail_stage=None):
        super().__init__(dry_run=True, initial_pwms=vision.near_pose(base))
        self.moves = []
        self.fail_stage = fail_stage

    def send_and_wait_readback(self, assignments, duration_ms, **kwargs):
        self.moves.append(dict(assignments))
        result = super().send_and_wait_readback(assignments, duration_ms, **kwargs)
        if self.fail_stage is not None and len(self.moves) == self.fail_stage:
            return replace(result,reason='injected arrival failure',readback_reached=False)
        return result


class ExternalVisualTests(unittest.TestCase):
    def setUp(self):
        self.profile = setup_data()
        self.plane = ExternalPlaneMap(self.profile, self.profile['camera'], self.profile['dependencies'])
        self.gate = external.ExternalGate(self.plane,True)

    def box(self, forward=5.25, left=0., **kwargs):
        u,v = project(np.linalg.inv(self.plane.matrix),[forward,left])
        return BBox(round(u-30),round(v-100),round(u+30),round(v),kwargs.get('score',.9),kwargs.get('cls','bottle'))

    def update(self, boxes=None, base=1500, t=100., **kwargs):
        return self.gate.update([self.box()] if boxes is None else boxes,(480,640,3),t,
            snapshot(base),kwargs.get('track_id',1),kwargs.get('locked',True),
            kwargs.get('reference_ok',True),dry_run=True,now=kwargs.get('now',t+.03))

    def test_stationary_needs_both_frames_and_elapsed_time(self):
        for i in range(16):
            d=self.update(t=100+i*.1)
            self.assertEqual(d.ready,i>=15)
        self.assertAlmostEqual(d.distance_cm,5.25,delta=.1)

    def test_many_fast_frames_do_not_trigger_grasp(self):
        for i in range(100):self.assertFalse(self.update(t=100+i*.005).ready)

    def test_far_inside_measured_plane_follows_but_never_grasps(self):
        for i in range(20):
            d=self.update([self.box(18,5)],t=100+i*.1)
            self.assertFalse(d.ready)
            self.assertEqual(d.yaw_pwm,1520)

    def test_far_already_facing_and_too_near_never_grasp(self):
        for forward in (-1.,18.):
            for i in range(20):
                d=self.update([self.box(forward)],t=100+i*.1)
                self.assertFalse(d.ready)
                self.assertIsNone(d.yaw_pwm)

    def test_outside_measured_plane_does_not_extrapolate(self):
        d=self.update([self.box(5.25,13)])
        self.assertFalse(d.ready)
        self.assertIsNone(d.yaw_pwm)
        self.assertIn('outside measured',d.status)

    def test_yaw_is_at_most_20_and_only_permitted_range(self):
        for actual,desired,expected in ((1500,2000,1520),(1500,1000,1480),
            (800,700,None),(2400,2500,None),(1500,1505,None),(1500,float('nan'),None)):
            self.assertEqual(external.yaw_target(actual,desired),expected)

    def test_left_right_geometry_and_radial_distance(self):
        for left in (-5.25,5.25):
            d=self.update([self.box(5.25,left)])
            self.assertEqual(d.yaw_pwm,1480 if left<0 else 1520)
            self.assertGreater(d.distance_cm,5.25)

    def test_no_placement_validation_permits_yaw_but_not_grasp(self):
        self.gate=external.ExternalGate(self.plane,False)
        for i in range(20):self.assertFalse(self.update(t=100+i*.1).ready)
        self.assertEqual(self.update([self.box(5.25,5)]).yaw_pwm,1520)

    def test_missing_ambiguous_low_score_or_cup_cannot_trigger(self):
        for boxes in ([],[self.box(),self.box(8)], [self.box(score=.3)],[self.box(cls='cup')]):
            for i in range(20):self.assertFalse(self.update(boxes,t=100+i*.1).ready)

    def test_target_change_motion_or_camera_reference_resets_dwell(self):
        for change in ({'track_id':2},{'reference_ok':False},{'locked':False}):
            self.gate.reset()
            for i in range(15):self.update(t=100+i*.1)
            self.assertFalse(self.update(t=101.5,**change).ready)

    def test_moving_bottle_and_base_never_accumulate_dwell(self):
        for i in range(30):
            self.assertFalse(self.update([self.box(5.25+(i%2))],t=100+i*.1).ready)
        self.gate.reset()
        for i in range(30):self.assertFalse(self.update(base=1500+(i%2)*3,t=100+i*.1).ready)

    def test_stale_reused_and_gapped_frames_restart_lock(self):
        for i in range(15):self.update(t=100+i*.1)
        self.assertFalse(self.update(t=101.4).ready)
        self.assertFalse(self.update(t=101.8,now=102.3).ready)
        for i in range(15):self.update(t=103+i*.1)
        self.assertFalse(self.update(t=105).ready)

    def test_wrong_near_pose_and_incomplete_snapshot_cannot_move(self):
        for state in (replace(snapshot(),pwms={0:1500}),
                      replace(snapshot(),pwms=dict(enumerate(manual.SEARCH)))):
            with self.assertRaises(RuntimeError):
                self.gate.update([self.box()],(480,640,3),100,state,1,True,True,dry_run=True,now=100.03)

    def test_fixed_camera_guard_checks_movement_every_approach(self):
        g=external.FixedBottleGuard();g.arm((.05,0,0))
        g.update(1,time.monotonic(),True,(.05,0,0));g.require(1)
        g.update(1,time.monotonic(),True,(.056,0,0))
        with self.assertRaisesRegex(RuntimeError,'moved'):g.require(1)

    def test_guard_missing_new_identity_or_stale_cannot_send(self):
        g=external.FixedBottleGuard();g.arm((0,0,0))
        for tid,stamp,allowed in ((2,time.monotonic(),True),(1,time.monotonic()-1,True),(1,time.monotonic(),False)):
            g.update(tid,stamp,allowed,(0,0,0))
            with self.assertRaises(RuntimeError):g.require(1)

    def test_full_mock_cycles_use_original_points_reverse_return_and_recenter(self):
        knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')
        with patch.object(manual.time,'sleep'):
            for distance in (0.,5.25,10.5):
                for base in (1500,1200):
                    arm=Recorder(base);arm.connect();events=[]
                    guard=external.FixedBottleGuard()
                    guard.update(1,time.monotonic(),True,(0,0,0))
                    result=external.run_cycle(arm,distance,base,knots,3000,events.append,guard,1,(0,0,0))
                    self.assertTrue(result['ok'])
                    self.assertFalse(result['grasp_success_confirmed'])
                    self.assertEqual(result['final_pwms'],list(manual.with_base(manual.SEARCH,1500)[:-1]) + [1700])
                    self.assertEqual(arm.moves[0][5],1112 if distance else 1700)
                    stages=[e['stage'] for e in events if e['event']=='STEP_START']
                    self.assertNotIn('NEAR_OPEN',stages)
                    self.assertNotIn('BASE_TURN_OPEN',stages)
                    self.assertEqual(stages.count('CLOSE'),1)
                    close=next(i for i,a in enumerate(arm.moves) if a.get(5)==1700)
                    self.assertTrue(all(a.get(5,1700)==1700 for a in arm.moves[close:]))
                    self.assertEqual(stages.count('APPROACH'),stages.count('RETRACT'))
                    arm.close()

    def test_lost_bottle_prevents_next_motion_and_no_retry(self):
        knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')
        arm=Recorder();arm.connect();guard=external.FixedBottleGuard()
        guard.update(1,time.monotonic(),False,(0,0,0))
        with self.assertRaises(RuntimeError):
            external.run_cycle(arm,5.25,1500,knots,3000,lambda e:None,guard,1,(0,0,0))
        self.assertFalse(arm.moves)
        arm.close()

    def test_actual_arrival_failure_stops_without_close_or_return(self):
        knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')
        arm=Recorder(fail_stage=1);arm.connect();guard=external.FixedBottleGuard()
        guard.update(1,time.monotonic(),True,(0,0,0))
        with patch.object(manual.time,'sleep'),self.assertRaises(RuntimeError):
            external.run_cycle(arm,5.25,1500,knots,3000,lambda e:None,guard,1,(0,0,0))
        self.assertEqual(len(arm.moves),1)
        self.assertEqual(arm.moves[0][5],1112)
        arm.close()

    def test_yaw_packets_only_assign_axis_zero(self):
        arm=Recorder();arm.connect()
        with patch.object(manual.time,'sleep'):
            vision.execute_step(arm,manual.Step('YAW_FOLLOW',vision.near_pose(1520),100,True,(0,)),
                                vision.near_pose(1500),lambda e:None)
        self.assertEqual(arm.moves,[{0:1520}])
        arm.close()

    def test_check_config_missing_plane_opens_no_hardware(self):
        with tempfile.TemporaryDirectory() as folder,contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(entry.main(['--check_config','--plane_profile',str(Path(folder)/'missing.json')]),0)
            self.assertIn('"hardware_opened": false',out.getvalue())
            self.assertIn('"motion_ready": false',out.getvalue())

    def test_execute_cannot_hide_window_or_use_frame_limit(self):
        for argv in (['--execute','--no_window'],['--execute','--max_frames','5']):
            with self.assertRaises(ValueError):entry.main(argv)

    def test_missing_plane_before_camera_or_serial_import(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                entry.main(['--plane_profile',str(Path(folder)/'missing.json')])

    def test_plane_changed_dependencies_reject_instead_of_relabel(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'plane.json';p.write_text(json.dumps(self.profile))
            with self.assertRaisesRegex(ValueError,'dependency'):
                external.load_setup(p,Path(folder)/'validation.json',{'manual':'changed'})

    def test_incomplete_four_placements_do_not_enable_grasp(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'plane.json';p.write_text(json.dumps(self.profile))
            v=Path(folder)/'validation.json'
            for names in ((),('near','middle','far'),tuple(PLACEMENTS)):
                rows=[]
                for n in names:
                    xy=PLACEMENTS[n];pixel=project(np.linalg.inv(self.plane.matrix),xy)
                    rows.append(dict(placement=n,pixel=list(pixel),plane_xy_cm=list(xy),valid_frames=20,
                        span_s=1.9,capture_stamp_start=100.,capture_stamp_end=101.9,
                        max_pixel_jitter=.1,max_plane_jitter_cm=.01))
                v.write_text(json.dumps(dict(schema_version=1,plane_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                    camera=self.profile['camera'],dependencies=self.profile['dependencies'],placements=rows)))
                self.assertEqual(external.load_setup(p,v,self.profile['dependencies'])[2],len(names)==4)


if __name__=='__main__':unittest.main()
