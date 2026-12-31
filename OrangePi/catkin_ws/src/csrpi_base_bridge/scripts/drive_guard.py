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
from std_srvs.srv import Empty, Trigger


SETTLE_REQUESTS = 2  # finish the last sub-threshold motion, not global recovery
STOP_RANGE = .55
REPLAN_WINDOW = 2.3  # one 0.5 Hz global planner cycle plus controller latency
# costmap_mecanum_params.yaml and base_link_to_laser_joint (yaw=0).
HALF_LENGTH, HALF_WIDTH = .122, .1275
LASER_X, LASER_Y = .0745, .0065


def coverage_limits(cmd):
    """Bearing of a padded footprint strip at the stop horizon, in laser degrees."""
    if cmd is None or cmd.linear.x >= 0:
        return 90, 270
    heading = math.atan2(cmd.linear.y, cmd.linear.x) % math.tau
    nx, ny = -math.sin(heading), math.cos(heading)
    offset = nx * LASER_X + ny * LASER_Y
    # Circumscribed radius includes corners at any yaw. Pad for drift and
    # heading change during the .4 s command timeout plus .25 s RF1 watchdog.
    radius = math.hypot(HALF_LENGTH, HALF_WIDTH) + .025
    turn = abs(cmd.angular.z) * .65
    low = heading + math.asin((-radius - offset) / STOP_RANGE) - turn
    high = heading + math.asin((radius - offset) / STOP_RANGE) + turn
    return math.floor(math.degrees(low)), math.ceil(math.degrees(high))


def rear_observation(scan):
    """Return per-degree hits in laser frame (+X forward); never smooth near returns."""
    step = abs(scan.angle_increment)
    if (scan.header.frame_id != 'laser' or
            not all(map(math.isfinite, (scan.angle_min, step, scan.range_min, scan.range_max))) or
            not 0 < step <= math.radians(1) or
            abs(step * len(scan.ranges) - math.tau) > math.radians(1.5) or
            not 0 < scan.range_min <= .2 < STOP_RANGE < scan.range_max):
        return None, 'invalid scan geometry'
    hits = bytearray(360)
    nearest = STOP_RANGE
    for i, value in enumerate(scan.ranges):
        deg = math.degrees(scan.angle_min + i * scan.angle_increment) % 360
        if not math.isfinite(value):
            continue
        idx = int(deg) % 360
        if value < STOP_RANGE:
            if 90 <= deg < 270:
                if value < nearest:
                    nearest, bearing = value, deg
            hits[idx] = 255
        elif value <= scan.range_max and hits[idx] < 254:
            hits[idx] += 1
    if nearest < STOP_RANGE:
        kind = 'near boundary' if nearest >= .50 else 'near'
        return None, '%s %.3f m at %.1f deg' % (kind, nearest, bearing)
    # A broad rear outage is never excused by a change of direction.
    if any(sum(hits[i:i+30]) < 5 for i in range(90, 241, 15)):
        return None, 'sparse sector across rear'
    return hits, ''


def rear_window(history, scan):
    """Three consecutive observations. Only bridge short-lived dropouts, not blind sectors."""
    hits, reason = rear_observation(scan)
    if reason:
        return [], reason
    stamp = scan.header.stamp.to_sec()
    if history and not 0 < stamp - history[-1][0] < .20:
        history = []
    history = [(t, h) for t, h in history[-2:] if stamp - t <= .22]
    history.append((stamp, hits))
    return history, ''


