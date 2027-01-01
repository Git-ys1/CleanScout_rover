"""Offline tests with Noetic messages; never initialize a node or touch serial."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch
import unittest

import rospy
from geometry_msgs.msg import Twist,PoseWithCovarianceStamped
from actionlib_msgs.msg import GoalID,GoalStatusArray
from move_base_msgs.msg import MoveBaseActionGoal,MoveBaseActionResult
from std_msgs.msg import Float32MultiArray,Int16MultiArray

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import drive_guard as guard


class Remote(unittest.TestCase):
    def setUp(self):
        self.now=rospy.Time.from_sec(30.)
        for obj,field,val in ((rospy.Time,'now',self.now),(guard.time,'monotonic',30.)):
            p=patch.object(obj,field,return_value=val)
            p.start()
            self.addCleanup(p.stop)
        g=self.g=guard.DriveGuard.__new__(guard.DriveGuard)
        g.nav=g.reverse=True
        g.armed=False
        g.initial=g.last_motion=10.
        g.data={k:(30.,v) for k,v in [
            ('/scan',None),('/odom',None),('/amcl_pose',None),('/drive/limited',Twist()),
            ('/rf1/vel',Float32MultiArray(data=[0]*8)),('/rf1/pwm',Int16MultiArray(data=[0]*4)),
            ('/move_base/status',GoalStatusArray())]}
        g.healthy=Mock(return_value=True)
        g.forward,g.cancel,g.out,g.action,g.seed=Mock(),Mock(),Mock(),Mock(),Mock()
        g.seed.get_num_connections.return_value=2
        self.goal=m=MoveBaseActionGoal()
        m._connection_header={'callerid':'/edge_lan_readonly'}
        m.header.stamp=self.now
        m.goal.target_pose.header.frame_id='map'
        m.goal_id.id='edge-one'

    def test_one_owner_cancel_specific(self):
        g=self.g
        g.remote_goal(self.goal)
        g.goal(self.goal.goal.target_pose)
        g.forward.publish.assert_not_called()
        g.remote_goal(self.goal)
        g.action.publish.assert_called_once()
        msg=GoalID(id='other')
        msg._connection_header=self.goal._connection_header
        g.remote_keep(msg)
        self.assertTrue(g.armed)
        msg.id='edge-one'
        g.remote_keep(msg)
        g.cancel.publish.assert_called_once_with(GoalID(id='edge-one'))
        g.out.publish.assert_called_once_with(Twist())
        self.assertFalse(g.armed)

    def test_cannot_preempt_local(self):
        g=self.g
        g.goal(self.goal.goal.target_pose)
        g.remote_goal(self.goal)
        g.action.publish.assert_not_called()
        g.forward.publish.assert_called_once()

    def test_stale_and_moving_and_bad_source(self):
        g=self.g
        self.goal.header.stamp=rospy.Time.from_sec(29.)
        g.remote_goal(self.goal)
        self.goal.header.stamp=self.now
        g.data['/rf1/pwm'][1].data[0]=20
        g.remote_goal(self.goal)
        g.data['/rf1/pwm'][1].data[0]=0
        self.goal._connection_header={'callerid':'/other'}
        g.remote_goal(self.goal)
        g.action.publish.assert_not_called()

    def test_watchdog(self):
        g=self.g
        g.remote_goal(self.goal)
        with patch.object(guard.time,'monotonic',return_value=31.),patch.object(
                rospy,'is_shutdown',side_effect=[False,True]):
            g.spin()
        g.cancel.publish.assert_called_once_with(GoalID(id='edge-one'))
        self.assertFalse(g.armed)

    def test_pose_is_not_a_goal(self):
        m=PoseWithCovarianceStamped()
        m._connection_header=self.goal._connection_header
        m.header.stamp=self.now
        m.header.frame_id='map'
        self.g.remote_pose(m)
        self.g.seed.publish.assert_called_once()
        self.g.action.publish.assert_not_called()

    def test_matches_result(self):
        g=self.g
        g.remote_goal(self.goal)
        m=MoveBaseActionResult()
        m.status.goal_id.id='other'
        g.remote_result(m)
        self.assertTrue(g.armed)
        m.status.goal_id.id='edge-one'
        g.remote_result(m)
        self.assertFalse(g.armed)
        g.cancel.publish.assert_not_called()
