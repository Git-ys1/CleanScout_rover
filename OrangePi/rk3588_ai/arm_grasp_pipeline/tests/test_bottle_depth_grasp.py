"""Existing bottle workflow, with no hardware access and no tracking changes."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from dataclasses import replace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT/'tools'))
from arm_grasp_pipeline.arm_motion import ArmMotion, MotionResult
from arm_grasp_pipeline.grasp_planner import GraspConfig, plan_lift
from arm_grasp_pipeline.bottle_demo import (
    BottleDemoConfig, BottleDemoStop, BottleDemoVision, BottleGraspDemo,
    RGBIdentityGuard, VisionSample, require_safe_close,
)
from arm_grasp_pipeline.geometry import CameraIntrinsics, FrameTransforms, invert_transform, transform_point
from arm_grasp_pipeline.grasp_state_machine import JsonlGraspLogger
from arm_grasp_pipeline.official_kinematics import OfficialArmKinematics
from arm_grasp_pipeline.realsense_source import RealSenseFrame
from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot, SerialServoArmAdapter
from arm_grasp_pipeline.target_depth import BBox, DepthObservation

spec = importlib.util.spec_from_file_location('bottle_depth_runtime', ROOT/'tools/bottle_depth_grasp.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class DemoScene:
    """Synthetic small-FOV-scale scene: logic/kinematics evidence, not a physical D435 test."""
    def __init__(self, arm, frames, *, no_depth=False, unstable=False):
        self.arm, self.frames = arm, frames
        self.no_depth, self.unstable = no_depth, unstable
        self.target = np.array([.3341, .0056, .1031])
        self.calls, self.near_holes = [], 0
        self.attachment = None
        self.intrinsics = CameraIntrinsics(10., 10., 320., 240.)

    def sample(self, after):
        snapshot = self.arm.get_actual_pwm_snapshot()
        wrist = self.arm.kin.forward_wrist_matrix_from_pwm(snapshot.ordered(range(4)))
        camera = self.frames.base_camera(wrist)
        tcp = self.frames.base_tcp(wrist, 'closed')
        target = self.target.copy()
        if snapshot.pwms[5] == 2000:
            if self.attachment is None:
                self.attachment = np.linalg.inv(tcp) @ np.r_[target, 1.]
            target = (tcp @ self.attachment)[:3]
        target[2] -= .04  # Undo the configured grasp-height correction before rendering.
        ray = target-camera[:3, 3]
        ray /= np.linalg.norm(ray)
        surface = target-ray*.032
        point = transform_point(invert_transform(camera), surface)
        if self.unstable and len(self.calls) >= 3:
            point[2] += .07
        u = 320.+10.*point[0]/point[2]
        v = 240.+10.*point[1]/point[2]
        bbox = BBox(u-20, v-30, u+20, v+30, .95, 'bottle')
        stamp = max(time.monotonic(), after)+.002
        valid = not self.no_depth and point[2] >= .17
        self.near_holes += not valid
        depth = DepthObservation(depth_m=float(point[2]) if valid else None,
            valid_count=100 if valid else 0, valid_ratio=1. if valid else 0.,
            median_m=float(point[2]), mad_m=0., iqr_m=0., near_percentile_m=float(point[2]),
            roi=(0, 0, 20, 20), quality_ok=valid, mode='synthetic',
            pixel_xy=(float(u), float(v)),
            reason='' if valid else 'near depth unavailable')
        frame = RealSenseFrame(np.zeros((480, 640), np.float32), self.intrinsics,
            color_bgr=np.zeros((480, 640, 3), np.uint8), color_intrinsics=self.intrinsics,
            monotonic_timestamp=stamp, device_timestamp_ms=stamp*1000, depth_aligned_to_color=True)
        self.calls.append((after, stamp, snapshot.ordered()))
        return VisionSample(frame, bbox, depth, 1.)

    def read_initial(self, after):
        return self.sample(after)

    def read_guarded(self, after, guard):
        sample = self.sample(after)
        guard.associate([sample.bbox], .25)
        return sample


class BottleDepthGraspTests(unittest.TestCase):
    def parts(self, **scene_kwargs):
        config = runtime.runtime_config(json.loads((ROOT/'config/arm_grasp_default.json').read_text()))
        frames = FrameTransforms.from_config(config)
        kin = OfficialArmKinematics.from_config(config['kinematics'], config['joint_pwm_calibration'])
        adapter = SerialServoArmAdapter(dry_run=True, initial_pwms=config['demo_grasp']['prepare_pose_pwms'])
        arm = runtime.PreviewArm(adapter, kin, frames=frames,
            servo_pwm_limits=config['grasp']['servo_pwm_limits'])
        self.addCleanup(arm.finish)
        scene = DemoScene(arm, frames, **scene_kwargs)
        logger = JsonlGraspLogger()
        controller = BottleGraspDemo(arm, frames, config, scene, logger,
            prepare_pose=False, acquisition_scan=False, depth_lock_frames=2,
            preflight_profile=True)
        return config, arm, scene, logger, controller

    def test_complete_mock_reuses_real_planners_and_marks_rgb_lift_as_candidate(self):
        _, arm, scene, logger, controller = self.parts()
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.verification, 'rgb_attachment_candidate_after_15mm_lift')
        labels = [row.get('motion_label') for row in logger.records]
        self.assertNotIn('PREPARE_TABLE_VIEW', labels)
        self.assertNotIn('TARGET_ACQUIRE_SCAN', labels)
        self.assertNotIn('FULL_LIFT', labels)
        self.assertIn('CLOSE', labels)
        self.assertIn('VERIFY_LIFT_15MM', labels)
        self.assertGreater(scene.near_holes, 0)
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 2000)
        self.assertIsNone(arm.adapter._ser)
        self.assertTrue(all(stamp > after for after, stamp, _ in scene.calls))

    def test_approach_finishes_without_insertion_close_or_lift(self):
        _, arm, _, logger, controller = self.parts()
        controller.max_stage, controller.approach_only = 'approach', True
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.stage, 'APPROACH_READY')
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 1112)
        labels = [row.get('motion_label') for row in logger.records]
        self.assertNotIn('CLOSE', labels)
        self.assertNotIn('VERIFY_LIFT_15MM', labels)
        self.assertNotIn('FINAL_HORIZONTAL_6MM_TO_GRASP_CENTER', labels)

    def test_close_and_hold_runs_complete_approach_without_any_lift(self):
        config, arm, _, logger, controller = self.parts()
        controller.max_stage, controller.approach_only = 'close', False
        controller.test_close_pwm = 2000
        original = json.dumps(config, sort_keys=True)
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.verification, 'close_command_confirmed_grasp_unverified')
        labels = [row.get('motion_label') for row in logger.records]
        self.assertIn('FINAL_HORIZONTAL_6MM_TO_GRASP_CENTER', labels)
        self.assertIn('CLOSE', labels)
        self.assertNotIn('VERIFY_LIFT_15MM', labels)
        self.assertNotIn('FULL_LIFT', labels)
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 2000)
        self.assertEqual(json.dumps(config, sort_keys=True), original)
        self.assertIsNone(arm.adapter._ser)

    def test_trial_does_not_calibrate_and_accepts_only_existing_bounded_candidate(self):
        config, _, _, _, _ = self.parts()
        config['grasp'].pop('gripper_open_calibrated', None)
        config['grasp'].pop('gripper_close_calibrated', None)
        original = json.dumps(config, sort_keys=True)
        require_safe_close(config, test_close_pwm=2000)
        self.assertEqual(json.dumps(config, sort_keys=True), original)
        with self.assertRaisesRegex(BottleDemoStop, 'not been calibrated'):
            require_safe_close(config)
        with self.assertRaisesRegex(BottleDemoStop, 'existing close candidate'):
            require_safe_close(config, test_close_pwm=1900)
        config['grasp']['gripper_close_pwm'] = config['demo_grasp']['gripper_close_pwm'] = 2300
        with self.assertRaisesRegex(BottleDemoStop, 'outside Servo005'):
            require_safe_close(config, test_close_pwm=2300)

    def test_trial_cannot_authorise_lift_or_readonly_hardware(self):
        for stage, extra in [('lift', []), ('close', ['--observe_only'])]:
            with mock.patch.object(SerialServoArmAdapter, 'connect') as connect, \
                 mock.patch.object(runtime, 'D435Source') as camera:
                with self.assertRaisesRegex(ValueError, 'requires --max_stage close'):
                    runtime.main(['--max_stage', stage, '--test_close_pwm', '2000',
                                  '--dry_run', 'false', '--enable_arm', '--check_config'] + extra)
            connect.assert_not_called()
            camera.assert_not_called()
        _, arm, _, logger, _ = self.parts()
        with self.assertRaisesRegex(ValueError, 'close-and-hold'):
            BottleGraspDemo(arm, None, runtime.runtime_config(json.loads(
                (ROOT/'config/arm_grasp_default.json').read_text())), None, logger,
                max_stage='lift', test_close_pwm=2000)

    def test_invalid_final_insertion_is_rejected_before_first_pregrasp(self):
        _, arm, _, _, controller = self.parts()
        controller.max_stage, controller.approach_only = 'close', False
        with mock.patch('arm_grasp_pipeline.bottle_demo.plan_final_insertion',
                        side_effect=ValueError('unreachable final insertion')), \
             mock.patch.object(arm, 'execute_assignments') as move:
            result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('final insertion preflight failed', result.reason)
        move.assert_not_called()

    def tracking_parts(self, *, no_depth=False, pixel_offset=0., no_bottle=False):
        config, arm, scene, logger, _ = self.parts(no_depth=no_depth)
        camera, detector = mock.Mock(), mock.Mock()
        rendered = [None]
        def capture(after, **kwargs):
            sample = scene.sample(after)
            # Let the independent tracking IO worker finish and give the
            # synthetic future capture timestamp time to pass.
            time.sleep(.004)
            # Windows monotonic() can tick more slowly than the simulated
            # camera. Do not deliver the frame before its capture time.
            deadline = time.perf_counter() + 1.
            while time.monotonic() < sample.frame.monotonic_timestamp:
                if time.perf_counter() >= deadline:
                    self.fail("simulated camera clock failed to advance")
                time.sleep(.001)
            rendered[0] = sample.bbox
            if pixel_offset:
                bias = pixel_offset + (arm.adapter._dry_run_pwms[0]-1500)/.3
                rendered[0] = replace(sample.bbox, x1=sample.bbox.x1+bias,
                                      x2=sample.bbox.x2+bias)
            sample.frame.depth_m[:] = sample.depth.depth_m or 0.
            sample.frame.arrival_monotonic_timestamp = time.monotonic()
            return sample.frame
        camera.read_fresh_after.side_effect = capture
        detector.infer.side_effect = lambda color: ([] if no_bottle else [rendered[0]], 1.)
        vision = BottleDemoVision(camera, detector, config,
            BottleDemoConfig.from_mapping(config['demo_grasp']), .25, require_complete_bbox=True)
        preview = SimpleNamespace(context={}, observe=mock.Mock())
        live = runtime.GraspTrackingSource(vision, config, preview)
        controller = runtime.TrackingBottleGraspDemo(arm, FrameTransforms.from_config(config),
            config, vision, logger, tracking_live=live, prepare_pose=False,
            acquisition_scan=False, depth_lock_frames=2, preflight_profile=True)
        return arm, scene, logger, live, controller

    def test_shared_camera_tracking_to_depth_to_full_mock_grasp(self):
        arm, _, logger, live, controller = self.tracking_parts()
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        events = [row.get('event') for row in logger.records]
        self.assertLess(events.index('tracking_started'), events.index('tracking_handover'))
        self.assertLess(events.index('tracking_handover'), events.index('valid_depth_lock'))
        self.assertLess(events.index('far_depth_stable'), events.index('profile_preflight_ok'))
        handover = next(row for row in logger.records if row.get('event') == 'tracking_handover')
        first_lock = next(row for row in logger.records if row.get('event') == 'valid_depth_lock')
        self.assertGreater(first_lock['monotonic_time'], handover['monotonic_time'])
        self.assertGreaterEqual(handover['stable_frames'], 2)
        self.assertEqual(live.tracker.target_class, 'bottle')
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 2000)
        self.assertIsNone(arm.adapter._ser)

    def test_same_locked_bottle_can_become_cup_during_full_mock_grasp(self):
        arm, _, logger, live, controller = self.tracking_parts()
        initial_shoulder = arm.adapter._dry_run_pwms[1]
        infer = live.detector.infer.side_effect
        def close_up(color):
            boxes, ms = infer(color)
            if arm.adapter._dry_run_pwms[1] != initial_shoulder:
                boxes = [replace(box, cls='cup') for box in boxes]
            return boxes, ms
        live.detector.infer.side_effect = close_up
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(live.tracker.target_class, 'bottle')
        self.assertEqual(controller.config['demo_grasp']['target_class_aliases'], ['bottle'])
        self.assertEqual(controller.handover_guard.last_bbox.cls, 'cup')
        self.assertTrue(any(row.get('motion_label') == 'CLOSE' for row in logger.records))
        self.assertIsNone(arm.adapter._ser)

    def test_far_cup_cannot_replace_bottle_before_pregrasp(self):
        arm, _, _, live, controller = self.tracking_parts()
        controller._center()
        box = replace(live.last_observation.bbox, cls='cup')
        live.detector.infer.side_effect = lambda color: ([box], 1.)
        with mock.patch.object(arm, 'execute_assignments') as move:
            with self.assertRaisesRegex(BottleDemoStop, 'RGB target lost'):
                controller._snapshot_then_initial_sample()
        move.assert_not_called()
        self.assertEqual(controller.handover_guard.aliases, ('bottle',))

    def test_motion_preview_keeps_identity_through_gradual_size_change(self):
        config, _, _, _, _ = self.parts()
        frame = RealSenseFrame(np.full((480, 640), .3, np.float32),
            CameraIntrinsics(600., 600., 320., 240.),
            color_bgr=np.zeros((480, 640, 3), np.uint8),
            color_intrinsics=CameraIntrinsics(600., 600., 320., 240.),
            monotonic_timestamp=time.monotonic(), depth_aligned_to_color=True)
        source, detector = mock.Mock(), mock.Mock()
        source.read_fresh_after.return_value = frame
        vision = BottleDemoVision(source, detector, config,
            BottleDemoConfig.from_mapping(config['demo_grasp']), .25, require_complete_bbox=True)
        initial = BBox(300, 200, 340, 280, .95, 'bottle')
        guard = RGBIdentityGuard(['bottle', 'cup'], 120., 2.2, initial)
        for width, height in ((55, 105), (75, 140), (100, 190)):
            box = BBox(320-width/2, 240-height/2, 320+width/2, 240+height/2, .95, 'cup')
            detector.infer.return_value = ([box], 1.)
            sample = runtime.read_preview(vision, 0., initial, guard)
            self.assertEqual(sample.bbox, box)
            self.assertEqual(guard.last_bbox, box)
        # The old pre-move box would reject this valid gradual enlargement.
        stale_guard = RGBIdentityGuard(['bottle', 'cup'], 120., 2.2, initial)
        with self.assertRaises(BottleDemoStop):
            stale_guard.associate([box], .25)
        other_cup = replace(box, x1=box.x1+200, x2=box.x2+200)
        detector.infer.return_value = ([other_cup], 1.)
        with self.assertRaises(BottleDemoStop):
            runtime.read_preview(vision, 0., initial, guard)
        self.assertEqual(guard.last_bbox, box)

    def test_existing_streaming_tracker_corrects_before_handover(self):
        arm, _, logger, live, controller = self.tracking_parts(pixel_offset=90.)
        controller.max_stage = 'center'
        arm.pump = mock.Mock(side_effect=AssertionError('another camera reader during tracking'))
        controller._center()
        self.assertIsNotNone(controller.handover_guard)
        writes = [row for row in logger.records if row.get('event') == 'TRACK_STREAM_WRITE']
        self.assertTrue(writes)
        self.assertTrue(any(row.get('event') == 'TRACK_STREAM_FINAL' for row in logger.records))
        arm.pump.assert_not_called()
        arm.pump = None
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 1112)
        self.assertGreater(controller.last_motion_end, live.last_observation.acquired_monotonic)
        self.assertFalse(any(row.get('motion_label') for row in logger.records))
        live.preview.observe.assert_called()

    def test_tracking_alignment_without_depth_never_starts_approach(self):
        _, _, logger, _, controller = self.tracking_parts(no_depth=True)
        result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('far aligned depth rejected', result.reason)
        self.assertTrue(any(row.get('event') == 'tracking_handover' for row in logger.records))
        self.assertFalse(any(row.get('motion_label') for row in logger.records))

    def test_absent_bottle_tracking_timeout_never_hands_over(self):
        arm, _, logger, _, controller = self.tracking_parts(no_bottle=True)
        controller.demo = replace(controller.demo, centering_timeout_s=.05)
        with mock.patch.object(arm, 'stream_tracking_assignments') as stream, \
             mock.patch.object(arm, 'execute_assignments') as move:
            result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('stable alignment', result.reason)
        stream.assert_not_called()
        move.assert_not_called()
        self.assertFalse(any(row.get('event') == 'tracking_handover' for row in logger.records))

    def test_handover_cannot_select_a_new_bottle_or_reuse_old_frame(self):
        arm, _, _, live, controller = self.tracking_parts()
        controller._center()
        controller.stage = 'FAR_DEPTH_LOCK'
        scene = DemoScene(arm, controller.frames)
        def switched(after, guard):
            self.assertGreaterEqual(after, controller.last_motion_end)
            self.assertGreater(after, live.last_observation.acquired_monotonic)
            sample = scene.sample(after)
            guard.associate([replace(sample.bbox, x1=0, x2=20, y1=0, y2=20)], .25)
            return sample
        controller.vision.read_guarded = mock.Mock(side_effect=switched)
        controller.vision.read_initial = mock.Mock(side_effect=AssertionError('no new acquisition'))
        with self.assertRaisesRegex(BottleDemoStop, 'switched/lost'):
            controller._snapshot_then_initial_sample()
        controller.vision.read_initial.assert_not_called()

    def test_bottle_moving_out_of_center_during_handover_stops_depth_lock(self):
        arm, _, _, _, controller = self.tracking_parts()
        controller._center()
        controller.stage = 'FAR_DEPTH_LOCK'
        sample = DemoScene(arm, controller.frames).sample(controller.last_motion_end)
        sample = replace(sample, bbox=replace(sample.bbox, x1=400, x2=440))
        with mock.patch.object(controller.vision, 'read_guarded', return_value=sample) as read:
            with self.assertRaisesRegex(BottleDemoStop, 'out of alignment'):
                controller._snapshot_then_initial_sample()
        self.assertEqual(read.call_count, 12)

    def test_one_handover_box_shift_waits_for_fresh_aligned_same_identity(self):
        arm, _, logger, _, controller = self.tracking_parts()
        controller._center()
        controller.stage = 'FAR_DEPTH_LOCK'
        sample = DemoScene(arm, controller.frames).sample(controller.last_motion_end)
        shifted = replace(sample, bbox=replace(sample.bbox, x1=400, x2=440))
        restored = replace(sample, frame=replace(sample.frame,
            monotonic_timestamp=sample.frame.monotonic_timestamp+.01,
            arrival_monotonic_timestamp=sample.frame.monotonic_timestamp+.01))
        restored2 = replace(sample, frame=replace(sample.frame,
            monotonic_timestamp=sample.frame.monotonic_timestamp+.02,
            arrival_monotonic_timestamp=sample.frame.monotonic_timestamp+.02))
        with mock.patch.object(controller.vision, 'read_guarded',
                               side_effect=[shifted, restored, restored2]) as read, \
             mock.patch.object(arm, 'execute_assignments') as move:
            _, accepted = controller._snapshot_then_initial_sample()
        self.assertIs(accepted, restored2)
        self.assertEqual(read.call_count, 3)
        self.assertGreater(read.call_args_list[2].args[0], read.call_args_list[1].args[0])
        self.assertTrue(any(r.get('event') == 'handover_wait_alignment' for r in logger.records))
        move.assert_not_called()

    def test_failed_final_tracking_readback_prevents_depth_handover(self):
        arm, _, logger, _, controller = self.tracking_parts()
        with mock.patch.object(runtime, 'run_visual_tracking',
                               side_effect=RuntimeError('final tracking target PRAD mismatch')):
            with self.assertRaisesRegex(RuntimeError, 'PRAD mismatch'):
                controller._center()
        self.assertIsNone(controller.handover_guard)
        self.assertFalse(any(row.get('event') == 'tracking_handover' for row in logger.records))
        self.assertIsNone(arm.pump)

    def test_operator_stop_in_tracking_never_enters_depth_or_approach(self):
        arm, _, logger, live, controller = self.tracking_parts()
        live.preview.observe.side_effect = KeyboardInterrupt('operator stopped grasp')
        with mock.patch.object(arm, 'execute_assignments') as move:
            with self.assertRaises(KeyboardInterrupt):
                controller.run()
        move.assert_not_called()
        self.assertIsNone(controller.handover_guard)
        self.assertFalse(any(row.get('event') == 'valid_depth_lock' for row in logger.records))

    def test_centering_ready_counts_controller_frames_not_repeated_polls(self):
        box = BBox(300, 220, 340, 260, .9, 'bottle')
        live = SimpleNamespace(last_observation=SimpleNamespace(bbox=box, track_id=1,
            image_shape_hw=(480, 640), acquired_monotonic=time.monotonic()),
            debug_context=dict(phase='ALIGNED - continue following', iterations=1, motion_held=False),
            tracker=SimpleNamespace(last_result=SimpleNamespace(motion_allowed=True)))
        ready = runtime.CenteringReady(live, 2, 18.)
        self.assertFalse(ready.is_set())
        self.assertFalse(ready.is_set())
        live.tracker.last_result.motion_allowed = False
        self.assertFalse(ready.is_set())
        live.tracker.last_result.motion_allowed = True
        live.debug_context['iterations'] = 2
        self.assertFalse(ready.is_set())
        live.debug_context['iterations'] = 3
        self.assertTrue(ready.is_set())

    def test_invalid_far_depth_cannot_authorise_pregrasp_or_close(self):
        _, _, _, logger, controller = self.parts(no_depth=True)
        result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('far aligned depth rejected', result.reason)
        self.assertFalse(any(row.get('motion_label') for row in logger.records))

    def test_later_unreachable_pose_stops_before_first_pregrasp_motion(self):
        _, arm, scene, logger, controller = self.parts()
        scene.target = np.array([.326910794, -.045871103, .072513883])
        controller.max_stage, controller.approach_only = 'approach', True
        with mock.patch.object(arm, 'execute_assignments',
                               side_effect=AssertionError('must not move')) as move:
            result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('profile preflight failed at step 3', result.reason)
        move.assert_not_called()
        self.assertFalse(any(row.get('motion_label') for row in logger.records))

    def test_unreachable_first_pregrasp_stops_without_motion(self):
        _, arm, scene, _, controller = self.parts()
        scene.target = np.array([.226811541, -.000863494, .053151780])
        controller.max_stage = 'pregrasp'
        with mock.patch.object(arm, 'execute_assignments',
                               side_effect=AssertionError('must not move')) as move:
            result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('profile preflight failed at step 0', result.reason)
        move.assert_not_called()

    def test_pregrasp_only_checks_and_executes_authorised_first_pose(self):
        _, arm, scene, logger, controller = self.parts()
        scene.target = np.array([.326910794, -.045871103, .072513883])
        controller.max_stage = 'pregrasp'
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        labels = [row.get('motion_label') for row in logger.records
                  if row.get('motion_label')]
        self.assertEqual(labels, ['OBSERVABLE_PREGRASP'])
        plans = [row for row in logger.records if row['event'] == 'profile_preflight_ok']
        self.assertEqual(len(plans[0]['planned_steps']), 1)
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 1112)

    def test_unstable_two_frame_far_lock_stops_before_pregrasp(self):
        _, _, _, logger, controller = self.parts(unstable=True)
        result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('far depth lock unstable', result.reason)
        self.assertFalse(any(row.get('motion_label') for row in logger.records))

    def test_absent_bottle_does_not_trigger_old_acquisition_scan(self):
        _, _, scene, logger, controller = self.parts()
        scene.read_initial = mock.Mock(side_effect=BottleDemoStop('target did not become RGB-stable'))
        result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('acquisition scan disabled', result.reason)
        self.assertFalse(any(row.get('motion_label') for row in logger.records))

    def test_real_unmeasured_close_refused_before_any_query_or_command(self):
        _, arm, _, _, controller = self.parts()
        arm.adapter.dry_run = False
        with mock.patch.object(arm, 'get_actual_pwm_snapshot') as query, \
             mock.patch.object(arm, 'execute_assignments') as write:
            result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('not been calibrated', result.reason)
        query.assert_not_called()
        write.assert_not_called()

    def test_direct_real_close_boundary_still_checks_calibration(self):
        _, arm, _, _, controller = self.parts()
        arm.adapter.dry_run = False
        with mock.patch.object(arm, 'get_actual_pwm_snapshot') as query:
            with self.assertRaisesRegex(BottleDemoStop, 'not been calibrated'):
                controller._close_and_verify(None, None)
        query.assert_not_called()

    def test_grasp_runtime_does_not_mutate_disk_config_or_allow_cup(self):
        original = json.loads((ROOT/'config/arm_grasp_default.json').read_text())
        before = json.dumps(original, sort_keys=True)
        config = runtime.runtime_config(original)
        self.assertEqual(before, json.dumps(original, sort_keys=True))
        self.assertEqual(config['demo_grasp']['target_class_aliases'], ['bottle'])
        self.assertFalse(config['demo_grasp']['full_lift_enabled'])
        for key in ('hand_eye', 'tool_tcp', 'grasp', 'joint_pwm_calibration'):
            self.assertEqual(config[key], original[key])
        self.assertEqual(config['serial'], original['serial'])

    def test_height_mismatch_is_checked_before_vision_acquisition(self):
        config, _, _, _, _ = self.parts()
        config['grasp_compensation']['grasp_height_offset_m'] = .06
        with self.assertRaisesRegex(ValueError, 'grasp_height_offset_m'):
            BottleDemoVision(None, None, config, BottleDemoConfig.from_mapping(config['demo_grasp']), .25)

    def center_depth_scene(self, center_valid=True):
        config, arm, _, logger, controller = self.parts()
        depth = np.zeros((480, 640), np.float32)
        if center_valid:
            depth[70:370, 250:350] = .342
        depth[70:160, 250:350] = .301  # Closer cap: measured depth is not interchangeable.
        intrinsics = CameraIntrinsics(600., 600., 320., 240.)
        frame = RealSenseFrame(depth, intrinsics,
            color_bgr=np.zeros((480, 640, 3), np.uint8), color_intrinsics=intrinsics,
            monotonic_timestamp=time.monotonic(), depth_aligned_to_color=True)
        bbox = BBox(250, 70, 350, 370, .95, 'bottle')
        source, detector = mock.Mock(), mock.Mock()
        source.read_fresh_after.return_value = frame
        detector.infer.return_value = ([bbox], 1.)
        vision = BottleDemoVision(source, detector, config,
            BottleDemoConfig.from_mapping(config['demo_grasp']), .25)
        return vision.read_initial(0.), arm, controller

    def test_grasp_depth_uses_center_region_with_center_projection_not_closer_cap(self):
        sample, _, _ = self.center_depth_scene()
        self.assertTrue(sample.depth.ok, sample.depth.reason)
        self.assertEqual(sample.depth.pixel_xy, sample.bbox.center)
        self.assertAlmostEqual(sample.depth.depth_m, .342, places=6)

    def test_valid_cap_depth_cannot_replace_missing_center_depth(self):
        sample, arm, controller = self.center_depth_scene(center_valid=False)
        self.assertFalse(sample.depth.ok)
        with self.assertRaisesRegex(BottleDemoStop, 'far aligned depth rejected'):
            controller._target_lock(arm.get_actual_pwm_snapshot(), sample)

    def partial_bottle_vision(self, *, enabled=True):
        config, arm, _, _, controller = self.parts()
        frame = RealSenseFrame(np.full((480, 640), .213, np.float32),
            CameraIntrinsics(600., 600., 320., 240.),
            color_bgr=np.zeros((480, 640, 3), np.uint8),
            color_intrinsics=CameraIntrinsics(600., 600., 320., 240.),
            depth_aligned_to_color=True)
        # Actual post-power image: bottle base below the bottom image edge.
        bbox = BBox(250, 160, 411, 478, .9, 'bottle')
        source, detector, observer = mock.Mock(), mock.Mock(), mock.Mock()
        source.read_fresh_after.return_value = frame
        detector.infer.return_value = ([bbox], 1.)
        vision = BottleDemoVision(source, detector, config,
            BottleDemoConfig.from_mapping(config['demo_grasp']), .25,
            observer=observer, require_complete_bbox=enabled)
        return vision, bbox, observer, arm, controller

    def test_partial_bottle_far_depth_cannot_authorise_grasp_coordinates(self):
        vision, _, observer, arm, controller = self.partial_bottle_vision()
        sample = vision.read_initial(0.)
        self.assertFalse(sample.depth.ok)
        self.assertIsNone(sample.depth.depth_m)
        self.assertIn('partial bottle', sample.depth.reason)
        self.assertGreater(sample.depth.valid_count, 0)
        self.assertFalse(observer.call_args.args[3].ok)
        with self.assertRaisesRegex(BottleDemoStop, 'partial bottle'):
            controller._target_lock(arm.get_actual_pwm_snapshot(), sample)

    def test_partial_bottle_near_depth_preserves_rgb_guard_without_refresh(self):
        vision, box, _, _, _ = self.partial_bottle_vision()
        guard = RGBIdentityGuard(['bottle'], 220, 3., box)
        sample = vision.read_guarded(0., guard)
        self.assertEqual(sample.bbox, box)
        self.assertEqual(guard.last_bbox, box)
        self.assertFalse(sample.depth.ok)
        self.assertIsNone(sample.depth.depth_m)  # Existing near fallback retains the valid far lock.

    def test_complete_bottle_retains_valid_depth_in_grasp_mode(self):
        vision, box, _, _, _ = self.partial_bottle_vision()
        box = replace(box, y2=440)
        vision.detector.infer.return_value = ([box], 1.)
        sample = vision.read_initial(0.)
        self.assertTrue(sample.depth.ok, sample.depth.reason)
        self.assertAlmostEqual(sample.depth.depth_m, .213, places=6)

    def test_old_vision_default_keeps_original_partial_bbox_behavior(self):
        vision, _, _, _, _ = self.partial_bottle_vision(enabled=False)
        sample = vision.read_initial(0.)
        self.assertTrue(sample.depth.ok, sample.depth.reason)

    def test_loose_pwm_arrival_cannot_authorise_next_grasp_step(self):
        config, original, _, _, _ = self.parts()
        frames = FrameTransforms.from_config(config)
        arm = runtime.PreviewArm(original.adapter, original.kin, frames=frames,
            servo_pwm_limits=config['grasp']['servo_pwm_limits'])
        self.addCleanup(arm.finish)
        before = [1513, 1201, 2464, 1706, 1500, 1112]
        current = frames.base_tcp(arm.kin.forward_wrist_matrix_from_pwm(before[:4]), 'closed')
        step = plan_lift(current, .04, frames.T_wrist_tcp_closed, arm.kin,
            GraspConfig.from_mapping(config['grasp']), before, duration_ms=5000)
        # Actual recorded PRAD: within the old 40 PWM gate, but about 20 mm short.
        after = [1513, 1295, 2357, 1497, 1500, 1112]
        self.assertLessEqual(max(abs(a-b) for a, b in zip(after, step.servo_pwms)), 40)
        snapshot = PWMReadbackSnapshot(dict(enumerate(after)), time.monotonic(), 1, True)
        result = MotionResult(ok=True, ik=step.ik, readback_reached=True,
            readback_snapshot=snapshot, simulated=True)
        with mock.patch.object(ArmMotion, 'execute_assignments', return_value=result) as send:
            outcome = arm.execute_assignments(dict(enumerate(step.servo_pwms)), 5000, ik=step.ik)
        self.assertFalse(outcome.ok)
        self.assertIn('TCP arrival error', outcome.reason)
        self.assertIn('hold without resend', outcome.reason)
        send.assert_called_once()
        self.assertIsNone(arm.adapter._ser)

    def test_grasp_arrival_accepts_quantised_target_feedback(self):
        config, original, _, _, _ = self.parts()
        frames = FrameTransforms.from_config(config)
        arm = runtime.PreviewArm(original.adapter, original.kin, frames=frames,
            servo_pwm_limits=config['grasp']['servo_pwm_limits'])
        self.addCleanup(arm.finish)
        before = [1513, 1201, 2464, 1706, 1500, 1112]
        current = frames.base_tcp(arm.kin.forward_wrist_matrix_from_pwm(before[:4]), 'closed')
        step = plan_lift(current, .04, frames.T_wrist_tcp_closed, arm.kin,
            GraspConfig.from_mapping(config['grasp']), before, duration_ms=5000)
        result = arm.execute_assignments(dict(enumerate(step.servo_pwms)), 5000, ik=step.ik)
        self.assertTrue(result.ok, result.reason)
        self.assertIsNone(arm.adapter._ser)

    def test_pregrasp_small_yaw_uses_proven_short_duration_with_slow_arm(self):
        adapter = runtime.GraspSerialAdapter(dry_run=True,
            initial_pwms=[1438, 1907, 1968, 745, 1500, 1112])
        adapter.read_required_pwms()
        target = [1412, 1388, 2056, 1214, 1500, 1112]
        command = adapter.pack_partial_pwm_command(dict(enumerate(target)), 5000)
        self.assertEqual(command,
            '{#000P1412T0400!#001P1388T5000!#002P2056T5000!'
            '#003P1214T5000!#004P1500T5000!#005P1112T5000!}')
        self.assertIsNone(adapter._ser)

    def test_pregrasp_large_yaw_and_existing_other_phases_keep_timing(self):
        adapter = runtime.GraspSerialAdapter(dry_run=True,
            initial_pwms=[1500, 1907, 1968, 745, 1500, 1112])
        adapter.read_required_pwms()
        original = SerialServoArmAdapter(dry_run=True)
        for target, duration in (
            (dict(enumerate([1412, 1388, 2056, 1214, 1500, 1112])), 5000),
            ({0: 1440, 3: 760, 4: 1500}, 100),
            (dict(enumerate([1412, 1388, 2056, 1214, 1500, 1112])), 600),
            (dict(enumerate([1412, 1388, 2056, 1214, 1500, 2000])), 1800),
        ):
            self.assertEqual(adapter.pack_partial_pwm_command(target, duration),
                             original.pack_partial_pwm_command(target, duration))

    def test_yaw_timing_cannot_use_missing_stale_or_partial_pose(self):
        adapter = runtime.GraspSerialAdapter(dry_run=True,
            initial_pwms=[1438, 1907, 1968, 745, 1500, 1112])
        target = dict(enumerate([1412, 1388, 2056, 1214, 1500, 1112]))
        with self.assertRaisesRegex(ValueError, 'fresh complete PRAD'):
            adapter.pack_partial_pwm_command(target, 5000)
        adapter.read_required_pwms(range(4))
        with self.assertRaisesRegex(ValueError, 'fresh complete PRAD'):
            adapter.pack_partial_pwm_command(target, 5000)
        snapshot = adapter.read_required_pwms()
        adapter.pregrasp_snapshot = replace(snapshot, monotonic_timestamp=time.monotonic()-2.)
        with self.assertRaisesRegex(ValueError, 'fresh complete PRAD'):
            adapter.pack_partial_pwm_command(target, 5000)

    def test_short_yaw_does_not_hide_recorded_shoulder_arrival_error(self):
        config, original, _, _, _ = self.parts()
        frames = FrameTransforms.from_config(config)
        arm = runtime.PreviewArm(original.adapter, original.kin, frames=frames,
            servo_pwm_limits=config['grasp']['servo_pwm_limits'])
        self.addCleanup(arm.finish)
        expected_pwms = [1412, 1388, 2056, 1214, 1500, 1112]
        actual_pwms = [1412, 1379, 2056, 1214, 1500, 1112]
        ik = SimpleNamespace(tcp_name='closed', tool_matrix=frames.base_tcp(
            arm.kin.forward_wrist_matrix_from_pwm(expected_pwms[:4]), 'closed'))
        snapshot = PWMReadbackSnapshot(dict(enumerate(actual_pwms)), time.monotonic(), 1, True)
        result = MotionResult(ok=True, ik=ik, readback_reached=True,
            readback_snapshot=snapshot, simulated=True)
        with mock.patch.object(ArmMotion, 'execute_assignments', return_value=result) as send:
            outcome = arm.execute_assignments(dict(enumerate(expected_pwms)), 5000, ik=ik)
        self.assertFalse(outcome.ok)
        self.assertIn('TCP arrival error 5.4 mm', outcome.reason)
        send.assert_called_once()

    def test_cli_refuses_real_full_grasp_before_hardware_construction(self):
        with mock.patch.object(runtime, 'D435Source') as camera, \
             mock.patch.object(runtime, 'GraspSerialAdapter') as adapter:
            with self.assertRaisesRegex(BottleDemoStop, 'not been calibrated'):
                runtime.main(['--max_stage', 'lift', '--dry_run', 'false', '--enable_arm'])
        camera.assert_not_called()
        adapter.assert_not_called()

    def test_two_endpoint_copies_must_agree_even_when_marked_calibrated(self):
        config, _, _, _, _ = self.parts()
        config['grasp'].update(gripper_open_calibrated=True, gripper_close_calibrated=True)
        config['demo_grasp']['gripper_close_pwm'] = 2100
        with self.assertRaisesRegex(BottleDemoStop, 'disagree'):
            require_safe_close(config)

    def test_gui_keeps_pumping_while_one_readback_runs(self):
        config, original_arm, _, _, _ = self.parts()
        arm = runtime.PreviewArm(original_arm.adapter, original_arm.kin,
                                 servo_pwm_limits=config['grasp']['servo_pwm_limits'])
        read = original_arm.adapter.read_required_pwms
        calls = []
        def slow_read(*args):
            time.sleep(.09)
            return read(*args)
        arm.pump = lambda: (calls.append(time.monotonic()), time.sleep(.01))
        try:
            with mock.patch.object(original_arm.adapter, 'read_required_pwms', side_effect=slow_read) as query:
                snapshot = arm.get_actual_pwm_snapshot()
            self.assertEqual(query.call_count, 1)
            self.assertGreaterEqual(len(calls), 3)
            self.assertEqual(snapshot.pwms[4], 1500)
        finally:
            arm.finish()

    def test_failed_camera_preflight_never_opens_real_serial(self):
        camera, detector = mock.Mock(), mock.Mock()
        camera.read_fresh_after.side_effect = RuntimeError('no fresh camera frame')
        camera.stop.side_effect = RuntimeError('stream not started')
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(runtime, 'D435Source', return_value=camera), \
             mock.patch('arm_grasp_pipeline.rknn_yolo_detector.RknnYolo11Detector', return_value=detector), \
             mock.patch.object(SerialServoArmAdapter, 'connect') as connect:
            self.assertEqual(runtime.main(['--max_stage', 'approach', '--dry_run', 'false',
                '--enable_arm', '--save_dir', folder, '--no_show']), 2)
        connect.assert_not_called()
        detector.start.assert_called_once()
        camera.start.assert_called_once()
        detector.close.assert_called_once()

    def test_preview_window_is_resizable_and_Q_aborts(self):
        config, arm, _, _, _ = self.parts()
        intrinsics = CameraIntrinsics(600., 600., 320., 240.)
        frame = RealSenseFrame(np.full((480, 640), .3, np.float32), intrinsics,
            color_bgr=np.zeros((480, 640, 3), np.uint8), color_intrinsics=intrinsics,
            depth_aligned_to_color=True)
        box = BBox(260, 160, 380, 380, .95, 'bottle')
        with tempfile.TemporaryDirectory() as folder:
            preview = runtime.Preview(config, FrameTransforms.from_config(config), folder)
            preview.kin = arm.kin
            self.assertTrue(np.isfinite(preview.last_capture))
            with mock.patch.object(runtime.cv2, 'namedWindow') as named, \
                 mock.patch.object(runtime.cv2, 'resizeWindow') as resize, \
                 mock.patch.object(runtime.cv2, 'imshow'), \
                 mock.patch.object(runtime.cv2, 'imwrite', return_value=True) as write, \
                 mock.patch.object(runtime.cv2, 'waitKey', return_value=ord('q')), \
                 mock.patch.object(runtime.cv2, 'getWindowProperty', side_effect=[-1, 0]):
                with self.assertRaises(KeyboardInterrupt):
                    preview.observe(frame, [box], box, SimpleNamespace(depth_m=.3, ok=True), 4.)
            named.assert_called_once()
            resize.assert_called_once_with('Bottle Grasp - RGB and Depth', 960, 520)
            self.assertEqual(write.call_args.args[1].shape[:2], (630, 1280))

    def test_real_observe_only_queries_but_never_moves_even_with_lift_option(self):
        config, arm, scene, _, _ = self.parts()
        camera, detector, vision = mock.Mock(), mock.Mock(), mock.Mock()
        # A temporarily missing bottle must not end continuous diagnostics.
        samples = [BottleDemoStop('bottle absent'), scene.sample(float('-inf'))]
        vision.read_initial.side_effect = samples
        vision.stale_timeout_s = 1.
        def read(*args):
            return PWMReadbackSnapshot(dict(enumerate(config['demo_grasp']['prepare_pose_pwms'])),
                monotonic_timestamp=time.monotonic(), attempts=1, simulated=False)
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(runtime, 'D435Source', return_value=camera), \
             mock.patch('arm_grasp_pipeline.rknn_yolo_detector.RknnYolo11Detector', return_value=detector), \
             mock.patch.object(runtime, 'BottleDemoVision', return_value=vision), \
             mock.patch.object(runtime.PreviewArm, '_with_preview', side_effect=lambda call, *a, **kw: call(*a, **kw)), \
             mock.patch.object(SerialServoArmAdapter, 'connect') as connect, \
             mock.patch.object(SerialServoArmAdapter, 'read_required_pwms', side_effect=read) as query, \
             mock.patch.object(runtime.PreviewArm, 'execute_assignments', side_effect=AssertionError('motion forbidden')) as move:
            self.assertEqual(runtime.main(['--observe_only', '--max_stage', 'lift', '--dry_run', 'false',
                '--max_observations', '2', '--save_dir', folder, '--no_show']), 0)
        connect.assert_called_once()
        self.assertEqual(query.call_count, 2)
        move.assert_not_called()


if __name__ == '__main__':
    unittest.main()
