"""Streaming tracking uses fresh images and feedback without point-to-point waits."""
import contextlib
import io
import json
from pathlib import Path
import sys
import threading
import time
import types
import unittest
from unittest import mock
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline import visual_tracking_debug as debug
from arm_grasp_pipeline.arm_motion import ArmMotion, MotionSafetyError, TrackingWrite
from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot, SerialServoArmAdapter
from arm_grasp_pipeline.target_depth import BBox
from arm_grasp_pipeline.target_tracker import TargetTracker


class StreamingMotionTests(unittest.TestCase):
    def setUp(self):
        self.adapter = SerialServoArmAdapter(dry_run=True)
        self.arm = ArmMotion(self.adapter, kinematics=mock.Mock())
        self.pwms = {0: 1500, 1: 1909, 2: 1968, 3: 620, 4: 1500, 5: 1112}

    def snapshot(self, pwms=None, age=0.):
        return PWMReadbackSnapshot(self.pwms if pwms is None else pwms,
                                   time.monotonic()-age, 1, simulated=True)

    def test_nonblocking_write_does_not_claim_arrival_or_wait_for_duration(self):
        with mock.patch.object(self.adapter, "send_and_wait_readback") as blocking, \
             mock.patch("arm_grasp_pipeline.arm_motion.time.sleep") as sleep, \
             contextlib.redirect_stdout(io.StringIO()):
            receipt = self.arm.stream_tracking_assignments({0: 1560, 3: 680}, 100, self.snapshot())
        self.assertEqual(receipt.command, "{#000P1560T0100!#003P0680T0100!#004P1500T0100!}")
        self.assertTrue(receipt.simulated)
        self.assertFalse(hasattr(receipt, "readback_reached"))
        self.assertEqual(receipt.readback_snapshot.pwms, self.pwms)
        blocking.assert_not_called()
        sleep.assert_not_called()

    def test_missing_feedback_frozen_wrist_gripper_and_stale_state_reject_before_write(self):
        cases = [dict(self.pwms)]
        cases[0].pop(5)
        cases += [dict(self.pwms) for _ in range(2)]
        cases[1][4] = 1501
        cases[2][5] = 1500
        snapshots = [self.snapshot(p) for p in cases] + [self.snapshot(age=.3), self.snapshot(age=-.1)]
        for snapshot in snapshots:
            with self.subTest(snapshot=snapshot), \
                 mock.patch.object(self.adapter, "send_partial_pwm_command") as send:
                with self.assertRaises(MotionSafetyError):
                    self.arm.stream_tracking_assignments({0: 1560}, 100, snapshot)
                send.assert_not_called()

    def test_only_yaw_pitch_within_sixty_pwm_can_be_written(self):
        for assignments in ({0: 1561}, {3: 681}, {5: 1112}, {1: 1909}, {4: 1500}, {}):
            with self.subTest(assignments=assignments), \
                 mock.patch.object(self.adapter, "send_partial_pwm_command") as send:
                with self.assertRaises(MotionSafetyError):
                    self.arm.stream_tracking_assignments(assignments, 100, self.snapshot())
                send.assert_not_called()

    def test_short_write_is_not_retried(self):
        with mock.patch.object(self.adapter, "send_partial_pwm_command", side_effect=OSError("short write")) as send:
            with self.assertRaises(OSError):
                self.arm.stream_tracking_assignments({0: 1560}, 100, self.snapshot())
        self.assertEqual(send.call_count, 1)

    def test_simulated_snapshot_cannot_authorize_real_write(self):
        self.adapter.dry_run = False
        with mock.patch.object(self.adapter, "send_partial_pwm_command") as send:
            with self.assertRaises(MotionSafetyError):
                self.arm.stream_tracking_assignments({0: 1560}, 100, self.snapshot())
        send.assert_not_called()


