import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import rospy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import rover_pose as rp
import drive_guard as guard
import roundtrip as trip


class TestTrip(unittest.TestCase):
    def setUp(self):
        with patch.object(rospy, 'Subscriber'):
            self.trip = trip.Trip()
        self.trip.pending = trip.PoseStamped()
        self.trip.pending.header.stamp = rospy.Time(10)

    def test_success_requires_matching_result(self):
        result = trip.MoveBaseActionResult()
        status = result.status
        status.goal_id.id = 'our-leg'
        status.goal_id.stamp = rospy.Time(11)
        status.status = 1
        self.trip.status(trip.GoalStatusArray(status_list=[status]))
        self.assertFalse(self.trip.done)
        status.status = 3
        self.trip.result(result)
        self.trip.check()
        self.assertTrue(self.trip.done)

    def test_unrelated_success_or_abort_stops_trip(self):
        for key, code in [('other', 3), ('', 3), ('our-leg', 4)]:
            self.trip.interrupted = False
            self.trip.goal_id = 'our-leg'
            result = trip.MoveBaseActionResult()
            result.status.goal_id.id = key
            result.status.status = code
            self.trip.result(result)
            self.assertTrue(self.trip.interrupted)
            self.assertFalse(self.trip.done)

    def test_map_change_interrupts_between_legs(self):
        self.trip.pending = None
        self.trip.map_update(None)
        self.trip.check()
        self.trip.map_update(None)
        with self.assertRaises(ValueError):
            self.trip.check()


class TestPoints(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)/'A.json'
        self.grid = Mock(key='407')
        self.item = dict(frame='map', map_sha256='407', xy_yaw_rad=[1., 2., -.7])

    def test_invalid_point(self):
        with self.assertRaises(ValueError):
            rp.point(self.path, self.grid)
        for bad in [dict(frame='odom'), dict(map_sha256='other'), dict(xy_yaw_rad=[1, 2]),
                    dict(xy_yaw_rad=[1, 2, math.nan]), dict(xy_yaw_rad=[1, 2, 4])]:
            self.path.write_text(json.dumps(dict(self.item, **bad)))
            with self.assertRaises(ValueError):
                rp.point(self.path, self.grid)
        self.grid.clear.return_value = False
        self.path.write_text(json.dumps(self.item))
        with self.assertRaises(ValueError):
            rp.point(self.path, self.grid)

    @patch.object(rospy.Time, 'now', return_value=rospy.Time.from_sec(10.))
    @patch.object(rospy, 'Subscriber')
    @patch.object(rospy, 'Publisher')
    def test_go(self, pub, sub, now):
        self.path.write_text(json.dumps(self.item))
        target = rp.point(self.path, self.grid)
        session = Mock()
        pub.return_value.publish.side_effect = lambda goal: sub.call_args[0][2](goal)
        rp.go(session, self.grid, target)
        self.assertEqual(pub.call_args[0][0], '/drive/goal')
        pub.return_value.publish.assert_called_once()
        sent = pub.return_value.publish.call_args[0][0]
        self.assertEqual(sent.header.frame_id, 'map')
        self.assertEqual(sent.pose.position.x, 1.)
        self.assertEqual(sent.pose.position.y, 2.)
        self.assertAlmostEqual(sent.pose.orientation.z, math.sin(-.35))
        self.assertAlmostEqual(sent.pose.orientation.w, math.cos(-.35))
        session.ready.return_value = False
        with self.assertRaises(ValueError):
            rp.go(session, self.grid, target)
        pub.return_value.publish.assert_called_once()

    def test_cancel_disarms(self):
        g = guard.DriveGuard.__new__(guard.DriveGuard)
        g.armed = g.nav = True
        g.out, g.cancel = Mock(), Mock()
        g.cancel_goal(None)
        self.assertFalse(g.armed)
        g.out.publish.assert_called_once_with(guard.Twist())
        g.cancel.publish.assert_called_once_with(guard.GoalID())
