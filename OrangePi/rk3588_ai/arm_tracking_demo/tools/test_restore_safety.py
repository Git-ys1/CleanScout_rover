#!/usr/bin/env python3
"""Hardware-free regression tests for restoration safety boundaries."""
import contextlib
import io
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent))
sys.path.insert(0, str(TOOLS.parent.parent))

import arm_servo_tune as tune
from arm_driver import ArmDriver, ArmDriverError
from arm_grasp_pipeline.serial_servo_adapter import SerialServoArmAdapter


class RestoreSafetyTests(unittest.TestCase):
    def setUp(self):
        self.environment = mock.patch.dict(os.environ, {"ROBOT_DRY_RUN": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_wrong_servo_reply_is_not_assigned_to_requested_id(self):
        serial_obj = mock.Mock()
        with mock.patch.object(tune, "transact", return_value="#004P1500!"):
            self.assertEqual(tune.read_positions(serial_obj, [5]), {5: None})
        serial_obj.reset_input_buffer.assert_called_once()

    def test_mixed_replies_select_requested_id_and_reject_invalid_pwm(self):
        with mock.patch.object(tune, "transact", side_effect=["#004P1200!#005P1112!", "#005P9999!"]):
            self.assertEqual(tune.read_positions(mock.Mock(), [5, 5]), {5: None})
        with mock.patch.object(tune, "transact", return_value="#004P1200!#005P1112!"):
            self.assertEqual(tune.read_positions(mock.Mock(), [5]), {5: 1112})

    def test_cli_nudge_never_uses_cached_value_after_failed_prad(self):
        with mock.patch.object(tune, "open_serial"), mock.patch.object(tune, "read_positions", return_value={0: None}), mock.patch.object(tune, "move_servos") as move:
            with self.assertRaises(SystemExit):
                tune.main(["--nudge", "0=10", "--values", "0=1500"])
            move.assert_not_called()

    def test_cli_save_never_uses_commanded_value_after_failed_prad(self):
        with mock.patch.object(tune, "open_serial"), mock.patch.object(tune, "read_positions", return_value={0: None}), mock.patch.object(tune, "save_start_pose") as save:
            with self.assertRaises(SystemExit):
                tune.main(["--read", "0", "--save-start-pose", "--ids", "0", "--values", "0=1500"])
            save.assert_not_called()

    def test_interactive_nudge_and_save_refuse_stale_readback(self):
        args = type("Args", (), dict(serial_port="FORBIDDEN", baudrate=115200, timeout=.1, ids="0", duration_ms=1500, config=str(tune.DEFAULT_CONFIG), dry_run=False))()
        with mock.patch.object(tune, "open_transport"), mock.patch("builtins.input", side_effect=["read 0", "nudge 0=10", "save 0", "quit"]), mock.patch.object(tune, "read_positions", side_effect=[{0: 1500}, {0: None}, {0: None}]), mock.patch.object(tune, "move_servos") as move, mock.patch.object(tune, "save_start_pose") as save:
            self.assertEqual(tune.interactive(args), 0)
            move.assert_not_called()
            save.assert_not_called()

    def test_environment_dry_run_blocks_serial_and_config_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yaml"
            original = tune.DEFAULT_CONFIG.read_bytes()
            config.write_bytes(original)
            with mock.patch.dict(os.environ, {"ROBOT_DRY_RUN": "1"}), mock.patch.object(tune, "open_serial", side_effect=AssertionError("hardware forbidden")):
                self.assertEqual(tune.main(["--config", str(config), "--serial_port", "FORBIDDEN", "--set", "0=1500,1=1907,2=1900,3=900,4=1500,5=1500", "--nudge", "3=20", "--save-start-pose", "--ids", "0-5"]), 0)
            self.assertEqual(config.read_bytes(), original)
            self.assertFalse(config.with_suffix(".yaml.bak").exists())

    def test_dry_run_transport_preserves_multi_servo_packet(self):
        transport = tune.DryRunSerial({0: 1500, 5: 1112})
        command = tune.pack_move({0: 1500, 5: 2000}, 1500)
        self.assertEqual(command, "{#000P1500T1500!#005P2000T1500!}")
        tune.transact(transport, command)
        self.assertEqual(tune.read_positions(transport, [0, 5]), {0: 1500, 5: 2000})

    def test_both_driver_boundaries_obey_environment_override(self):
        import serial
        with mock.patch.dict(os.environ, {"ROBOT_DRY_RUN": "1"}), mock.patch.object(serial, "Serial", side_effect=AssertionError("hardware forbidden")):
            driver = ArmDriver("FORBIDDEN", 115200, dry_run=False)
            driver.connect()
            driver.prepare_tracking_pose()
            driver.set_servo_pwm(5, 2000)
            driver.stop()
            driver.close()
            adapter = SerialServoArmAdapter(port="FORBIDDEN", dry_run=False)
            adapter.connect()
            result = adapter.send_and_wait_readback({5: 2000}, 1500)
            self.assertTrue(result.simulated)
            self.assertFalse(result.command_written)
            self.assertIsNone(adapter._ser)

    def test_short_writes_fail_without_retransmitting_motion(self):
        transport = mock.Mock()
        transport.write.return_value = 1
        with self.assertRaises(RuntimeError):
            tune.transact(transport, "#000P1500T1500!")
        transport.write.assert_called_once()
        driver = ArmDriver("FORBIDDEN", 115200, dry_run=False)
        driver.serial, driver.connected = transport, True
        transport.write.reset_mock()
        with self.assertRaises(ArmDriverError):
            driver.set_servo_pwm(0, 1500)
        transport.write.assert_called_once()

    def test_dry_run_smoke_cannot_be_enabled_for_real_motion(self):
        with mock.patch.object(sys, "argv", ["test_arm_driver_dryrun.py", "--dry_run", "false"]), mock.patch.object(ArmDriver, "connect", side_effect=AssertionError("hardware forbidden")):
            with self.assertRaises(SystemExit) as result:
                runpy.run_path(str(TOOLS / "test_arm_driver_dryrun.py"), run_name="__main__")
            self.assertEqual(result.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
