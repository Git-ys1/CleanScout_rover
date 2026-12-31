#!/usr/bin/env python3
"""C-6.0.2 stationary test: no TX descriptor, no command subscribers."""
import math
import os
import select
import stat
import time
from contextlib import contextmanager
from pathlib import Path


def parse_line(line):
    fields = line.rstrip(b"\r").split(b",")
    tag = fields.pop(0)
    if (tag, len(fields)) not in ((b"VEL", 8), (b"PWM", 4)):
        return None
    try:
        values = list(map(float if tag == b"VEL" else int, fields))
    except ValueError:
        return None
    if not all(math.isfinite(x) and abs(x) <= 1000 for x in values):
        return None
    return tag, values


@contextmanager
def receive_port():
    import fcntl
    import termios
    fd = os.open("/dev/clbbase", os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        desc = os.fstat(fd)
        path = Path("/sys/dev/char/%d:%d" % (os.major(desc.st_rdev), os.minor(desc.st_rdev)))
        if not stat.S_ISCHR(desc.st_mode) or "fc8c0000.usb" not in path.resolve().parts:
            raise RuntimeError("wrong RF1 physical port")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.ioctl(fd, termios.TIOCEXCL)
        original = termios.tcgetattr(fd)
        try:
            opts = termios.tcgetattr(fd)
            opts[:6] = [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL,
                        0, termios.B115200, termios.B115200]
            opts[6][termios.VMIN] = 1
            opts[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSAFLUSH, opts)
            yield fd
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, original)
    finally:
        os.close(fd)


def main():
    import rospy
    from std_msgs.msg import Float32MultiArray, Int16MultiArray

    rospy.init_node("rf1_rx_only")
    publishers = {b"VEL": rospy.Publisher("/rf1/vel", Float32MultiArray, queue_size=5),
                  b"PWM": rospy.Publisher("/rf1/pwm", Int16MultiArray, queue_size=5)}
    with receive_port() as fd:
        deadline = time.monotonic() + 3
        tail = b""
        while not rospy.is_shutdown():
            if time.monotonic() > deadline:
                raise RuntimeError("no fresh RF1 VEL; stopping stationary test")
            if not select.select([fd], [], [], 0.2)[0]:
                continue
            chunk = os.read(fd, 4096)
            if not chunk:
                raise RuntimeError("RF1 disconnected")
            *lines, tail = (tail + chunk).split(b"\n")
            if len(tail) > 512:
                raise RuntimeError("invalid RF1 framing")
            for line in lines:
                parsed = parse_line(line)
                if parsed:
                    tag, values = parsed
                    if tag == b"VEL":
                        deadline = time.monotonic() + 1
                    publishers[tag].publish(data=values)


if __name__ == "__main__":
    main()
