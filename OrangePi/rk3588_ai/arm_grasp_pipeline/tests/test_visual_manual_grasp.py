import copy
import contextlib
from dataclasses import replace
import importlib.util
import json
import io
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline import visual_manual_grasp as vision
from arm_grasp_pipeline import depth_preset_grasp as presets
from arm_grasp_pipeline.tools import manual_distance_grasp as manual
from arm_grasp_pipeline.geometry import CameraIntrinsics
from arm_grasp_pipeline.realsense_source import RealSenseFrame
from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot, SerialServoArmAdapter, ServoCommandResult
from arm_grasp_pipeline.target_depth import BBox, observe_depth_from_frame
from arm_grasp_pipeline.target_tracker import TargetTracker


def snapshot(pose=manual.NEAR, simulated=True):
    return PWMReadbackSnapshot(dict(enumerate(pose)), time.monotonic(), 1, simulated)


def profile():
    return dict(schema_version=1, camera={'test': 'camera'}, dependencies={'script': 'hash'},
        samples=[dict(distance_cm=d, point_camera_m=[0., 0., .3+d/100],
                      valid_frames=20, span_s=2., max_jitter_m=.001,
                      actual_pwms=list(manual.NEAR)) for d in vision.CALIBRATION_DISTANCES])


def reach(data=None):
    return vision.ReachMap(data or profile(), {'test': 'camera'}, {'script': 'hash'})


class Recorder(manual.ManualDistanceArmAdapter):
    def __init__(self, base=1500, fail_at=None):
        super().__init__(dry_run=True, initial_pwms=vision.near_pose(base))
        self.moves = []
        self.fail_at = fail_at

    def send_and_wait_readback(self, assignments, duration_ms, **kwargs):
        self.moves.append(dict(assignments))
        result = super().send_and_wait_readback(assignments, duration_ms, **kwargs)
        if len(self.moves) == self.fail_at:
            return replace(result, readback_reached=False, reason='injected failure')
        return result


class ReachMapTests(unittest.TestCase):
    def test_distance_is_relative_to_near_not_raw_camera_z(self):
        result = reach().estimate([0., 0., .355])
        self.assertAlmostEqual(result.distance_cm, 5.5)
        self.assertTrue(result.in_range)

    def test_whole_interval_and_endpoints(self):
        for cm in np.linspace(0, 10.5, 22):
            with self.subTest(cm=cm):
                result = reach().estimate([0,0,.3+cm/100])
                self.assertTrue(result.in_range)
                self.assertAlmostEqual(cm, result.distance_cm)

    def test_no_clamping_for_far_or_behind_near(self):
        for z in (.299, .406, .8):
            self.assertFalse(reach().estimate([0,0,z]).in_range)

    def test_height_and_lateral_positions_are_rejected(self):
        for point in ([.009,0,.35], [0,.009,.35], [.2,0,.35]):
            self.assertEqual(reach().estimate(point).reason, 'lateral_or_height_offset')

    def test_valid_small_offset(self):
        self.assertTrue(reach().estimate([.003,.002,.35]).in_range)

    def test_missing_placements(self):
        data = profile(); data['samples'].pop(1)
        with self.assertRaisesRegex(ValueError, 'placements'):
            reach(data)

    def test_wrong_scale_and_bent_midpoint(self):
        for middle, far in ((.34,.377), (.38,.405)):
            data = profile()
            data['samples'][1]['point_camera_m'][2] = middle
            data['samples'][2]['point_camera_m'][2] = far
            with self.assertRaises(ValueError):
                reach(data)

    def test_wrong_camera_and_changed_manual_dependency(self):
        for camera, dep in (({'test':'other'}, {'script':'hash'}),
                            ({'test':'camera'}, {'script':'changed'})):
            with self.assertRaises(ValueError):
                vision.ReachMap(profile(), camera, dep)

    def test_nonfinite_and_unstable_samples(self):
        for key, value in (('valid_frames',14), ('span_s',1.), ('span_s',float('nan')),
                           ('max_jitter_m',.01), ('max_jitter_m',float('nan'))):
            data=profile(); data['samples'][0][key]=value
            with self.assertRaises(ValueError):
                reach(data)

    def test_depth_below_existing_reliable_limit(self):
        data = profile()
        for row in data['samples']:
            row['point_camera_m'][2] -= .2
        with self.assertRaises(ValueError):
            reach(data)

    def test_pose_drift_between_samples(self):
        data=profile(); data['samples'][1]['actual_pwms'][3] += 10
        with self.assertRaises(ValueError):
            reach(data)

    def test_map_tracks_base_rotation_but_not_wrist_changes(self):
        mapping=reach()
        self.assertEqual(mapping.check_pose(snapshot(vision.near_pose(2200)),True)[0],2200)
        pose=list(manual.NEAR); pose[3]-=10
        with self.assertRaisesRegex(RuntimeError, 'reference'):
            mapping.check_pose(snapshot(pose),True)

    def test_nonfinite_runtime_point(self):
        with self.assertRaises(ValueError):
            reach().estimate([0,0,float('nan')])


