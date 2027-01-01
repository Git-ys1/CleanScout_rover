#!/usr/bin/env python3
"""Legacy read-only telemetry plus optional signed, guard-mediated navigation."""
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import random
import select
import socket
import stat
import sys
from collections import Counter, deque
from threading import Event, Lock
import time
import uuid

# Optional isolated dependency on the robot; leave the ROS Python environment untouched.
_deps = Path.home()/'.local/share/cleanscout/edge-v1'
if _deps.is_dir():
    sys.path.insert(0, str(_deps))
import websocket
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nav_contract
import nav_control

MAX_BYTES = 8 * 1024 * 1024
MAX_CELLS = 1024 * 1024
TF = '/tf_static'
RESULT = '/move_base/result'
TEB = '/move_base/TebLocalPlannerROS/'
TOPICS = {
    '/map': ('nav_msgs/OccupancyGrid', 0),
    TF: ('tf2_msgs/TFMessage', 0),
    '/tf': ('tf2_msgs/TFMessage', 20),
    '/scan': ('sensor_msgs/LaserScan', 5),
    '/odom': ('nav_msgs/Odometry', 5),
    '/amcl_pose': ('geometry_msgs/PoseWithCovarianceStamped', 5),
    TEB+'global_plan': ('nav_msgs/Path', 5),
    TEB+'local_plan': ('nav_msgs/Path', 5),
    '/move_base/status': ('actionlib_msgs/GoalStatusArray', 5),
    RESULT: ('move_base_msgs/MoveBaseActionResult', 0),
    '/move_base/feedback': ('move_base_msgs/MoveBaseActionFeedback', 5),
    '/particlecloud': ('geometry_msgs/PoseArray', 2),
}
RESOURCES = ('catalog', 'map', 'tf_static')


