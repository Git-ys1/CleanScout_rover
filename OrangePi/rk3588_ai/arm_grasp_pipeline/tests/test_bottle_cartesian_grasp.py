"""Verify the non-ROS Cartesian strategy with real planners, no hardware."""
import contextlib
import copy
from dataclasses import replace
import io
import time
import unittest
from unittest import mock

import numpy as np

if __package__:
    from . import test_bottle_depth_grasp as fixtures
else:
    import test_bottle_depth_grasp as fixtures
from arm_grasp_pipeline.bottle_demo import BottleDemoStop, FarTargetLock
import bottle_cartesian_grasp as cartesian


class CartesianDepthTests(unittest.TestCase):
    def parts(self, depth):
        fixture = fixtures.BottleDepthGraspTests()
        self.addCleanup(fixture.doCleanups)
        config, arm, scene, logger, controller = fixture.parts()
        frame = fixtures.RealSenseFrame(depth,
            fixtures.CameraIntrinsics(600., 600., 320., 240.),
            color_bgr=np.zeros((480, 640, 3), np.uint8),
            color_intrinsics=fixtures.CameraIntrinsics(600., 600., 320., 240.),
            monotonic_timestamp=time.monotonic(), depth_aligned_to_color=True)
        box = fixtures.BBox(250, 80, 390, 400, .9, 'bottle')
        options = dict(require_complete_bbox=True)
        vision = cartesian.CartesianBottleVision(None, None, config, controller.demo, .25, **options)
        old = cartesian.BottleDemoVision(None, None, config, controller.demo, .25, **options)
        return frame, box, vision, old, arm, controller

    def test_near_layer_away_from_target_pixel_cannot_be_projected_or_move_arm(self):
        depth = np.full((480, 640), .294, np.float32)
        depth[232:248, 312:328] = .350
        frame, box, vision, old, arm, controller = self.parts(depth)
        original = old._observe_depth(frame, box)
        self.assertTrue(original.ok)
        observed = vision._observe_depth(frame, box)
        self.assertFalse(observed.ok)
        self.assertIsNone(observed.depth_m)
        self.assertIn('does not represent target pixel', observed.reason)
        sample = fixtures.VisionSample(frame, box, observed, 1.)
        with mock.patch.object(arm, 'execute_assignments') as move:
            with self.assertRaisesRegex(BottleDemoStop, 'far aligned depth rejected'):
                controller._target_lock(arm.get_actual_pwm_snapshot(), sample)
        move.assert_not_called()
        # Existing vision still uses its original estimator.
        self.assertTrue(old._observe_depth(frame, box).ok)

    def test_consistent_surface_preserves_current_pixel_and_depth(self):
        frame, box, vision, old, _, _ = self.parts(np.full((480, 640), .321, np.float32))
        observed = vision._observe_depth(frame, box)
        self.assertEqual(observed, old._observe_depth(frame, box))
        self.assertEqual(observed.pixel_xy, box.center)
        self.assertTrue(observed.ok)

    def test_missing_target_pixel_depth_cannot_use_surrounding_surface(self):
        depth = np.full((480, 640), .321, np.float32)
        depth[232:248, 312:328] = np.nan
        frame, box, vision, old, _, _ = self.parts(depth)
        self.assertTrue(old._observe_depth(frame, box).ok)
        observed = vision._observe_depth(frame, box)
        self.assertFalse(observed.ok)
        self.assertIsNone(observed.depth_m)
        self.assertIn('target pixel depth rejected', observed.reason)

    def test_partial_bottle_still_cannot_refresh_a_depth_lock(self):
        frame, box, vision, _, _, _ = self.parts(np.full((480, 640), .321, np.float32))
        observed = vision._observe_depth(frame, replace(box, y1=5))
        self.assertFalse(observed.ok)
        self.assertIn('partial bottle', observed.reason)