class StationaryAndYawTests(unittest.TestCase):
    box = BBox(280,130,340,330,.9,'bottle')

    def add(self, window, i, point=None, ident=1, base=1500, stamp=None):
        return window.add(ident, i*.1 if stamp is None else stamp,
                          [0,0,.35] if point is None else point, self.box, base)

    def test_stationary_waits_for_real_time_and_frames(self):
        w=vision.StationaryWindow()
        for i in range(15):
            self.assertFalse(self.add(w,i))
        self.assertTrue(self.add(w,15))

    def test_moving_bottle_never_triggers(self):
        w=vision.StationaryWindow()
        self.assertFalse(any(self.add(w,i,[i*.001,0,.35]) for i in range(80)))

    def test_identity_gap_duplicate_frame_and_base_motion_reset(self):
        for kwargs in (dict(ident=2), dict(stamp=3.), dict(stamp=1.3), dict(base=1510)):
            w=vision.StationaryWindow()
            for i in range(14): self.add(w,i)
            self.assertFalse(self.add(w,14,**kwargs))
            self.assertEqual(len(w.rows),1)

    def test_loss_resets_dwell_and_memory_is_bounded(self):
        w=vision.StationaryWindow()
        for i in range(500): self.add(w,i)
        self.assertLessEqual(len(w.rows),80)
        w.reset()
        self.assertFalse(self.add(w,501))

    def test_yaw_only_and_direction_limits(self):
        intr=CameraIntrinsics(600,600,320,240)
        for center, base in ((500,1500),(150,1500),(500,800),(150,2400)):
            box=replace(self.box,x1=center-30,x2=center+30)
            command=vision.yaw_assignment(box,intr,base)
            self.assertTrue(set(command)<={0})
            if command:
                self.assertLessEqual(abs(command[0]-base),20)
                self.assertTrue(800<=command[0]<=2400)

    def test_grasp_alignment_uses_calibrated_path_projection(self):
        intr=CameraIntrinsics(600,600,320,240)
        box=replace(self.box,x1=350,x2=410)
        estimate=vision.ReachEstimate(5,0,True,'in_reach',(.035,0,.35))
        self.assertEqual(vision.yaw_assignment(box,intr,1500,estimate),{})
        self.assertNotEqual(vision.yaw_assignment(box,intr,1500),{})

    def test_cropped_bbox_is_rejected(self):
        self.assertTrue(vision.full_box(self.box,(480,640,3)))
        self.assertFalse(vision.full_box(replace(self.box,x1=0),(480,640,3)))

    def test_no_depth_and_invalid_depth_cannot_become_a_point(self):
        intr=CameraIntrinsics(600,600,320,240)
        for depth in (0.,.1,float('nan')):
            frame=RealSenseFrame(np.full((480,640),depth),intr,
                np.zeros((480,640,3),np.uint8),intr,depth_aligned_to_color=True)
            observation=observe_depth_from_frame(frame,self.box,{'min_depth_m':.17})
            with self.assertRaises((ValueError,RuntimeError)):
                vision.point_from_depth(frame,observation)

    def test_same_model_tracker_rejects_ambiguous_target(self):
        tracker=TargetTracker(stable_frames=2, use_depth_association=False)
        tracker.update_result([self.box],1.,image_shape=(480,640))
        self.assertTrue(tracker.update_result([self.box],1.1,image_shape=(480,640)).motion_allowed)
        result=tracker.update_result([self.box,replace(self.box,x1=282,x2=342)],1.2,
                                     image_shape=(480,640))
        self.assertFalse(result.motion_allowed)


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.knots=manual.load_knots(ROOT/'config/manual_distance_grasp.json')
        self.guard=vision.IdentityGuard()

    def test_plan_is_exact_manual_suffix_for_all_direction_endpoints(self):
        for base in (800,1200,1500,2400):
            for cm in (0,5.25,10.5):
                plan=manual.build_plan(cm,self.knots,3000,base)
                index=next(i for i,s in enumerate(plan) if s.stage=='NEAR_OPEN')
                self.assertEqual(vision.grasp_plan(cm,base,self.knots),plan[index+1:])

    def test_complete_near_approach_close_retract_fold_and_recenter(self):
        for cm,base in ((0,1500),(5.25,1200),(10.5,2400)):
            with self.subTest(cm=cm,base=base):
                adapter=Recorder(base)
                self.guard.update(7,time.monotonic(),True)
                events=[]
                result=vision.run_grasp(adapter,vision.grasp_plan(cm,base,self.knots),base,
                                        events.append,self.guard,7)
                self.assertTrue(result['ok'])
                self.assertFalse(result['grasp_success_confirmed'])
                self.assertEqual(result['final_pwms'],list(manual.with_gripper(manual.SEARCH,1700)))
                stages=[e['stage'] for e in events if e['event']=='STEP_START']
                self.assertEqual(stages.count('CLOSE'),1)
                self.assertNotIn('NEAR_OPEN',stages)
                self.assertNotIn('BASE_TURN_OPEN',stages)

    def test_failed_step_ends_flow_without_closing_or_retry(self):
        adapter=Recorder(1500,fail_at=1); self.guard.update(1,time.monotonic(),True)
        with self.assertRaisesRegex(RuntimeError,'injected'):
            vision.run_grasp(adapter,vision.grasp_plan(5.5,1500,self.knots),1500,
                             lambda e:None,self.guard,1)
        self.assertEqual(len(adapter.moves),1)
        self.assertEqual(adapter.moves[0][5],1112)

    def test_lost_stale_or_switched_bottle_blocks_first_write(self):
        for ident,stamp,allowed in ((2,time.monotonic(),True),
                (1,time.monotonic()-1,True),(1,time.monotonic(),False)):
            adapter=Recorder(); self.guard.update(ident,stamp,allowed)
            with self.assertRaises(RuntimeError):
                vision.run_grasp(adapter,vision.grasp_plan(5,1500,self.knots),1500,
                                 lambda e:None,self.guard,1)
            self.assertEqual(adapter.moves,[])

    def test_bottle_motion_since_trigger_blocks_first_write(self):
        adapter=Recorder(); self.guard.update(1,time.monotonic(),True,[.01,0,.35])
        with self.assertRaisesRegex(RuntimeError,'moved'):
            vision.run_grasp(adapter,vision.grasp_plan(5,1500,self.knots),1500,
                             lambda e:None,self.guard,1,reference_point=[0,0,.35])
        self.assertEqual(adapter.moves,[])

    def test_guard_checked_after_full_prad_immediately_before_send(self):
        adapter=Recorder(); self.guard.update(1,time.monotonic(),True)
        original=adapter.read_required_pwms
        def query(*args,**kwargs):
            self.guard.update(1,time.monotonic(),False)
            return original(*args,**kwargs)
        adapter.read_required_pwms=query
        with self.assertRaises(RuntimeError):
            vision.execute_step(adapter,manual.Step('APPROACH',manual.NEAR,600,True),manual.NEAR,
                lambda e:None,pre_send=lambda:self.guard.require(1))
        self.assertEqual(adapter.moves,[])

    def test_stop_and_actual_120_pwm_limit_before_write(self):
        adapter=Recorder()
        for stopped,pose in ((lambda:True,manual.NEAR),(lambda:False,manual.FAR)):
            with self.assertRaises(RuntimeError):
                vision.execute_step(adapter,manual.Step('APPROACH',pose,600,True),manual.NEAR,
                                    lambda e:None,stopped)
            self.assertEqual(adapter.moves,[])

    def test_yaw_sends_only_axis_zero_and_checks_other_axes(self):
        adapter=Recorder()
        result=vision.execute_step(adapter,manual.Step('YAW_FOLLOW',vision.near_pose(1480),100,True,(0,)),
                                   manual.NEAR,lambda e:None)
        self.assertEqual(adapter.moves,[{0:1480}])
        self.assertEqual(result.ordered()[1:],manual.NEAR[1:])

    def test_changed_camera_pose_after_trigger_blocks_first_send(self):
        adapter=Recorder(); self.guard.update(1,time.monotonic(),True)
        pose=list(manual.NEAR); pose[3]-=10
        # Return fresh, complete feedback still within the manual tolerance,
        # but outside the tighter camera-reference gate.
        adapter.read_required_pwms=lambda *a,**k:snapshot(pose)
        with self.assertRaisesRegex(RuntimeError,'reference'):
            vision.run_grasp(adapter,vision.grasp_plan(5,1500,self.knots),1500,
                lambda e:None,self.guard,1,start_validator=lambda s:reach().check_pose(s,True))
        self.assertEqual(adapter.moves,[])

    def test_wrong_start_and_incomplete_readback_send_nothing(self):
        adapter=Recorder()
        with self.assertRaises(RuntimeError):
            vision.execute_step(adapter,manual.Step('APPROACH',manual.NEAR,600),manual.SEARCH,lambda e:None)
        self.assertEqual(adapter.moves,[])


