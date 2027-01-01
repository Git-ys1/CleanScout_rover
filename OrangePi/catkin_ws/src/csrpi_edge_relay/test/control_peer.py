"""JSONL peer for V's test client. No ROS or device access. Test vector only."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from nav_control import Channel,Control


class Simulated:
    phase = None
    def prepare(self, name, args, grid):
        return 'fixture-goal'
    def start(self):
        self.phase='running'
    def status(self,stopping):
        if stopping:
            return 'canceled','FIXTURE',True
        return self.phase,'FIXTURE',None
    def cancel(self):
        pass


with TemporaryDirectory() as tmp:
    channel=Channel(bytes(range(32)),'fixture','s1')
    app=Control(Path(tmp)/'demo.sqlite',channel,Simulated(),
                lambda f:print(json.dumps(f),flush=True))
    try:
        for line in sys.stdin:
            app.receive(json.loads(line),SimpleNamespace(key='1'*64))
            app.poll()
    finally:
        app.close()