class StreamingLoopTests(unittest.TestCase):
    def simulate(self, frame_period=1/14., query_delay=.065, duration=2., loss_at=None,
                 fault_at=None, manual_reset_at=None, expired_before_write_at=None,
                 real_tracker=False, lost_frames=()):
        config = json.loads((Path(__file__).resolve().parents[1]/"config/arm_grasp_default.json").read_text())
        config["visual_centering"].update(max_pwm_step=60, yaw_pwm_per_px=.3,
                                        pitch_pwm_per_px=1.2, duration_ms=100, interval_s=0.)
        clock, writes, frames, queried = [0.], [], [], []
        expired_once = [False]
        stop = threading.Event()
        machine, arm = mock.Mock(), mock.Mock()
        live = types.SimpleNamespace(debug_context={}, reset_requested=False,
                                     reacquire_ready=False, previous_depth_m=None)
        tracker = TargetTracker(stable_frames=2) if real_tracker else types.SimpleNamespace(reset=mock.Mock(), last_result=None)
        live.tracker = tracker
        pwms = {0: 1500, 1: 1909, 2: 1968, 3: 750, 4: 1500, 5: 1112}
        def snapshot():
            return PWMReadbackSnapshot(dict(pwms), clock[0], 1, True)
        class InlineIO:
            def __init__(self, _arm, streaming=False):
                self.streaming = streaming
                self.busy = False
                self.kind = "idle"
                self.generation = self.job_generation = 0
                self.pending = self.ready_at = None
                self.finished = False
            def invalidate(self):
                self.generation += 1
            def query(self):
                assert not self.busy
                queried.append(clock[0])
                self.busy, self.kind = True, "PRAD"
                self.job_generation = self.generation
                self.ready_at = clock[0] + query_delay
                self.pending = "query"
            def move(self, updates, duration_ms, valid_until, stopped, snapshot, **kwargs):
                assert not self.busy and not stopped() and clock[0] < valid_until
                assert set(updates).issubset({0, 3})
                assert clock[0] - snapshot.monotonic_timestamp <= .25
                assert max(abs(snapshot.pwms[s]-v) for s, v in updates.items()) <= 60
                if (expired_before_write_at is not None and not expired_once[0]
                        and len(writes) == expired_before_write_at):
                    expired_once[0] = True
                    self.busy, self.kind = True, "motion"
                    self.job_generation = self.generation
                    self.ready_at, self.pending = clock[0] + query_delay, None
                    return
                writes.append((clock[0], dict(updates), len(frames)))
                # A recentered camera sees the next bottle position, while the
                # feedback can still be short of this in-flight target.
                receipt = TrackingWrite("mock target", clock[0], True, snapshot)
                self.busy, self.kind = True, "motion"
                self.job_generation = self.generation
                self.ready_at = clock[0] + query_delay
                self.pending = receipt
            def poll(self):
                if not self.busy or clock[0] < self.ready_at:
                    return None
                kind, pending = self.kind, self.pending
                self.busy, self.kind = False, "idle"
                if fault_at is not None and len(writes) >= fault_at:
                    raise OSError("simulated serial fault")
                if kind == "PRAD":
                    return kind, snapshot() if self.job_generation == self.generation else None
                if pending is None:
                    return kind, None
                return kind, debug.replace(pending, readback_snapshot=snapshot())
            def finish(self, _machine):
                self.finished = True
        def observe(barrier, *_args, **_kwargs):
            clock[0] += frame_period
            # At high frame rates the camera can have captured during the
            # six-joint query, which is still usable for pure pixel following.
            stamp = clock[0] - min(.04, frame_period/2)
            frames.append(stamp)
            moving = (loss_at is None or len(frames) < loss_at) and len(frames) not in lost_frames
            bbox = BBox(490, 100, 530, 140, score=.9, cls="bottle")
            if real_tracker:
                tracker.update_result([bbox] if moving else [], stamp,
                    image_shape=(480, 640), depths_m=[.3] if moving else [])
                live.reacquire_ready = moving
            else:
                tracker.last_result = types.SimpleNamespace(
                    status=types.SimpleNamespace(value="tracking" if moving else "lost"),
                    motion_allowed=moving, association_reason="ok" if moving else "target lost",
                    as_dict=lambda: {})
            if manual_reset_at == len(frames):
                live.reset_requested = True
            return types.SimpleNamespace(acquired_monotonic=stamp,
                track_id=tracker.last_result.track_id if real_tracker else 1,
                bbox=tracker.last_result.bbox if real_tracker else bbox,
                image_shape_hw=(480, 640), depth_observation=types.SimpleNamespace(ok=True))
        live.next_observation = observe
        with mock.patch.object(debug, "TrackingIO", InlineIO), \
             mock.patch.object(debug.time, "monotonic", side_effect=lambda: clock[0]), \
             contextlib.redirect_stdout(io.StringIO()):
            outcome = debug.run_visual_tracking(live, arm, machine, config, duration,
                async_io=True, streaming=True, control_rate_hz=14., stop_event=stop)
        return writes, frames, queried, live, machine, outcome

    def test_fresh_fourteen_fps_can_update_thirteen_to_fourteen_times_per_second(self):
        writes, frames, queries, live, machine, _ = self.simulate(duration=3.)
        periods = [b[0]-a[0] for a, b in zip(writes, writes[1:])]
        self.assertGreater(len(writes), 35)
        self.assertTrue(all(period >= 1/14.-1e-9 for period in periods))
        self.assertTrue(13 <= 1/(sum(periods)/len(periods)) <= 14.01)
        self.assertTrue(all(b[2] > a[2] for a, b in zip(writes, writes[1:])))
        self.assertTrue(all(frames[index-1] > previous[0]
            for previous, (_, _, index) in zip(writes, writes[1:])))
        self.assertEqual(queries, [queries[0]])
        self.assertEqual(writes[0][1], {0: 1443, 3: 810})
        machine._execute_motion.assert_not_called()
        self.assertGreater(live.debug_context["control_hz"], 13.)

    def test_low_yolo_rate_does_not_replay_old_image_to_invent_fourteen_hz(self):
        writes, frames, *_ = self.simulate(frame_period=.12, duration=3.)
        self.assertTrue(writes)
        self.assertTrue(all(b[0]-a[0] >= .12-1e-9 for a, b in zip(writes, writes[1:])))
        self.assertEqual(len({row[2] for row in writes}), len(writes))

    def test_busy_serial_drops_new_intents_instead_of_queuing_old_targets(self):
        writes, frames, *_ = self.simulate(query_delay=.20, duration=3.)
        self.assertGreater(len(frames), len(writes)*2)
        self.assertTrue(all(b[0]-a[0] >= .20 for a, b in zip(writes, writes[1:])))

    def test_target_loss_stops_new_writes_and_control_hz_falls_to_zero(self):
        writes, frames, queries, live, *_ = self.simulate(loss_at=12, duration=3.)
        self.assertTrue(writes)
        self.assertTrue(all(index < 12 for _, _, index in writes))
        self.assertEqual(live.debug_context["control_hz"], 0.)
        self.assertIn("target lost", live.debug_context["phase"])

    def test_uncertain_motion_holds_window_and_does_not_auto_replay(self):
        writes, frames, queries, live, machine, _ = self.simulate(fault_at=2, duration=4.)
        self.assertEqual(len(writes), 2)
        self.assertGreater(len(frames), 40)
        self.assertIn("HOLD IO", live.debug_context["phase"])
        self.assertTrue(any(c.args[0].get("rearm_required") is True
            for c in machine.logger.log.call_args_list))

    def test_expiry_before_write_refreshes_feedback_and_resumes_without_R(self):
        writes, frames, queries, live, machine, _ = self.simulate(
            expired_before_write_at=2, duration=3.)
        self.assertGreater(len(writes), 25)
        self.assertEqual(len(queries), 2)
        self.assertNotIn("HOLD IO", live.debug_context["phase"])
        self.assertFalse(any(c.args[0].get("event") == "TRACK_IO_FAULT"
                             for c in machine.logger.log.call_args_list))
        self.assertFalse(live.reset_requested)

    def test_real_target_tracker_relocks_after_local_expiry_and_missed_frames(self):
        writes, frames, queries, live, machine, _ = self.simulate(real_tracker=True,
            expired_before_write_at=2, lost_frames=range(12, 18), duration=3.)
        self.assertTrue(any(index > 20 for _, _, index in writes))
        self.assertTrue(all(index not in range(12, 18) for _, _, index in writes))
        self.assertTrue(live.tracker.last_result.motion_allowed)
        self.assertGreater(live.tracker.last_result.track_id, 1)
        self.assertTrue(any(c.args[0].get("event") == "TRACK_REACQUIRE"
                             for c in machine.logger.log.call_args_list))
        self.assertFalse(any(c.args[0].get("event") == "TRACK_IO_FAULT"
                             for c in machine.logger.log.call_args_list))

    def test_green_arrow_and_pwm_correction_use_same_target_center(self):
        writes, _, _, live, _, _ = self.simulate(real_tracker=True)
        config = json.loads((Path(__file__).resolve().parents[1]/"config/arm_grasp_default.json").read_text())
        frame = types.SimpleNamespace(color_bgr=np.zeros((480,640,3), np.uint8), frame_number=1)
        tracking = live.tracker.last_result
        with mock.patch.object(debug.cv2, "arrowedLine") as arrow, \
             mock.patch.object(debug.cv2, "rectangle") as rectangle:
            debug.tracking_overlay(frame, [tracking.bbox], tracking, None, config, live.debug_context)
        self.assertEqual(arrow.call_args.args[1:4], ((320,240),(510,120),(0,255,0)))
        self.assertEqual(rectangle.call_args.args[3], (0,255,0))
        self.assertEqual(writes[-1][1], {0:1443,3:810})