class SampleTests(unittest.TestCase):
    def test_real_samples_persist_and_validate_without_fabricating_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'reach.json'; data=profile()
            for i,row in enumerate(data['samples']):
                evidence={k:row[k] for k in ('point_camera_m','valid_frames','span_s','max_jitter_m')}
                complete=vision.save_sample(path,row['distance_cm'],evidence,manual.NEAR,
                                           data['camera'],data['dependencies'])
                self.assertEqual(complete,i==2)
            reach(json.loads(path.read_text()))
            with self.assertRaisesRegex(ValueError,'already exists'):
                vision.save_sample(path,0,evidence,manual.NEAR,data['camera'],data['dependencies'])

    def test_bad_final_sample_does_not_overwrite_prior_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'reach.json'; data=profile()
            for row in data['samples'][:2]:
                evidence={k:row[k] for k in ('point_camera_m','valid_frames','span_s','max_jitter_m')}
                vision.save_sample(path,row['distance_cm'],evidence,manual.NEAR,data['camera'],data['dependencies'])
            before=path.read_bytes(); evidence['point_camera_m']=[0,0,.8]
            with self.assertRaises(ValueError):
                vision.save_sample(path,10.5,evidence,manual.NEAR,data['camera'],data['dependencies'])
            self.assertEqual(path.read_bytes(),before)


class PartialBottleContinuationTests(unittest.TestCase):
    shape=(480,640,3)

    def setUp(self):
        self.clock=SimpleNamespace(now=100.)
        patcher=mock.patch('time.monotonic',side_effect=lambda:self.clock.now)
        patcher.start();self.addCleanup(patcher.stop)
        self.box=BBox(280,30,340,330,.9,'bottle')
        self.partial=BBox(280,0,340,135,.7,'bottle')
        self.cont=vision.GraspBottleContinuation()
        self.cont.arm(7,self.box,self.clock.now,self.shape)

    def update(self, boxes, delta=.1):
        self.clock.now+=delta
        return self.cont.update(boxes,self.clock.now,self.shape)

    def test_partial_body_can_shrink_beyond_old_size_gate(self):
        self.assertGreater(self.box.area/self.partial.area,2.)
        self.assertEqual(self.update([self.partial]),self.partial)
        self.assertEqual(self.cont.track_id,7)
        self.assertIn('partial body',self.cont.reason)

    def test_cap_not_required_for_same_bottle_cup_alias(self):
        cup=replace(self.partial,cls='cup',score=.8)
        self.assertEqual(self.update([cup]),cup)
        self.assertEqual(self.cont.bbox.cls,'cup')  # Raw label is preserved.
        self.assertEqual(self.cont.track_id,7)

    def test_occluded_body_subset_inside_image_can_continue(self):
        body=replace(self.box,y1=210)
        self.assertTrue(vision.full_box(body,self.shape))
        self.assertGreater(self.box.area/body.area,2.)
        self.assertEqual(self.update([body]),body)
        self.assertTrue(self.cont.partial)

    def test_cup_cannot_acquire_an_initial_grasp_target(self):
        cont=vision.GraspBottleContinuation()
        self.assertIsNone(cont.update([replace(self.box,cls='cup')],self.clock.now,self.shape))
        with self.assertRaises(ValueError):
            cont.arm(1,replace(self.box,cls='cup'),self.clock.now,self.shape)

    def test_initial_clipped_or_low_confidence_lock_cannot_supply_new_distance(self):
        for box in (self.partial,replace(self.box,score=.3)):
            with self.assertRaises(ValueError):
                vision.GraspBottleContinuation().arm(1,box,self.clock.now,self.shape)

    def test_nearby_unrelated_cup_cannot_replace_the_bottle(self):
        cup=BBox(350,90,410,210,.9,'cup')
        self.assertIsNone(self.update([cup]))
        self.assertEqual(self.cont.track_id,7)

    def test_other_classes_and_low_confidence_cups_are_rejected(self):
        for box in (replace(self.partial,cls='person'),replace(self.partial,cls='cup',score=.3)):
            self.assertIsNone(self.update([box]))

    def test_two_distinct_compatible_candidates_are_ambiguous(self):
        cup=replace(self.box,x1=300,x2=360,cls='cup',score=.9)
        self.assertIsNone(self.update([self.box,cup]))
        self.assertIn('2 compatible',self.cont.reason)

    def test_duplicate_cross_class_proposals_keep_one_physical_region(self):
        cup=replace(self.box,cls='cup')
        self.assertEqual(self.update([cup,self.box]),self.box)

    def test_missing_bottle_does_not_reuse_last_bbox_as_current(self):
        self.assertIsNone(self.update([]))
        self.assertIsNone(self.cont.bbox)
        self.assertIsNone(self.update([self.box],delta=.4))

    def test_stale_duplicate_future_and_interrupted_frames_cannot_authorize(self):
        for stamp in (self.clock.now,self.clock.now+1,self.clock.now-1):
            self.assertIsNone(self.cont.update([self.partial],stamp,self.shape))

    def test_lower_confidence_bottle_can_continue_an_existing_lock(self):
        self.assertIsNotNone(self.update([replace(self.partial,score=.3)]))

    def test_full_grasp_and_return_continue_with_partial_cup_without_new_depth(self):
        adapter=Recorder();identity=vision.IdentityGuard()
        identity.update(7,self.clock.now,True,[0,0,.355])
        original=adapter.send_and_wait_readback
        def send(*args,**kwargs):
            result=original(*args,**kwargs)
            selected=self.update([replace(self.partial,cls='cup',score=.8)])
            identity.update(7,self.clock.now,selected is not None)  # No fabricated depth.
            return result
        adapter.send_and_wait_readback=send
        knots=manual.load_knots(ROOT/'config/manual_distance_grasp.json')
        outcome=vision.run_grasp(adapter,vision.grasp_plan(5.25,1500,knots),1500,
            lambda event:None,identity,7,reference_point=[0,0,.355])
        self.assertTrue(outcome['ok'])
        self.assertEqual(outcome['final_pwms'],list(manual.with_gripper(manual.SEARCH,1700)))


