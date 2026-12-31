import importlib.util
import math
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from geometry_msgs.msg import Twist
import rospy
from sensor_msgs.msg import LaserScan


spec = importlib.util.spec_from_file_location(
    "drive_guard", Path(__file__).resolve().parents[1] / "scripts/drive_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class TestDriveGuard(unittest.TestCase):
    @patch.object(rospy.Time, "now", return_value=rospy.Time.from_sec(10.))
    @patch.object(guard.time, "monotonic", return_value=10.)
    def test_settle_only_after_fresh_stop(self, clock, _):
        g = guard.DriveGuard.__new__(guard.DriveGuard)
        g.refresh = Mock()
        g.settle_event = None
        self.s.header.stamp = rospy.Time.from_sec(10.)
        g.data = {'/drive/limited': (10., Twist()), '/scan': (10., self.s),
                  '/rf1/vel': (10., guard.Float32MultiArray(data=[0.] * 8)),
                  '/rf1/pwm': (10., guard.Int16MultiArray(data=[0] * 4))}
        g.initial = None
        g.last_motion = 9.
        g.settle(None)
        g.initial = 1.
        g.last_motion = 8.  # wheels coasted past the old 1.6 s window
        g.settle(None)
        for topic in ('/rf1/vel', '/rf1/pwm'):
            g.data[topic][1].data[0] = 1
            g.settle(None)
            g.data[topic][1].data[0] = 0
        g.data['/drive/limited'][1].linear.x = .1
        g.settle(None)
        g.data['/drive/limited'][1].linear.x = 0.
        g.data['/scan'] = (9., LaserScan())
        g.settle(None)
        g.refresh.assert_not_called()
        def tick(t):
            clock.return_value = t
            g.data = {k: (t, v) for k, (_, v) in g.data.items()}
            g.settle(None)

        tick(10.1)  # old scan header, even if just received
        g.data['/scan'] = (10.2, self.s)
        tick(10.2)
        tick(10.5)
        g.refresh.assert_not_called()
        with patch.object(rospy, 'loginfo'):
            for i in range(5):
                tick(10.7 + .2 * i)
            self.assertEqual(g.refresh.call_count, 2)
            g.last_motion = 17.
            tick(17.1)
            self.assertEqual(g.refresh.call_count, 2)
            tick(17.6)
            self.assertEqual(g.refresh.call_count, 3)
            g.data['/drive/limited'][1].linear.x = .2
            tick(17.8)
            g.data['/drive/limited'][1].linear.x = 0.
            tick(18.0)
            self.s.header.stamp = rospy.Time.from_sec(9.)
            tick(18.5)
            self.s.header.stamp = rospy.Time.from_sec(10.)
            tick(18.7)
            tick(27.)
            self.assertEqual(g.refresh.call_count, 3)

    def setUp(self):
        self.s = LaserScan()
        self.s.header.frame_id = "laser"
        self.s.angle_min = -math.pi
        self.s.angle_increment = math.pi / 720
        self.s.range_min, self.s.range_max = .15, 25.
        self.s.ranges = [1.] * 1440

    def test_default_and_reverse_cap(self):
        cmd = Twist()
        cmd.linear.x = -.1
        self.assertEqual(guard.limited(cmd), Twist())
        self.assertEqual(guard.limited(cmd, True).linear.x, -.10)
        cmd.linear.x, cmd.linear.y = -.12, .16
        out = guard.limited(cmd, True)
        self.assertAlmostEqual(out.linear.x, -.06)
        self.assertAlmostEqual(out.linear.y, .08)
        cmd.linear.x = float("nan")
        self.assertEqual(guard.limited(cmd, True), Twist())

    def test_forward_nav_only(self):
        for reverse in (False, True):
            for x in (.04, .15, .20, .25):
                self.assertAlmostEqual(guard.limited(self.command(x=x), reverse, nav=True).linear.x,
                                       min(x, .20))
        self.assertAlmostEqual(guard.limited(self.command(x=.20)).linear.x, .10)
        self.assertEqual(guard.limited(self.command(x=-.2), nav=True), Twist())
        self.assertAlmostEqual(guard.limited(self.command(x=-.2), True, True).linear.x, -.10)
        out = guard.limited(self.command(.15, .5, .20), True, True)
        self.assertAlmostEqual(out.angular.z, .25)
        self.assertAlmostEqual(out.linear.x, .10)
        self.assertAlmostEqual(out.linear.y, .075)
        out = guard.limited(self.command(.15, x=.01), nav=True)
        self.assertAlmostEqual(out.linear.y, .10)
        self.assertAlmostEqual(guard.limited(self.command(.10, x=.20), nav=True).linear.x,
                               .20 / math.hypot(1, .5))

    def test_obstacle_and_missing(self):
        for i in (0, 1439, 1100, 300):
            self.s.ranges[i] = .54
            self.assertIn('near', guard.rear_observation(self.s)[1])
            self.s.ranges[i] = 1.
        self.s.ranges[:240] = [float("inf")] * 240
        self.assertIn('sparse', guard.rear_observation(self.s)[1])
        self.s.ranges = []
        self.assertIn('invalid', guard.rear_observation(self.s)[1])

    def test_clockwise_and_bad_geometry(self):
        self.s.angle_min = math.pi
        self.s.angle_increment *= -1
        self.assertFalse(guard.rear_observation(self.s)[1])
        self.s.angle_increment = 0.
        self.assertTrue(guard.rear_observation(self.s)[1])

    def feed(self, stamp, history):
        self.s.header.stamp = rospy.Time.from_sec(stamp)
        h, reason = guard.rear_window(history, self.s)
        return h, reason or guard.coverage_reason(h, None)

    def test_a3_intermittent_gap_vs_persistent_gap(self):
        self.s.angle_min = math.radians(-179)
        self.s.angle_increment = math.radians(359) / 1439
        h = []
        for i in range(3):
            h, why = self.feed(1 + .08 * i, h)
        self.assertFalse(why)
        self.s.ranges[1360:1416] = [float("inf")] * 56
        for i in range(3):
            h, why = self.feed(1.24 + .08 * i, h)
            self.assertEqual(bool(why), i == 2)
        self.assertIn("persistent", why)

    def test_near_return_wins_and_resets(self):
        h = []
        for i in range(3):
            h, why = self.feed(1 + .08 * i, h)
        self.s.ranges[0] = .22
        h, why = self.feed(1.24, h)
        self.assertEqual(h, [])
        self.assertIn("near", why)

    def test_boundary_holds_zero_and_deeper_hit_wins(self):
        h, why = self.replay(269.5, .25, .548)
        self.assertFalse(h)
        self.assertEqual(guard.cancel_after(why), 2.3)
        self.s.ranges[1200] = .35  # +120 degrees; later than -90.5 in the scan
        self.assertEqual(guard.cancel_after(guard.rear_observation(self.s)[1]), 0.)
        self.assertEqual(guard.cancel_after('stale scan'), 0.)
        self.assertEqual(guard.cancel_after('near side'), 0.)

    def command(self, y=0., w=0., x=-.05):
        cmd = Twist()
        cmd.linear.x, cmd.linear.y, cmd.angular.z = x, y, w
        return cmd

    def replay(self, start, width, value=float('inf')):
        for i in range(1440):
            deg = (i / 4. - 180) % 360
            self.s.ranges[i] = value if start <= deg < start + width else 1.
        h = []
        for i in range(3):
            h, why = self.feed(1. + i * .08, h)
        return h, why

    def test_opposite_direction_does_not_inherit_gap(self):
        for start, sign in ((136, 1), (210, -1)):
            h, why = self.replay(start, 14)
            self.assertTrue(why)
            self.assertFalse(guard.coverage_reason(h, self.command()))
            self.assertFalse(guard.coverage_reason(h, self.command(-sign * .05)))
            self.assertTrue(guard.coverage_reason(h, self.command(sign * .05)))
            self.assertFalse(guard.coverage_reason(h, self.command(-sign * .05)))

    def test_missing_in_sweep_or_across_seam(self):
        for start in (174, 156, 196):
            h, _ = self.replay(start, 14)
            self.assertTrue(guard.coverage_reason(h, self.command()))
        h, _ = self.replay(142, 14)
        self.assertFalse(guard.coverage_reason(h, self.command()))
        self.assertTrue(guard.coverage_reason(h, self.command(w=.25)))

    def test_near_and_outage_cannot_be_bypassed(self):
        for start, width, value in ((138, 1, .2), (105, 38, float('inf'))):
            h, why = self.replay(start, width, value)
            self.assertFalse(h)
            self.assertTrue(why)
        for start, sign in ((80, 1), (280, -1)):
            h, _ = self.replay(start, 1, .3)
            self.assertIn('near', guard.coverage_reason(h, self.command(sign * .09, x=-.005)))

    def test_rotation_clamps_translation_not_real_reverse(self):
        self.assertEqual(guard.limited(self.command(-.004, .173, -.006), True).linear.x, 0.)
        cmd = guard.limited(self.command(.002, .15, -.003), True)
        self.assertEqual((cmd.linear.x, cmd.linear.y, cmd.angular.z), (0., 0., .15))
        self.assertLess(guard.limited(self.command(x=-.003), True).linear.x, 0)
        self.assertLess(guard.limited(self.command(.02, .15, -.003), True).linear.x, 0)

    def test_blocked_pivot_has_no_translation(self):
        cmd = self.command(.08, .22, -.08)
        self.s.ranges[1100] = .45
        turn = guard.pivot_only(cmd, self.s)
        self.assertEqual((turn.linear.x, turn.linear.y, turn.angular.z), (0., 0., .22))
        self.assertEqual(guard.pivot_only(self.command(), self.s), Twist())
        self.s.ranges[40] = .36
        self.assertEqual(guard.pivot_only(cmd, self.s), Twist())

    @patch.object(rospy.Time, "now", return_value=rospy.Time.from_sec(2.))
    def test_three_distinct_fresh_frames_and_reset(self, _):
        g = guard.DriveGuard.__new__(guard.DriveGuard)
        g.reverse, g.rear, g.data = True, ([], 'no scan', None), {}
        for stamp, ok in [(1.7, False), (1.8, False), (1.9, True), (1.9, False)]:
            self.s.header.stamp = rospy.Time.from_sec(stamp)
            g.receive(self.s, "/scan")
            self.assertEqual(not g.reverse_block(), ok)
        self.s.header.stamp = rospy.Time.from_sec(1.5)
        self.assertIn("stale", g.reverse_block())