class StreamingWorkerTests(unittest.TestCase):
    def test_feedback_expiring_on_worker_is_skipped_not_latched_as_motion_fault(self):
        adapter = SerialServoArmAdapter(dry_run=True)
        arm = ArmMotion(adapter, kinematics=mock.Mock())
        snapshot = PWMReadbackSnapshot({0:1500, 1:1909, 2:1968, 3:620, 4:1500, 5:1112},
                                      time.monotonic()-.3, 1, True)
        io_worker = debug.TrackingIO(arm, streaming=True)
        with mock.patch.object(adapter, "send_partial_pwm_command") as send:
            io_worker.move({0:1560}, 100, time.monotonic()+.25, lambda: False, snapshot=snapshot)
            self.assertIsNone(io_worker.future.result(timeout=1.))
            self.assertEqual(io_worker.poll(), ("motion", None))
            io_worker.finish(mock.Mock())
        send.assert_not_called()
        self.assertIsNone(io_worker.last_write)

    def test_non_expiry_write_error_still_reaches_fault_handler(self):
        arm = mock.Mock()
        arm.stream_tracking_assignments.side_effect = OSError("uncertain serial write")
        io_worker = debug.TrackingIO(arm, streaming=True)
        io_worker.move({0:1560}, 100, time.monotonic()+.25, lambda: False, snapshot=mock.Mock())
        with self.assertRaises(OSError):
            io_worker.future.result(timeout=1.)
        with self.assertRaises(OSError):
            io_worker.poll()
        io_worker.finish(mock.Mock())
        self.assertIsNone(io_worker.last_write)

    def test_expired_image_or_stop_never_enters_motion_sender(self):
        for valid_until, stopped in ((time.monotonic()-.1, lambda: False),
                                     (time.monotonic()+1., lambda: True)):
            arm, machine = mock.Mock(), mock.Mock()
            io_worker = debug.TrackingIO(arm, streaming=True)
            io_worker.move({0: 1500}, 100, valid_until, stopped)
            io_worker.finish(machine)
            arm.stream_tracking_assignments.assert_not_called()

    def test_invalidation_before_worker_write_drops_intent(self):
        arm, machine = mock.Mock(), mock.Mock()
        gate = threading.Event()
        io_worker = debug.TrackingIO(arm, streaming=True)
        io_worker.executor.submit(lambda: gate.wait(1.))
        io_worker.move({0: 1500}, 100, time.monotonic()+1., lambda: False)
        io_worker.invalidate()
        gate.set()
        io_worker.finish(machine)
        arm.stream_tracking_assignments.assert_not_called()
        machine._execute_motion.assert_not_called()

    def test_shutdown_only_queries_final_target_and_never_resends(self):
        adapter = SerialServoArmAdapter(dry_run=True)
        adapter._dry_run_pwms = {0: 1500, 1: 1909, 2: 1968, 3: 620, 4: 1500, 5: 1112}
        arm = ArmMotion(adapter, kinematics=mock.Mock())
        snapshot = arm.get_actual_pwm_snapshot()
        machine = mock.Mock()
        io_worker = debug.TrackingIO(arm, streaming=True)
        with mock.patch.object(adapter, "send_partial_pwm_command", wraps=adapter.send_partial_pwm_command) as send, \
             contextlib.redirect_stdout(io.StringIO()):
            io_worker.move({0: 1560}, 100, time.monotonic()+.25, lambda: False, snapshot=snapshot)
            io_worker.future.result(timeout=1.)
            io_worker.finish(machine)
            io_worker.finish(machine)
        self.assertEqual(send.call_count, 1)
        machine._execute_motion.assert_not_called()
        self.assertTrue(machine.logger.log.call_args.args[0]["readback_reached"])


if __name__ == "__main__":
    unittest.main()