class TrackerReacquisitionTests(unittest.TestCase):
    def setUp(self):
        self.tracker=TargetTracker(stable_frames=2,max_lost_frames=1,
                                   use_depth_association=False,max_observation_age_s=.35)
        self.box=BBox(280,100,340,330,.9,'bottle')
        vision.track_bottle(self.tracker,[self.box],10.,(480,640),10.,may_reacquire=True)
        self.initial_id=self.tracker.locked_track_id

    def update(self, boxes, stamp, allowed):
        return vision.track_bottle(self.tracker,boxes,stamp,(480,640),stamp,may_reacquire=allowed)

    def test_observation_restarts_dwell_with_a_new_identity_after_full_loss(self):
        self.update([],10.1,True)
        self.update([],10.2,True)
        result,_=self.update([self.box],10.3,True)
        self.assertNotEqual(result.track_id,self.initial_id)
        self.assertFalse(result.motion_allowed)
        result,_=self.update([self.box],10.4,True)
        self.assertTrue(result.motion_allowed)

    def test_committed_grasp_never_resets_to_a_new_target(self):
        self.update([],10.1,False);self.update([],10.2,False)
        result,reacquired=self.update([self.box],10.3,False)
        self.assertFalse(reacquired)
        self.assertFalse(result.motion_allowed)
        self.assertIsNone(result.bbox)

    def test_stale_observation_does_not_reset_identity(self):
        result,reacquired=vision.track_bottle(self.tracker,[self.box],9.,(480,640),10.1,
                                            may_reacquire=True)
        self.assertFalse(reacquired)
        self.assertFalse(result.motion_allowed)
        self.assertEqual(self.tracker.locked_track_id,self.initial_id)

    def test_ambiguous_candidates_are_not_reset_into_an_arbitrary_lock(self):
        boxes=[self.box,replace(self.box,x1=282,x2=342)]
        result,reacquired=self.update(boxes,10.1,True)
        self.assertFalse(reacquired)
        self.assertFalse(result.motion_allowed)
        self.assertEqual(self.tracker.locked_track_id,self.initial_id)


