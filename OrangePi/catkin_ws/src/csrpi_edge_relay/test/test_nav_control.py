import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from synthetic import lan
from nav_control import Channel, Control
from test_resident import example, MAP


class Navigation(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.driver=Mock()
        self.driver.prepare.return_value='real-goal-id'
        self.driver.status.return_value=(None,'',None)
        self.now=10.
        self.output=[]
        self.grid=SimpleNamespace(key=MAP)
        self.lease=dict(op='control_lease',actor={'userId':'admin1'},leaseId='l1',action='renew')
        self.connect('s1')

    def connect(self, stream):
        args=(bytes(range(32)),'fixture',stream)
        self.pc=Channel(*args,'pc')
        self.c=Control(Path(self.tmp.name)/'tasks.db',Channel(*args),self.driver,
                       lambda f:self.output.append(self.pc.unpack(f)),lambda:self.now)
        self.addCleanup(self.c.db.close)

    def send(self,frame):
        self.c.receive(self.pc.pack(frame),self.grid)
        return self.output[-1]

    def test_bad_signature_replay_and_session(self):
        frame=self.pc.pack(self.lease)
        for bad in [dict(frame,seq=True),dict(frame,mac='incorrect'),dict(frame,payload='{}')]:
            with self.assertRaises(ValueError):
                self.c.receive(bad,self.grid)
        self.c.receive(frame,self.grid)
        with self.assertRaises(ValueError):
            self.c.receive(frame,self.grid)
        self.connect('s2')
        with self.assertRaises(ValueError):
            self.c.receive(frame,self.grid)
        self.driver.start.assert_not_called()

    def test_negotiated_only(self):
        for mode,ack,enabled in [('lan_readonly',1,False),('lan_auto',0,False),('lan_auto',1,True)]:
            ws=Mock()
            r=lan.Relay(ws,'fixture',lan.Feed(),None,Path(self.tmp.name))
            r.resident,r.driver=mode,self.driver
            r.read=lambda:dict(r.identity,op='hello_ack',accepted=True,navMode='readonly',
                               controlMode='leased',controlVersion=ack)
            with patch('nav_control.control_key',return_value=bytes(range(32))):
                r.handshake('test')
            self.assertEqual(bool(r.control),enabled)
            if enabled:
                self.addCleanup(r.control.close)
            self.assertNotIn('control_signed',str(ws.send.call_args))

    def test_lease_busy_and_revoke(self):
        self.assertEqual(self.send(example())['code'],'NO_LEASE')
        self.send(self.lease)
        self.assertFalse(self.send(dict(self.lease,leaseId='l2'))['accepted'])
        self.assertEqual(self.send(example())['status'],'accepted')
        self.send(dict(self.lease,action='revoke'))
        self.driver.cancel.assert_called_once()
        self.now+=6
        self.c.poll()
        self.assertEqual(self.output[-1]['status'],'unknown')
        self.assertIsNone(self.output[-1]['stopped'])

    def test_ledger_restart_expiry(self):
        self.send(self.lease)
        self.send(example())
        self.assertEqual(self.send(example())['status'],'accepted')
        self.assertEqual(self.send(dict(example(),args={'mapId':MAP,'name':'B'}))['code'],'ID_CONFLICT')
        self.now+=6
        self.c.poll()
        self.c.close()
        self.driver.cancel.assert_called_once()
        self.connect('s2')
        self.assertEqual(self.send(example())['status'],'unknown')
        self.driver.start.assert_called_once()

    def test_result_and_cancel(self):
        self.send(self.lease)
        self.send(example())
        self.driver.status.return_value=('running','',None)
        self.c.poll()
        self.assertEqual(self.output[-1]['goalId'],'real-goal-id')
        req=dict(example(),command='navigation.cancel',requestId='q2',args={'targetRequestId':'q1'})
        self.assertIsNone(self.send(req)['stopped'])
        self.send(req)
        self.driver.cancel.assert_called_once()
        self.driver.status.return_value=('canceled','ACTION_2',True)
        self.c.poll()
        self.assertEqual([r['status'] for r in self.output[-2:]],['canceled','succeeded'])
        self.assertTrue(self.output[-1]['stopped'])
        self.assertEqual(self.send(dict(req,command='navigation.get_request',requestId='q3'))['status'],'canceled')

    def test_map_pose_and_busy(self):
        self.send(self.lease)
        self.grid=None
        self.assertEqual(self.send(example())['code'],'MAP_CHANGED')
        self.grid=SimpleNamespace(key=MAP)
        for command in ('send_goal','set_initial_pose'):
            args=dict(x=1,y=0,yaw=.1,mapId=MAP,frameId='map')
            frame=dict(example(),command='navigation.'+command,requestId=command,args=args)
            self.assertEqual(self.send(frame)['status'],'accepted')
            self.assertEqual(self.send(example())['code'],'BUSY')
            self.c.finish('succeeded','OK',True)

    def test_disconnect_does_not_stop_local(self):
        self.send(self.lease)
        self.c.close()
        self.driver.cancel.assert_not_called()
