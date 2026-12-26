from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from arm_grasp_pipeline.target_depth import BBox  # noqa: E402
from arm_grasp_pipeline.target_tracker import (  # noqa: E402
    TargetTracker,
    TrackResult,
    TrackingStatus,
)


def bottle(x1, y1, x2, y2, score=0.9):
    return BBox(x1, y1, x2, y2, score, "bottle")


class TargetTrackerTests(unittest.TestCase):
    def test_same_track_must_stabilise_and_uses_current_bbox(self):
        tracker = TargetTracker(stable_frames=3, ambiguity_margin=0.02)
        first = tracker.update_result(
            [bottle(300, 210, 340, 270, 0.99)], 1.0, image_shape=(480, 640)
        )
        second_box = bottle(302, 211, 342, 271, 0.60)
        second = tracker.update_result([second_box], 2.0, image_shape=(480, 640))
        current_box = bottle(304, 212, 344, 272, 0.55)
        third = tracker.update_result([current_box], 3.0, image_shape=(480, 640))

        self.assertIsInstance(third, TrackResult)
        self.assertEqual(first.track_id, second.track_id)
        self.assertEqual(second.track_id, third.track_id)
        self.assertFalse(first.stable)
        self.assertFalse(second.stable)
        self.assertTrue(third.stable)
        self.assertTrue(third.motion_allowed)
        self.assertEqual(third.bbox, current_box)
        self.assertEqual(third.target.observation_timestamp, 3.0)

    def test_iou_keeps_lock_instead_of_switching_to_high_confidence_bottle(self):
        tracker = TargetTracker(stable_frames=1, ambiguity_margin=0.02)
        acquired = tracker.update_result(
            [bottle(40, 40, 80, 100)], 1.0, image_shape=(480, 640)
        )
        same = bottle(43, 42, 83, 102, 0.55)
        other = bottle(280, 180, 340, 280, 0.99)
        result = tracker.update_result([other, same], 2.0, image_shape=(480, 640))

        self.assertEqual(result.status, TrackingStatus.TRACKING)
        self.assertEqual(result.track_id, acquired.track_id)
        self.assertEqual(result.bbox, same)
        self.assertFalse(result.switched)

    def test_ambiguous_candidates_return_no_motion_target(self):
        tracker = TargetTracker(stable_frames=1, ambiguity_margin=0.08)
        tracker.update_result(
            [bottle(100, 100, 140, 160)], 1.0, image_shape=(480, 640)
        )
        result = tracker.update_result(
            [
                bottle(99, 100, 139, 160, 0.9),
                bottle(101, 100, 141, 160, 0.9),
            ],
            2.0,
            image_shape=(480, 640),
        )

        self.assertEqual(result.status, TrackingStatus.AMBIGUOUS)
        self.assertIsNone(result.target)
        self.assertTrue(result.must_stop)
        self.assertIn("ambigu", result.association_reason)

    def test_loss_does_not_jump_and_requires_reset_after_expiry(self):
        tracker = TargetTracker(
            stable_frames=1,
            max_lost_frames=1,
            max_center_distance_px=30.0,
            ambiguity_margin=0.02,
        )
        acquired = tracker.update_result(
            [bottle(10, 10, 40, 50)], 1.0, image_shape=(480, 640)
        )
        unrelated = bottle(250, 200, 300, 280)
        lost = tracker.update_result([unrelated], 2.0, image_shape=(480, 640))
        expired = tracker.update_result([unrelated], 3.0, image_shape=(480, 640))
        switched = tracker.update_result([unrelated], 4.0, image_shape=(480, 640))

        self.assertEqual(lost.status, TrackingStatus.LOST)
        self.assertEqual(lost.locked_track_id, acquired.track_id)
        self.assertEqual(expired.status, TrackingStatus.EXPIRED)
        self.assertEqual(switched.status, TrackingStatus.SWITCHED)
        self.assertTrue(switched.switched)
        self.assertIsNone(switched.target)
        tracker.reset()
        new_target = tracker.update_result(
            [unrelated], 5.0, image_shape=(480, 640)
        )
        self.assertNotEqual(new_target.track_id, acquired.track_id)

    def test_depth_gate_rejects_visual_match_with_large_jump(self):
        tracker = TargetTracker(
            stable_frames=1,
            max_depth_difference_m=0.05,
            ambiguity_margin=0.02,
        )
        tracker.update_result(
            [bottle(100, 100, 140, 160)],
            1.0,
            image_shape=(480, 640),
            depths_m=[0.30],
        )
        result = tracker.update_result(
            [bottle(101, 101, 141, 161)],
            2.0,
            image_shape=(480, 640),
            depths_m=[0.46],
        )
        self.assertEqual(result.status, TrackingStatus.LOST)
        self.assertTrue(result.must_stop)

    def test_center_proximity_alone_cannot_reassociate_nonoverlapping_bottle(self):
        tracker = TargetTracker(
            stable_frames=1,
            max_center_distance_px=90.0,
            ambiguity_margin=0.02,
        )
        tracker.update_result(
            [bottle(100, 100, 120, 140)], 1.0, image_shape=(480, 640)
        )
        nearby_but_separate = bottle(150, 100, 170, 140)
        result = tracker.update_result(
            [nearby_but_separate], 2.0, image_shape=(480, 640)
        )
        self.assertEqual(result.status, TrackingStatus.LOST)
        self.assertIsNone(result.target)

    def test_duplicate_or_old_timestamp_is_rejected_without_mutating_track(self):
        tracker = TargetTracker(stable_frames=1)
        acquired = tracker.update_result(
            [bottle(100, 100, 140, 160)], 10.0, image_shape=(480, 640)
        )
        stale = tracker.update_result(
            [bottle(101, 101, 141, 161)], 10.0, image_shape=(480, 640)
        )
        self.assertEqual(stale.status, TrackingStatus.STALE)
        self.assertTrue(stale.must_stop)
        self.assertEqual(tracker.locked_track_id, acquired.track_id)
        self.assertEqual(tracker.last_observed_target.bbox, acquired.bbox)

    def test_rgb_following_accepts_overlapping_box_despite_depth_jump_or_hole(self):
        tracker = TargetTracker(stable_frames=2, use_depth_association=False)
        for index, depth in enumerate((.3, .626, None, 1.903), 1):
            box = bottle(100 + index, 100, 180 + index, 220)
            result = tracker.update_result([box], index, depths_m=[depth])
            self.assertEqual(result.bbox, box)
            self.assertEqual(result.track_id, 1)
            self.assertEqual(result.motion_allowed, index >= 2)

    def test_confirmed_rgb_track_recovers_on_first_matching_frame_after_short_loss(self):
        tracker = TargetTracker(stable_frames=2, recovery_stable_frames=1,
                                use_depth_association=False)
        box = bottle(100, 100, 180, 220)
        tracker.update_result([box], 1.)
        confirmed = tracker.update_result([box], 2.)
        self.assertTrue(confirmed.motion_allowed)
        missing = tracker.update_result([], 3.)
        self.assertTrue(missing.must_stop)
        self.assertIsNone(missing.target)
        recovered = tracker.update_result([bottle(105, 100, 185, 220)], 4.)
        self.assertTrue(recovered.motion_allowed)
        self.assertEqual(recovered.track_id, confirmed.track_id)
        self.assertTrue(tracker.update_result([box], 5.).motion_allowed)

    def test_unconfirmed_track_cannot_use_one_frame_recovery(self):
        tracker = TargetTracker(stable_frames=2, recovery_stable_frames=1,
                                use_depth_association=False)
        box = bottle(100, 100, 180, 220)
        self.assertFalse(tracker.update_result([box], 1.).motion_allowed)
        tracker.update_result([], 2.)
        self.assertFalse(tracker.update_result([box], 3.).motion_allowed)
        self.assertTrue(tracker.update_result([box], 4.).motion_allowed)

    def test_expired_reset_rgb_track_still_requires_two_initial_frames(self):
        tracker = TargetTracker(stable_frames=2, recovery_stable_frames=1,
                                use_depth_association=False, max_lost_frames=1)
        box = bottle(100, 100, 180, 220)
        tracker.update_result([box], 1.)
        tracker.update_result([box], 2.)
        tracker.update_result([], 3.)
        self.assertEqual(tracker.update_result([], 4.).status, TrackingStatus.EXPIRED)
        self.assertFalse(tracker.update_result([box], 5.).motion_allowed)
        tracker.reset()
        self.assertFalse(tracker.update_result([box], 6.).motion_allowed)
        self.assertTrue(tracker.update_result([box], 7.).motion_allowed)

    def test_rgb_following_does_not_jump_to_nonoverlapping_box_even_with_depth(self):
        tracker = TargetTracker(stable_frames=1, use_depth_association=False)
        tracker.update_result([bottle(100, 100, 120, 140)], 1., depths_m=[.3])
        result = tracker.update_result([bottle(150, 100, 170, 140)], 2., depths_m=[.3])
        self.assertEqual(result.status, TrackingStatus.LOST)
        self.assertIsNone(result.target)

    def test_rgb_following_still_stops_for_two_equally_matching_bottles(self):
        tracker = TargetTracker(stable_frames=1, use_depth_association=False)
        tracker.update_result([bottle(100, 100, 140, 160)], 1.)
        result = tracker.update_result(
            [bottle(99, 100, 139, 160), bottle(101, 100, 141, 160)], 2.)
        self.assertEqual(result.status, TrackingStatus.AMBIGUOUS)
        self.assertTrue(result.must_stop)

    def test_clear_center_bottle_can_reacquire_despite_edge_bottle(self):
        tracker = TargetTracker(stable_frames=2, use_depth_association=False)
        main = bottle(379, 2, 502, 319, .93)
        edge = bottle(0, 13, 37, 312, .72)
        tracker.update_result([main], 1., image_shape=(480, 640))
        previous = tracker.last_result
        self.assertTrue(tracker.can_acquire([main, edge], image_shape=(480, 640)))
        self.assertIs(tracker.last_result, previous)
        self.assertFalse(tracker.last_result.motion_allowed)
        tracker.reset()
        acquired = tracker.update_result([main, edge], 2., image_shape=(480, 640))
        self.assertEqual(acquired.bbox, main)
        self.assertFalse(acquired.motion_allowed)
        self.assertTrue(tracker.update_result([main, edge], 3., image_shape=(480, 640)).motion_allowed)

    def test_reacquisition_selection_rejects_ambiguous_or_absent_bottles(self):
        tracker = TargetTracker(stable_frames=2, use_depth_association=False)
        left, right = bottle(270, 190, 310, 290), bottle(330, 190, 370, 290)
        self.assertFalse(tracker.can_acquire([left, right], image_shape=(480, 640)))
        self.assertFalse(tracker.can_acquire([], image_shape=(480, 640)))
        self.assertFalse(tracker.can_acquire([BBox(300, 190, 340, 290, .9, "cup")],
                                            image_shape=(480, 640)))


if __name__ == "__main__":
    unittest.main()