class LiveEntryTests(unittest.TestCase):
    """Drive the actual camera/UI/serial coordinator with isolated substitutes."""
    def exercise(self, *, mapped=True, depth=.355, center=320, readonly=False, score=.9,
                 dropout=False, context_scale=2., depth_preset=False, depth_values=None,
                 initial_pose=None, fail_at=None, confirmation='yes', restore_readback=None,
                 post_trigger_camera_failure=False, abort_latched=False,keep_pose=False,
                 side_args=()):
        import arm_grasp_pipeline.realsense_source as rs_module
        import arm_grasp_pipeline.rknn_yolo_detector as yolo_module
        spec=importlib.util.spec_from_file_location('visual_entry_test', ROOT/'tools/visual_manual_grasp.py')
        entry=importlib.util.module_from_spec(spec); spec.loader.exec_module(entry)
        clock=SimpleNamespace(now=100.)
        moves=[]
        lifecycle=[]
        latch=SimpleNamespace(active=False)
        class FakeArm:
            dry_run=False
            joint_maps=SerialServoArmAdapter(dry_run=True).joint_maps
            def __init__(self,**kwargs):
                self.pose=list(initial_pose or (presets.OBSERVATION if depth_preset else manual.NEAR))
            def connect(self): pass
            def close(self): pass
            def read_required_pwms(self,*a,**k):
                return PWMReadbackSnapshot(dict(enumerate(self.pose)),clock.now,1,False)
            def set_motion_reference(self,s): pass
            def send_and_wait_readback(self,assignments,duration,**kwargs):
                moves.append(dict(assignments))
                lifecycle.append(dict(kind='motion',assignments=dict(assignments),duration_ms=duration))
                for axis,pwm in assignments.items(): self.pose[axis]=pwm
                if restore_readback is not None and len(moves)==1:
                    self.pose=list(restore_readback)
                if len(moves)==fail_at:
                    return ServoCommandResult('MOCK',True,True,False,False,clock.now,
                                              self.read_required_pwms(),reason='injected failure')
                return ServoCommandResult('MOCK',True,True,True,False,clock.now,self.read_required_pwms())
        class FakeSource:
            frames=0
            def start(self): lifecycle.append(dict(kind='camera_start'))
            def stop(self):
                if post_trigger_camera_failure and latch.active:
                    raise RuntimeError('camera disconnected while stopping')
            def read(self):
                if post_trigger_camera_failure and latch.active:
                    raise RuntimeError('camera was read after the distance latch')
                clock.now+=.1
                self.frames+=1
                z = depth_values(self.frames) if depth_values else depth
                intr=CameraIntrinsics(600,600,320,240)
                return RealSenseFrame(np.full((480,640),z),intr,
                    np.zeros((480,640,3),np.uint8),intr,monotonic_timestamp=clock.now,
                    depth_aligned_to_color=True)
        class FakeDetector:
            def __init__(self,*a,**k): self.frames=0
            def start(self): pass
            def close(self): pass
            def infer(self,image):
                if post_trigger_camera_failure and latch.active:
                    raise RuntimeError('inference was called after the distance latch')
                self.frames+=1
                left,top=(image.shape[1]-640)//2,(image.shape[0]-480)//2
                return ([] if dropout and 7<=self.frames<=14 else
                        [BBox(center-30+left,140+top,center+30+left,340+top,score,'bottle')]),20.
        class ImmediatePool:
            def __init__(self,**kwargs): pass
            def submit(self,func,*args):
                if (post_trigger_camera_failure or abort_latched) and func is presets.run_grasp:
                    latch.active=True
                    future=SimpleNamespace(polls=0,finished=False,value=None,error=None)
                    def done():
                        future.polls+=1
                        if future.polls==1:
                            return False  # Exercise the UI while the grasp worker is pending.
                        if not future.finished:
                            try: future.value=func(*args)
                            except Exception as exc: future.error=exc
                            future.finished=True
                        return True
                    def delayed_result():
                        if future.error: raise future.error
                        return future.value
                    return SimpleNamespace(done=done,result=delayed_result)
                try: value=func(*args); error=None
                except Exception as exc: value=None; error=exc
                def result():
                    if error: raise error
                    return value
                return SimpleNamespace(done=lambda:True,result=result)
            def shutdown(self,**kwargs): pass
        keys=[]
        def key(*a):
            keys.append(1)
            return ord('q') if len(keys)>35 or (abort_latched and latch.active) else -1
        cv2=SimpleNamespace(WINDOW_NORMAL=0,FONT_HERSHEY_SIMPLEX=0,WND_PROP_VISIBLE=0,
            namedWindow=lambda *a:None,resizeWindow=lambda *a:None,imwrite=lambda *a:True,
            rectangle=lambda *a:None,putText=lambda *a:None,imshow=lambda *a:None,
            waitKey=key,getWindowProperty=lambda *a:1,destroyAllWindows=lambda:None)
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp); reach_path=folder/'reach.json'; conf=folder/'config.json'
            conf.write_text(json.dumps(dict(depth_observation={'min_depth_m':.17})))
            if mapped:
                data=profile();data['dependencies']=vision.fingerprint([
                    manual.__file__,ROOT/'config/manual_distance_grasp.json',conf])
                data['camera']['near_context_scale']=context_scale
                reach_path.write_text(json.dumps(data))
            run=folder/'run'
            args=['--config',str(conf),'--reach_profile',str(reach_path),'--save_dir',str(run)]
            args+=['--near_context_scale',str(context_scale)]
            if depth_preset:
                args+=['--depth_preset','--transform_ms','5000']
            if keep_pose:
                args+=['--keep_observation_pose']
            args.extend(side_args)
            args+=['--no_window','--max_frames','30'] if readonly else ['--execute']
            with mock.patch.dict(sys.modules,{'cv2':cv2}), \
                    mock.patch.object(entry,'ThreadPoolExecutor',ImmediatePool), \
                    mock.patch.object(manual,'ManualDistanceArmAdapter',FakeArm), \
                    mock.patch.object(presets,'SpeedArmAdapter',FakeArm), \
                    mock.patch.object(manual,'require_free_port'), \
                    mock.patch.object(rs_module,'D435Source',FakeSource), \
                    mock.patch.object(yolo_module,'RknnYolo11Detector',FakeDetector), \
                    mock.patch.object(vision,'camera_identity',return_value={'test':'camera'}), \
                    mock.patch('time.monotonic',side_effect=lambda:clock.now), \
                    mock.patch('builtins.input',return_value=confirmation), \
                    contextlib.redirect_stdout(io.StringIO()):
                code=entry.main(args)
            summary=json.loads((run/'summary.json').read_text())
            summary['_test_lifecycle']=lifecycle
            events=[json.loads(line) for line in (run/'events.jsonl').read_text().splitlines()]
            return code,moves,summary,events

    def test_actual_entry_completes_one_cycle_from_stationary_in_range_bottle(self):
        code,moves,summary,events=self.exercise()
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        stages=[e['stage'] for e in events if e['event']=='STEP_START']
        self.assertEqual(stages.count('CLOSE'),1)
        self.assertIn('RETURN_CLOSED',stages)
        self.assertEqual(moves[-1][5],1700)

    def test_depth_presets_select_continuous_distances_between_taught_bands(self):
        for z,cm in ((.23,5.25),(.235,5.25),(.24,5.25),(.245,6.5625),(.25,7.875),
                     (.255,9.1875),(.26,10.5),(.264,10.5),(.268,10.5)):
            with self.subTest(depth=z):
                code,moves,summary,events=self.exercise(depth_preset=True,depth=z,mapped=False)
                self.assertEqual(code,0)
                self.assertTrue(summary['ok'])
                triggers=[e for e in events if e['event']=='GRASP_TRIGGER']
                self.assertEqual(len(triggers),1)
                self.assertAlmostEqual(triggers[0]['estimated_distance_cm'],cm)
                executed=min(cm+.5,10.5)
                self.assertAlmostEqual(triggers[0]['distance_cm'],executed)
                self.assertAlmostEqual(triggers[0]['extra_reach_applied_cm'],executed-cm)
                self.assertEqual(triggers[0]['extra_reach_capped'],cm+.5>10.5)
                close=next(e for e in events if e['event']=='STEP_START' and e['stage']=='CLOSE')
                knots=manual.load_knots(ROOT/'config/manual_distance_grasp.json')
                self.assertEqual(tuple(close['pwms']),manual.with_gripper(
                    manual.with_base(manual.target_pose(executed,knots),1533),1700))
                stages=[e['stage'] for e in events if e['event']=='STEP_START']
                self.assertEqual(stages[:3],['YAW_COMPENSATE_OPEN','OBSERVATION_TO_SEARCH_OPEN','NEAR_OPEN'])
                self.assertEqual(summary['aim_base_pwm'],1500)
                self.assertEqual(summary['latched_base_pwm'],1533)
                self.assertEqual(moves[0],{0:1533})
                self.assertEqual(stages.count('YAW_COMPENSATE_OPEN'),1)
                self.assertEqual(stages.count('CLOSE'),1)
                self.assertEqual(stages[stages.index('CLOSE')+1:stages.index('RETURN_CLOSED')+1],
                                 ['RETURN_VIA_CLOSED','RETURN_CLOSED'])
                self.assertEqual(stages.count(presets.EXTRA_REACH_STAGE),int(executed>cm))
                if executed>cm:
                    slow=next(e for e in events if e['event']=='STEP_START' and e['stage']==presets.EXTRA_REACH_STAGE)
                    self.assertEqual(tuple(slow['before_pwms']),manual.with_base(manual.target_pose(cm,knots),1533))
                    self.assertEqual(slow['duration_ms'],2*slow['normal_duration_ms'])
                self.assertNotIn('RETRACT',stages)
                self.assertEqual(summary['final_pwms'][5],1700)
                self.assertFalse(summary['grasp_success_confirmed'])

    def test_depth_presets_readonly_never_moves_without_a_reach_map(self):
        code,moves,summary,_=self.exercise(depth_preset=True,depth=.264,readonly=True,mapped=False)
        self.assertEqual(code,0)
        self.assertEqual(moves,[])
        self.assertGreater(summary['valid_depth_frames'],15)

    def test_side_lock_uses_aim_pwm_and_median_once_then_slows_only_final_half_cm(self):
        knots = manual.load_knots(ROOT/'config/manual_distance_grasp.json')
        for base, expected in ((1200, 5.375), (1350, 6.625), (1650, 6.625), (1800, 5.375)):
            with self.subTest(base=base):
                code, moves, summary, events = self.exercise(
                    depth_preset=True, mapped=False, initial_pose=presets.observation_pose(base),
                    keep_pose=True, depth_values=lambda n: .253 if n >= 18 else .25,
                    post_trigger_camera_failure=True)
                self.assertEqual(code, 0)
                self.assertEqual(moves[0], {0:base+33})
                self.assertAlmostEqual(summary['latched_estimated_distance_cm'], expected)
                self.assertAlmostEqual(summary['latched_distance_cm'], expected+.5)
                trigger, = [e for e in events if e['event']=='GRASP_TRIGGER']
                self.assertAlmostEqual(trigger['camera_depth_for_distance_m'], .25)
                self.assertAlmostEqual(trigger['camera_depth_m'], .253)
                self.assertAlmostEqual(trigger['side_reduction_cm'], 7.875-expected)
                slow, = [e for e in events if e['event']=='STEP_START' and e['stage']==presets.EXTRA_REACH_STAGE]
                self.assertEqual(tuple(slow['before_pwms']), manual.with_base(manual.target_pose(expected, knots),base+33))
                self.assertEqual(slow['duration_ms'], 2*slow['normal_duration_ms'])
                close, = [e for e in events if e['event']=='STEP_START' and e['stage']=='CLOSE']
                self.assertEqual(tuple(close['pwms']), manual.with_gripper(
                    manual.with_base(manual.target_pose(expected+.5, knots),base+33),1700))
                self.assertEqual(summary['final_pwms'], [1500,2299,2450,910,1500,1700])

    def test_far_side_bottle_grasps_only_inside_its_own_limit(self):
        for base, depth, expected in ((1200,.28,9.7), (1800,.293,10.5),
                                      (1350,.28,10.5), (1650,.281,None),
                                      (1200,.2931,None), (1500,.28,None), (1550,.269,None)):
            with self.subTest(base=base, depth=depth):
                _, moves, summary, events = self.exercise(depth_preset=True, mapped=False,
                    initial_pose=presets.observation_pose(base), keep_pose=True, depth=depth)
                if expected is None:
                    self.assertEqual(moves, [])
                    self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))
                else:
                    self.assertTrue(summary['ok'])
                    self.assertAlmostEqual(summary['latched_distance_cm'], expected)
                    self.assertEqual(sum(e['event']=='BLIND_GRASP_LATCHED' for e in events), 1)

    def test_preview_and_custom_side_settings_use_the_same_limit_as_execution(self):
        params = dict(depth_preset=True, mapped=False, depth=.28, initial_pose=presets.observation_pose(1700),
                      side_args=('--side_correction_cm','2','--side_start_pwm','100','--side_full_pwm','200'))
        _, moves, _, events = self.exercise(**params, readonly=True)
        self.assertEqual(moves, [])
        ready = next(e['status'] for e in events if e['event']=='STATE' and e['status'].startswith('READY'))
        self.assertIn('MAX 28.80', ready)
        self.assertIn('EXEC 10.20', ready)
        self.assertIn('CENTER --', ready)
        _, _, summary, _ = self.exercise(**params, keep_pose=True)
        self.assertAlmostEqual(summary['latched_distance_cm'], 10.20)
        self.assertAlmostEqual(summary['max_depth_cm'], 28.80)
        self.assertIsNone(summary['center_execution_cm'])
        self.assertIsNone(summary['execution_reduction_cm'])

    def test_side_comparison_reports_final_commands_after_extension_and_cap(self):
        for z, center_cm, final_cm in ((.24, 5.75, 5.75), (.25, 8.375, 5.875), (.26, 10.5, 8.5)):
            with self.subTest(depth=z):
                _, _, summary, events = self.exercise(depth_preset=True, mapped=False, depth=z,
                    initial_pose=presets.observation_pose(1200), keep_pose=True)
                trigger, = [e for e in events if e['event']=='GRASP_TRIGGER']
                self.assertAlmostEqual(trigger['center_execution_cm'], center_cm)
                self.assertAlmostEqual(trigger['execution_reduction_cm'], center_cm-final_cm)
                self.assertAlmostEqual(summary['latched_distance_cm'], final_cm)
                self.assertAlmostEqual(summary['execution_reduction_cm'], center_cm-final_cm)
                ready = next(e['status'] for e in events if e['event']=='STATE' and e['status'].startswith('READY'))
                self.assertIn(f'CENTER {center_cm:.2f} EXEC {final_cm:.2f}', ready)
                self.assertIn('SIDE', ready[:93])

    def test_depth_state_keeps_voice_range_event_prefix(self):
        for z, category in ((.277, 'OUTSIDE'), (.25, 'EST')):
            _, _, _, events = self.exercise(depth_preset=True, mapped=False, depth=z, readonly=True)
            prefix = f'DEPTH {z*100:.1f} cm -> {category} '
            self.assertTrue(any(e['event']=='STATE' and e['status'].startswith(prefix) for e in events))

    def test_saturated_yaw_is_not_a_centered_bottle(self):
        for base, center in ((800, 333), (2400, 307)):
            _, moves, _, events = self.exercise(depth_preset=True, mapped=False, depth=.28,
                center=center, initial_pose=presets.observation_pose(base), keep_pose=True)
            self.assertEqual(moves, [])
            self.assertTrue(any(e['event']=='STATE' and 'yaw limit' in e['status'] for e in events))
            self.assertFalse(any(e['event']=='GRASP_TRIGGER' or
                                 (e['event']=='STATE' and e['status'].startswith('READY')) for e in events))

    def test_readonly_side_limit_must_leave_room_for_left_compensation(self):
        for base, can_grasp in ((2367, True), (2368, False)):
            _, moves, _, events = self.exercise(depth_preset=True, mapped=False, depth=.28,
                initial_pose=presets.observation_pose(base), readonly=True)
            self.assertEqual(moves, [])
            self.assertEqual(any(e['event']=='STATE' and e['status'].startswith('READY')
                                 for e in events), can_grasp)

    def test_depth_presets_invalid_or_outside_depth_cannot_grasp(self):
        for z in (0.,.16,.20,.2299,.2681,.274,.28,.30,.35,.6):
            with self.subTest(depth=z):
                _,moves,_,events=self.exercise(depth_preset=True,depth=z,mapped=False)
                self.assertEqual(moves,[])
                self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_depth_presets_wrong_pose_cannot_show_ready_readonly(self):
        _,moves,_,events=self.exercise(depth_preset=True,depth=.264,readonly=True,
                                      initial_pose=manual.NEAR,mapped=False)
        self.assertEqual(moves,[])
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' or
            (e['event']=='STATE' and e['status'].startswith('READY')) for e in events))

    def test_depth_presets_initialize_to_raised_before_observing(self):
        code,moves,summary,events=self.exercise(depth_preset=True,depth=.264,
                                               initial_pose=manual.NEAR,mapped=False)
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        self.assertEqual(moves[0],dict(enumerate(presets.OBSERVATION)))
        self.assertEqual(next(e['stage'] for e in events if e['event']=='STEP_START'),
                         'OBSERVE_RAISED_OPEN')
        self.assertEqual(summary['_test_lifecycle'][0]['duration_ms'],2500)
        self.assertEqual(summary['_test_lifecycle'][1]['kind'],'camera_start')
        self.assertLess(next(i for i,e in enumerate(events) if e['event']=='OBSERVATION_READY'),
                        next(i for i,e in enumerate(events) if e['event']=='CAMERA_STARTED'))

    def test_depth_presets_recorded_restore_readback_opens_camera_and_completes_mock_cycle(self):
        code,moves,summary,events=self.exercise(depth_preset=True,depth=.264,mapped=False,
            initial_pose=manual.NEAR,restore_readback=(1500,1903,1968,620,1500,1112))
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        self.assertEqual(summary['_test_lifecycle'][1]['kind'],'camera_start')
        self.assertEqual(sum(e.get('stage')=='CLOSE' and e['event']=='STEP_START' for e in events),1)

    def test_depth_presets_never_read_camera_or_infer_after_latch(self):
        code,moves,summary,events=self.exercise(depth_preset=True,depth=.237,mapped=False,
                                                post_trigger_camera_failure=True)
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        self.assertEqual(summary['execution_mode'],'latched_taught_plan_no_visual_feedback')
        self.assertEqual(summary['latched_estimated_distance_cm'],5.25)
        self.assertEqual(summary['latched_distance_cm'],5.75)
        self.assertIn('camera disconnected',summary['camera_cleanup_error'])
        self.assertEqual(sum(e['event']=='BLIND_GRASP_LATCHED' for e in events),1)
        self.assertEqual(summary['final_pwms'][5],1700)

    def test_depth_presets_operator_stop_still_cancels_latched_pending_plan(self):
        code,moves,summary,_=self.exercise(depth_preset=True,depth=.264,mapped=False,abort_latched=True)
        self.assertEqual(code,130)
        self.assertEqual(moves,[])
        self.assertEqual(summary['reason'],'operator_stop')

    def test_keep_current_verified_observation_does_not_repeat_restore_or_recenter(self):
        code,moves,summary,events=self.exercise(depth_preset=True,depth=.264,mapped=False,
            initial_pose=presets.observation_pose(1200),keep_pose=True)
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        self.assertEqual(moves[0],{0:1233})
        self.assertEqual(moves[1],dict(enumerate(manual.with_base(manual.SEARCH,1233))))
        stages=[e for e in events if e['event']=='STEP_START']
        self.assertEqual(sum(e['stage']=='YAW_COMPENSATE_OPEN' for e in stages),1)
        self.assertTrue(all(e['pwms'][0]==1233 for e in stages if e['stage']!='BASE_RECENTER_CLOSED'))
        self.assertFalse(any(e['event']=='STEP_START' and e['stage']=='OBSERVE_RAISED_OPEN' for e in events))

    def test_compensation_outside_direction_range_stops_before_any_grasp_motion(self):
        code,moves,summary,events=self.exercise(depth_preset=True,depth=.264,mapped=False,
            initial_pose=presets.observation_pose(2400),keep_pose=True)
        self.assertEqual(code,2)
        self.assertEqual(moves,[])
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_keep_current_wrong_pose_stops_without_motion_or_camera(self):
        code,moves,summary,_=self.exercise(depth_preset=True,depth=.264,mapped=False,
                                           initial_pose=manual.NEAR,keep_pose=True)
        self.assertEqual(code,2)
        self.assertEqual(moves,[])
        self.assertFalse(any(e['kind']=='camera_start' for e in summary['_test_lifecycle']))

    def test_depth_presets_outside_original_manual_tolerance_still_blocks_camera(self):
        code,moves,summary,_=self.exercise(depth_preset=True,depth=.264,mapped=False,
            initial_pose=manual.NEAR,restore_readback=(1500,1873,1968,620,1500,1112))
        self.assertEqual(code,2)
        self.assertEqual(len(moves),1)
        self.assertFalse(any(e['kind']=='camera_start' for e in summary['_test_lifecycle']))

    def test_depth_presets_startup_recenters_base_before_camera(self):
        code,moves,summary,_=self.exercise(depth_preset=True,depth=.264,mapped=False,
                                          initial_pose=presets.observation_pose(1200))
        self.assertEqual(code,0)
        self.assertEqual(moves[0],dict(enumerate(presets.OBSERVATION)))
        self.assertEqual(summary['_test_lifecycle'][1]['kind'],'camera_start')

    def test_depth_presets_restore_failure_does_not_open_camera_or_grasp(self):
        code,moves,summary,events=self.exercise(depth_preset=True,depth=.264,mapped=False,
                                               initial_pose=manual.NEAR,fail_at=1)
        self.assertEqual(code,2)
        self.assertEqual(len(moves),1)
        self.assertFalse(any(e['kind']=='camera_start' for e in summary['_test_lifecycle']))
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_depth_presets_declined_confirmation_opens_no_camera_and_sends_no_motion(self):
        code,moves,summary,_=self.exercise(depth_preset=True,depth=.264,mapped=False,
                                          initial_pose=manual.NEAR,confirmation='no')
        self.assertEqual(code,2)
        self.assertEqual(moves,[])
        self.assertFalse(any(e['kind']=='camera_start' for e in summary['_test_lifecycle']))

    def test_depth_presets_yaw_only_holds_raised_axes(self):
        _,moves,_,events=self.exercise(depth_preset=True,depth=.264,center=380,mapped=False)
        self.assertGreater(len(moves),0)
        self.assertTrue(all(set(move)=={0} for move in moves))
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_depth_presets_boundary_changes_reset_stationary_dwell(self):
        # A 2 mm crossing is inside the 4 mm stationary gate, but entering
        # the gap must reset dwell rather than accumulating in-range frames.
        for inside,outside in ((.231,.229),(.267,.269)):
            with self.subTest(inside=inside,outside=outside):
                _,moves,_,events=self.exercise(depth_preset=True,mapped=False,
                    depth_values=lambda n: inside if n%2 else outside)
                self.assertEqual(moves,[])
                self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_continuous_depth_noise_does_not_reset_dwell_and_latches_median(self):
        for left,right in ((.239,.241),(.249,.251),(.259,.261)):
            with self.subTest(depths=(left,right)):
                code,moves,summary,events=self.exercise(depth_preset=True,mapped=False,
                    depth_values=lambda n:left if n%2 else right,post_trigger_camera_failure=True)
                self.assertEqual(code,0)
                self.assertTrue(summary['ok'])
                trigger=next(e for e in events if e['event']=='GRASP_TRIGGER')
                locked_z=trigger['camera_depth_for_distance_m']
                expected=5.25 if locked_z<=.24 else 10.5 if locked_z>=.26 else 5.25+(locked_z-.24)/.02*5.25
                self.assertAlmostEqual(trigger['estimated_distance_cm'],expected)
                self.assertAlmostEqual(trigger['distance_cm'],min(expected+.5,10.5))
                self.assertAlmostEqual(summary['latched_distance_cm'],min(expected+.5,10.5))
                self.assertEqual(sum(e['event']=='BLIND_GRASP_LATCHED' for e in events),1)
                self.assertIn('camera disconnected',summary['camera_cleanup_error'])

    def test_continuous_distance_locks_median_instead_of_last_depth_outlier(self):
        code,moves,summary,events=self.exercise(depth_preset=True,mapped=False,
            depth_values=lambda n:.253 if n>=18 else .25)
        self.assertEqual(code,0)
        trigger=next(e for e in events if e['event']=='GRASP_TRIGGER')
        self.assertAlmostEqual(trigger['camera_depth_m'],.253)
        self.assertAlmostEqual(trigger['camera_depth_for_distance_m'],.25)
        self.assertAlmostEqual(summary['latched_estimated_distance_cm'],7.875)
        self.assertAlmostEqual(summary['latched_distance_cm'],8.375)
        close=next(e for e in events if e['event']=='STEP_START' and e['stage']=='CLOSE')
        knots=manual.load_knots(ROOT/'config/manual_distance_grasp.json')
        self.assertEqual(tuple(close['pwms']),manual.with_gripper(
            manual.with_base(manual.target_pose(8.375,knots),1533),1700))

    def test_original_input_mode_keeps_cycle_behavior(self):
        code,moves,summary,_=self.exercise(context_scale=1.)
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        self.assertEqual(moves[-1][5],1700)

    def test_out_of_reach_bottle_never_closes(self):
        _,moves,_,events=self.exercise(depth=.6)
        self.assertEqual(moves,[])
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_observation_recovers_after_loss_then_requires_a_new_stable_lock(self):
        code,_,summary,events=self.exercise(dropout=True)
        self.assertEqual(code,0)
        self.assertTrue(summary['ok'])
        self.assertTrue(any(e['event']=='TRACK_REACQUIRE' for e in events))
        triggers=[e for e in events if e['event']=='GRASP_TRIGGER']
        self.assertEqual(len(triggers),1)
        self.assertGreater(triggers[0]['monotonic_time'],103.)

    def test_uncalibrated_entry_can_only_yaw(self):
        _,moves,_,events=self.exercise(mapped=False,center=380)
        self.assertGreater(len(moves),0)
        self.assertTrue(all(set(move)=={0} for move in moves))
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_invalid_depth_entry_can_only_yaw(self):
        _,moves,_,events=self.exercise(depth=0,center=380)
        self.assertTrue(all(set(move)=={0} for move in moves))
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_lower_confidence_detection_can_face_but_cannot_grasp(self):
        _,moves,_,events=self.exercise(score=.3,center=380)
        self.assertGreater(len(moves),0)
        self.assertTrue(all(set(move)=={0} for move in moves))
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_readonly_actual_entry_never_moves_even_when_ready(self):
        code,moves,summary,events=self.exercise(readonly=True)
        self.assertEqual(code,0)
        self.assertEqual(moves,[])
        self.assertEqual(summary['motion_commands'],0)
        self.assertFalse(any(e['event']=='GRASP_TRIGGER' for e in events))

    def test_gtk_unsupported_visible_keeps_resizable_window_open(self):
        spec=importlib.util.spec_from_file_location('visual_window_test',ROOT/'tools/visual_manual_grasp.py')
        entry=importlib.util.module_from_spec(spec);spec.loader.exec_module(entry)
        cv=SimpleNamespace(WND_PROP_VISIBLE=4,WND_PROP_AUTOSIZE=1,error=RuntimeError,
                           getWindowProperty=mock.Mock(side_effect=[-1,0]))
        self.assertFalse(entry.window_closed(cv,'window'))
        cv.getWindowProperty.side_effect=[-1,-1]
        self.assertTrue(entry.window_closed(cv,'window'))


