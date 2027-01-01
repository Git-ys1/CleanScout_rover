"""C-side acceptance sink. No storage, no control op, no forwarding."""
import argparse
import hmac
import ipaddress
import json
import math
import os
import threading
import time
import uuid
from websockets.sync.server import serve
from websockets.exceptions import ConnectionClosed
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from lan_readonly import TOPICS, MAX_BYTES, MAX_CELLS


def check(condition):
    if not condition:
        raise ValueError('invalid frame')


class Receiver:
    def __init__(self, device, token, mode='v1'):
        self.device, self.token, self.mode = device, token, mode
        self.active = None
        self.lock = threading.Lock()
        self.rejected = 0

    def accept(self, frame, stream):
        check(frame.get('deviceId') == self.device and stream == self.active)
        op = frame['op']
        if op in ('heartbeat','telemetry'):
            return
        check(self.mode in ('v1','slow') and frame['streamId'] == stream and frame['navVersion'] == 1)
        key = op
        if op == 'nav_message':
            key = frame['topic']
            check(key in TOPICS and frame['type'] == TOPICS[key][0])
            msg = frame['msg']
            if key == '/map':
                cells = msg['info']['width'] * msg['info']['height']
                check(0 < cells <= MAX_CELLS and cells == len(msg['data']))
            if key == '/scan':
                check(all(r is None or math.isfinite(r) for r in msg['ranges']))
            check(frame['mapId'] == self.map_id)
        elif op == 'nav_catalog':
            check(frame['control']['enabled'] is False)
            check(all(p['mapId'] == frame['mapId'] for p in frame['points']))
            check({t['topic']:t['type'] for t in frame['topics']} == {t:v[0] for t,v in TOPICS.items()})
        else:
            check(op in ('nav_snapshot_done','nav_error'))
        check(isinstance(frame['sentAtMs'],int) and type(frame['seq']) is int)
        if frame['seq'] <= self.seq.get(key,0):
            self.rejected += 1
            return False
        self.seq[key] = frame['seq']
        if op == 'nav_catalog':
            self.map_id = frame['mapId']
        return True

    def __call__(self, ws):
        try:
            if ws.request.path != '/edge/ros':
                return ws.close(1008)
            hello = json.loads(ws.recv(timeout=5))
            if (hello.get('op') != 'hello' or hello.get('deviceId') != self.device
                    or not hmac.compare_digest(hello.get('token','').encode(),self.token.encode())):
                ws.send(json.dumps(dict(op='hello_ack',accepted=False)))
                return ws.close(1008)
            stream = str(uuid.UUID(hello['streamId']))
            legacy = ['odom','scan_summary','navigation_readonly_v1']
            check(hello['capabilities'] in (legacy, legacy+['navigation_catalog_v1']))
            with self.lock:
                self.active, self.seq, self.map_id = stream, {}, None
            ack = dict(op='hello_ack',deviceId=self.device,accepted=True)
            if self.mode != 'legacy':
                ack.update(streamId=stream,navMode='readonly',navVersion=2 if self.mode=='wrong' else 1)
            ws.send(json.dumps(ack))
            requested = False
            for data in ws:
                frame = json.loads(data)
                with self.lock:
                    if self.accept(frame,stream) is False:
                        continue
                print(frame.get('topic',frame['op']),frame.get('seq','-'),len(data),
                      frame.get('code',''),frame.get('ok',''),flush=True)
                if frame['op']=='nav_catalog' and frame['mapId'] and not requested:
                    requested = True
                    ws.send(json.dumps(dict(op='nav_snapshot_request',deviceId=self.device,
                        navVersion=1,streamId=stream,requestId='test-1',resources=['catalog','map','tf_static'])))
                if self.mode == 'slow':
                    time.sleep(.15)
        except (ConnectionClosed, TimeoutError, KeyError, ValueError, AttributeError, TypeError):
            ws.close(1008)


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--host',default='127.0.0.1')
    p.add_argument('--port',type=int,default=3013)
    p.add_argument('--mode',choices=['v1','legacy','wrong','slow'],default='v1')
    a=p.parse_args()
    ip=ipaddress.IPv4Address(a.host)
    if not ip.is_loopback:
        from lan_readonly import endpoint
        endpoint('ws://%s:%d/edge/ros' % (ip,a.port))
    secret=os.environ.pop('EDGE_DEVICE_TOKEN','').strip()
    device=os.getenv('EDGE_DEVICE_ID','')
    if not secret or not device:
        p.error('Set EDGE_DEVICE_ID and EDGE_DEVICE_TOKEN')
    with serve(Receiver(device,secret,a.mode),str(ip),a.port,compression=None,max_size=MAX_BYTES) as server:
        print('Listening',ip,a.port,a.mode,flush=True)
        server.serve_forever()
