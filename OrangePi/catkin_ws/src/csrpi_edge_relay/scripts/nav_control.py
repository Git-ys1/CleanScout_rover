"""LAN-03: authenticated frames, lease, durable per-device results. No ROS imports."""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import stat
import time
from pathlib import Path

from nav_contract import IDENT, validate_args


def ident(value):
    return isinstance(value,str) and re.fullmatch(IDENT['pattern'],value)


def control_key():
    path = Path.home()/'.config/cleanscout/edge.control'
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)) as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.getuid():
            raise ValueError('CONTROL_KEY_PERMISSIONS')
        text = f.read(67).strip()
        if st.st_size > 66 or not re.fullmatch('[0-9a-f]{64}',text):
            raise ValueError('CONTROL_KEY_INVALID')
        return bytes.fromhex(text)


class Channel:
    def __init__(self, key, device, stream, sender='edge'):
        self.key, self.sender = key, sender
        self.ids = dict(controlVersion=1,deviceId=device,streamId=stream)
        self.tx = self.rx = 0

    def mac(self, direction, seq, payload):
        text = '\n'.join([direction,self.ids['deviceId'],self.ids['streamId'],str(seq),payload])
        return hmac.new(self.key,text.encode(),hashlib.sha256).hexdigest()

    def pack(self, fields):
        payload = json.dumps(dict(fields,**self.ids),ensure_ascii=False,allow_nan=False,separators=(',',':'))
        self.tx += 1
        return dict(op='control_signed',seq=self.tx,payload=payload,mac=self.mac(self.sender,self.tx,payload))

    def unpack(self, frame):
        seq, payload, sig = (frame.get(k) for k in ('seq','payload','mac'))
        other = 'pc' if self.sender=='edge' else 'edge'
        if (set(frame)!={'op','seq','payload','mac'} or frame['op']!='control_signed'
                or type(seq)!=int or seq!=self.rx+1 or not isinstance(payload,str)
                or not isinstance(sig,str) or not sig.isascii()
                or not hmac.compare_digest(sig,self.mac(other,seq,payload))):
            raise ValueError('CONTROL_SIGNATURE')
        data = json.loads(payload)
        if (not isinstance(data,dict) or type(data.get('controlVersion'))!=int
                or any(data.get(k)!=v for k,v in self.ids.items())):
            raise ValueError('CONTROL_SESSION')
        self.rx = seq
        return data