def endpoint(url):
    match = re.fullmatch(r'ws://([0-9.]+):([1-9][0-9]{0,4})/edge/ros', url)
    if not match or int(match[2]) > 65535:
        raise ValueError('LAN_ENDPOINT_INVALID')
    ip = ipaddress.IPv4Address(match[1])
    if str(ip) != match[1] or not any(ip in ipaddress.ip_network(net) for net in
                                      ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise ValueError('LAN_ENDPOINT_INVALID')
    return str(ip), int(match[2])


def connect(url):
    # Numeric destination, direct socket, never inherit HTTP_PROXY or follow redirects.
    address = endpoint(url)
    check_client()
    sock = socket.create_connection(address, timeout=4)
    try:
        ws = websocket.create_connection(url, socket=sock, timeout=4,
                                         redirect_limit=0, http_no_proxy=[address[0]])
        if ws.getstatus() != 101:
            raise ValueError('LAN_HANDSHAKE_REJECTED')
        return ws
    except Exception:
        sock.close()
        raise


def ros_json(value):
    if isinstance(value, (list, tuple)):
        return [ros_json(v) for v in value]
    if hasattr(value, '__slots__'):
        return {k: ros_json(getattr(value, k)) for k in value.__slots__}
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def encode(frame):
    return json.dumps(frame, separators=(',', ':'), allow_nan=False)


def telemetry(odom, scan):
    summary = pose = None
    if odom is not None:
        p, v = odom.pose.pose.position, odom.twist.twist
        pose = dict(x=p.x, y=p.y, vx=v.linear.x, vy=v.linear.y, wz=v.angular.z)
    if scan is not None and scan.ranges:
        buckets = [[] for _ in range(12)]
        sides = [[], [], []]
        for i, r in enumerate(scan.ranges):
            if not math.isfinite(r):
                continue
            buckets[min(i // max(1, len(scan.ranges)//12), 11)].append(r)
            a = math.degrees(scan.angle_min + scan.angle_increment*i)
            for sector, center in zip(sides, (0, 90, -90)):
                if abs((a-center+180) % 360-180) <= 25:
                    sector.append(r)
        f, l, r = (min(s, default=None) for s in sides)
        summary = dict(frontMin=f, leftMin=l, rightMin=r,
                       danger=any(b and min(b) < .35 for b in buckets),
                       buckets=[min(b, default=None) for b in buckets] if any(buckets) else [])
    return dict(odom=pose, scanSummary=summary)


class Feed:
    """Single-slot sampling; TF coalesced per child. No event replay after map changes."""
    def __init__(self):
        self.lock = Lock()
        self.latest, self.changed, self.times = {}, set(), {}
        self.static, self.dynamic = {}, {}
        self.results = deque(maxlen=16)
        self.drops = Counter()
        self.peak = 0
        self.errors = set()
        self.generation = 0

    def receive(self, msg, topic):
        now = time.monotonic()
        with self.lock:
            self.times[topic] = now
            if topic in (TF, '/tf'):
                dest = self.static if topic == TF else self.dynamic
                for tr in msg.transforms:
                    key = tr.child_frame_id
                    if not key or not tr.header.frame_id or (key not in dest and len(dest) >= 256):
                        self.errors.add('NAV_TF_UNAVAILABLE')
                        continue
                    if topic == '/tf' and key in dest:
                        self.drops[topic] += 1
                    dest[key] = tr
            elif topic == RESULT:
                if len(self.results) == self.results.maxlen:
                    self.errors.add('NAV_RESULT_OVERFLOW')
                    self.drops[topic] += 1
                self.results.append(msg)
            else:
                if topic == '/map':
                    self.generation += 1
                    self.latest.clear()
                    # The latched static transforms can arrive before the large map.
                    self.changed.intersection_update((TF,))
                    self.dynamic.clear()
                    self.results.clear()
                    self.times = {k:v for k,v in self.times.items() if k in ('/map', TF)}
                elif topic in self.changed:
                    self.drops[topic] += 1
                self.latest[topic] = msg
            self.changed.add(topic)
            self.peak = max(self.peak, len(self.latest)+len(self.dynamic)+len(self.static)+len(self.results))

    def take(self, due):
        with self.lock:
            messages = []
            for topic in TOPICS:
                if topic not in self.changed or topic not in due:
                    continue
                self.changed.remove(topic)
                if topic == RESULT:
                    messages.extend((topic, msg) for msg in self.results)
                    self.results.clear()
                elif topic in (TF, '/tf'):
                    dest = self.static if topic == TF else self.dynamic
                    messages.append((topic, tuple(dest.values())))
                    if topic == '/tf':
                        dest.clear()
                else:
                    messages.append((topic, self.latest[topic]))
            errors, self.errors = self.errors, set()
            return self.generation, messages, self.times.copy(), errors


class Relay:
    def __init__(self, ws, device, feed, pose, root):
        self.ws, self.feed, self.pose, self.root = ws, feed, pose, root
        self.identity = dict(deviceId=device, streamId=str(uuid.uuid4()), navVersion=1)
        self.seq, self.sent = Counter(), Counter()
        self.total = 0
        self.grid = self.map_msg = self.catalog = None
        self.static, self.links, self.points = (), {}, []
        self.next_due = Counter()
        self.nav = False
        self.resident = None
        self.last_peer = self.next_ping = time.monotonic()
        self.command_catalog = None
        self.driver = self.control = None
        self.digest_time = self.heartbeat = self.summary = 0
        self.generation = -1
        self.requests = deque(maxlen=128)

    def send(self, frame):
        raw = encode(frame)
        if len(raw) > MAX_BYTES:
            raise OverflowError
        self.ws.send(raw)
        self.total += len(raw)
        self.sent[frame.get('topic', frame['op'])] += 1

    def handshake(self, token):
        caps = ['odom', 'scan_summary', 'navigation_readonly_v1']
        key = None
        if self.resident=='lan_auto' and self.driver and self.driver.bound():
            try:
                key = nav_control.control_key()
            except (OSError,ValueError):
                pass
            if key and token!=key.hex():
                caps.append('navigation_control_v1')
            else:
                key=None
        if self.resident:
            caps.append('navigation_catalog_v1')
        self.send(dict(self.identity, op='hello', token=token, transport='edge-relay',
                       topics=dict(odom='/odom', scan='/scan'),
                       capabilities=caps))
        ack = self.read()
        if (ack.get('op') != 'hello_ack' or ack.get('accepted') is not True
                or ack.get('deviceId') != self.identity['deviceId']):
            raise PermissionError('EDGE_AUTH_FAILED')
        self.nav = (type(ack.get('navVersion')) is int and ack.get('navMode') == 'readonly'
                    and all(ack.get(k) == v for k,v in self.identity.items()))
        self.ws.settimeout(2)
        if (self.nav and key and type(ack.get('controlVersion')) is int
                and ack['controlVersion']==1 and ack.get('controlMode')=='leased'):
            self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
            device=self.identity['deviceId']
            ch=nav_control.Channel(key,device,self.identity['streamId'])
            self.control=nav_control.Control(self.root/('edge-'+device+'.sqlite'),ch,self.driver,self.send)
            return 'NAV_V1_LEASED'
        return 'NAV_V1_READONLY' if self.nav else 'NAV_PROTOCOL_UNSUPPORTED'

    def read(self):
        opcode, raw = self.ws.recv_data(control_frame=True)
        if opcode in (websocket.ABNF.OPCODE_PING, websocket.ABNF.OPCODE_PONG):
            self.last_peer = time.monotonic()
            return {}
        if opcode == websocket.ABNF.OPCODE_TEXT and isinstance(raw, bytes):
            raw = raw.decode('utf8')
        if not isinstance(raw, str) or not raw or len(raw) > 4096:
            raise ValueError('EDGE_CLOSED_OR_INVALID')
        item = json.loads(raw)
        if not isinstance(item, dict):
            raise ValueError('EDGE_INVALID')
        return item

    def emit(self, op, request=None, **fields):
        key = fields.get('topic', op)
        self.seq[key] += 1
        frame = dict(self.identity, op=op, seq=self.seq[key], sentAtMs=int(time.time()*1000),
                     mapId=self.grid.key if self.grid else None, **fields)
        if request is not None:
            frame['requestId'] = request
        self.send(frame)

    def error(self, code, request=None):
        self.emit('nav_error', request, code=code, message=code)

    def message(self, topic, msg, request=None):
        payload = {'transforms': ros_json(msg)} if topic in (TF, '/tf') else ros_json(msg)
        try:
            self.emit('nav_message', request, topic=topic, type=TOPICS[topic][0], msg=payload)
            return True
        except OverflowError:
            self.error('NAV_MESSAGE_TOO_LARGE', request)
            return False

    def read_points(self):
        points = []
        if self.grid is None:
            return points
        folder = self.root / self.grid.key
        if folder.is_symlink():
            return points
        for name in ('A', 'B'):
            path = folder / (name+'.json')
            if not path.exists():
                continue
            item = dict(name=name, frame='map', mapId=self.grid.key)
            try:
                if path.is_symlink() or path.stat().st_size > 16384:
                    raise ValueError
                x, y, yaw = self.pose.point(path, self.grid)
                item.update(x=float(x), y=float(y), yawRad=float(yaw), valid=True, reason='')
            except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                item.update(x=None, y=None, yawRad=None, valid=False, reason='NAV_POINT_INVALID_OR_MISMATCH')
            points.append(item)
        return points

    def snapshot(self, resources, request=None):
        missing = []
        for name in RESOURCES:
            if name not in resources:
                continue
            if name == 'catalog':
                self.emit('nav_catalog', request, **self.catalog)
            elif name == 'map' and self.grid:
                if not self.message('/map', self.map_msg, request):
                    missing.append(name)
            elif name == 'tf_static' and self.static:
                if not self.message(TF, self.static, request):
                    missing.append(name)
            else:
                missing.append(name)
                self.error('NAV_MAP_UNAVAILABLE' if name == 'map' else 'NAV_TF_UNAVAILABLE', request)
        if request:
            self.emit('nav_snapshot_done', request, ok=not missing, missing=missing)

    def request(self, frame):
        if frame.get('op')=='control_signed':
            if self.control:
                current=self.generation==self.feed.generation
                if not current:
                    self.control.stop()
                self.control.receive(frame,self.grid if current else None)
            return
        if self.resident and self.nav and frame.get('op') == 'control_request':
            if (frame.get('deviceId') == self.identity['deviceId']
                    and frame.get('streamId') == self.identity['streamId']
                    and isinstance(frame.get('requestId'), str)
                    and re.fullmatch(nav_contract.IDENT['pattern'], frame['requestId'])):
                self.error('READ_ONLY' if self.resident=='lan_readonly' else 'CONTROL_NOT_NEGOTIATED',
                           frame['requestId'])
            return
        if not self.nav or frame.get('op') != 'nav_snapshot_request':
            return
        if (type(frame.get('navVersion')) is not int or
                any(frame.get(k) != v for k,v in self.identity.items())):
            return
        req, names = frame.get('requestId'), frame.get('resources')
        if not isinstance(req, str) or not re.fullmatch('[a-zA-Z0-9_.:-]{1,80}', req):
            self.error('NAV_INVALID_REQUEST')
        elif (req in self.requests or not isinstance(names, list) or not 1 <= len(names) <= 3
              or not all(n in RESOURCES for n in names) or len(set(names)) != len(names)):
            self.error('NAV_INVALID_REQUEST', req)
        elif self.generation != self.feed.generation:
            self.error('NAV_MAP_UNAVAILABLE', req)
        else:
            self.requests.append(req)
            self.snapshot(names, req)

    def update_map(self, msg):
        self.grid = self.map_msg = None
        self.links.clear()
        info = msg.info
        if info.width*info.height > MAX_CELLS:
            return 'NAV_MESSAGE_TOO_LARGE'
        if min(info.width, info.height) <= 0 or len(msg.data) != info.width*info.height:
            return 'NAV_MAP_UNAVAILABLE'
        try:
            self.grid = self.pose.Map(msg)
            self.map_msg = msg
        except (TypeError, ValueError, OverflowError):
            return 'NAV_MAP_UNAVAILABLE'

    def linked(self, now):
        static = {tr.child_frame_id:tr.header.frame_id for tr in self.static}
        chain = ['laser']
        while chain[-1] != 'map':
            child = chain[-1]
            parent, stamp = self.links.get(child, (None, 0))
            parent = static.get(child, parent if now-stamp <= 1 else None)
            if not parent or parent in chain:
                return False
            chain.append(parent)
        return 'base_link' in chain and 'odom' in chain and chain.index('base_link') < chain.index('odom')


    def tick(self):
        now = time.monotonic()
        base = dict(deviceId=self.identity['deviceId'], ts=int(time.time()*1000))
        if now >= self.heartbeat:
            self.send(dict(base, op='heartbeat'))
            self.heartbeat = now+5
        if now >= self.summary:
            with self.feed.lock:
                samples = [self.feed.latest.get(k) if now-self.feed.times.get(k,-math.inf)<1 else None
                           for k in ('/odom','/scan')]
            self.send(dict(base, op='telemetry', **telemetry(*samples)))
            self.summary = now+1
        if not self.nav:
            return
        due = {k for k in TOPICS if now >= self.next_due[k]}
        gen, batch, times, errors = self.feed.take(due)
        initial = self.catalog is None
        refresh = gen != self.generation
        self.generation = gen
        static_changed = False
        for topic, msg in batch:
            hz = TOPICS[topic][1]
            if hz:
                self.next_due[topic] = now+1/hz
            if topic == '/map':
                code = self.update_map(msg)
                if code:
                    errors.add(code)
            elif topic == TF:
                self.static = msg
                static_changed = True
            elif topic == '/tf':
                self.links = {k:v for k,v in self.links.items() if now-v[1] <= 1}
                for tr in msg:
                    if len(self.links) < 256 or tr.child_frame_id in self.links:
                        self.links[tr.child_frame_id] = (tr.header.frame_id, times[topic])
        if refresh or now >= self.digest_time:
            self.points = self.read_points()
            self.digest_time = now+1
        topics = []
        for k,(kind,_) in TOPICS.items():
            reason = '' if k in times else 'NOT_SEEN'
            if k == '/map' and self.grid is None:
                reason = 'NAV_MAP_UNAVAILABLE'
            elif k == TF and not self.static:
                reason = 'NAV_TF_UNAVAILABLE'
            elif k in ('/tf','/scan','/odom') and now-times.get(k,-math.inf)>1:
                reason = 'STALE' if k in times else 'NOT_SEEN'
            elif k == '/tf' and not self.linked(now):
                reason = 'NAV_TF_UNAVAILABLE'
            topics.append(dict(topic=k, type=kind, available=not reason, reason=reason))
        enabled=bool(self.control and self.driver.bound())
        catalog = dict(fixedFrame='map', topics=topics, points=self.points, control={'enabled':enabled})
        if self.resident:
            linked = self.linked(now)
            if refresh or self.command_catalog is None or self.command_catalog[:3] != (linked, self.points,enabled):
                self.command_catalog = (linked, self.points,enabled,nav_contract.catalog(
                    self.resident=='lan_readonly', linked, self.grid.key if self.grid else None, self.points,enabled))
            catalog['commandCatalog'] = self.command_catalog[3]
            active=self.control.active if self.control else None
            catalog['state'] = dict(mapId=self.grid.key if self.grid else None, tfReady=linked,
                                    source='remote' if active else 'local', remoteControl=enabled,
                                    activeRequestId=active['key'] if active else None,
                                    missing=[t['topic'] for t in topics if not t['available']])
        if refresh or catalog != self.catalog:
            self.catalog = catalog
            self.snapshot(['catalog'])
        for code in sorted(errors):
            self.error(code)
        if refresh and self.grid:
            self.snapshot(['map'])
        if (initial or refresh or static_changed) and self.static:
            self.snapshot(['tf_static'])
        if not self.grid:
            return
        for topic, msg in batch:
            if gen != self.feed.generation:
                break
            if topic not in ('/map', TF):
                self.message(topic, msg)


def check_client():
    version = getattr(websocket, '__version__', '').split('.')
    if len(version) < 2 or (int(version[0]), int(version[1])) < (1, 8):
        raise ValueError('websocket-client >= 1.8 required')


def config():
    check_client()
    device = os.getenv('EDGE_DEVICE_ID', '')
    url = os.getenv('EDGE_LAN_URL', '')
    if not device and not url:
        file = Path.home()/'.config'/'cleanscout'/'edge.json'
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o022 or info.st_size > 1024):
                raise ValueError('LAN_CONFIG_PERMISSIONS')
            data = json.loads(stream.read(1025))
            if not isinstance(data,dict) or set(data) != {'deviceId','url'} or not all(isinstance(v,str) for v in data.values()):
                raise ValueError('LAN_CONFIG_INVALID')
            device, url = data['deviceId'], data['url']
    endpoint(url)
    if not re.fullmatch('[a-zA-Z0-9_.-]{1,64}', device) or os.getenv('EDGE_FALLBACK_URL'):
        raise ValueError('LAN_DEVICE_OR_FALLBACK')
    # Never pass the token down roslaunch's environment, ROS params or argv.
    path = Path.home()/'.config'/'cleanscout'/'edge.token'
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or not 0 < info.st_size <= 1024):
            raise ValueError('LAN_TOKEN_PERMISSIONS')
        token = f.read(1025).strip()
        if not token or len(token) > 1024 or not token.isprintable():
            raise ValueError('LAN_TOKEN_INVALID')
    return device, url, token


def pump(relay, stop, stats):
    while not stop.is_set():
        now = time.monotonic()
        if now - relay.last_peer > 15:
            raise TimeoutError('EDGE_PEER_TIMEOUT')
        if now >= relay.next_ping:
            relay.ws.ping()
            relay.next_ping = now+5
        if relay.control:
            if relay.generation!=relay.feed.generation:
                relay.control.stop()
            relay.control.poll()
        relay.tick()
        if select.select([relay.ws.sock], [], [], .01)[0]:
            relay.request(relay.read())
        stats(relay)


def supervise(mode, stop, subscribe, pose, log, stats, driver=None):
    failures, previous = 0, None
    while not stop.is_set():
        try:
            device, url, token = config()
        except (OSError, ValueError, RecursionError):
            if previous != 'waiting_config':
                log('waiting_config: 检查 ~/.config/cleanscout/edge.json、edge.token 和 websocket-client 版本')
            previous = 'waiting_config'
            if not mode:
                return 2
            stop.wait(3)
            continue
        ws, subs, since, relay = None, [], None, None
        try:
            log('connecting')
            ws = connect(url)
            feed = Feed()
            relay = Relay(ws, device, feed, pose, Path.home()/'.ros'/'cleanscout')
            relay.resident = mode
            relay.driver = driver
            result = relay.handshake(token)
            for topic, (kind, _) in TOPICS.items():
                if relay.nav or topic in ('/odom','/scan'):
                    subs.append(subscribe(topic, kind, feed))
            since = time.monotonic()
            relay.last_peer = since
            log('connected: '+result)
            pump(relay, stop, stats)
            return 0
        except PermissionError:
            delay, previous = 60, 'auth_failed'
        except (OSError, websocket.WebSocketException, ValueError, OverflowError, TypeError) as exc:
            if since is not None and time.monotonic()-since >= 15:
                failures = 0
            base = (1,2,5,10,30)[min(4,failures)]
            failures += 1
            delay = min(30,base*random.uniform(.9,1.1))
            previous = 'backoff: '+type(exc).__name__
        finally:
            if relay and relay.control:
                relay.control.close()
            for sub in subs:
                sub.unregister()
            if ws is not None:
                ws.close(timeout=.3)
        if not mode:
            log(previous+'; disconnected, no retry')
            return 1
        log('%s; retry %.1fs' % (previous, delay))
        stop.wait(delay)
    return 0


def main():
    if sys.argv[1:] == ['--catalog']:
        print(json.dumps(nav_contract.catalog(False,False,None,[]),indent=2))
        return 0
    if sys.argv[1:] == ['--check']:
        try:
            config()
            return 0
        except (OSError, ValueError, RecursionError):
            print('LAN configuration unavailable', file=sys.stderr)
            return 2
    import rospy
    import roslib.message
    import rospkg
    args = rospy.myargv()[1:]
    mode = None
    if args:
        if len(args)!=2 or args[0]!='--resident' or args[1] not in ('lan_auto','lan_readonly'):
            return 2
        mode = args[1]
    rospy.init_node('edge_lan_readonly')
    if (rospy.get_param('~fallback_url','')
            or any(rospy.get_param('~'+flag, False) is not False for flag in
                   ('allow_manual_control','publish_cmd_vel','allow_fan_control','toggle_motion_enabled'))):
        rospy.logerr('EDGE_READONLY_CONFIG_INVALID')
        return 2
    sys.path.insert(0, str(Path(rospkg.RosPack().get_path('csrpi_base_bridge')) / 'scripts'))
    import rover_pose
    stop = Event()
    rospy.on_shutdown(stop.set)

    def subscribe(topic, kind, feed):
        cls = roslib.message.get_message_class(kind)
        if not cls:
            raise ImportError(kind)
        return rospy.Subscriber(topic, cls, feed.receive, callback_args=topic,
                    queue_size=16 if topic in ('/tf', TF, RESULT) else 1,
                    buff_size=MAX_BYTES if topic == '/map' else 262144)

    def stats(relay):
        rospy.loginfo_throttle(15, 'LAN bytes=%d drops=%d peak=%d',
                               relay.total, sum(relay.feed.drops.values()), relay.feed.peak)

    driver=None
    if mode=='lan_auto' and rospy.get_param('/drive_guard/remote_nav',False) is True:
        from ros_control import Driver
        driver=Driver(rover_pose,Path.home()/'.ros'/'cleanscout')
        # Wait only in the optional Edge process for guard subscriptions.
        for _ in range(40):
            if driver.bound() or stop.wait(.1):
                break
    return supervise(mode, stop, subscribe, rover_pose, rospy.loginfo, stats, driver)


if __name__ == '__main__':
    sys.exit(main())
