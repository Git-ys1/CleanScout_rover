"""Local transport fixture: actual reconnect loop, no ROS publishers or robot."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch, Mock
from synthetic import lan, pose, seed

if __name__ == '__main__':
    port = int(sys.argv[1])
    secret = os.environ.pop('EDGE_TEST_SECRET')
    stop = threading.Event()
    with tempfile.TemporaryDirectory() as root:
        points = Path(root)/'.ros'/'cleanscout'
        points.mkdir(parents=True)
        def subscribe(topic, kind, feed):
            if topic == '/map':
                seed(feed, points)
            return Mock()

        def log(message):
            print(message, flush=True)

        def stats(relay):
            if relay.sent['nav_snapshot_done'] and not getattr(relay,'reported',False):
                relay.reported = True
                print('snapshot', relay.identity['streamId'], flush=True)
        timer = threading.Timer(18, stop.set)
        timer.daemon = True
        timer.start()
        connect = lan.connect
        def local(url):
            with patch.object(lan, 'endpoint', return_value=('127.0.0.1',port)):
                return connect('ws://127.0.0.1:%d/edge/ros' % port)
        def finish():
            sys.stdin.readline()
            stop.set()
        threading.Thread(target=finish, daemon=True).start()
        with patch.object(Path,'home',return_value=Path(root)), \
                patch.object(lan, 'config', return_value=('nav-test-device','fixture',secret)), \
                patch.object(lan, 'connect', local):
            sys.exit(lan.supervise('lan_auto',stop,subscribe,pose,log,stats))
