"""Noetic first-plan regression. Private master; no bridge, actuator, or live topics."""
import math
import os
import signal
import subprocess as sp
import sys
import time
from pathlib import Path

import rosbag
import rospy
import tf2_ros
import yaml
from geometry_msgs.msg import PoseStamped, TransformStamped, Twist
from nav_msgs.msg import Odometry, Path as NavPath
from sensor_msgs.msg import LaserScan
from actionlib_msgs.msg import GoalID
from dynamic_reconfigure.client import Client

URI = 'http://127.0.0.1:11372'
TEB = '/move_base/TebLocalPlannerROS'
children = []


def launch(*args):
    children.append(sp.Popen(args, start_new_session=True, stdout=sp.DEVNULL))


def tf(parent, child, x=0., y=0., a=0.):
    t = TransformStamped()
    t.header.frame_id, t.child_frame_id = parent, child
    t.header.stamp = rospy.Time.now()
    t.transform.translation.x, t.transform.translation.y = x, y
    t.transform.rotation.z, t.transform.rotation.w = math.sin(a/2), math.cos(a/2)
    return t


def cases(folder):
    for name in ['initialA', 'round1']:
        with rosbag.Bag(str(folder/(name+'.bag'))) as bag:
            for k,m,_ in bag.read_messages(topics=['/tf_static','/scan','/drive/goal']):
                if k == '/tf_static':
                    laser = next(t for t in m.transforms if t.child_frame_id == 'laser')
                elif k == '/scan':
                    scan = m
                else:
                    yield scan, laser, m


def bench(folder):
    import socket
    with socket.socket() as s:
        s.bind(('127.0.0.1',11372))
    os.environ.update(ROS_MASTER_URI=URI, ROS_IP='127.0.0.1')
    os.environ.pop('ROS_HOSTNAME',None)
    launch('roscore','-p','11372')
    cfg = yaml.safe_load(sp.check_output(['roslaunch','--dump-params','clbrobot',
                        'cleanscout_rover.launch','mode:=nav','drive:=true','guarded_reverse:=true']))
    if children[0].poll() is not None:
        raise RuntimeError('private master failed')
    rospy.init_node('offline_replay')
    if rospy.get_master().getUri()[2].rstrip('/') != URI:
        raise RuntimeError('wrong master')
    for key, value in cfg.items():
        if key.startswith('/move_base/'):
            rospy.set_param(key,value)
    if not rospy.get_param('/move_base/GlobalPlanner/old_navfn_behavior'):
        raise RuntimeError('requires the validated map edge behavior')
    launch('rosrun','map_server','map_server',str(Path.home()/'cleanscout_rover/src/clbrobot_project/clbrobot/maps/407-5.22-2120.yaml'))
    launch('rosrun','move_base','move_base','cmd_vel:=/bench/cmd','__name:=move_base')
    st = tf2_ros.StaticTransformBroadcaster()
    br = tf2_ros.TransformBroadcaster()
    def pub(topic, cls):
        return rospy.Publisher(topic,cls,queue_size=1)
    od, ls = pub('/odom', Odometry), pub('/scan', LaserScan)
    goal, cancel = pub('/move_base_simple/goal',PoseStamped), pub('/move_base/cancel',GoalID)
    state = {}
    def capture(m,k):
        if hasattr(m,'poses') and not m.poses:
            return
        if k == 'cmd' and not (m.linear.x or m.linear.y or m.angular.z):
            return
        state.setdefault(k,m)
    subs = [rospy.Subscriber(t,typ,capture,k) for k,t,typ in [
        ('cmd','/bench/cmd',Twist), ('local',TEB+'/local_plan',NavPath),
        ('global','/move_base/GlobalPlanner/plan',NavPath)]]
    starts = [(0.338,.317,-99.2),(-.022,-.030,-171.3),(.351,-2.855,177.7)]
    for i,(scan,laser,target) in enumerate(cases(folder)):
        x,y,deg = starts[i]
        a = math.radians(deg)
        st.sendTransform([tf('map','odom'),laser])
        def tick():
            tr = tf('odom','base_link',x,y,a)
            br.sendTransform(tr)
            o = Odometry()
            o.header, o.child_frame_id = tr.header, 'base_link'
            p = o.pose.pose
            p.position.x,p.position.y,p.orientation = x,y,tr.transform.rotation
            od.publish(o)
            scan.header.stamp = tr.header.stamp
            ls.publish(scan)
            time.sleep(.05)
        for _ in range(65 if not i else 25):
            tick()
        client = Client(TEB,timeout=4)
        tests = [('trip'+str(i),target)]
        if i == 0:
            t = PoseStamped()
            t.header.frame_id = 'map'
            t.pose.position.x,t.pose.position.y = x+.4*math.cos(a),y+.4*math.sin(a)
            t.pose.orientation = tf('odom','base_link',x,y,a).transform.rotation
            tests.append(('ahead',t))
        for label,t in tests:
            gp = Client('/move_base/GlobalPlanner',timeout=3)
            legacy = dict(global_plan_overwrite_orientation=True,weight_kinematics_nh=1.,
                          max_global_plan_lookahead_dist=1.5,dt_ref=.30,max_vel_x=.25,
                          max_vel_theta=.40,weight_acc_lim_theta=1.,weight_max_vel_theta=1.,
                          weight_kinematics_forward_drive=0.)
            current = {name:cfg[TEB+'/'+name] for name in legacy}
            # One profile per process. Reusing a warm TEB for the same goal
            # can retain the previous plan's winding even after reconfiguration.
            profiles = [('606',legacy,3.)] if '--legacy' in sys.argv else [('607-t4',current,1.)]
            for version,settings,cost in profiles:
                gp.update_configuration(dict(cost_factor=cost))
                config = client.update_configuration(settings)
                assert all(config[k]==v for k,v in settings.items())
                for _ in range(5):
                    tick()
                state.clear()
                t.header.stamp = rospy.Time.now()
                goal.publish(t)
                for _ in range(30):
                    tick()
                    if len(state)==3:
                        break
                cancel.publish(GoalID())
                c = state.get('cmd',Twist())
                if len(state)!=3:
                    raise RuntimeError('missing first plan or command: '+label)
                print(label,version,'cmd',*[round(v,3) for v in (c.linear.x,c.linear.y,c.angular.z)],end=' ')
                for k in ['global','local']:
                    ps = [s.pose for s in state.get(k,NavPath()).poses]
                    angles = [2*math.atan2(p.orientation.z,p.orientation.w) for p in ps]
                    da = [math.atan2(math.sin(r-l), math.cos(r-l)) for l,r in zip(angles,angles[1:])]
                    off = max([abs((p.position.x-x)*math.sin(a)-(p.position.y-y)*math.cos(a)) for p in ps] or [0])
                    print(k,len(ps),round(math.degrees(sum(da))),round(math.degrees(sum(map(abs,da)))),round(off,3),end=' ')
                print()
                for _ in range(6):
                    tick()
            gp.close()
        client.close()


if __name__=='__main__':
    try:
        bench(Path(sys.argv[1]))
    finally:
        for child in reversed(children):
            if child.poll() is None:
                os.killpg(child.pid,signal.SIGINT)
                child.wait(timeout=8)