class CartesianGraspTests(unittest.TestCase):
    def test_close_bottle_centering_converges_without_changing_original_tracker_config(self):
        fixture = fixtures.BottleDepthGraspTests()
        self.addCleanup(fixture.doCleanups)
        arm, scene, logger, live, original = fixture.tracking_parts()
        config_before = copy.deepcopy(original.config)
        # The observed response was about 90 px for a 60 PWM wrist step.
        # A 2 px/PWM scene exposes overshoot at the original grasp gain.
        def infer(color):
            error_y = 2*(arm.adapter._dry_run_pwms[3]-700)
            box = fixtures.BBox(280, int(100+error_y), 360, int(380+error_y), .9, 'bottle')
            return [box], 1.
        live.detector.infer.side_effect = infer
        original.demo = replace(original.demo, centering_timeout_s=1.)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(BottleDemoStop):
            original._center()
        arm.adapter._dry_run_pwms[3] = config_before['demo_grasp']['prepare_pose_pwms'][3]
        arm.finish()
        # Use a fresh fixture so an expired old track cannot be reused.
        arm, scene, logger, live, original = fixture.tracking_parts()
        live.detector.infer.side_effect = infer
        controller = cartesian.CartesianBottleGraspDemo(arm, original.frames,
            original.config, scene, logger, tracking_live=live, prepare_pose=False,
            acquisition_scan=False, max_stage='center')
        controller.demo = replace(controller.demo, centering_timeout_s=2.)
        with contextlib.redirect_stdout(io.StringIO()):
            controller._center()
        self.assertLessEqual(abs(2*(arm.adapter._dry_run_pwms[3]-700)), 18)
        self.assertEqual(controller.config, config_before)
        self.assertEqual(live.config, config_before)
        started = next(r for r in logger.records if r.get('event') == 'tracking_started')
        self.assertEqual(started['max_pwm_step'], 20)
        self.assertEqual(started['pitch_pwm_per_px'], .3)

    def parts(self, **scene_kwargs):
        fixture = fixtures.BottleDepthGraspTests()
        self.addCleanup(fixture.doCleanups)
        return fixture, fixture.parts(**scene_kwargs)

    @staticmethod
    def lock(point):
        return FarTargetLock(tuple(point), (point[0], point[1], 0.), .335, None, time.monotonic())

    def test_reachable_old_profile_is_retained_and_configuration_is_not_changed(self):
        _, (_, arm, _, _, controller) = self.parts()
        controller.max_stage = 'close'
        original = controller.demo.approach_profile_standoff_pitch
        profile = cartesian.select_pitch_profile(controller, self.lock((.350, -.068, .105)),
                                                arm.get_actual_pwm_snapshot().ordered())
        self.assertEqual(profile, original)
        self.assertEqual(controller.demo.approach_profile_standoff_pitch, original)
        self.assertIsNone(arm.adapter._ser)

    def test_horizontal_unreachable_target_is_rejected_before_any_command(self):
        _, (_, arm, _, _, controller) = self.parts()
        controller.max_stage = 'close'
        with mock.patch.object(arm, 'execute_assignments') as move:
            with self.assertRaisesRegex(BottleDemoStop, 'no complete path'):
                cartesian.select_pitch_profile(controller, self.lock((.300, .001, .100)),
                                               arm.get_actual_pwm_snapshot().ordered())
        move.assert_not_called()

    def test_pitch_search_fixes_122_pwm_discontinuity_without_relaxing_limits(self):
        _, (config, arm, scene, logger, original) = self.parts()
        original.max_stage = 'close'
        lock = self.lock((.360, .001, .115))
        with self.assertRaisesRegex(BottleDemoStop, '122 exceeds configured limit 120'):
            original._preflight_profile(lock)
        controller = cartesian.CartesianBottleGraspDemo(arm, scene.frames, config,
            scene, logger, tracking_live=None, prepare_pose=False,
            preflight_profile=True, max_stage='close', test_close_pwm=2000)
        with mock.patch.object(arm, 'execute_assignments') as move:
            controller._preflight_profile(lock)
        self.assertEqual(controller.demo.approach_profile_standoff_pitch[0], (.102, 39.))
        self.assertEqual(config['closed_loop']['max_joint_pwm_step'], 120)
        move.assert_not_called()

    def test_no_pose_feedback_cannot_start_tracking_or_grasp(self):
        _, (config, arm, scene, logger, _) = self.parts()
        controller = cartesian.CartesianBottleGraspDemo(arm,
            scene.frames, config, scene, logger, tracking_live=None,
            prepare_pose=False, preflight_profile=True, max_stage='close', test_close_pwm=2000)
        with mock.patch.object(arm, 'get_actual_pwm_snapshot', side_effect=RuntimeError('PRAD missing')), \
             mock.patch.object(arm, 'execute_assignments') as move:
            result = controller.run()
        self.assertFalse(result.ok)
        self.assertIn('PRAD missing', result.reason)
        move.assert_not_called()

    def test_complete_tracking_depth_approach_close_hold_reuses_existing_flow(self):
        fixture = fixtures.BottleDepthGraspTests()
        self.addCleanup(fixture.doCleanups)
        arm, scene, logger, live, original = fixture.tracking_parts()
        controller = cartesian.CartesianBottleGraspDemo(arm, original.frames,
            original.config, original.vision, logger, tracking_live=live,
            prepare_pose=False, acquisition_scan=False, depth_lock_frames=5,
            preflight_profile=True, max_stage='close', test_close_pwm=2000)
        result = controller.run()
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.verification, 'close_command_confirmed_grasp_unverified')
        events = [row.get('event') for row in logger.records]
        labels = [row.get('motion_label') for row in logger.records]
        self.assertLess(events.index('far_depth_stable'), events.index('cartesian_profile_selected'))
        self.assertIn('FINAL_HORIZONTAL_6MM_TO_GRASP_CENTER', labels)
        self.assertEqual(labels.count('CLOSE'), 1)
        self.assertNotIn('VERIFY_LIFT_15MM', labels)
        self.assertNotIn('PREPARE_TABLE_VIEW', labels)
        self.assertEqual(arm.get_actual_pwm_snapshot().pwms[5], 2000)
        self.assertIsNone(arm.adapter._ser)

    def test_lift_is_not_a_stage_of_this_entry(self):
        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(cartesian, 'select_pitch_profile') as plan:
            with self.assertRaises(SystemExit) as error:
                cartesian.main(['--max_stage', 'lift', '--check_config'])
        self.assertEqual(error.exception.code, 2)
        plan.assert_not_called()


if __name__ == '__main__':
    unittest.main()
