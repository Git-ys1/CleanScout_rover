"""Synthetic ROS1 messages, only local sockets. No ROS master or vehicle."""
import importlib.util
import os
import cv2
import numpy
from pathlib import Path
import sys
import math
import json
from types import ModuleType
from unittest.mock import patch

WS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WS/'src/csrpi_edge_relay/scripts'))
import lan_readonly as lan


def load_pose():
    # Use the actual Map.key and point validator, with ROS imports stubbed on PC.
    stubs = {name: ModuleType(name) for name in ('rospy', 'tf2_ros')}
    for package, names in {
        'actionlib_msgs.msg':'GoalStatusArray', 'std_srvs.srv':'Trigger',
        'geometry_msgs.msg':'PoseStamped PoseWithCovarianceStamped Twist',
        'nav_msgs.msg':'OccupancyGrid Odometry', 'sensor_msgs.msg':'LaserScan',
        'std_msgs.msg':'Bool Float32MultiArray Int16MultiArray'}.items():
        stubs[package] = ModuleType(package)
        for name in names.split():
            setattr(stubs[package], name, object)
    spec = importlib.util.spec_from_file_location('pose', WS/'src/csrpi_base_bridge/scripts/rover_pose.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


pose = load_pose()


def obj(**kw):
    result = type('ROS', (), {'__slots__': tuple(kw)})()
    for k,v in kw.items():
        setattr(result,k,v)
    return result


stamp = obj(secs=1700000000,nsecs=123)
def header(frame):
    return obj(frame_id=frame, stamp=stamp, seq=7)


def vec(x=0.,y=0.):
    return obj(x=x,y=y,z=0.)


quat = obj(x=0.,y=0.,z=0.,w=1.)
origin = obj(position=vec(),orientation=quat)
def grid(size=24):
    return obj(header=header('map'),info=obj(map_load_time=stamp,width=size,height=size,
               resolution=.05,origin=origin),data=[-1,100]+[0]*(size*size-2))


def tf(parent, child):
    return obj(transforms=[obj(header=header(parent), child_frame_id=child,
               transform=obj(translation=vec(),rotation=quat))])


def fixtures():
    laser = obj(header=header('laser'),angle_min=-math.pi, angle_max=math.pi,
                angle_increment=math.tau/1439,time_increment=.00005,scan_time=.08,
                range_min=.15,range_max=25.,ranges=[1.,math.nan,math.inf,-math.inf]+[2.]*1436,
                intensities=[1.]*1440)
    status = obj(goal_id=obj(stamp=stamp,id='fixture'),status=3,text='test')
    p = obj(pose=origin, covariance=[0.]*36)
    stamped = obj(header=header('map'),pose=origin)
    return [('/map',grid()),(lan.TF,tf('base_link','laser')),(lan.TF,tf('base_link','camera')),
            ('/tf',tf('map','odom')),('/tf',tf('odom','base_link')),('/scan',laser),
            ('/odom',obj(header=header('odom'),child_frame_id='base_link',pose=p,
                         twist=obj(twist=obj(linear=vec(),angular=vec()),covariance=[0.]*36))),
            ('/amcl_pose',obj(header=header('map'),pose=p)),
            (lan.TEB+'global_plan',obj(header=header('map'),poses=[stamped])),
            (lan.TEB+'local_plan',obj(header=header('odom'),poses=[])),
            ('/move_base/status',obj(header=header(''),status_list=[status])),
            (lan.RESULT,obj(header=header(''),status=status,result=obj())),
            ('/move_base/feedback',obj(header=header(''),status=status,feedback=obj(base_position=stamped))),
            ('/particlecloud',obj(header=header('map'),poses=[origin]))]


def seed(feed, root):
    data = fixtures()
    key = pose.Map(data[0][1]).key
    folder = root/key
    folder.mkdir(exist_ok=True)
    for name,x in [('A',.5),('B',.7)]:
        (folder/(name+'.json')).write_text(json.dumps(dict(frame='map',map_sha256=key,xy_yaw_rad=[x,.6,.1])))
    for topic,msg in data:
        feed.receive(msg, topic)
    return data


def loopback(port):
    # Test-only injection. Production endpoint() refuses even localhost.
    with patch.object(lan,'endpoint',return_value=('127.0.0.1',port)):
        return lan.connect('ws://127.0.0.1:%d/edge/ros' % port)


if __name__ == '__main__':
    import tempfile
    import time
    with tempfile.TemporaryDirectory() as root:
        feed=lan.Feed()
        seed(feed,Path(root))
        ws=loopback(int(sys.argv[1]))
        try:
            relay=lan.Relay(ws,'nav-test-device',feed,pose,Path(root))
            print(relay.handshake(os.environ.pop('EDGE_TEST_SECRET')))
            assert not relay.nav
            relay.tick()
            assert not relay.seq
            time.sleep(.5)
        finally:
            ws.close()
