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