class Control:
    """Executed only on the Edge I/O loop. The guard times out independently."""
    def __init__(self, path, channel, driver, send, clock=time.monotonic):
        self.channel, self.driver, self.send, self.clock = channel,driver,send,clock
        self.lease = self.active = None
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, actor TEXT, body TEXT, status TEXT, seq INTEGER,
                goal TEXT, code TEXT, stopped INTEGER)""")
            self.db.execute("""UPDATE tasks SET status='unknown', seq=seq+1, code='INTERRUPTED'
                               WHERE status IN ('accepted','running')""")

    def reply(self, **fields):
        self.send(self.channel.pack(fields))

    def result(self, key, row):
        phase,seq,goal,code,stop = row
        self.reply(op='control_result',requestId=key,status=phase,seq=seq,goalId=goal,
                   code=code,message={'accepted':'已受理','running':'执行中','failed':'执行失败',
                   'rejected':'未受理','canceled':'已取消','succeeded':'已完成','unknown':'结果待核实'}[phase],
                   stopped=None if stop is None else bool(stop),data={})

    def lookup(self, key, user, body=None):
        row = self.db.execute('SELECT actor,body,status,seq,goal,code,stopped FROM tasks WHERE id=?',(key,)).fetchone()
        if not row:
            return False
        if user!=row[0]:
            raise ValueError('NOT_FOUND')
        if body is not None and body!=row[1]:
            raise ValueError('ID_CONFLICT')
        self.result(key,row[2:])
        return True

    def receive(self, frame, grid):
        received = self.clock()
        item = self.channel.unpack(frame)
        self.poll()
        actor = item.get('actor')
        user = actor.get('userId') if isinstance(actor,dict) else None
        lease = item.get('leaseId')
        if not ident(user) or actor!={'userId':user} or not ident(lease):
            raise ValueError('INVALID_PRINCIPAL')
        base = set(self.channel.ids)|{'op','actor','leaseId'}
        if item.get('op')=='control_lease':
            code='OK'
            if set(item)!=base|{'action'} or item['action'] not in ('renew','revoke'):
                code='INVALID_LEASE'
            elif self.lease and self.lease[:2]!=(user,lease):
                code='BUSY'
            elif item['action']=='revoke':
                self.revoke()
            elif self.active and not self.lease:
                code='STOPPING'
            else:
                self.lease = (user,lease,received+6)
            self.reply(op='control_lease_ack',leaseId=lease,accepted=code=='OK',code=code)
            return
        key = item.get('requestId')
        if not ident(key):
            raise ValueError('INVALID_ID')
        try:
            if (set(item)!=base|{'command','commandVersion','args','requestId','startWithinMs'}
                    or item['op']!='control_request' or type(item['commandVersion'])!=int
                    or item['commandVersion']!=1 or not isinstance(item['command'],str)
                    or not item['command'].startswith('navigation.')):
                raise ValueError('INVALID_ENVELOPE')
            name,args,ttl = item['command'][11:],item['args'],item['startWithinMs']
            if type(ttl)!=int or not 1<=ttl<=3000:
                raise ValueError('EXPIRED')
            body=json.dumps([name,args],sort_keys=True,separators=(',',':'),allow_nan=False)
            if self.lookup(key,user,body):
                return
            validate_args(name,args,grid.key if grid else None)
            if name=='get_request':
                if not self.lookup(args['targetRequestId'],user):
                    raise ValueError('NOT_FOUND')
                return
            if not self.lease or self.lease[:2]!=(user,lease):
                raise ValueError('NO_LEASE')
            if name=='cancel':
                if not self.active or self.active['key']!=args['targetRequestId'] or self.active['user']!=user:
                    raise ValueError('NOT_ACTIVE')
                if self.active['cancel']:
                    raise ValueError('CANCEL_PENDING')
                goal=self.active['goal']
            elif name in ('go_to_point','send_goal','set_initial_pose'):
                if self.active:
                    raise ValueError('BUSY')
                goal=self.driver.prepare(name,args,grid)
            else:
                raise ValueError('NOT_IMPLEMENTED')
            expiry=min(received+ttl/1000,self.lease[2])
            if self.clock()>=expiry:
                raise ValueError('EXPIRED')
        except ValueError as exc:
            code=str(exc)
            self.result(key,('rejected',1,None,code if re.fullmatch('[A-Z_]{1,64}',code) else 'INVALID_REQUEST',None))
            return
        with self.db:
            self.db.execute("INSERT INTO tasks VALUES(?,?,?,'accepted',1,?,'OK',NULL)",(key,user,body,goal))
        if name=='cancel':
            self.active['cancel']=key
            self.stop()
        else:
            self.active=dict(key=key,user=user,goal=goal,cancel=None,stopping=False,
                             deadline=self.clock()+50,map=grid.key,running=False)
            if self.clock()>=expiry:
                self.finish('failed','EXPIRED',None)
                return
            self.driver.start()
        self.lookup(key,user)

    def stop(self):
        if self.active and not self.active['stopping']:
            self.active['stopping']=True
            self.active['deadline']=self.clock()+5
            self.driver.cancel()

    def revoke(self):
        self.lease=None
        self.stop()

    def finish(self, phase, code, stopped):
        task=self.active
        with self.db:
            for key,status in [(task['key'],phase),(task['cancel'],'succeeded' if phase=='canceled' and stopped
                                                     else 'unknown' if phase=='unknown' else 'failed')]:
                if key:
                    self.db.execute('UPDATE tasks SET status=?,code=?,seq=seq+1,stopped=? WHERE id=?',
                                    (status,code,stopped,key))
        self.active=None
        for key in (task['key'],task['cancel']):
            if key:
                self.lookup(key,task['user'])

    def poll(self):
        if self.lease and self.clock()>=self.lease[2]:
            self.revoke()
        task=self.active
        if not task:
            return
        if self.clock()>=task['deadline']:
            if task['stopping']:
                self.finish('unknown','STOP_UNCONFIRMED',None)
                return
            self.stop()
        phase,code,stopped=self.driver.status(task['stopping'])
        if phase=='running':
            if not task['running']:
                task['running']=True
                with self.db:
                    self.db.execute("UPDATE tasks SET status='running',seq=seq+1 WHERE id=?",(task['key'],))
                self.lookup(task['key'],task['user'])
        elif phase:
            self.finish(phase,code,stopped)

    def close(self):
        try:
            self.revoke()
        finally:
            self.db.close()
