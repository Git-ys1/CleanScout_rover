"""Continuous following must keep observing without bypassing motion guards."""
import json
import contextlib
import io
import importlib.util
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
from arm_grasp_pipeline.target_depth import BBox


class VisualTrackingTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.config = json.loads((root / "config/arm_grasp_default.json").read_text())

    def run_script(self, states, *, query_hook=None, stop_event=None, pwms=None, bbox=None,
                   observation_delay=0., duration=5., auto_reacquire=False, manual_reset_at=None,
                   depth_ok=True):
        clock = [0.]
        live = types.SimpleNamespace(debug_context={}, tracker=types.SimpleNamespace())
        live.tracker.reset = mock.Mock()
        live.reacquire_ready = manual_reset_at is not None
        live.reset_requested = False
        arm, machine = mock.Mock(), mock.Mock()
        snapshot = types.SimpleNamespace(ordered=lambda: pwms or [1389, 1907, 1968, 718, 1500, 1112])
        def query():
            if query_hook:
                query_hook(clock)
            snapshot.monotonic_timestamp = clock[0]
            return snapshot
        arm.get_actual_pwm_snapshot.side_effect = query
        arm.execute_assignments.return_value = types.SimpleNamespace(
            motion_end_monotonic=.5, readback_snapshot=snapshot)
        rows = iter(states)
        def observe(*args, **kwargs):
            clock[0] += 1.
            if clock[0] == manual_reset_at:
                live.reset_requested = True
            state = next(rows, "tracking")
            tracking = types.SimpleNamespace(
                status=types.SimpleNamespace(value=state),
                motion_allowed=state == "tracking", association_reason=state,
                as_dict=lambda: {"status": state})
            live.tracker.last_result = tracking
            stamp = clock[0]
            clock[0] += observation_delay
            return types.SimpleNamespace(acquired_monotonic=stamp, track_id=1,
                bbox=bbox or BBox(410, 100, 450, 200, score=.9, cls="bottle"),
                image_shape_hw=(480, 640), depth_observation=types.SimpleNamespace(ok=depth_ok))
        live.next_observation = mock.Mock(side_effect=observe)
        with mock.patch.object(debug.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(debug.time, "sleep"):
            outcome = debug.run_visual_tracking(live, arm, machine, self.config, duration,
                                                stop_event=stop_event, dry_run=True,
                                                auto_reacquire=auto_reacquire)
        return live, arm, machine, outcome

    def test_loss_keeps_video_without_sending_motion(self):
        live, arm, machine, _ = self.run_script(["no_target", "lost", "tracking", "tracking"])
        self.assertEqual(live.next_observation.call_count, 5)
        self.assertEqual(arm.execute_assignments.call_count, 1)
        self.assertEqual(machine._execute_motion.call_count, 1)
        assignments = arm.execute_assignments.call_args.args[0]
        self.assertEqual(set(assignments), {0, 3})
        self.assertLessEqual(abs(assignments[0]-1389), 30)
        self.assertLessEqual(abs(assignments[3]-718), 30)
        self.assertEqual(live.next_observation.call_args.kwargs, {"wait_stable": False})

    def test_expired_lock_latches_hold_even_if_next_frame_claims_stable(self):
        live, arm, machine, _ = self.run_script(["expired", "tracking", "tracking", "tracking"])
        self.assertEqual(live.next_observation.call_count, 5)
        arm.execute_assignments.assert_not_called()
        machine._fail.assert_called_once()

    def test_deadline_during_readback_prevents_motion(self):
        _, arm, _, _ = self.run_script(["tracking"], query_hook=lambda clock: clock.__setitem__(0, 5.))
        arm.execute_assignments.assert_not_called()

    def test_operator_stop_during_readback_prevents_motion(self):
        preview = types.SimpleNamespace(stop_requested=threading.Event(), set_status=mock.Mock())
        _, arm, _, _ = self.run_script(["tracking"], query_hook=lambda clock: preview.stop_requested.set(),
                                      stop_event=preview.stop_requested)
        arm.execute_assignments.assert_not_called()

    def test_stale_target_after_processing_prevents_motion(self):
        _, arm, _, _ = self.run_script(["tracking"], observation_delay=1.1)
        arm.execute_assignments.assert_not_called()

    def test_slow_readback_precedes_new_command_frame(self):
        live, arm, _, _ = self.run_script(["tracking"], query_hook=lambda clock: clock.__setitem__(0, clock[0]+.8))
        self.assertGreater(arm.execute_assignments.call_count, 0)
        # The barrier includes the completed PRAD query, not an old image.
        self.assertGreaterEqual(live.next_observation.call_args.args[0], 3.5)

    def test_closed_gripper_is_not_opened_automatically(self):
        live, arm, _, _ = self.run_script(["tracking"], pwms=[1389, 1907, 1968, 718, 1500, 2000])
        arm.execute_assignments.assert_not_called()
        self.assertEqual(live.next_observation.call_count, 5)
        self.assertIn("gripper must already be open", live.debug_context["phase"])

    def test_reboot_pose_cannot_jump_into_centering_range(self):
        _, arm, _, _ = self.run_script(["tracking"] * 4,
                                       pwms=[1500, 1907, 1968, 1500, 1500, 1112])
        arm.execute_assignments.assert_not_called()

    def test_invalid_duration_fails_without_any_observation_or_motion(self):
        live, arm, machine = mock.Mock(), mock.Mock(), mock.Mock()
        for duration in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                debug.run_visual_tracking(live, arm, machine, self.config, duration)
        live.next_observation.assert_not_called()
        arm.execute_assignments.assert_not_called()

    def test_centered_target_does_not_end_following(self):
        live, arm, machine, _ = self.run_script(["tracking"]*4,
                                              bbox=BBox(300, 220, 340, 260, score=.9, cls="bottle"))
        self.assertEqual(live.next_observation.call_count, 5)
        arm.execute_assignments.assert_not_called()
        machine.outcome.assert_called_once()

    def test_saturation_holds_and_keeps_video(self):
        class Aligned:
            def command(self, *args):
                return {}
        # A centerer returning no updates while far from the center must hold,
        # rather than silently report aligned or send arbitrary commands.
        with mock.patch.object(debug, "PWMVisualCentering", return_value=Aligned()):
            live, arm, machine, _ = self.run_script(["tracking"]*4)
        self.assertEqual(live.next_observation.call_count, 5)
        arm.execute_assignments.assert_not_called()
        machine.outcome.assert_called_once()

    def test_continuous_following_exceeds_old_120s_limit_and_stops_on_request(self):
        preview = types.SimpleNamespace(stop_requested=threading.Event(), set_status=mock.Mock())
        def stop_later(clock):
            if clock[0] >= 130:
                preview.stop_requested.set()
        live, arm, machine, _ = self.run_script(["tracking"], duration=0,
                                               query_hook=stop_later, stop_event=preview.stop_requested)
        self.assertGreater(live.next_observation.call_count, 120)
        self.assertIsNone(live.debug_context["remaining_s"])
        self.assertEqual(machine.outcome.call_args.args[1], "operator stopped tracking")

    def test_expired_track_reacquires_single_target_only_after_new_stable_frames(self):
        from arm_grasp_pipeline.target_tracker import TargetTracker
        clock = [0.]
        tracker = TargetTracker(target_class="bottle", stable_frames=2, max_lost_frames=1)
        live = types.SimpleNamespace(debug_context={}, tracker=tracker, reacquire_ready=False)
        arm, machine = mock.Mock(), mock.Mock()
        trace = []
        left = BBox(100, 100, 150, 200, cls="bottle", score=.9)
        right = BBox(450, 100, 500, 200, cls="bottle", score=.9)
        boxes = iter([left, left, None, None, right, right, right, right, right, right])
        def observe(*args, **kwargs):
            clock[0] += 1
            box = next(boxes, right)
            result = tracker.update_result([] if box is None else [box], clock[0],
                image_shape=(480, 640), depths_m=[] if box is None else [.3])
            live.reacquire_ready = box is not None
            trace.append(("frame", clock[0], result.track_id, result.stable))
            return types.SimpleNamespace(acquired_monotonic=clock[0], track_id=result.track_id,
                bbox=result.bbox, image_shape_hw=(480, 640),
                depth_observation=types.SimpleNamespace(ok=box is not None))
        live.next_observation = observe
        def query():
            trace.append(("query", clock[0]))
            return types.SimpleNamespace(monotonic_timestamp=clock[0],
                ordered=lambda: [1400, 1907, 1968, 718, 1500, 1112])
        arm.get_actual_pwm_snapshot.side_effect = query
        def move(*args):
            trace.append(("move", clock[0]))
            return types.SimpleNamespace(motion_end_monotonic=clock[0], readback_snapshot=None)
        arm.execute_assignments.side_effect = move
        with mock.patch.object(debug.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(debug.time, "sleep"):
            debug.run_visual_tracking(live, arm, machine, self.config, 10, auto_reacquire=True)
        reset_events = [call.args[0] for call in machine.logger.log.call_args_list
                        if call.args[0].get("event") == "TRACK_REACQUIRE"]
        self.assertEqual(len(reset_events), 1)
        self.assertFalse(reset_events[0]["manual"])
        self.assertEqual(machine.track_id, 2)
        self.assertTrue(any(row[0] == "move" for row in trace))
        self.assertTrue(all(row[1] >= 8 for row in trace if row[0] == "move"))

    def test_expired_track_with_ambiguous_candidates_cannot_auto_reset(self):
        # No unique RGB candidate evidence: even a later stable claim
        # cannot clear an expired lock. The source must supply that evidence.
        _, arm, machine, _ = self.run_script(["expired", "tracking"], auto_reacquire=True)
        arm.execute_assignments.assert_not_called()
        self.assertFalse(any(call.args[0].get("event") == "TRACK_REACQUIRE"
                             for call in machine.logger.log.call_args_list))

    def test_manual_relock_clears_expired_lock_but_does_not_move_on_reset_frame(self):
        live, arm, machine, _ = self.run_script(["expired", "tracking", "tracking", "tracking"],
                                               manual_reset_at=2)
        live.tracker.reset.assert_called_once()
        self.assertEqual(arm.execute_assignments.call_count, 1)
        events = [call.args[0] for call in machine.logger.log.call_args_list
                  if call.args[0].get("event") == "TRACK_REACQUIRE"]
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["manual"])

    def test_rgb_tracking_commands_yaw_and_pitch_even_when_depth_is_invalid(self):
        _, arm, _, _ = self.run_script(["tracking"] * 4, depth_ok=False)
        self.assertGreater(arm.execute_assignments.call_count, 0)
        self.assertEqual(set(arm.execute_assignments.call_args.args[0]), {0, 3})

    def test_tracking_dead_zone_responds_to_25px_offset_without_increasing_speed(self):
        self.config["visual_centering"]["dead_zone_px"] = 18.
        _, arm, _, _ = self.run_script(["tracking"] * 4,
            bbox=BBox(325, 220, 365, 260, score=.9, cls="bottle"))
        self.assertGreater(arm.execute_assignments.call_count, 0)
        self.assertEqual(set(arm.execute_assignments.call_args.args[0]), {0})
        self.assertLessEqual(abs(arm.execute_assignments.call_args.args[0][0] - 1389), 30)


class AsyncTrackingTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.config = json.loads((root / "config/arm_grasp_default.json").read_text())

    # The 3 ms mock frame interval is below the Windows monotonic clock
    # resolution on older Python. All threads must share one high-res clock.
    @mock.patch.object(time, "monotonic", time.perf_counter)
    def test_yolo_continues_during_slow_queries_and_motion_with_no_command_queue(self):
        preview = types.SimpleNamespace(stop_requested=threading.Event(), set_status=mock.Mock())
        arm, machine = mock.Mock(), mock.Mock()
        frames = []
        calls = []
        phases = {"query": [], "motion": []}
        pwms = [1400, 1907, 1968, 718, 1500, 1112]
        active = [None]
        snapshots = []
        live = types.SimpleNamespace(debug_context={}, tracker=types.SimpleNamespace(),
                                     reset_requested=False, reacquire_ready=True)
        tracking = types.SimpleNamespace(status=types.SimpleNamespace(value="tracking"),
                                         motion_allowed=True, association_reason="ok", as_dict=lambda: {})
        def snapshot():
            return types.SimpleNamespace(monotonic_timestamp=time.monotonic(),
                                         ordered=lambda: list(pwms))
        def query():
            self.assertIsNone(active[0])
            active[0] = "query"
            time.sleep(.10)
            result = snapshot()
            snapshots.append(result.monotonic_timestamp)
            calls.append(("query_done", result.monotonic_timestamp))
            active[0] = None
            return result
        def move(updates, duration):
            self.assertIsNone(active[0])
            active[0] = "motion"
            calls.append(("move", time.monotonic()))
            self.assertTrue(set(updates).issubset({0, 3}))
            for servo_id, pwm in updates.items():
                self.assertLessEqual(abs(pwm - pwms[servo_id]), 30)
            time.sleep(.15)
            for servo_id, pwm in updates.items():
                pwms[servo_id] = pwm
            result = types.SimpleNamespace(motion_end_monotonic=time.monotonic(),
                                           readback_snapshot=snapshot())
            calls.append(("move_done", time.monotonic()))
            active[0] = None
            return result
        arm.get_actual_pwm_snapshot.side_effect = query
        arm.execute_assignments.side_effect = move
        def observe(barrier, *_args, **_kwargs):
            time.sleep(.003)
            stamp = time.monotonic()
            self.assertGreater(stamp, barrier)
            frames.append(stamp)
            if active[0] is not None:
                phases[active[0]].append(stamp)
            live.tracker.last_result = tracking
            if len(frames) >= 140:
                preview.stop_requested.set()
            return types.SimpleNamespace(acquired_monotonic=stamp, track_id=1,
                bbox=BBox(410, 100, 450, 200, score=.9, cls="bottle"),
                image_shape_hw=(480, 640), depth_observation=types.SimpleNamespace(ok=True))
        live.next_observation = mock.Mock(side_effect=observe)
        debug.run_visual_tracking(live, arm, machine, self.config, 3, stop_event=preview.stop_requested, async_io=True)
        self.assertEqual(len(frames), 140)
        self.assertGreater(len(phases["query"]), 10)
        self.assertGreater(len(phases["motion"]), 10)
        self.assertGreaterEqual(arm.execute_assignments.call_count, 1)
        self.assertEqual(arm.execute_assignments.call_count, machine._execute_motion.call_count)
        # A fresh camera observation occurs after completed PRAD and before dispatch.
        for name, stamp in calls:
            if name == "move":
                prior_queries = [value for value in snapshots if value < stamp]
                self.assertTrue(prior_queries)
                self.assertTrue(any(prior_queries[-1] < value <= stamp for value in frames))
        self.assertIsNone(active[0])

    def test_expired_image_cannot_be_dispatched_by_serial_worker(self):
        arm = mock.Mock()
        io = debug.TrackingIO(arm)
        try:
            io.move({0: 1400}, 1000, time.monotonic() - .01, lambda: False)
            io.future.result(timeout=1)
            self.assertEqual(io.poll(), ("motion", None))
            arm.execute_assignments.assert_not_called()
        finally:
            io.finish(mock.Mock())

    def test_stop_request_cannot_dispatch_a_step(self):
        arm = mock.Mock()
        io = debug.TrackingIO(arm)
        try:
            io.move({0: 1400}, 1000, time.monotonic() + 1, lambda: True)
            io.future.result(timeout=1)
            self.assertEqual(io.poll(), ("motion", None))
            arm.execute_assignments.assert_not_called()
        finally:
            io.finish(mock.Mock())

    def test_loss_invalidates_pending_query_and_no_second_job_can_queue(self):
        arm = mock.Mock()
        release = threading.Event()
        arm.get_actual_pwm_snapshot.side_effect = lambda: release.wait(1)
        io = debug.TrackingIO(arm)
        try:
            io.query()
            with self.assertRaisesRegex(RuntimeError, "already pending"):
                io.move({0: 1400}, 1000, time.monotonic() + 1, lambda: False)
            io.invalidate()
            release.set()
            io.future.result(timeout=1)
            self.assertEqual(io.poll(), ("PRAD", None))
            arm.execute_assignments.assert_not_called()
        finally:
            release.set()
            io.finish(mock.Mock())

    def test_serial_exception_propagates_and_is_not_retried(self):
        arm = mock.Mock()
        arm.get_actual_pwm_snapshot.side_effect = OSError("USB lost")
        io = debug.TrackingIO(arm)
        try:
            io.query()
            with self.assertRaisesRegex(OSError, "USB lost"):
                io.future.result(timeout=1)
            with self.assertRaisesRegex(OSError, "USB lost"):
                io.poll()
            self.assertEqual(arm.get_actual_pwm_snapshot.call_count, 1)
            arm.execute_assignments.assert_not_called()
        finally:
            io.finish(mock.Mock())

    def test_shutdown_checks_inflight_motion_result_before_closing(self):
        arm, machine = mock.Mock(), mock.Mock()
        entered = threading.Event()
        release = threading.Event()
        result = object()
        def move(*args):
            entered.set()
            release.wait(1)
            return result
        arm.execute_assignments.side_effect = move
        io = debug.TrackingIO(arm)
        io.move({0: 1400}, 1000, time.monotonic() + 1, lambda: False)
        self.assertTrue(entered.wait(1))
        release.set()
        io.finish(machine)
        io.finish(machine)
        machine._execute_motion.assert_called_once_with(result, "VISUAL_TRACK")
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            io.query()

    def test_operator_stop_while_query_pending_does_not_send_motion(self):
        preview = types.SimpleNamespace(stop_requested=threading.Event(), set_status=mock.Mock())
        arm, machine = mock.Mock(), mock.Mock()
        live = types.SimpleNamespace(debug_context={}, tracker=types.SimpleNamespace())
        count = [0]
        def query():
            preview.stop_requested.wait(1)
            return types.SimpleNamespace(monotonic_timestamp=time.monotonic(),
                                          ordered=lambda: [1400, 1907, 1968, 718, 1500, 1112])
        arm.get_actual_pwm_snapshot.side_effect = query
        def observe(*args, **kwargs):
            time.sleep(.002)
            count[0] += 1
            live.tracker.last_result = types.SimpleNamespace(
                status=types.SimpleNamespace(value="tracking"), motion_allowed=True,
                association_reason="ok", as_dict=lambda: {})
            if count[0] == 20:
                preview.stop_requested.set()
            return types.SimpleNamespace(acquired_monotonic=time.monotonic(), track_id=1,
                bbox=BBox(410, 100, 450, 200, cls="bottle", score=.9),
                image_shape_hw=(480, 640), depth_observation=types.SimpleNamespace(ok=True))
        live.next_observation = mock.Mock(side_effect=observe)
        debug.run_visual_tracking(live, arm, machine, self.config, 3, stop_event=preview.stop_requested, async_io=True)
        self.assertEqual(count[0], 20)
        arm.execute_assignments.assert_not_called()
        machine._execute_motion.assert_not_called()


class TrackingRecoveryTests(unittest.TestCase):
    def run_fault(self, *, failures=0, motion_failure=False, reset_frame=None,
                  reply_during_inference=False, expire_frame=None, auto_reacquire=False):
        config = json.loads((Path(__file__).resolve().parents[1]/"config/arm_grasp_default.json").read_text())
        config["visual_centering"].update(duration_ms=300, interval_s=0.)
        clock, frames, queries, moves = [0.], [], [], []
        live = types.SimpleNamespace(debug_context={}, tracker=types.SimpleNamespace(reset=mock.Mock()),
                                     reset_requested=False, reacquire_ready=True)
        machine = mock.Mock()
        pwms = [1400, 1907, 1968, 718, 1500, 1112]
        def snapshot():
            return types.SimpleNamespace(monotonic_timestamp=clock[0], ordered=lambda: list(pwms))
        def validate(result, _label):
            if not result.ok:
                raise RuntimeError("PRAD missing after transmitted motion")
        machine._execute_motion.side_effect = validate
        class InlineIO:
            kind = "idle"
            generation = 0
            job_generation = 0
            busy = False
            pending = None
            def invalidate(self): self.generation += 1
            def query(self):
                self.kind, self.busy = "PRAD", True
                self.job_generation = self.generation
                queries.append(clock[0])
                self.pending = OSError("no PRAD") if len(queries) <= failures else snapshot()
            def move(self, updates, duration, *_args):
                moves.append((clock[0], duration, dict(updates)))
                self.kind, self.busy = "motion", True
                self.job_generation = self.generation
                self.pending = types.SimpleNamespace(ok=not(motion_failure and len(moves)==1),
                    motion_end_monotonic=clock[0], readback_snapshot=snapshot())
            def poll(self):
                if not self.busy: return None
                kind, result = self.kind, self.pending
                self.kind, self.busy, self.pending = "idle", False, None
                if isinstance(result, Exception): raise result
                if kind == "PRAD" and reply_during_inference:
                    result = snapshot()
                return kind, result
            def finish(self, *_args): pass
        def observe(barrier, *_args, **_kwargs):
            clock[0] += .1
            self.assertGreater(clock[0], barrier)
            capture = clock[0]
            if reply_during_inference:
                clock[0] += .05
            frames.append(dict(live.debug_context))
            live.reset_requested = len(frames) == reset_frame
            expired = expire_frame is not None and len(frames) == expire_frame
            live.tracker.last_result = types.SimpleNamespace(
                status=types.SimpleNamespace(value="track_switched" if expired else "tracking"),
                motion_allowed=not expired, association_reason="expired" if expired else "ok",
                as_dict=lambda: {})
            return types.SimpleNamespace(acquired_monotonic=capture, track_id=1,
                bbox=BBox(410, 100, 450, 200, cls="bottle", score=.9), image_shape_hw=(480, 640),
                depth_observation=types.SimpleNamespace(ok=True))
        live.next_observation = observe
        with mock.patch.object(debug.time, "monotonic", side_effect=lambda: clock[0]):
            debug._run_visual_tracking(live, mock.Mock(), machine, config, 12,
                                       io=InlineIO(), auto_reacquire=auto_reacquire)
        return frames, queries, moves, live, machine

    def test_permanent_serial_outage_keeps_observing_and_never_moves(self):
        frames, queries, moves, _, machine = self.run_fault(failures=100)
        self.assertGreater(len(frames), 100)
        self.assertGreaterEqual(len(queries), 4)
        self.assertFalse(moves)
        self.assertTrue(any("HOLD IO" in x.get("phase", "") for x in frames))
        machine._fail.assert_called_once()

    def test_expired_target_relocks_during_serial_outage_without_moving(self):
        frames, queries, moves, live, _ = self.run_fault(
            failures=100, expire_frame=10, auto_reacquire=True)
        live.tracker.reset.assert_called_once()
        self.assertGreaterEqual(len(queries), 4)
        self.assertFalse(moves)
        self.assertTrue(any("HOLD IO" in x.get("phase", "") for x in frames[10:]))

    def test_visual_relock_does_not_rearm_uncertain_motion(self):
        frames, queries, moves, live, _ = self.run_fault(
            motion_failure=True, expire_frame=10, auto_reacquire=True)
        live.tracker.reset.assert_called_once()
        self.assertGreater(len(queries), 2)
        self.assertEqual(len(moves), 1)
        self.assertTrue(any("R after repair" in x.get("phase", "") for x in frames[10:]))

    def test_query_recovery_requires_fresh_target_and_does_not_duplicate_readback(self):
        frames, queries, moves, live, _ = self.run_fault(failures=2)
        self.assertGreater(len(frames), 100)
        # Two failures, a recovery query, then a new query after resetting the target.
        self.assertEqual(len(queries), 4)
        self.assertTrue(moves)
        self.assertGreaterEqual(moves[0][0], queries[-1] + .1)
        live.tracker.reset.assert_called_once()
        self.assertTrue(all(x[1] == 300 for x in moves))

    def test_healthy_tracking_reuses_verified_post_motion_snapshot(self):
        _, queries, moves, live, _ = self.run_fault()
        self.assertGreater(len(moves), 10)
        self.assertEqual(len(queries), 1)
        self.assertGreater(live.debug_context["control_period_ms"], 0)

    def test_reply_after_image_capture_waits_for_another_fresh_image(self):
        _, queries, moves, _, _ = self.run_fault(reply_during_inference=True)
        self.assertTrue(moves)
        # The first capture precedes the reply delivered during inference.
        # Wait for the following capture instead of dispatching from that image.
        self.assertGreaterEqual(moves[0][0]-queries[0], .29)

    def test_uncertain_motion_never_replays_or_auto_resumes(self):
        frames, queries, moves, _, _ = self.run_fault(motion_failure=True)
        self.assertGreater(len(frames), 100)
        self.assertEqual(len(moves), 1)
        self.assertGreater(len(queries), 2)
        self.assertTrue(any("R after repair" in x.get("phase", "") for x in frames))

    def test_R_requires_new_full_query_then_new_target_before_resuming(self):
        _, queries, moves, live, _ = self.run_fault(motion_failure=True, reset_frame=60)
        self.assertGreater(len(moves), 1)
        recovery_queries = [stamp for stamp in queries if stamp >= 6.]
        self.assertTrue(recovery_queries)
        self.assertGreaterEqual(moves[1][0], recovery_queries[0]+.1)
        live.tracker.reset.assert_called_once()


class TrackingProfileTests(unittest.TestCase):
    def run_profile(self, mode, step=None, streaming=True, max_pwm_step=None):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("tracking_profile", root/"tools/d435_yolo_grasp.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        captured = {}
        original_live = runtime.LiveObservationSource
        def live(*args, **kwargs):
            captured.update(args[3])
            return original_live(*args, **kwargs)
        camera = mock.Mock()
        logger = runtime.JsonlGraspLogger()
        camera.start.side_effect = RuntimeError("end safely before camera or serial access")
        args = ["--mode", mode, "--dry_run", "true", "--prepare_center_pose", "false", "--no_show"]
        if not streaming:
            args += ["--track_streaming", "false"]
        if step is not None:
            args += ["--track_step_ms", str(step)]
        if max_pwm_step is not None:
            args += ["--track_max_pwm_step", str(max_pwm_step)]
        with mock.patch.object(runtime, "D435Source", return_value=camera), \
             mock.patch.object(runtime, "JsonlGraspLogger", return_value=logger), \
             mock.patch("arm_grasp_pipeline.rknn_yolo_detector.RknnYolo11Detector", return_value=mock.Mock()), \
             mock.patch.object(runtime, "LiveObservationSource", side_effect=live), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(runtime.main(args), 2)
        camera.read_fresh_after.assert_not_called()
        captured["_logger_memory_limit"] = getattr(logger.records, "maxlen", None)
        return captured

    def test_fast_profile_changes_only_tracking_and_keeps_pwm_limits(self):
        original = json.loads((Path(__file__).resolve().parents[1]/"config/arm_grasp_default.json").read_text())
        config = self.run_profile("track")
        self.assertEqual(config["visual_centering"]["duration_ms"], 100)
        self.assertEqual(config["serial"]["motion_settle_s"], .02)
        self.assertEqual(config["target_tracker"]["stable_frames"], 2)
        self.assertEqual(config["target_tracker"]["recovery_stable_frames"], 1)
        self.assertFalse(config["target_tracker"]["use_depth_association"])
        self.assertEqual(config["visual_centering"]["dead_zone_px"], 18.)
        self.assertEqual(config["visual_centering"]["max_pwm_step"], 60)
        self.assertEqual(config["_logger_memory_limit"], 256)
        self.assertEqual(config["visual_centering"]["yaw_pwm_per_px"],
                         4 * original["visual_centering"]["yaw_pwm_per_px"])
        self.assertEqual(config["visual_centering"]["pitch_pwm_per_px"],
                         original["visual_centering"]["pitch_pwm_per_px"])
        self.assertEqual(config["visual_centering"]["pitch_max_pwm_step"], 60)
        for name in ("yaw_pwm_min", "yaw_pwm_max", "pitch_pwm_min", "pitch_pwm_max", "prepare_pose_pwms"):
            self.assertEqual(config["visual_centering"][name], original["visual_centering"][name])
        self.assertEqual(config["grasp"], original["grasp"])

    def test_faster_yaw_keeps_pitch_and_joint_bounds(self):
        from dataclasses import replace
        from arm_grasp_pipeline.visual_centering import CenteringConfig, PWMVisualCentering
        values = self.run_profile("track")["visual_centering"]
        cfg = CenteringConfig(**{name: values[name] for name in
                                  CenteringConfig.__dataclass_fields__ if name in values})
        before = PWMVisualCentering(replace(cfg, yaw_pwm_per_px=cfg.yaw_pwm_per_px/2))
        after = PWMVisualCentering(cfg)
        pwms = [1500, 1909, 1968, 800, 1500, 1112]
        for x in (-100, -60, -40, -20, 20, 40, 60, 100):
            box = BBox(310+x, 270, 330+x, 290, score=.9, cls="bottle")
            old = before.command(box, (480, 640), pwms)
            new = after.command(box, (480, 640), pwms)
            self.assertEqual(new[0]-1500, 2*(old[0]-1500))
            self.assertEqual(new[3], old[3])
            self.assertLessEqual(abs(new[3]-800), 30)
            self.assertLessEqual(abs(new[0]-1500), 60)
        for yaw, error in ((cfg.yaw_pwm_min, 300), (cfg.yaw_pwm_max, -300)):
            pwms[0] = yaw
            box = BBox(310+error, 230, 330+error, 250, score=.9, cls="bottle")
            self.assertEqual(after.command(box, (480, 640), pwms), {})

    def test_fast_both_axes_preserve_dead_zone_and_lower_user_limits(self):
        from arm_grasp_pipeline.visual_centering import CenteringConfig, PWMVisualCentering
        pwms = [1500, 1909, 1968, 800, 1500, 1112]
        for limit in (10, 30, 60):
            values = self.run_profile("track", max_pwm_step=limit)["visual_centering"]
            cfg = CenteringConfig(**{name: values[name] for name in
                                      CenteringConfig.__dataclass_fields__ if name in values})
            centerer = PWMVisualCentering(cfg)
            for error in (-200, -100, -50, -20, -18, 0, 18, 20, 50, 100, 200):
                box = BBox(310+error, 230+error, 330+error, 250+error,
                           score=.9, cls="bottle")
                updates = centerer.command(box, (480, 640), pwms)
                if abs(error) <= 18:
                    self.assertEqual(updates, {})
                    continue
                yaw = updates[0]-1500
                pitch = updates[3]-800
                self.assertEqual(yaw, pitch)
                self.assertLessEqual(abs(yaw), limit)
                self.assertLess(yaw*error, 0)
                if abs(error) >= 100:
                    self.assertEqual(abs(yaw), limit)

    def test_other_motion_modes_keep_original_timing_and_stability(self):
        original = json.loads((Path(__file__).resolve().parents[1]/"config/arm_grasp_default.json").read_text())
        for mode in ("center", "pregrasp", "approach", "grasp"):
            with self.subTest(mode=mode):
                config = self.run_profile(mode)
                for name in ("visual_centering", "serial", "target_tracker"):
                    self.assertEqual(config[name], original[name])

    def test_slower_tracking_duration_remains_selectable(self):
        self.assertEqual(self.run_profile("track", 300)["visual_centering"]["duration_ms"], 300)

    def test_stepped_fallback_keeps_original_gain_and_step(self):
        original = json.loads((Path(__file__).resolve().parents[1]/"config/arm_grasp_default.json").read_text())
        config = self.run_profile("track", streaming=False)
        self.assertEqual(config["visual_centering"]["duration_ms"], 150)
        for name in ("max_pwm_step", "yaw_pwm_per_px", "pitch_pwm_per_px"):
            self.assertEqual(config["visual_centering"][name], original["visual_centering"][name])


class LiveDepthSensitivityTests(unittest.TestCase):
    def run_source(self, mode, *, follow=False, detections=None, expired=False):
        from arm_grasp_pipeline.geometry import CameraIntrinsics
        from arm_grasp_pipeline.realsense_source import RealSenseFrame
        from arm_grasp_pipeline.target_tracker import TargetTracker
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("depth_sensitivity_runtime", root/"tools/d435_yolo_grasp.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        config = TrackingProfileTests().run_profile(mode)
        tracker = TargetTracker.from_config(config["target_tracker"])
        clock = [0.]
        source, detector, arm, machine = mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()
        intrinsics = CameraIntrinsics(600., 600., 320., 240.)
        def frame(*args, **kwargs):
            clock[0] += 1.
            return RealSenseFrame(np.zeros((480, 640), np.float32), intrinsics,
                color_bgr=np.zeros((480, 640, 3), np.uint8), color_intrinsics=intrinsics,
                monotonic_timestamp=clock[0], device_timestamp_ms=clock[0]*1000,
                depth_aligned_to_color=True)
        source.read_fresh_after.side_effect = frame
        boxes = detections if detections is not None else [BBox(410, 100, 450, 200, score=.9, cls="bottle")]
        detector.infer.return_value = (boxes, 1.)
        if expired:
            tracker.update_result([boxes[0]], -10.)
            tracker.update_result([boxes[0]], -9.)
            for stamp in (-8., -7., -6., -5.):
                tracker.update_result([], stamp)
            self.assertEqual(tracker.last_result.status.value, "expired")
        def snapshot():
            return types.SimpleNamespace(monotonic_timestamp=clock[0],
                ordered=lambda: [1400, 1907, 1968, 718, 1500, 1112])
        arm.get_actual_pwm_snapshot.side_effect = snapshot
        arm.execute_assignments.side_effect = lambda *args: types.SimpleNamespace(
            motion_end_monotonic=clock[0], readback_snapshot=snapshot())
        with mock.patch.object(debug.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(debug.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            live = runtime.LiveObservationSource(source, detector, tracker, config, .25)
            live.debug_context["mode"] = mode
            if follow:
                debug.run_visual_tracking(live, arm, machine, config, 6., dry_run=True,
                                          auto_reacquire=True)
            else:
                observation = live.next_observation(0., None, wait_stable=False)
                self.assertFalse(observation.depth_observation.ok)
        source.start.assert_not_called()
        return live, arm

    def test_real_depth_estimator_hole_does_not_block_rgb_following(self):
        live, arm = self.run_source("track", follow=True)
        self.assertTrue(live.reacquire_ready)
        self.assertTrue(live.tracker.last_result.motion_allowed)
        self.assertGreater(arm.execute_assignments.call_count, 0)
        self.assertEqual(set(arm.execute_assignments.call_args.args[0]), {0, 3})

    def test_nontracking_reacquisition_still_requires_valid_depth(self):
        live, arm = self.run_source("center")
        self.assertFalse(live.reacquire_ready)
        arm.execute_assignments.assert_not_called()

    def test_expired_lock_with_clear_main_and_edge_bottle_auto_recovers(self):
        main = BBox(379, 2, 502, 319, score=.93, cls="bottle")
        edge = BBox(0, 13, 37, 312, score=.72, cls="bottle")
        live, arm = self.run_source("track", follow=True, detections=[main, edge], expired=True)
        self.assertTrue(live.reacquire_ready)
        self.assertEqual(live.tracker.last_result.bbox, main)
        self.assertTrue(live.tracker.last_result.motion_allowed)
        self.assertGreater(arm.execute_assignments.call_count, 0)

    def test_expired_lock_with_equal_bottles_keeps_observing_without_motion(self):
        boxes = [BBox(270, 190, 310, 290, score=.9, cls="bottle"),
                 BBox(330, 190, 370, 290, score=.9, cls="bottle")]
        live, arm = self.run_source("track", follow=True, detections=boxes, expired=True)
        self.assertFalse(live.reacquire_ready)
        self.assertFalse(live.tracker.last_result.motion_allowed)
        arm.execute_assignments.assert_not_called()


class OpenCVWindowTests(unittest.TestCase):
    def test_headless_without_saved_images_skips_all_overlay_work(self):
        import importlib.util
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("headless_runtime", root/"tools/d435_yolo_grasp.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        config = json.loads((root/"config/arm_grasp_default.json").read_text())
        live = runtime.LiveObservationSource(None, None, None, config, .25)
        with mock.patch.object(runtime, "tracking_overlay") as overlay:
            live._save_debug(None, [], None, None)
        overlay.assert_not_called()

    def test_track_rgb_writes_only_latest_and_skips_depth_archives(self):
        import importlib.util
        from arm_grasp_pipeline.target_tracker import TargetTracker
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("rgb_window_runtime", root/"tools/d435_yolo_grasp.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        config = json.loads((root/"config/arm_grasp_default.json").read_text())
        tracker = TargetTracker(stable_frames=1)
        result = tracker.update_result([BBox(100, 100, 180, 200, cls="bottle", score=.9)], 1.)
        self.assertTrue(result.motion_allowed)
        live = runtime.LiveObservationSource(None, None, tracker, config, .25)
        live.debug_context["mode"] = "track"
        live.show_depth = False
        live.save_dir = Path("unused-diagnostic-dir")
        live.debug_latest_interval_s = 1.
        frame = types.SimpleNamespace(frame_number=1, color_bgr=np.zeros((480, 640, 3), np.uint8),
                                      depth_m=np.full((480, 640), .3, np.float32))
        with mock.patch.object(runtime, "draw_depth") as depth, \
             mock.patch.object(runtime.time, "monotonic", side_effect=[1., 1.1, 2.1]), \
             mock.patch.object(runtime.cv2, "imwrite", return_value=True) as write:
            for _ in range(3):
                live._save_debug(frame, [], result, None)
        depth.assert_not_called()
        self.assertEqual(write.call_count, 2)
        self.assertTrue(all(call.args[0].endswith("latest_debug.jpg") for call in write.call_args_list))
        self.assertEqual(write.call_args.args[1].shape[1], 640)

    def test_window_resizes_once_and_R_only_requests_relock(self):
        import importlib.util
        from arm_grasp_pipeline.target_tracker import TargetTracker
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("window_runtime", root/"tools/d435_yolo_grasp.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        config = json.loads((root/"config/arm_grasp_default.json").read_text())
        tracker = TargetTracker()
        result = tracker.update_result([BBox(100, 100, 180, 200, cls="bottle", score=.9)], 1.)
        live = runtime.LiveObservationSource(None, None, tracker, config, .25, show=True)
        live.debug_context.update(mode="track", dry_run=True)
        frame = types.SimpleNamespace(frame_number=1, color_bgr=np.zeros((480, 640, 3), np.uint8),
                                      depth_m=np.full((480, 640), .3, np.float32))
        with mock.patch.object(runtime.cv2, "namedWindow") as named, \
             mock.patch.object(runtime.cv2, "resizeWindow") as resize, \
             mock.patch.object(runtime.cv2, "imshow"), \
             mock.patch.object(runtime.cv2, "getWindowProperty", side_effect=[-1, 0, -1, 0]), \
             mock.patch.object(runtime.cv2, "waitKey", side_effect=[ord("r"), -1]):
            live._save_debug(frame, [], result, None)
            live._save_debug(frame, [], result, None)
        self.assertEqual(named.call_count, 1)
        resize.assert_called_once_with("D435 Dynamic Closed Loop", 960, 520)
        self.assertTrue(live.reset_requested)
        self.assertEqual(tracker.locked_track_id, 1)


if __name__ == "__main__":
    unittest.main()
