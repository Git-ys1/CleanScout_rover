"""Temporarily use Pi 5 Max Pins 15/16 as open-drain I2C, without a boot overlay."""

import fcntl
from pathlib import Path
import os
import struct
import sys
import time


def request(number, size, read_only=False):
    direction = 2 if read_only else 3
    return (direction << 30) | (size << 16) | (0xB4 << 8) | number


class Bus:
    def __init__(self, line):
        self.line = line

    def set(self, sda, scl):
        fcntl.ioctl(self.line, request(9, 64), bytes((sda, scl)) + bytes(62))
        until = time.perf_counter_ns() + 12000
        while time.perf_counter_ns() < until:
            pass

    def levels(self):
        return fcntl.ioctl(self.line, request(8, 64), bytes(64))[:2]

    def bit(self, sda):
        self.set(sda, 0)
        self.set(sda, 1)
        deadline = time.monotonic() + 0.025
        while True:
            data, clock = self.levels()
            if clock:
                break
            if time.monotonic() >= deadline:
                raise OSError('clock line held low')
        self.set(sda, 0)
        return data

    def send(self, value, name):
        for position in range(7, -1, -1):
            self.bit((value >> position) & 1)
        if self.bit(1):
            raise OSError(f'no ACK for {name}')

    def receive(self, last):
        value = 0
        for _ in range(8):
            value = (value << 1) | self.bit(1)
        self.bit(int(last))
        return value

    def start(self):
        self.set(1, 1)
        if self.levels() != b'\x01\x01':
            raise OSError('I2C lines are not both released high')
        self.set(0, 1)
        self.set(0, 0)

    def stop(self):
        self.set(0, 0)
        self.set(0, 1)
        self.set(1, 1)

    def query(self, resource, command):
        for _ in range(5):
            self.start()
            try:
                self.send(0x2C << 1, 'address 0x2c')
                for name, value in [('resource', resource), ('read command', command), ('length', 4)]:
                    self.send(value, name)
            finally:
                self.stop()
            time.sleep(0.005)
            self.start()
            try:
                self.send((0x2C << 1) | 1, 'read address 0x2c')
                result = bytes(self.receive(last=index == 3) for index in range(4))
            finally:
                self.stop()
            if result[0] == 0:
                return result[1:]
            if result[0] != 64:
                raise OSError(f'ReSpeaker status {result[0]}')
        raise OSError('temporary busy status persisted')


options = sys.argv[1:]
if any(option not in ('--dfu', '--swap', '--levels') for option in options):
    raise SystemExit('Usage: read_xvf_version.py [--dfu] [--swap] [--levels]')
dfu = '--dfu' in options
if Path('/proc/device-tree/model').read_bytes().rstrip(b'\0') != b'RK3588 OPi 5 Max':
    raise SystemExit('Board profile mismatch')
with open('/dev/gpiochip1', 'rb', buffering=0) as chip:
    info = fcntl.ioctl(chip, request(1, 68, read_only=True), bytes(68))
    if info[32:64].rstrip(b'\0') != b'gpio1':
        raise SystemExit('GPIO1 label mismatch')
    # Pin 15/16 = GPIO1_A2/A3. Output and open drain flags, initially released.
    offsets = (3, 2) if '--swap' in options else (2, 3)
    line_request = struct.pack('=64II64s32sIi', *offsets, *([0] * 62), 2 | 8,
                               b'\1\1', b'xvf-version-read', 2, 0)
    line = struct.unpack_from('=i', fcntl.ioctl(chip, request(3, len(line_request)), line_request),
                              len(line_request) - 4)[0]
try:
    bus = Bus(line)
    if '--levels' in options:
        for levels in ((1, 1), (0, 1), (1, 1), (1, 0), (1, 1)):
            bus.set(*levels)
            measured = tuple(bus.levels())
            print(f'GPIO requested={levels}, measured={measured}', flush=True)
            if measured != levels:
                raise OSError('GPIO line levels did not match open-drain request')
        raise SystemExit(0)
    command = (0xF0, 0xD8) if dfu else (0x30, 0x80)
    version = bus.query(*command)
    print('ReSpeaker DFU_GETVERSION' if dfu else 'ReSpeaker VERSION', '.'.join(map(str, version)))
except OSError as error:
    raise SystemExit(str(error))
finally:
    os.close(line)
