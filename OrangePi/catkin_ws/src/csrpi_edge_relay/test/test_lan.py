import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from websockets.sync.server import serve

from synthetic import lan, pose, seed, loopback, grid, tf
from receiver import Receiver


class Capture:
    def __init__(self):
        self.frames = []

    def send(self, raw):
        self.frames.append(json.loads(raw))


class Protocol(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.feed = lan.Feed()
        self.data = seed(self.feed, self.root)
        self.ws = Capture()
        self.relay = lan.Relay(self.ws,'fixture',self.feed,pose,self.root)
        self.relay.nav = True
        self.relay.tick()
        self.frames = self.ws.frames

    def test_topics(self):
        events = [f for f in self.frames if f['op'].startswith('nav_')]
        self.assertEqual([f.get('topic',f['op']) for f in events[:3]],['nav_catalog','/map','/tf_static'])
        self.assertEqual([p['name'] for p in events[0]['points'] if p['valid']],['A','B'])
        self.assertTrue(all(t['available'] for t in events[0]['topics']))
        sent = {f['topic']:f['msg'] for f in events[1:]}
        self.assertEqual(sent.keys(),lan.TOPICS.keys())
        self.assertEqual(sent['/map']['data'].count(-1),1)
        self.assertEqual(len(sent['/scan']['ranges']),1440)
        self.assertEqual(sent['/scan']['ranges'][:5],[1,None,None,None,2])
        self.assertEqual(sent['/scan']['header']['stamp'],dict(secs=1700000000,nsecs=123))
        self.assertEqual(sent[lan.TEB+'local_plan']['poses'],[])
        for key in ('/tf','/tf_static'):
            self.assertEqual(len(sent[key]['transforms']),2)
        self.relay.tick()
        self.assertEqual(self.relay.seq['/map'],1)

    def test_latched_static_before_map(self):
        feed = lan.Feed()
        for topic, msg in self.data:
            if topic == lan.TF:
                feed.receive(msg, topic)
        feed.receive(grid(), '/map')
        relay = lan.Relay(Capture(), 'fixture', feed, pose, self.root)
        relay.nav = True
        relay.tick()
        self.assertEqual(len(relay.static), 2)
        self.assertEqual(relay.seq[lan.TF], 1)

    def test_map_change(self):
        msg = grid()
        msg.data[1] = 0
        self.feed.receive(msg,'/map')
        self.relay.tick()
        self.assertEqual(self.relay.points,[])
        self.assertFalse(self.relay.linked(time.monotonic()))
        self.assertEqual(self.relay.seq['/map'],2)
        msg.info.width = lan.MAX_CELLS
        self.feed.receive(msg,'/map')
        self.relay.tick()
        self.assertIsNone(self.relay.grid)
        self.assertIn('NAV_MESSAGE_TOO_LARGE',[f.get('code') for f in self.frames])
        msg.info.width = 10
        self.feed.receive(msg,'/map')
        self.relay.tick()
        self.assertIsNone(self.relay.grid)

    def test_invalid_points(self):
        (self.root/self.relay.grid.key/'A.json').write_text('{}')
        self.relay.digest_time = 0
        self.relay.tick()
        self.assertFalse(self.relay.points[0]['valid'])
        self.assertIsNone(self.relay.points[0]['x'])

    def test_request(self):
        req=dict(self.relay.identity,op='nav_snapshot_request',resources=list(lan.RESOURCES),requestId='snapshot')
        self.relay.request(req)
        self.assertTrue(self.frames[-1]['ok'])
        self.assertEqual([f['requestId'] for f in self.frames[-4:]],['snapshot']*4)
        self.relay.request(req)
        self.assertEqual(self.frames[-1]['op'],'nav_error')
        self.relay.request(dict(req,requestId='b',resources=['/cmd_vel']))
        self.assertEqual(self.frames[-1]['op'],'nav_error')
        n=len(self.frames)
        self.relay.request(dict(req,op='manual_control'))
        self.relay.request(dict(req,streamId='other'))
        self.assertEqual(n,len(self.frames))

    def test_missing_static(self):
        self.relay.static=()
        self.relay.snapshot(['tf_static'],'missing')
        self.assertEqual(self.frames[-1]['missing'],['tf_static'])
        self.assertFalse(self.frames[-1]['ok'])

    def test_expired_sources(self):
        with patch.object(time,'monotonic',return_value=time.monotonic()+2):
            self.relay.tick()
        self.assertEqual(self.relay.seq['/scan'],1)
        reasons={t['topic']:t['reason'] for t in self.relay.catalog['topics']}
        self.assertEqual(reasons['/scan'],'STALE')
        self.assertFalse(reasons['/map'])

    def test_backpressure(self):
        for _ in range(4000):
            self.feed.receive(self.data[5][1],'/scan')
            self.feed.receive(self.data[3][1],'/tf')
            self.feed.receive(self.data[11][1],lan.RESULT)
        self.assertLessEqual(self.feed.peak,32)
        self.assertEqual(len(self.feed.results),16)
        self.assertGreater(self.feed.drops['/scan'],3900)
        self.assertIn('NAV_RESULT_OVERFLOW',self.feed.errors)

    def test_replay(self):
        sink=Receiver('fixture','')
        sink.active=self.relay.identity['streamId']
        sink.seq={}
        frame=next(f for f in self.frames if f['op']=='nav_catalog')
        self.assertTrue(sink.accept(dict(frame,seq=2),sink.active))
        for i in (2,1):
            self.assertFalse(sink.accept(dict(frame,seq=i),sink.active))
        self.assertEqual(sink.rejected,2)

    def test_endpoints(self):
        for h in ('127.0.0.1','localhost','172.32.0.1','169.254.1.2','10.1.1.1@8.8.8.8','8.8.8.8'):
            with self.assertRaises(ValueError):
                lan.endpoint('ws://%s:3013/edge/ros'%h)
        self.assertEqual(lan.endpoint('ws://192.168.1.10:3013/edge/ros'),('192.168.1.10',3013))

    def test_size_unsupported_client_and_fail_closed(self):
        with patch.object(lan.websocket, '__version__', '0.53.0'):
            with self.assertRaises(ValueError):
                lan.check_client()
        with patch.object(lan,'MAX_BYTES',1000):
            self.relay.snapshot(['map'],'too-big')
        self.assertEqual(self.frames[-2]['code'],'NAV_MESSAGE_TOO_LARGE')
        self.assertFalse(self.frames[-1]['ok'])

    def test_no_follow(self):
        import socket
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0))
            listener.listen()
            port=listener.getsockname()[1]
            def redirect():
                with listener.accept()[0] as client:
                    client.recv(4096)
                    client.sendall(('HTTP/1.1 302 Found\r\nLocation: ws://127.0.0.1:%d/edge/ros\r\n\r\n'%port).encode())
            thread=threading.Thread(target=redirect,daemon=True)
            thread.start()
            with self.assertRaises(ValueError):
                loopback(port)
            thread.join(1)
            listener.settimeout(.1)
            with self.assertRaises(socket.timeout):
                listener.accept()

    def test_handshakes(self):
        ids=set()
        for mode in ('legacy','wrong','reject','v1','v1'):
            token=os.urandom(16).hex()
            sink=Receiver('fixture',token,mode)
            with serve(sink,'127.0.0.1',0,compression=None) as server:
                threading.Thread(target=server.serve_forever,daemon=True).start()
                ws=loopback(server.socket.getsockname()[1])
                try:
                    feed=lan.Feed()
                    seed(feed,self.root)
                    relay=lan.Relay(ws,'fixture',feed,pose,self.root)
                    ids.add(relay.identity['streamId'])
                    if mode=='reject':
                        with self.assertRaises(PermissionError):
                            relay.handshake('bad')
                        self.assertEqual(relay.total>0,True)
                        continue
                    relay.handshake(token)
                    relay.tick()
                    self.assertEqual(relay.nav,mode=='v1')
                    if relay.nav:
                        relay.request(relay.read())
                        for _ in range(100):
                            if sink.seq.get('nav_snapshot_done'):
                                break
                            time.sleep(.01)
                        self.assertEqual(sink.seq['/map'],2)
                        self.assertEqual(sink.seq['/tf_static'],2)
                        self.assertEqual(sink.seq['nav_snapshot_done'],1)
                    else:
                        self.assertFalse(relay.seq)
                finally:
                    ws.close()
                    server.shutdown()
        self.assertEqual(len(ids),5)