class DetectionStatusTests(unittest.TestCase):
    def setUp(self):
        spec=importlib.util.spec_from_file_location('visual_status_test',ROOT/'tools/visual_manual_grasp.py')
        self.entry=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.entry)
        self.box=BBox(280,130,340,330,.9,'bottle')
        self.tracked=SimpleNamespace(bbox=self.box,motion_allowed=True,reason='fresh target')

    def status(self, boxes=None, fresh=True):
        return self.entry.detection_status([self.box] if boxes is None else boxes,
            self.tracked,fresh,(480,640,3),'no reach profile')

    def test_no_bottle_only_when_detector_has_no_accepted_bottle(self):
        self.assertEqual(self.status([]),'NO BOTTLE')

    def test_detected_but_lost_or_ambiguous_lock_does_not_say_no_bottle(self):
        self.tracked.bbox=None;self.tracked.motion_allowed=False
        for reason in ('ambiguous target','stale frame','target association failed'):
            self.tracked.reason=reason
            self.assertIn('BOTTLE DETECTED',self.status())
            self.assertIn(reason,self.status())

    def test_unstable_identity_is_labeled_locking(self):
        self.tracked.motion_allowed=False
        self.assertIn('LOCKING BOTTLE',self.status())

    def test_clipped_bottle_is_recognized_but_does_not_create_new_distance(self):
        self.tracked.bbox=replace(self.box,y1=1)
        self.assertIn('PARTIAL BOTTLE',self.status())
        self.assertIn('recognized',self.status())
        self.assertIn('distance not locked',self.status())

    def test_stale_image_and_missing_mapping_are_separate_states(self):
        self.assertIn('stale frame',self.status(fresh=False))
        self.assertIn('no reach profile',self.status())


if __name__=='__main__':
    unittest.main()
