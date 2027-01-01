import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from synthetic import lan
from control_fixture import ContractFixture, validate_args

MAP = '1'*64

def example():
    return dict(op='control_request', controlVersion=1, deviceId='fixture', streamId='s1',
                requestId='q1', leaseId='l1', command='navigation.go_to_point', commandVersion=1,
                args=dict(name='A',mapId=MAP), actor=dict(userId='admin1'),startWithinMs=3000)


class Contract(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'tasks.sqlite'
        self.now=10
        self.start('s1')

    def start(self,stream):
        self.c=ContractFixture(self.path,'fixture',stream,MAP,lambda:self.now)
        self.addCleanup(self.c.db.close)
        self.c.renew('admin1','l1',stream,True)

    def submit(self,**changes):
        return self.c.submit(dict(example(),**changes),'admin1',True,10)

    def test_invalid_and_stale(self):
        for change in (dict(actor={'userId':'other'}),dict(streamId='old'),dict(commandVersion=True),
                       dict(command='shell'),dict(args=dict(mapId='2'*64,name='A')),dict(leaseId='wrong')):
            with self.assertRaises(ValueError):
                self.submit(**change)
        for admin,busy in ((False,False),(True,True)):
            with self.assertRaises(ValueError):
                self.c.submit(example(),'admin1',admin,10,busy)
        self.now=13
        with self.assertRaisesRegex(ValueError,'EXPIRED'):
            self.submit()
        self.assertEqual(self.c.events,[])

    def test_pose(self):
        args=dict(mapId=MAP,frameId='map',x=1,y=1,yaw=0)
        validate_args('set_initial_pose',args,MAP)
        for change in [dict(x=True),dict(x=float('nan')),dict(frameId='odom'),dict(yaw=4),
                       dict(covariance=[0]*3),dict(covariance=[.1,.1]),dict(extra='anything')]:
            with self.assertRaises(ValueError):
                validate_args('set_initial_pose',dict(args,**change),MAP)

    def test_idempotent_and_goal_bound(self):
        result=self.submit()
        self.assertEqual(self.submit(),result)
        with self.assertRaisesRegex(ValueError,'ID_CONFLICT'):
            self.submit(args=dict(name='B',mapId=MAP))
        with self.assertRaisesRegex(ValueError,'UNRELATED_GOAL'):
            self.c.observe('other','succeeded')
        self.c.observe(result['goalId'],'running')
        self.c.observe(result['goalId'],'succeeded')
        self.assertEqual(self.submit()['status'],'succeeded')
        self.assertEqual(len(self.c.events),1)

    def test_cancel_and_expiry(self):
        goal=self.submit()['goalId']
        with self.assertRaisesRegex(ValueError,'BUSY'):
            self.c.renew('admin2','l2','s1',True)
        cancel=dict(command='navigation.cancel',requestId='q2',args=dict(targetRequestId='q1'))
        self.assertIsNone(self.submit(**cancel)['stopped'])
        self.submit(**cancel)
        self.now+=6
        self.c.poll()
        self.assertEqual(self.c.events,[('submit',goal),('cancel',goal)])
        self.c.observe(goal,'canceled')
        self.assertEqual(self.c.lookup('q1','admin1')['status'],'canceled')
        self.assertEqual(self.c.lookup('q2','admin1')['status'],'succeeded')

    def test_lost_lease_without_manual_cancel(self):
        goal=self.submit()['goalId']
        self.now+=6
        self.c.poll()
        self.c.revoke()
        self.assertEqual(self.c.events,[('submit',goal),('cancel',goal)])

    def test_restart_unknown_never_replays(self):
        self.submit()
        self.c.db.close()
        self.start('s2')
        self.assertEqual(self.submit(streamId='s2')['status'],'unknown')
        with self.assertRaisesRegex(ValueError,'BUSY'):
            self.submit(streamId='s2',requestId='new')
        with self.assertRaises(ValueError):
            self.c.lookup('q1','other')
        self.assertEqual(self.c.events,[])


class Resident(unittest.TestCase):
    def test_wait_and_backoff(self):
        stop=Mock()
        stop.is_set.side_effect=[False]*9+[True]
        log=Mock()
        creds=('test','url','secret')
        with patch.object(lan,'config',side_effect=[ValueError(),ValueError()]+[creds]*7), \
                patch.object(lan,'connect',side_effect=[ConnectionRefusedError()]*6+[PermissionError()]), \
                patch.object(lan.random,'uniform',return_value=1):
            lan.supervise('lan_auto',stop,None,None,log,None)
        self.assertEqual([c.args[0] for c in stop.wait.call_args_list],[3,3,1,2,5,10,30,30,60])
        self.assertEqual(sum('waiting_config' in c.args[0] for c in log.call_args_list),1)
        self.assertNotIn('secret',str(log.call_args_list))

    def test_heartbeat_expiry(self):
        relay=Mock(last_peer=0)
        with patch.object(lan.time,'monotonic',return_value=16),self.assertRaises(TimeoutError):
            lan.pump(relay,lan.Event(),None)
        relay.tick.assert_not_called()

    def test_readonly_and_foreign_stream(self):
        r=lan.Relay(Mock(),'fixture',lan.Feed(),None,None)
        r.resident='lan_readonly'
        r.nav=True
        r.request(example())
        r.ws.send.assert_not_called()
        r.request(dict(example(),streamId=r.identity['streamId']))
        self.assertIn('READ_ONLY',r.ws.send.call_args[0][0])
