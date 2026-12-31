"""Run a synthetic producer and optional loopback WebSocket sink; JSON metrics only."""
import tempfile
import threading
import time
import psutil
import sys
from websockets.sync.server import serve
from synthetic import Path, lan, seed, pose, loopback

duration = float(sys.argv[1])
mode = sys.argv[2]
assert mode in ('idle','stream','slow')


def sink(ws):
    for _ in ws:
        if mode == 'slow':
            time.sleep(.06)


def producer():
    due = lan.Counter()
    while not done.wait(.002):
        now = time.monotonic()
        for i,(topic,msg) in enumerate(data):
            hz = {'/scan':12,'/tf':30,'/odom':30,'/particlecloud':5}.get(topic,lan.TOPICS[topic][1])
            if hz and now >= due[i]:
                feed.receive(msg,topic)
                due[i] = now+1/hz


with tempfile.TemporaryDirectory() as temp, serve(sink,'127.0.0.1',0,compression=None) as server:
    done = threading.Event()
    threading.Thread(target=server.serve_forever,daemon=True).start()
    feed = lan.Feed()
    data = seed(feed, Path(temp))
    ws = None if mode == 'idle' else loopback(server.socket.getsockname()[1])
    relay = lan.Relay(ws,'test',feed,pose,Path(temp))
    relay.nav = True
    proc = psutil.Process()
    rss = peak = proc.memory_info().rss
    proc.cpu_percent()
    start = time.monotonic()
    thread = threading.Thread(target=producer,daemon=True)
    thread.start()
    try:
        while time.monotonic()-start < duration:
            if ws:
                relay.tick()
            peak = max(peak,proc.memory_info().rss)
            time.sleep(.01)
    finally:
        done.set()
        thread.join()
        elapsed = time.monotonic()-start
        print(mode,round(elapsed,2),'CPU%',proc.cpu_percent(),'RSS MiB',round(rss/1048576,2),round(peak/1048576,2),
              'bytes/s',int(relay.total/elapsed),'peak slots',feed.peak,'replaced',sum(feed.drops.values()),
              'sent',dict(relay.sent))
        if ws:
            ws.close()
        server.shutdown()
