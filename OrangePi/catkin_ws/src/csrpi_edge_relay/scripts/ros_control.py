"""ROS adapter for one negotiated remote task, never a velocity publisher."""
import math
import time
import uuid

import rospy
from actionlib_msgs.msg import GoalID
from geometry_msgs.msg import PoseWithCovarianceStamped
from move_base_msgs.msg import MoveBaseActionGoal, MoveBaseActionResult


class Driver:
    def __init__(self, pose, root):
        self.pose,self.root = pose,root
        self.session = pose.Session(False)
        self.goal = rospy.Publisher('/drive/edge_goal',MoveBaseActionGoal,queue_size=1)
        self.seed = rospy.Publisher('/drive/edge_pose',PoseWithCovarianceStamped,queue_size=1)
        self.keep = rospy.Publisher('/drive/edge_keep',GoalID,queue_size=2)
        self.message = self.key = self.result = None
        self.results = rospy.Subscriber('/move_base/result',MoveBaseActionResult,self.observe,queue_size=8)

    def observe(self,msg):
        if self.key and msg.status.goal_id.id==self.key:
            self.completed=time.monotonic()
            self.result=msg.status.status

    def bound(self):
        return all(pub.get_num_connections()==1 for pub in (self.goal,self.seed,self.keep))

    def stopped(self):
        s=self.session
        s.abort=False
        return s.ready() and all(len(s.data[t][1].data)>=4 and not any(s.data[t][1].data)
                                 for t in ('/rf1/vel','/rf1/pwm'))

    def prepare(self, name, args, grid):
        if not self.bound() or not self.stopped():
            raise ValueError('BUSY_OR_NOT_READY')
        if name=='go_to_point':
            path=self.root/grid.key/(args['name']+'.json')
            if path.parent.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size>16384:
                raise ValueError('INVALID_POINT')
            target=self.pose.point(path,grid)
        else:
            target=[args['x'],args['y'],args['yaw']]
        if not grid.clear(target):
            raise ValueError('INVALID_TARGET')
        self.target,self.grid=target,grid
        self.result=None
        if name=='set_initial_pose':
            self.key=None
            msg=PoseWithCovarianceStamped()
            msg.header.frame_id='map'
            p=msg.pose.pose
            cov=args.get('covariance',[.25,.25,math.radians(15)**2])
            msg.pose.covariance[0],msg.pose.covariance[7],msg.pose.covariance[35]=cov
        else:
            try:
                fit=self.fit(grid)
                if not math.isfinite(fit) or fit<.60:
                    raise ValueError('POOR_LOCALIZATION')
            except Exception as exc:
                raise ValueError('LOCALIZATION_NOT_READY') from exc
            self.key='edge-'+uuid.uuid4().hex
            msg=MoveBaseActionGoal()
            msg.goal_id.id=self.key
            msg.goal.target_pose.header.frame_id='map'
            p=msg.goal.target_pose.pose
        p.position.x,p.position.y=target[:2]
        p.orientation.z,p.orientation.w=math.sin(target[2]/2),math.cos(target[2]/2)
        self.message=msg
        return self.key

    def fit(self,grid):
        s=self.session
        cloud=self.pose.cloud(s.data['/scan'][1],s.tf('base_link','laser'))
        return grid.fit(cloud,s.tf('map','base_link'))

    def start(self):
        self.started=self.next_keep=time.monotonic()
        self.seen=False
        self.message.header.stamp=rospy.Time.now()
        if self.key:
            self.message.goal_id.stamp=self.message.header.stamp
            self.message.goal.target_pose.header.stamp=self.message.header.stamp
            self.goal.publish(self.message)
        else:
            self.seed.publish(self.message)

    def cancel(self):
        if self.key:
            self.keep.publish(GoalID(id=self.key))  # zero stamp: revoke only this remote ID

    def status(self,stopping):
        now=time.monotonic()
        s=self.session
        elapsed=now-self.started
        if not self.key:
            msg=s.data.get('/initialpose',(0,None))[1]
            if (msg and msg.header.stamp==self.message.header.stamp
                    and msg.pose.pose==self.message.pose.pose
                    and tuple(msg.pose.covariance)==tuple(self.message.pose.covariance)):
                self.seen=True
                if elapsed>1 and self.stopped():
                    try:
                        if self.fit(self.grid)>=.60 and self.pose.close(
                                s.tf('map','base_link'),self.target,.25,.35):
                            return 'succeeded','POSE_VERIFIED',True
                    except Exception:
                        pass
            if elapsed>4:
                return 'unknown','POSE_NOT_VERIFIED',None
            return ('running' if self.seen else None),'',None
        if self.result is not None:
            if now-self.completed>=.65 and self.stopped():
                phase={3:'succeeded',2:'canceled',8:'canceled',9:'unknown'}.get(self.result,'failed')
                return phase,'ACTION_'+str(self.result),True
            return None,'',None
        stamp,status=s.data.get('/move_base/status',(0,None))
        if status and any(x.goal_id.id==self.key and x.status in (0,1,6,7) for x in status.status_list):
            self.seen=True
        if (not self.seen and elapsed>2) or now-stamp>.8 or not self.bound():
            self.cancel()
            return 'unknown','ACTION_NOT_CONFIRMED',None
        if not stopping and now>=self.next_keep:
            self.keep.publish(GoalID(stamp=rospy.Time.now(),id=self.key))
            self.next_keep=now+.15
        return ('running' if self.seen else None),'',None
