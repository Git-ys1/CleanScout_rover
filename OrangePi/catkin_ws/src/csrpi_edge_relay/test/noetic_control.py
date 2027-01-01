"""Run on Noetic with no ROS master: real messages, mocked transport, no device I/O."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock,patch
import time

import rospy
from actionlib_msgs.msg import GoalStatus,GoalStatusArray
from move_base_msgs.msg import MoveBaseActionResult
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from nav_control import Channel,Control
from ros_control import Driver


def exercise(folder):
    pose=Mock()
    grid=Mock(key='a'*64)
    grid.fit.return_value=.83
    with patch.object(rospy,'Publisher',side_effect=lambda *a,**kw: Mock(get_num_connections=lambda:1)), \
         patch.object(rospy,'Subscriber'):
        driver=Driver(pose,folder)
    s=driver.session
    stopped=Mock(data=[0]*4)
    s.data={'/rf1/vel':(0,stopped),'/rf1/pwm':(0,stopped),'/scan':(0,Mock()),
            '/move_base/status':(time.monotonic(),GoalStatusArray())}
    s.ready.return_value=True
    keys=(bytes(range(32)),'fixture','s1')
    pc=Channel(*keys,'pc')
    out=[]
    ctrl=Control(folder/'ledger.sqlite',Channel(*keys),driver,lambda f:out.append(pc.unpack(f)))
    def send(**args):
        ctrl.receive(pc.pack(dict(args,leaseId='l1',actor={'userId':'admin1'})),grid)
    def submit(i,command,args):
        send(op='control_request',requestId=str(i),command='navigation.'+command,
             commandVersion=1,startWithinMs=3000,args=args)
    send(op='control_lease',action='renew')
    (folder/grid.key).mkdir()
    (folder/grid.key/'A.json').touch()
    pose.point.return_value=(.1,-.2,.4)
    submit(1,'go_to_point',dict(mapId=grid.key,name='A'))
    m=driver.goal.publish.call_args[0][0]
    goal=m.goal_id.id
    assert goal and goal==out[-1]['goalId'] and m.goal.target_pose.pose.position.y==-.2
    status=GoalStatus(goal_id=m.goal_id,status=1)
    s.data['/move_base/status'][1].status_list=[status]
    ctrl.poll()
    assert out[-1]['status']=='running'
    driver.observe(MoveBaseActionResult())
    assert driver.result is None
    submit(2,'cancel',dict(targetRequestId='1'))
    assert driver.keep.publish.call_args[0][0].id==goal
    assert driver.keep.publish.call_args[0][0].stamp==rospy.Time()
    status.status=2
    driver.observe(MoveBaseActionResult(status=status))
    stopped.data[2]=1
    driver.completed-=1
    ctrl.poll()
    assert out[-1]['stopped'] is None
    stopped.data[2]=0
    ctrl.poll()
    assert out[-2]['status']=='canceled' and out[-1]['stopped'] is True
    target=dict(mapId=grid.key,frameId='map',x=.5,y=-.5,yaw=0.)
    submit(3,'send_goal',target)
    m=driver.goal.publish.call_args[0][0]
    assert m.goal_id.id!=goal and m.goal.target_pose.pose.position.y==-.5
    driver.observe(MoveBaseActionResult(status=GoalStatus(goal_id=m.goal_id,status=3)))
    driver.completed-=1
    ctrl.poll()
    assert out[-1]['status']=='succeeded'
    submit(4,'set_initial_pose',target)
    seed=driver.seed.publish.call_args[0][0]
    assert seed.pose.covariance[0]==.25
    s.data['/initialpose']=(time.monotonic(),seed)
    driver.started-=2
    pose.close.return_value=True
    ctrl.poll()
    assert out[-1]['code']=='POSE_VERIFIED'
    ctrl.close()
    print('PASS: signed request, Noetic goals, goal-specific cancel, stop evidence, pose')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp,patch.object(rospy.Time,'now',return_value=rospy.Time.from_sec(10.)):
        exercise(Path(tmp))
