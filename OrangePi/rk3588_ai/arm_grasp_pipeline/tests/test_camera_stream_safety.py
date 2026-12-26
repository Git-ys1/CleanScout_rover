"""Camera failures cannot reach pose preparation or replay arm commands."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline.realsense_source import CameraStreamError, RealSenseSource
from arm_grasp_pipeline.target_depth import BBox
from arm_grasp_pipeline.target_tracker import TargetTracker

spec = importlib.util.spec_from_file_location("restore_camera_runtime", ROOT / "tools/d435_yolo_grasp.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class CameraStreamSafetyTests(unittest.TestCase):
    def test_frame_timeout_is_chained_without_restart_or_cached_frame(self):
        source = RealSenseSource.__new__(RealSenseSource)
        source.depth_scale = .001
        source.width, source.height, source.fps = 640, 480, 30
        source.pipeline = mock.Mock()
        original = RuntimeError("Frame didn't arrive within 5000")
        source.pipeline.wait_for_frames.side_effect = original
        with self.assertRaises(CameraStreamError) as caught:
            source.read()
        self.assertIs(caught.exception.__cause__, original)
        source.pipeline.wait_for_frames.assert_called_once()
        source.pipeline.start.assert_not_called()
        source.pipeline.stop.assert_not_called()

    def run_failure(self, step):
        camera, detector, arm, adapter, live = (mock.Mock() for _ in range(5))
        ready = types.SimpleNamespace(frame_number=1, device_timestamp_ms=10.)
        camera.read_fresh_after.return_value = ready
        arm.get_actual_pwm_snapshot.return_value.monotonic_timestamp = 1.
        error = CameraStreamError("Frame didn't arrive within 5000")
        if step == "camera_start":
            camera.start.side_effect = RuntimeError("No device connected")
        elif step == "camera_preflight":
            camera.read_fresh_after.side_effect = error
        else:
            live.next_observation.side_effect = error
        with tempfile.TemporaryDirectory() as directory:
            metrics = Path(directory) / "events.jsonl"
            with mock.patch.object(runtime, "D435Source", return_value=camera), \
                 mock.patch("arm_grasp_pipeline.rknn_yolo_detector.RknnYolo11Detector", return_value=detector), \
                 mock.patch.object(runtime, "ArmMotion", return_value=arm), \
                 mock.patch.object(runtime, "SerialServoArmAdapter", return_value=adapter), \
                 mock.patch.object(runtime, "LiveObservationSource", return_value=live), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = runtime.main([
                    "--mode", "center", "--dry_run", "false", "--enable_arm",
                    "--prepare_center_pose", "false" if step == "center" else "true",
                    "--metrics_path", str(metrics), "--save_dir", directory, "--no_show",
                ])
            self.assertEqual(code, 2)
            rows = [json.loads(line) for line in metrics.read_text().splitlines()]
            failure = next(row for row in rows if row.get("event") == "RUNTIME_ERROR")
            self.assertEqual(failure["step"], step)
            self.assertFalse(failure["automatic_motion_retry"])
            self.assertIn("Traceback", failure["traceback"])
            summary = json.loads((Path(directory) / "grasp_summary.json").read_text())
            self.assertFalse(summary["ok"])
            self.assertIn("FAILED", str(summary["state"]))
            self.assertEqual(summary["commands_executed"], 0)
        arm.execute_assignments.assert_not_called()
        adapter.stop.assert_not_called()
        adapter.close.assert_called_once()
        if step != "center":
            adapter.connect.assert_not_called()
        else:
            adapter.connect.assert_called_once()

    def test_start_failure_never_prepares_pose(self):
        self.run_failure("camera_start")

    def test_preflight_failure_never_opens_arm_or_prepares_pose(self):
        self.run_failure("camera_preflight")

    def test_center_frame_loss_holds_arm_and_records_failed_summary(self):
        self.run_failure("center")

    def test_reacquisition_past_deadline_cannot_send_another_motion(self):
        camera, detector, arm, adapter, live = (mock.Mock() for _ in range(5))
        camera.read_fresh_after.return_value = types.SimpleNamespace(frame_number=1, device_timestamp_ms=10.)
        arm.get_actual_pwm_snapshot.return_value.monotonic_timestamp = 1.
        clock = [10.]
        def delayed_observation(*args):
            clock[0] = 30.
            return types.SimpleNamespace(bbox=BBox(400, 100, 450, 200), track_stable=True)
        live.next_observation.side_effect = delayed_observation
        with mock.patch.object(runtime, "D435Source", return_value=camera), \
             mock.patch("arm_grasp_pipeline.rknn_yolo_detector.RknnYolo11Detector", return_value=detector), \
             mock.patch.object(runtime, "ArmMotion", return_value=arm), \
             mock.patch.object(runtime, "SerialServoArmAdapter", return_value=adapter), \
             mock.patch.object(runtime, "LiveObservationSource", return_value=live), \
             mock.patch.object(runtime.time, "monotonic", side_effect=lambda: clock[0]), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = runtime.main([
                "--mode", "center", "--dry_run", "false", "--enable_arm",
                "--prepare_center_pose", "false", "--center_duration_s", "12", "--no_show",
            ])
        self.assertEqual(code, 2)
        arm.execute_assignments.assert_not_called()
        self.assertEqual(arm.get_actual_pwm_snapshot.call_count, 1)

    def test_failed_acquisition_reports_tracker_reason_and_status(self):
        config = json.loads((ROOT / "config/arm_grasp_default.json").read_text())
        source, detector = mock.Mock(), mock.Mock()
        source.read_fresh_after.return_value = types.SimpleNamespace(
            monotonic_timestamp=10., arrival_monotonic_timestamp=10.,
            color_bgr=np.zeros((480, 640, 3), dtype=np.uint8),
        )
        # Increasing timestamps are essential: repeated frame IDs must fail
        # freshness instead of being counted as independent stable detections.
        counter = iter(range(1, 122))
        def next_frame(*args, **kwargs):
            stamp = float(next(counter))
            return types.SimpleNamespace(monotonic_timestamp=stamp,
                arrival_monotonic_timestamp=stamp,
                color_bgr=np.zeros((480, 640, 3), dtype=np.uint8))
        source.read_fresh_after.side_effect = next_frame
        detector.infer.return_value = ([], 1.)
        tracker = TargetTracker.from_config(config["target_tracker"], max_observation_age_s=1.)
        live = runtime.LiveObservationSource(source, detector, tracker, config, .25)
        live._save_debug = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "status=no_target reason=no matching target detection"):
                live.next_observation(0., None)
        self.assertEqual(source.read_fresh_after.call_count, 121)


if __name__ == "__main__":
    unittest.main()
