#!/usr/bin/env python3
"""Read map poses, or propose one stationary seed at desktop navigation startup."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time

import cv2
import numpy as np
import rospy
import tf2_ros
from actionlib_msgs.msg import GoalStatusArray
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped, Twist
from nav_msgs.msg import OccupancyGrid, Odometry
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Bool, Float32MultiArray, Int16MultiArray
from std_srvs.srv import Trigger


def xyz(t):
    q = t.rotation
    return np.array([t.translation.x, t.translation.y,
                     math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))])


def describe(q):
    return 'map: x=%.4f m  y=%.4f m  yaw=%.2f° (%.5f rad)' % (
        q[0], q[1], math.degrees(q[2]), q[2])


def project(points, q):
    c, s = math.cos(q[2]), math.sin(q[2])
    return points @ np.array([[c, s], [-s, c]]) + q[:2]


def cloud(scan, mount):
    r = np.asarray(scan.ranges)
    a = scan.angle_min + scan.angle_increment*np.arange(len(r))
    valid = (r > max(.16, scan.range_min)) & (r < min(6., scan.range_max))
    if (scan.header.frame_id != 'laser' or valid.sum() < 300 or
            np.count_nonzero(np.histogram(a[valid] % math.tau, 12, (0, math.tau))[0] >= 8) < 8):
        raise ValueError('雷达有效方向不足')
    return project(np.column_stack((r[valid]*np.cos(a[valid]), r[valid]*np.sin(a[valid]))), mount)


class Map:
    def __init__(self, msg):
        m = msg.info
        if msg.header.frame_id != 'map' or abs(m.origin.orientation.w) < .999999 or not .02 <= m.resolution <= .10:
            raise ValueError('只支持轴对齐的二维导航地图')
        self.origin = np.array([m.origin.position.x, m.origin.position.y])
        self.r = m.resolution
        self.grid = np.asarray(msg.data, dtype=np.int8).reshape(m.height, m.width)
        meta = (m.width, m.height, self.r, *self.origin.tolist())
        self.key = hashlib.sha256(repr(meta).encode() + self.grid.tobytes()).hexdigest()
        self.dist = cv2.distanceTransform((self.grid < 65).astype('uint8'), cv2.DIST_L2, 5)*self.r
        self.free = cv2.distanceTransform((self.grid == 0).astype('uint8'), cv2.DIST_L2, 5)*self.r

    def clear(self, q):
        x, y = np.floor((q[:2]-self.origin)/self.r).astype(int)
        h, w = self.grid.shape
        return 0 <= x < w and 0 <= y < h and self.free[y, x] > .22

    def errors(self, points, q):
        xy = ((project(points, q)-self.origin)/self.r-.5).astype('f')
        return cv2.remap(self.dist, xy.reshape(1, -1, 2), None, cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=2.)[0]

    def fit(self, points, q):
        return float(np.mean(self.errors(points, q) < .10))

    def search(self, points):
        # Coarse global voting. Padding prevents off-map returns wrapping across rows.
        y, x = np.where(self.free > .22)
        use = (x % 3 == 0) & (y % 3 == 0)
        x, y = x[use], y[use]
        if not 8 <= len(x) <= 20000:
            raise ValueError('当前地图不适合启动搜索')
        pad = math.ceil(np.linalg.norm(points, axis=1).max()/self.r)+2
        field = np.pad(np.exp(-.5*(self.dist/.15)**2), pad)
        base = ((y+pad)*field.shape[1]+x+pad)[:, None]
        votes = []
        for deg in range(-180, 180, 3):
            a = math.radians(deg)
            off = np.rint(project(points[::12], (0, 0, a))/self.r).astype(int)
            score = field.ravel()[base + off[:, 0]+off[:, 1]*field.shape[1]].mean(axis=1)
            for i in np.argpartition(-score, 7)[:8]:
                votes.append((-score[i], int(i), a))
        seeds = []
        for _, i, a in sorted(votes):
            q = np.r_[self.origin + (np.array([x[i], y[i]])+.5)*self.r, a]
            if any(close(q, z, .35, .26) for z in seeds):
                continue
            seeds.append(q)
            if len(seeds) == 20:
                break
        offsets = np.indices((3, 3, 3)).reshape(3, -1).T-1
        results = []
        for q in seeds:
            for step in (.08, .04, .02, .01, .005):
                def score(p):
                    e = self.errors(points[::3], p)
                    return np.exp(-.5*(e/max(step*1.5, .075))**2).mean()
                q = max(q + offsets*[step, step, step*.5], key=score)
            if self.clear(q):
                results.append((self.fit(points, q), q))
        return sorted(results, key=lambda p: -p[0])


def close(a, b, meters, radians):
    return np.linalg.norm(a[:2]-b[:2]) < meters and math.cos(a[2]-b[2]) > math.cos(radians)


def choose(results):
    if not results:
        raise ValueError('没有可用候选')
    best, q = results[0]
    second = max((s for s, p in results if not close(p, q, .20, .14)), default=0.)
    print('贴图 %.1f%%，异位候选 %.1f%%，%s' % (100*best, 100*second, describe(q)), flush=True)
    if best < .70 or best-second < .09:
        raise ValueError('匹配不足或存在相似位置')
    return q

class Session:
    def __init__(self, auto):
        self.abort = False
        self.data = {}
        self.last_motion = time.monotonic()
        self.buf = tf2_ros.Buffer()
        self.listener = tf2_ros.TransformListener(self.buf)
        for topic, typ in (('/initialpose', PoseWithCovarianceStamped), ('/drive/goal', PoseStamped),
                           ('/drive/stop', Bool), ('/move_base/status', GoalStatusArray),
                           ('/rf1/vel', Float32MultiArray), ('/rf1/pwm', Int16MultiArray),
                           ('/drive/limited', Twist), ('/odom', Odometry), ('/scan', LaserScan),
                           ('/rf1/ready', Bool)):
            rospy.Subscriber(topic, typ, self.receive, callback_args=topic, queue_size=1)
        self.pub = rospy.Publisher('/initialpose', PoseWithCovarianceStamped, queue_size=1) if auto else None

    def receive(self, msg, topic):
        now = time.monotonic()
        moving = ((topic in ('/rf1/vel', '/rf1/pwm') and (len(msg.data) < 4 or any(msg.data))) or
                  (topic == '/drive/limited' and msg != Twist()) or
                  (topic == '/move_base/status' and any(s.status in (0, 1, 6, 7) for s in msg.status_list)))
        if moving or topic in ('/initialpose', '/drive/goal', '/drive/stop'):
            self.abort = True
            self.last_motion = now
        self.data[topic] = now, msg

    def ready(self):
        now = time.monotonic()
        if self.abort or now-self.last_motion < .65:
            return False
        for key in ('/scan', '/odom', '/drive/limited', '/rf1/vel', '/rf1/pwm', '/move_base/status'):
            if key not in self.data or now-self.data[key][0] > (.7 if key == '/move_base/status' else .35):
                return False
        if not self.data.get('/rf1/ready', (None, Bool()))[1].data:
            return False
        return all(0 <= (rospy.Time.now()-self.data[t][1].header.stamp).to_sec() < .35
                   for t in ('/scan', '/odom'))

    def tf(self, parent, child):
        tf = self.buf.lookup_transform(parent, child, rospy.Time(0), rospy.Duration(.6))
        if parent == 'map' and abs((rospy.Time.now()-tf.header.stamp).to_sec()) > .8:
            raise ValueError('定位 TF 已过期')
        return xyz(tf.transform)

    def sample(self, grid, search):
        for _ in range(400 if self.pub else 60):
            if self.abort or rospy.is_shutdown():
                break
            if (self.ready() and (not self.pub or self.pub.get_num_connections() >= 2)
                    and self.buf.can_transform('base_link', 'laser', rospy.Time(0))
                    and self.buf.can_transform('map', 'base_link', rospy.Time(0))):
                break
            time.sleep(.05)
        if not self.ready():
            raise ValueError('请停车、结束目标，等传感器就绪后再试')
        mount = self.tf('base_link', 'laser')
        s = self.data['/scan'][1]
        points = cloud(s, mount)
        q = choose(grid.search(points)) if search else self.tf('map', 'base_link')
        if search:
            # Independent second global vote, not just a good fit near the first guess.
            nxt = self.data['/scan'][1]
            if not self.ready() or nxt.header.stamp <= s.header.stamp:
                raise ValueError('静止扫描中断')
            second = choose(grid.search(cloud(nxt, mount)))
            if not close(q, second, .07, math.radians(3)):
                raise ValueError('两次全图搜索不一致')
            s = nxt
        if not grid.clear(q):
            raise ValueError('车体不在地图净空内')
        for _ in range(2):
            time.sleep(.16)
            nxt = self.data['/scan'][1]
            if not self.ready() or nxt.header.stamp <= s.header.stamp:
                raise ValueError('没有新的静止扫描')
            s = nxt
            fit = grid.fit(cloud(s, mount), q)
            if fit < (.70 if search else .60):
                raise ValueError('复核贴图仅 %.1f%%' % (fit*100))
        if self.pub:
            msg = PoseWithCovarianceStamped()
            msg.header.frame_id = 'map'
            msg.header.stamp = rospy.Time.now()
            p = msg.pose.pose
            p.position.x, p.position.y = q[:2]
            p.orientation.z, p.orientation.w = math.sin(q[2]/2), math.cos(q[2]/2)
            msg.pose.covariance[0] = msg.pose.covariance[7] = .08**2
            msg.pose.covariance[35] = math.radians(5)**2
            if self.pub.get_num_connections() < 2 or not self.ready() or rospy.is_shutdown():
                raise ValueError('启动定位已取消')
            self.pub.publish(msg)
            time.sleep(.35)
            print('已发送一次初始位姿，请看 RViz 复核；未发送目标。')
        print(describe(q), '贴图 %.1f%%' % (100*fit))
        return q


def clearance(grid, points, q):
    # Relative test at current heading. No action client, no velocity output.
    candidates = []
    here = project(points, q)
    for angle in (0, 25, -25, 50, -50, 75, -75):
        t = math.radians(angle)
        for length in (.20, .30, .40):
            v = length*np.array([math.cos(t), math.sin(t)])
            path = project(np.linspace([0, 0], v, 11), q)
            cells = np.floor((path-grid.origin)/grid.r).astype(int)
            if np.any(cells < 0) or np.any(cells >= grid.grid.shape[::-1]):
                continue
            gap = min(grid.free[cells[:, 1], cells[:, 0]].min(),
                      np.linalg.norm(path[:, None]-here, axis=2).min())
            laser = path[-1] + project(np.array([.0745, .0065]), [0, 0, q[2]])
            end = np.linalg.norm(here-laser, axis=1).min()
            if gap > .32 and end > .62:
                candidates.append((round(end-.35*length, 3), angle, v, path[-1], gap, end))
    if not candidates:
        raise ValueError('附近没有合适的过渡点')
    _, angle, v, pos, gap, end = max(candidates, key=lambda item: item[0])
    print('仅供复核，不发车：前 %.2f m、左 %.2f m（左为负即右），保持朝向' % tuple(v))
    print(describe([*pos, q[2]]), '静态估计最近点 %.2f m' % end)


def point(path, grid):
    if not path.is_file():
        raise ValueError('当前地图没有这个点，请先 rover points 查看')
    item = json.loads(path.read_text())
    if not isinstance(item, dict) or item.get('frame') != 'map' or item.get('map_sha256') != grid.key:
        raise ValueError('点位不属于当前地图')
    q = np.asarray(item.get('xy_yaw_rad'), dtype=float)
    if q.shape != (3,) or not np.isfinite(q).all() or abs(q[2]) > math.pi or not grid.clear(q):
        raise ValueError('点位无效或地图净空不足')
    return q


def go(session, grid, target, before_send=None):
    # Same guarded input as RViz. Observe forwarding; never retry a motion request.
    from threading import Event
    forwarded = Event()
    msg = PoseStamped()
    msg.header.frame_id = 'map'
    msg.pose.position.x, msg.pose.position.y = target[:2]
    msg.pose.orientation.z = math.sin(target[2]/2)
    msg.pose.orientation.w = math.cos(target[2]/2)

    def observe(goal):
        if goal.header.stamp == msg.header.stamp and goal.pose == msg.pose:
            forwarded.set()

    sub = rospy.Subscriber('/move_base_simple/goal', PoseStamped, observe, queue_size=1)
    pub = rospy.Publisher('/drive/goal', PoseStamped, queue_size=1)
    session.sample(grid, False)
    if not pub.get_num_connections() or not sub.get_num_connections() or not session.ready():
        raise ValueError('导航未就绪或已有任务，未发送')
    msg.header.stamp = rospy.Time.now()
    if before_send is not None:
        before_send(msg)
    pub.publish(msg)
    if not forwarded.wait(2.):
        raise ValueError('未确认转发，请检查导航状态，不要盲目重发')
    print('已转交导航（不代表已到达）：', describe(target))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['auto', 'locate', 'mark', 'pose', 'points', 'detour', 'go', 'cancel'])
    parser.add_argument('name', nargs='?')
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args(rospy.myargv()[1:])
    if ((args.action in ('mark', 'go')) != (args.name is not None)
            or (args.name is not None and not args.name.isidentifier())
            or (args.replace and args.action != 'mark')):
        parser.error('用法：rover mark A [--replace] 或 rover go A')
    rospy.init_node('rover_pose', anonymous=True)
    if args.action == 'cancel':
        rospy.wait_for_service('/drive/cancel', timeout=1.)
        print(rospy.ServiceProxy('/drive/cancel', Trigger)().message)
        return
    session = Session(args.action == 'auto') if args.action != 'points' else None
    grid = Map(rospy.wait_for_message('/map', OccupancyGrid, timeout=15))
    if args.action in ('auto', 'locate'):
        for attempt in range(3):
            try:
                session.sample(grid, True)
                break
            except ValueError as exc:
                if session.abort or not session.ready() or attempt == 2:
                    raise
                print('暂不采用：%s，换新帧复核' % exc, flush=True)
                time.sleep(.25)
        return
    print('map 坐标原点 (0,0)，栅格左下角 (%.2f,%.2f)，不是停车点。' % tuple(grid.origin))
    if args.action == 'pose':
        print(describe(session.tf('map', 'base_link')))
        return
    if args.action == 'detour':
        q = session.sample(grid, False)
        clearance(grid, cloud(session.data['/scan'][1], session.tf('base_link', 'laser')), q)
        return
    folder = Path.home()/'.ros'/'cleanscout'/grid.key
    print(folder)
    if args.action == 'points':
        for path in sorted(folder.glob('*.json')):
            print(path.stem, describe(json.loads(path.read_text())['xy_yaw_rad']))
        return
    path = folder/(args.name+'.json')
    if args.action == 'go':
        go(session, grid, point(path, grid))
        return
    q = session.sample(grid, False)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=folder, delete=False) as f:
        json.dump(dict(frame='map', map_sha256=grid.key, xy_yaw_rad=q.tolist(),
                       yaw_deg=math.degrees(q[2]), time=time.time()), f, indent=2)
    try:
        if args.replace:
            os.replace(f.name, path)
        else:
            os.link(f.name, path)
    except FileExistsError:
        raise ValueError('点位已存在，确认覆盖请加 --replace')
    finally:
        Path(f.name).unlink(missing_ok=True)
    print('已保存', args.name)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TypeError, OSError, rospy.ROSException, rospy.ServiceException, tf2_ros.TransformException) as exc:
        print('未完成：%s' % exc)
        if 'cancel' in rospy.myargv()[1:2]:
            print('取消未确认，请立即用 rover stop 或现场断电。')
        if 'auto' in rospy.myargv()[1:2]:
            print('请用 2D Pose Estimate 手动定位。')
        if 'auto' not in rospy.myargv()[1:2]:
            raise SystemExit(1)
