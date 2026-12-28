#!/usr/bin/env python3
"""Single-board low-speed session. A moving sensor fault requires a restart."""
import math
import time

import rospy
import tf2_ros
from actionlib_msgs.msg import GoalID
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped, Twist
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Bool, Float32MultiArray, Int16MultiArray


def limited(cmd):
    x, y, w = cmd.linear.x, cmd.linear.y, cmd.angular.z
    if not all(map(math.isfinite, (x, y, w))):
        return Twist()
    scale = max(1., math.hypot(x, y) / .10, abs(w) / .25)
    out = Twist()
    out.linear.x = max(0., x / scale)
    out.linear.y = y / scale
    out.angular.z = w / scale
    return out


class DriveGuard:
    def __init__(self):
        mode = rospy.get_param('~mode')
        if mode not in ('nav', 'mapping'):
            raise ValueError(mode)
        self.nav = mode == 'nav'
        self.tf = tf2_ros.Buffer()
        self.listener = tf2_ros.TransformListener(self.tf)
        self.data = {}
        self.armed = False
        self.initial = None
        self.last_motion = -math.inf
        self.out = rospy.Publisher('/cmd_vel', Twist, queue_size=1)
        self.cancel = rospy.Publisher('/move_base/cancel', GoalID, queue_size=1)
        self.forward = rospy.Publisher('/move_base_simple/goal', PoseStamped, queue_size=1)
        for topic, cls in (('/drive/limited', Twist), ('/rf1/ready', Bool),
                           ('/rf1/vel', Float32MultiArray), ('/rf1/pwm', Int16MultiArray),
                           ('/scan', LaserScan), ('/odom', Odometry), ('/amcl_pose', PoseWithCovarianceStamped)):
            rospy.Subscriber(topic, cls, self.receive, callback_args=topic, queue_size=1)
        if self.nav:
            rospy.Subscriber('/initialpose', PoseWithCovarianceStamped, self.locate, queue_size=1)
            rospy.Subscriber('/drive/goal', PoseStamped, self.goal, queue_size=1)
        rospy.Subscriber('/drive/stop', Bool, self.stop, queue_size=1)
        rospy.on_shutdown(self.halt)

    def receive(self, msg, topic):
        self.data[topic] = (time.monotonic(), msg)

    def halt(self):
        self.armed = False
        self.out.publish(Twist())
        if self.nav:
            self.cancel.publish(GoalID())

    def stop(self, msg):
        if msg.data:
            self.halt()
            rospy.signal_shutdown('operator stop')

    def locate(self, msg):
        self.halt()
        self.initial = time.monotonic() if msg.header.frame_id == 'map' else None
        rospy.loginfo('Pose reset; check scan alignment, then select a NEW goal')

    def goal(self, msg):
        if (self.initial is None or msg.header.frame_id != 'map' or
                self.data.get('/amcl_pose', (0.,))[0] < self.initial or
                time.monotonic() - self.initial < 1 or not self.healthy() or
                not self.forward.get_num_connections()):
            rospy.logwarn('Goal rejected: set 2D Pose Estimate, wait for AMCL and live sensors')
            return
        self.forward.publish(msg)
        self.armed = True

    def healthy(self):
        now = time.monotonic()
        if not self.data.get('/rf1/ready', (0., Bool()))[1].data:
            return False
        for topic in ('/rf1/vel', '/rf1/pwm', '/odom', '/scan', '/drive/limited'):
            if topic not in self.data or now - self.data[topic][0] > .4:
                return False
        scan = self.data['/scan'][1]
        for header in (scan.header, self.data['/odom'][1].header):
            if not -.1 <= (rospy.Time.now() - header.stamp).to_sec() <= .55:
                return False
        return (scan.header.frame_id == 'laser' and
                sum(math.isfinite(r) and scan.range_min <= r <= scan.range_max
                    for r in scan.ranges) >= 30 and
                self.tf.can_transform('map', 'laser', rospy.Time(0)) and
                self.tf.can_transform('map', 'odom', rospy.Time(0)) and
                abs((rospy.Time.now() - self.tf.lookup_transform(
                    'map', 'odom', rospy.Time(0)).header.stamp).to_sec()) < .9 and
                abs((rospy.Time.now() - self.tf.lookup_transform(
                    'map', 'laser', rospy.Time(0)).header.stamp).to_sec()) < .6)

    def spin(self):
        while not rospy.is_shutdown():
            now = time.monotonic()
            cmd = Twist()
            if self.healthy():
                if self.armed or not self.nav:
                    cmd = limited(self.data['/drive/limited'][1])
                    if cmd != Twist():
                        self.last_motion = now
            elif self.armed or now - self.last_motion < 1.:
                self.halt()
                raise RuntimeError('drive feedback unavailable; stopped, restart required')
            self.out.publish(cmd)
            time.sleep(.025)


if __name__ == '__main__':
    rospy.init_node('drive_guard')
    DriveGuard().spin()
