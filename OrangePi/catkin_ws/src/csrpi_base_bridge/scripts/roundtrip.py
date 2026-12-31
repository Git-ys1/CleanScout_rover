#!/usr/bin/env python3
"""One supervised A -> B -> A, never retry or resume."""
import math
from pathlib import Path
import signal
import sys
import time

import rospy
from actionlib_msgs.msg import GoalID, GoalStatusArray
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from move_base_msgs.msg import MoveBaseActionGoal, MoveBaseActionResult
from nav_msgs.msg import OccupancyGrid
from std_srvs.srv import Trigger

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rover_pose as rp


class Trip:
    def __init__(self):
        self.interrupted = False
        self.pending = None
        self.goal_id = None
        self.done = False
        self.accepted = False
        self.map_seen = False
        self.subs = [rospy.Subscriber(t, cls, cb, queue_size=8) for t, cls, cb in (
            ('/move_base/goal', MoveBaseActionGoal, self.observe),
            ('/move_base/status', GoalStatusArray, self.status),
            ('/move_base/result', MoveBaseActionResult, self.result),
            ('/move_base/cancel', GoalID, self.interrupt),
            ('/initialpose', PoseWithCovarianceStamped, self.interrupt),
            ('/drive/goal', PoseStamped, self.observe_input),
            ('/map', OccupancyGrid, self.map_update))]

    def map_update(self, msg):
        if getattr(self, 'map_seen', False):
            self.interrupt()
        self.map_seen = True

    def interrupt(self, *_):
        self.interrupted = True

    def check(self):
        if self.interrupted or rospy.is_shutdown():
            raise ValueError('取消、定位/地图变化或并发目标，结束往返')

    def observe_input(self, msg):
        if self.pending is None or msg.header.stamp != self.pending.header.stamp or msg.pose != self.pending.pose:
            self.interrupt()

    def observe(self, msg):
        self.observe_input(msg.goal.target_pose)
        if self.accepted:
            self.interrupt()
        self.accepted = True

    def status(self, msg):
        for s in msg.status_list:
            if s.status in (0, 1, 6, 7):
                if (self.pending is None or not s.goal_id.id or
                        s.goal_id.stamp < self.pending.header.stamp or
                        self.goal_id not in (None, s.goal_id.id)):
                    self.interrupt()
                else:
                    self.goal_id = s.goal_id.id

    def result(self, msg):
        s = msg.status
        if self.pending is None or not s.goal_id.id or s.goal_id.id != self.goal_id or s.status != 3:
            self.interrupt()
        else:
            self.done = True

    def validate(self, session, start=False):
        self.check()
        now = time.monotonic()
        for topic in ('/scan','/odom','/move_base/status','/rf1/vel','/rf1/pwm','/drive/limited'):
            if topic not in session.data or now-session.data[topic][0] > (.7 if topic == '/move_base/status' else .38):
                raise ValueError('反馈中断 '+topic)
        scan = session.data['/scan'][1]
        if not 0 <= (rospy.Time.now()-scan.header.stamp).to_sec() < .35:
            raise ValueError('扫描过期')
        dist = min((r for r in scan.ranges if math.isfinite(r) and r > .12), default=0.)
        if dist < (.34 if start else .305):
            raise ValueError('往返测试净空不足 %.3f m' % dist)
        return dist

    def leg(self, grid, session, name, target):
        def before_send(msg):
            self.validate(session, True)
            if not self.map_seen or not all(s.get_num_connections() for s in self.subs[:4]):
                raise ValueError('监控话题未连接')
            self.goal_id, self.accepted, self.done = None, False, False
            self.pending = msg
        start = time.monotonic()
        rp.go(session, grid, target, before_send)
        deadline = start+50
        next_log = start
        nearest = math.inf
        while True:
            now = time.monotonic()
            nearest = min(nearest, self.validate(session))
            if now >= deadline or (now-start > 5 and not (self.accepted and self.goal_id)):
                raise ValueError('未确认唯一新目标或超时')
            if self.done and self.accepted and self.goal_id:
                break
            if now >= next_log:
                print(name, '%.1fs' % (now-start), rp.describe(session.tf('map','base_link')),
                      '最近回波 %.3f m' % nearest, flush=True)
                next_log = now+3
            time.sleep(.05)
        elapsed = (rospy.Time.now()-self.pending.header.stamp).to_sec()
        self.pending = None
        limit = time.monotonic()+6
        while time.monotonic() < limit:
            self.validate(session)
            if time.monotonic()-session.last_motion > 1.5:
                break
            time.sleep(.1)
        else:
            raise ValueError('未停稳')
        session.abort = False
        self.check()
        actual = session.sample(grid, False)
        self.check()
        if not rp.close(actual,target,.12,math.radians(12)):
            raise ValueError('到站误差超限，不继续')
        print('%s 已到站并停稳 %.2fs，最近回波 %.3f m' % (name,elapsed,nearest), flush=True)

    def run(self):
        session = rp.Session(False)
        grid = rp.Map(rospy.wait_for_message('/map',OccupancyGrid,timeout=5))
        root = Path.home()/'.ros'/'cleanscout'/grid.key
        a,b = (rp.point(root/(key+'.json'),grid) for key in ('A','B'))
        if not rp.close(session.sample(grid,False),a,.12,math.radians(12)):
            raise ValueError('需先在 A 停稳，使用 rover go A')
        try:
            self.leg(grid,session,'B',b)
            self.leg(grid,session,'A',a)
        finally:
            if self.pending is not None:
                rospy.wait_for_service('/drive/cancel',timeout=1.)
                print(rospy.ServiceProxy('/drive/cancel',Trigger)(),flush=True)


if __name__ == '__main__':
    rospy.init_node('rover_roundtrip',anonymous=True,disable_signals=True)
    trip = Trip()
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
        signal.signal(sig,trip.interrupt)
    try:
        trip.run()
    except Exception as exc:
        sys.exit('往返终止，请确认停稳：%s' % exc)
