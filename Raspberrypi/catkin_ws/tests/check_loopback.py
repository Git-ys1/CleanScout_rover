#!/usr/bin/env python3
"""No real serial ports. Run after sourcing use_cleanscout_local.sh."""
import asyncio
import json
import os
from pathlib import Path
import pty
import signal
import socket
import subprocess
import tempfile
import tty

import websockets


async def test():
    master, slave = pty.openpty()
    tty.setraw(slave)
    name = os.ttyname(slave)
    if not name.startswith('/dev/pts/'):
        raise RuntimeError("not a pseudo-terminal")
    os.set_blocking(master, False)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, ROS_MASTER_URI='http://127.0.0.1:%d' % port,
               ROS_IP='127.0.0.1', NO_PROXY='127.0.0.1', no_proxy='127.0.0.1')
    for key in ('ROS_HOSTNAME', 'EDGE_DEVICE_TOKEN', 'HTTP_PROXY', 'HTTPS_PROXY',
                'http_proxy', 'https_proxy', 'ALL_PROXY', 'all_proxy'):
        env.pop(key, None)
    frames = []
    done = asyncio.get_running_loop().create_future()
    feedback = False

    async def wire():
        buf = b''
        while True:
            if feedback:
                os.write(master, b'VEL,0,0,0,0,0,0,0,0\r\nPWM,0,0,0,0\r\n')
            try:
                buf += os.read(master, 16384)
            except BlockingIOError:
                pass
            *lines, buf = buf.split(b'\n')
            frames.extend(line.decode().strip() for line in lines)
            await asyncio.sleep(.05)

    zero = 'W,0.000,0.000,0.000,0.000'
    async def server(ws, path):
        nonlocal feedback
        try:
            hello = json.loads(await ws.recv())
            assert hello['topics']['cmd_vel'] == '/cmd_vel_nav'
            assert set(hello['capabilities']) == {'manual_control', 'odom', 'scan_summary'}
            assert not hello['token']
            await asyncio.sleep(.75)
            assert not frames, "TX before feedback"
            feedback = True
            await ws.send(json.dumps(dict(op='hello_ack', accepted=True)))
            while True:
                msg = json.loads(await ws.recv())
                if msg['op'] == 'telemetry' and msg.get('odom') and len(frames) > 10:
                    assert 'fans' not in msg and msg['odom']['vx'] == 0
                    break
            assert set(frames) == {zero}
            print("PASS no early TX, hello, odom telemetry, idle zero")
            await ws.send(json.dumps(dict(op='manual_control', vx=-1, vy=0.5, holdMs=350)))
            await asyncio.sleep(.6)
            assert 'W,0.150,-0.150,-0.150,0.150' in frames, frames[-10:]
            await asyncio.sleep(.6)
            assert frames[-8:] == [zero] * 8
            print("PASS reverse blocked, lateral limit, wheel order, expiry")
            await ws.send(json.dumps(dict(op='manual_control', vx=.12, holdMs=1400)))
            await asyncio.sleep(.35)
            assert frames[-1] == 'W,0.120,0.120,0.120,0.120'
            await ws.send(json.dumps(dict(op='stop')))
            await asyncio.sleep(.3)
            assert frames[-5:] == [zero] * 5
            await ws.send(json.dumps(dict(op='manual_control', vx=.11, holdMs=1400)))
            await asyncio.sleep(.3)
            assert frames[-1] == 'W,0.110,0.110,0.110,0.110'
            await ws.close()
            await asyncio.sleep(.8)
            assert frames[-8:] == [zero] * 8
            print("PASS explicit stop and WebSocket disconnect")
            feedback = False
            await asyncio.sleep(1.1)
            assert frames[-3:] == ['STOP'] * 3, frames[-4:]
            done.set_result(True)
        except Exception as exc:
            if not done.done():
                done.set_exception(exc)

    calls = 0
    async def accept(ws, path=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            await server(ws, path)
        else:
            await ws.recv()
            await ws.send(json.dumps(dict(op='hello_ack', accepted=True)))
            await ws.wait_closed()

    async with websockets.serve(accept, '127.0.0.1', 0) as listener:
        url = 'ws://127.0.0.1:%d/edge/ros' % listener.sockets[0].getsockname()[1]
        with tempfile.TemporaryFile() as log:
            proc = subprocess.Popen(['roslaunch', '-p', str(port),
                                     str(Path(__file__).with_name('loopback.launch')),
                                     'pty:=' + name, 'endpoint:=' + url],
                                    env=env, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True)
            task = asyncio.create_task(wire())
            try:
                await asyncio.wait_for(done, 22)
                for _ in range(90):
                    if proc.poll() is not None:
                        break
                    await asyncio.sleep(.1)
                assert proc.poll() is not None, "required RF1 failure did not stop launch"
                log.seek(0)
                assert b'lost RF1 telemetry' in log.read()
                assert calls > 1, "WebSocket reconnect not tested"
                print("PASS reconnect, feedback loss, STOP x3 and launch shutdown")
            except Exception:
                log.seek(0)
                print(log.read().decode(errors='replace')[-1400:])
                raise
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGINT)
                    proc.wait(timeout=12)
                task.cancel()
                os.close(master)
                os.close(slave)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit("Assertions required")
    asyncio.run(test())