def coverage_reason(history, cmd):
    # Re-evaluate all three frames on each command, including direction changes.
    lo, hi = coverage_limits(cmd)
    if any(255 in hits[lo:hi] for _, hits in history):
        return 'near side'
    if len(history) < 3:
        return 'awaiting 3 consecutive scans'
    # Include runs straddling a corridor boundary. The A3 lost 138..148 deg
    # continuously in the cabinet test, even with good returns on either side.
    gap = 0
    for i in range(lo - 9, hi + 9):
        gap = 0 if any(0 < h[i] < 255 for _, h in history) else gap + 1
        if gap >= 10:
            return 'persistent missing sector around %d deg' % (i - 5)
    # Keep the original fixed 15-degree sectors. Sliding them to align
    # with an intermittent gap would defeat the three-frame union.
    for _, hits in history:
        for i in range(lo // 15 * 15, hi, 15):
            if sum(hits[i:i+15]) < 5:
                return 'sparse sector %d deg' % i
    return ''


def limited(cmd, reverse=False, nav=False):
    x, y, w = cmd.linear.x, cmd.linear.y, cmd.angular.z
    if not all(map(math.isfinite, (x, y, w))):
        return Twist()
    # Match the forward safety gate; keep mapping, lateral and reverse limits.
    speed = .20 if nav and x > 0 else .10
    scale = max(1., math.hypot(x, y) / speed, abs(y) / .10, abs(w) / .25)
    out = Twist()
    out.linear.x = x / scale if reverse else max(0., x / scale)
    out.linear.y = y / scale
    out.angular.z = w / scale
    if reverse and abs(out.angular.z) >= .05 and math.hypot(out.linear.x, out.linear.y) <= .018:
        # Pure rotation: remove both residual translations, never pass a blind reverse.
        out.linear.x = out.linear.y = 0.
    return out


def pivot_only(cmd, scan):
    """Keep only a planner-requested turn, never translate into a blocked reverse."""
    if cmd.linear.x >= 0 or abs(cmd.angular.z) < .12:
        return Twist()
    # The entire chassis fits inside the swept circle. Require additional
    # clearance for laser offset, mounting error and rotation drift.
    if any(math.isfinite(r) and r < .38 for r in scan.ranges):
        return Twist()
    out = Twist()
    out.angular.z = cmd.angular.z
    return out


def cancel_after(reason):
    # Reverse stays zero immediately, including during the replan window.
    if reason.startswith('near boundary'):
        return REPLAN_WINDOW
    if reason.startswith(('near', 'invalid', 'stale', 'no scan')):
        return 0.
    return .8


class DriveGuard:
    def __init__(self):
        mode = rospy.get_param('~mode')
        if mode not in ('nav', 'mapping'):
            raise ValueError(mode)
        self.nav = mode == 'nav'
        self.reverse = self.nav and rospy.get_param('~guarded_reverse', False) is True
        self.rear = ([], 'no scan', None)
        self.blocked_since = None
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
            self.settle_event = None
            self.refresh = rospy.ServiceProxy('/request_nomotion_update', Empty)
            self.refresh_timer = rospy.Timer(rospy.Duration(.2), self.settle)
            rospy.loginfo('Nav forward cap 0.20 m/s; AMCL stationary updates enabled (max %d)', SETTLE_REQUESTS)
            rospy.Subscriber('/initialpose', PoseWithCovarianceStamped, self.locate, queue_size=1)
            rospy.Subscriber('/drive/goal', PoseStamped, self.goal, queue_size=1)
            self.cancel_service = rospy.Service('/drive/cancel', Trigger, self.cancel_goal)
        rospy.Subscriber('/drive/stop', Bool, self.stop, queue_size=1)
        rospy.on_shutdown(self.halt)

    def settle(self, _event):
        """A few fresh scans after stopping, never wait in the velocity loop."""
        initial = self.initial
        if initial is None:
            return
        since = max(initial, self.last_motion)
        now = time.monotonic()
        if self.settle_event != since:
            self.settle_event = since
            self.still_since = None
            self.requests = 0
        if self.requests >= SETTLE_REQUESTS or now - since >= 10.:
            return
        topics = ('/scan', '/rf1/vel', '/rf1/pwm', '/drive/limited')
        if (any(k not in self.data or now - self.data[k][0] > .25 for k in topics) or
                not 0 <= (rospy.Time.now() - self.data['/scan'][1].header.stamp).to_sec() < .30 or
                self.data['/drive/limited'][1] != Twist() or
                any(self.data['/rf1/vel'][1].data) or any(self.data['/rf1/pwm'][1].data)):
            self.still_since = None
            return
        if self.still_since is None:
            self.still_since = now
        if now - self.still_since < .4:
            return
        try:
            self.refresh()
            self.requests += 1
            if self.requests in (1, SETTLE_REQUESTS):
                rospy.loginfo('AMCL stationary request %d/%d', self.requests, SETTLE_REQUESTS)
        except rospy.ServiceException as exc:
            rospy.logwarn_throttle(10, 'AMCL stationary update unavailable: %s', exc)

    def receive(self, msg, topic):
        if self.reverse and topic == '/scan':
            window, reason = rear_window(self.rear[0], msg)
            self.rear = (window, reason, msg)
        self.data[topic] = (time.monotonic(), msg)

    def reverse_block(self, cmd=None):
        received, scan = self.data['/scan']
        history, reason, checked = self.rear
        if scan is not checked:
            return 'scan changing'
        age = (rospy.Time.now() - scan.header.stamp).to_sec()
        if time.monotonic() - received >= .20 or not 0 <= age < .30:
            return 'stale scan %.3f s' % age
        return coverage_reason(history, cmd) if history else reason

    def halt(self):
        self.armed = False
        self.blocked_since = None
        self.out.publish(Twist())
        if self.nav:
            self.cancel.publish(GoalID())

    def cancel_goal(self, _request):
        self.halt()
        return True, '已关闭驱动放行并请求取消目标；请确认停稳，导航保留。'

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
                    cmd = limited(self.data['/drive/limited'][1], self.reverse, self.nav)
                    reason = self.reverse_block(cmd) if cmd.linear.x < 0 else ''
                    if not reason and cmd != Twist():
                        self.blocked_since = None
                    elif reason:
                        turning = (reason.startswith(('near', 'persistent', 'sparse', 'awaiting'))
                                   and self.data['/scan'][1] is self.rear[2])
                        cmd = pivot_only(cmd, self.data['/scan'][1]) if turning else Twist()
                        if self.blocked_since is None:
                            self.blocked_since = now
                            rospy.logwarn('Reverse paused: %s', reason)
                        wait = 4. if cmd.angular.z else cancel_after(reason)
                        if now - self.blocked_since >= wait:
                            self.halt()
                            rospy.logwarn('Reverse blocked: %s; goal cancelled', reason)
                            continue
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
