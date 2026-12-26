"""Smaller pitch corrections keep yaw response and legacy centering intact."""
import unittest
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline.target_depth import BBox
from arm_grasp_pipeline.visual_centering import CenteringConfig, PWMVisualCentering


class TrackingPitchTests(unittest.TestCase):
    def setUp(self):
        self.pwms = [1500, 1909, 1968, 800, 1500, 1112]
        self.old = CenteringConfig(dead_zone_px=18, max_pwm_step=60,
                                   yaw_pwm_per_px=.3, pitch_pwm_per_px=1.2)
        self.new = replace(self.old, pitch_pwm_per_px=.6, pitch_max_pwm_step=30)

    def command(self, cfg, x, y):
        box = BBox(310+x, 230+y, 330+x, 250+y, score=.9, cls="bottle")
        return PWMVisualCentering(cfg).command(box, (480, 640), self.pwms)

    def test_pitch_sweep_is_bounded_and_moves_toward_center(self):
        for error in range(-200, 201):
            update = self.command(self.new, 0, error)
            self.assertLessEqual(abs(update.get(3, 800)-800), 30)
            self.assertLessEqual(set(update), {3})
            if abs(error) > 18:
                self.assertLess((update[3]-800)*error, 0)
            else:
                self.assertEqual(update, {})

    def test_yaw_is_identical_across_image(self):
        for error in range(-300, 301):
            self.assertEqual(self.command(self.old, error, 0),
                             self.command(self.new, error, 0))

    def test_near_center_pitch_and_large_pitch_are_halved(self):
        for error in (-200, -40, -20, 20, 40, 200):
            before = self.command(self.old, 0, error)[3]-800
            after = self.command(self.new, 0, error)[3]-800
            self.assertEqual(2*after, before)

    def test_lower_shared_step_limit_is_respected(self):
        cfg = replace(self.new, max_pwm_step=10)
        update = self.command(cfg, 200, 200)
        self.assertEqual(update, {0: 1490, 3: 790})

    def test_legacy_centering_keeps_its_original_step(self):
        cfg = replace(self.old, max_pwm_step=30)
        self.assertEqual(self.command(cfg, 200, 200), {0: 1470, 3: 770})

    def test_joint_bounds_and_non_tracking_axes_remain_unchanged(self):
        self.pwms[3] = self.new.pitch_pwm_min
        self.assertEqual(self.command(self.new, 0, 200), {})
        self.pwms[3] = self.new.pitch_pwm_max
        self.assertEqual(self.command(self.new, 0, -200), {})


if __name__ == "__main__":
    unittest.main()
