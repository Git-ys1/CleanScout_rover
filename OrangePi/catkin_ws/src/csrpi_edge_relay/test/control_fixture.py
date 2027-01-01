"""Offline C/V control contract fixture. No ROS, network, or motor access."""
import json
import re
import sqlite3
import time
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from nav_contract import IDENT, READS, validate_args


def ident(s):
    return isinstance(s,str) and re.fullmatch(IDENT['pattern'],s)


class ContractFixture:
    """One device, one writer. Caller supplies a verified principal, not a browser role."""
    def __init__(self, path, device, stream, map_id, clock=time.monotonic):
        self.device, self.stream, self.map_id = device, stream, map_id
        self.clock = clock
        self.lease = self.active = None
        self.events = []
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, actor TEXT, body TEXT, goal TEXT, phase TEXT, seq INTEGER)""")
            self.db.execute("UPDATE tasks SET phase='unknown',seq=seq+1 WHERE phase IN ('running','accepted')")
        self.blocked = bool(self.db.execute("SELECT 1 FROM tasks WHERE phase='unknown'").fetchone())

    def renew(self, user, lease, stream, admin):
        self.poll()
        if admin is not True or stream!=self.stream or not ident(user) or not ident(lease):
            raise ValueError('UNAUTHORIZED')
        if self.lease and self.lease[:2]!=(user,lease):
            raise ValueError('BUSY')
        self.lease = user,lease,self.clock()+6

    def poll(self):
        if self.lease and self.clock()>=self.lease[2]:
            self.revoke()

    def revoke(self):
        self.lease = None
        if self.active and not self.active['cancel']:
            self.active['cancel'] = True
            self.events.append(('cancel',self.active['goal']))

    def lookup(self, key, user):
        row=self.db.execute("SELECT actor,body,goal,phase,seq FROM tasks WHERE id=?",(key,)).fetchone()
        if not row or row[0]!=user:
            raise ValueError('NOT_FOUND')
        return self.result(key,row[3],row[2],row[4])

    def result(self,key,phase,goal,seq):
        return dict(op='control_result',controlVersion=1,deviceId=self.device,streamId=self.stream,
                    status=phase,code='FIXTURE',message='模拟状态，未连接车',requestId=key,goalId=goal,
                    seq=seq,stopped=None,data={})

    def submit(self, frame, user, admin, received, local_busy=False):
        self.poll()
        keys={'op','controlVersion','deviceId','streamId','requestId','leaseId','command',
              'commandVersion','args','actor','startWithinMs'}
        if (not isinstance(frame,dict) or set(frame)!=keys or frame['op']!='control_request'
                or frame['deviceId']!=self.device or frame['streamId']!=self.stream
                or any(type(frame[k]) is not int or frame[k]!=1 for k in ('controlVersion','commandVersion'))):
            raise ValueError('INVALID_ENVELOPE')
        if not ident(user) or frame['actor']!={'userId':user}:
            raise ValueError('UNAUTHORIZED')
        key, args, cmd = frame['requestId'], frame['args'], frame['command']
        if not ident(key) or not isinstance(cmd,str) or not cmd.startswith('navigation.'):
            raise ValueError('INVALID_COMMAND')
        name=cmd[len('navigation.'):]
        if name not in READS and admin is not True:
            raise ValueError('UNAUTHORIZED')
        ttl=frame['startWithinMs']
        if type(ttl) is not int or not 1<=ttl<=3000 or not 0<=(self.clock()-received)*1000<ttl:
            raise ValueError('EXPIRED')
        validate_args(name,args,self.map_id)
        if name=='get_request':
            return self.lookup(args['targetRequestId'],user)
        if name not in ('go_to_point','send_goal','cancel'):
            raise ValueError('NOT_IMPLEMENTED')
        if not self.lease or self.lease[:2]!=(user,frame['leaseId']):
            raise ValueError('NO_LEASE')
        body=json.dumps([cmd,args],sort_keys=True,allow_nan=False)
        old=self.db.execute("SELECT actor,body FROM tasks WHERE id=?",(key,)).fetchone()
        if old:
            if old!=(user,body):
                raise ValueError('ID_CONFLICT')
            return self.lookup(key,user)
        if self.blocked or local_busy:
            raise ValueError('BUSY')
        if name=='cancel':
            target=self.lookup(args['targetRequestId'],user)
            if not self.active or self.active['id']!=target['requestId']:
                raise ValueError('NOT_ACTIVE')
            goal=target['goalId']
        else:
            if self.active:
                raise ValueError('BUSY')
            goal='fixture-'+key
        with self.db:
            self.db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,1)',(key,user,body,goal,'accepted'))
        if name=='cancel':
            if not self.active['cancel']:
                self.active['cancel']=True
                self.events.append(('cancel',goal))
        else:
            self.active=dict(id=key,goal=goal,cancel=False)
            self.events.append(('submit',goal))
        return self.lookup(key,user)

    def observe(self,goal,phase):
        if not self.active or self.active['goal']!=goal:
            raise ValueError('UNRELATED_GOAL')
        if phase not in ('running','failed','succeeded','canceled'):
            raise ValueError('INVALID_STATUS')
        with self.db:
            self.db.execute("UPDATE tasks SET phase=?,seq=seq+1 WHERE id=?",(phase,self.active['id']))
            if phase!='running':
                self.db.execute("UPDATE tasks SET phase=?,seq=seq+1 WHERE goal=? AND phase='accepted'",
                                ('succeeded' if phase=='canceled' else 'failed',goal))
                self.active=None


if __name__ == '__main__':
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as temp:
        db = ContractFixture(Path(temp)/'demo.sqlite','fixture','stream1','1'*64)
        db.renew('admin1','lease1','stream1',True)
        request = dict(op='control_request',controlVersion=1,deviceId='fixture',streamId='stream1',
                       requestId='q1',leaseId='lease1',command='navigation.go_to_point',commandVersion=1,
                       args=dict(name='A',mapId='1'*64),actor=dict(userId='admin1'),startWithinMs=3000)
        print(json.dumps(request))
        accepted = db.submit(request,'admin1',True,time.monotonic())
        print(json.dumps(accepted))
        for phase in ('running','succeeded'):
            db.observe(accepted['goalId'],phase)
            print(json.dumps(db.lookup('q1','admin1')))
        db.db.close()
