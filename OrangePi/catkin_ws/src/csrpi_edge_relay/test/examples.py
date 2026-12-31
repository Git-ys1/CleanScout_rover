"""Print redacted synthetic JSONL only; never load real credentials or points."""
import tempfile
from synthetic import Path, lan, seed, pose


class Example:
    def send(self, raw):
        print(raw)

    def recv_data(self, **kwargs):
        ack = lan.encode(dict(relay.identity, op='hello_ack',accepted=True,navMode='readonly'))
        print(ack)
        return 1,ack

    def settimeout(self, seconds):
        pass


with tempfile.TemporaryDirectory() as tmp:
    feed = lan.Feed()
    seed(feed,Path(tmp))
    relay = lan.Relay(Example(),'fixture',feed,pose,Path(tmp))
    relay.handshake('<redacted>')
    relay.tick()
    for req,names in [('r1',list(lan.RESOURCES)),('r2',['unknown'])]:
        frame = dict(relay.identity,op='nav_snapshot_request',requestId=req,resources=names)
        print(lan.encode(frame))
        relay.request(frame)
