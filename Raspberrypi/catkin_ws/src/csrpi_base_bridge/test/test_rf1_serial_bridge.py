#!/usr/bin/env python3

import importlib.util
from pathlib import Path
import threading
import time
import unittest


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "rf1_serial_bridge.py"
SPEC = importlib.util.spec_from_file_location("rf1_serial_bridge", SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BlockingSerial:
    def __init__(self):
        self.read_started = threading.Event()
        self.release_read = threading.Event()
        self.writes = []

    def readline(self, size=-1):
        self.read_started.set()
        self.release_read.wait(timeout=0.3)
        return b""

    def write(self, payload):
        self.writes.append(payload)

    def flush(self):
        pass

    def close(self):
        self.release_read.set()


class Rf1SerialBridgeLockTest(unittest.TestCase):
    def test_targets_expire_independently_of_upstream_zero(self):
        bridge = self.make_bridge(None)
        bridge.default_targets = (0.,) * 4
        bridge.target_timeout = 0.4
        bridge.last_vel_time = bridge.last_pwm_time = 10.
        bridge.target_sample = (10., (.1,) * 4)
        self.assertEqual(bridge.current_targets(10.1), (.1,) * 4)
        for now in (9., 10.41):
            self.assertEqual(bridge.current_targets(now), bridge.default_targets)
        bridge.last_pwm_time = 8.
        self.assertEqual(bridge.current_targets(10.1), bridge.default_targets)

    def test_unverified_stop_does_not_write_to_an_unknown_device(self):
        serial = BlockingSerial()
        bridge = self.make_bridge(serial)
        bridge.verified = False
        bridge.send_stop_burst()
        self.assertFalse(serial.writes)

    def make_bridge(self, conn):
        bridge = MODULE.Rf1SerialBridge.__new__(MODULE.Rf1SerialBridge)
        bridge.serial_conn = conn
        bridge.connection_lock = threading.Lock()
        bridge.serial_read_lock = threading.Lock()
        bridge.serial_write_lock = threading.Lock()
        return bridge

    def test_blocking_read_does_not_delay_writes(self):
        conn = BlockingSerial()
        bridge = self.make_bridge(conn)
        reader = threading.Thread(target=bridge.read_line_once)
        reader.start()
        self.assertTrue(conn.read_started.wait(timeout=0.1))

        started = time.monotonic()
        bridge.send_frame("W,0.000,0.000,0.000,0.000\n")
        elapsed = time.monotonic() - started

        conn.release_read.set()
        reader.join(timeout=0.5)
        self.assertLess(elapsed, 0.1)
        self.assertEqual(conn.writes, [b"W,0.000,0.000,0.000,0.000\n"])

    def test_stale_read_error_cannot_close_new_connection(self):
        old_conn = BlockingSerial()
        new_conn = BlockingSerial()
        bridge = self.make_bridge(new_conn)

        bridge.close_serial(expected_conn=old_conn)

        self.assertIs(bridge.current_connection(), new_conn)

    def test_shutdown_waits_for_outstanding_read(self):
        conn = BlockingSerial()
        bridge = self.make_bridge(conn)
        bridge.verified = False
        bridge.publish_ready = lambda _: None
        reader = threading.Thread(target=bridge.read_line_once)
        reader.start()
        self.assertTrue(conn.read_started.wait(.2))
        closer = threading.Thread(target=bridge.close_serial)
        closer.start()
        self.assertFalse(conn.release_read.wait(.04))
        conn.release_read.set()
        reader.join(.5)
        closer.join(.5)
        self.assertFalse(closer.is_alive())
        self.assertIsNone(bridge.current_connection())


if __name__ == "__main__":
    unittest.main()
