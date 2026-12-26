"""Continuous OpenCV tracking with one independent serial operation at a time."""
from __future__ import annotations

import json
import math
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

try:
    import cv2
except ImportError:
    cv2 = None
import numpy as np

from .visual_centering import CenteringConfig, PWMVisualCentering
from .arm_motion import TrackingFeedbackExpired


def tracking_overlay(frame, detections, tracking, depth, config, context):
    color = frame.color_bgr.copy()
    height, width = color.shape[:2]
    center = (width // 2, height // 2)
    zone = int(config["visual_centering"]["dead_zone_px"])
    cv2.drawMarker(color, center, (255, 255, 255), cv2.MARKER_CROSS, 24, 2)
    cv2.rectangle(color, (center[0]-zone, center[1]-zone),
                  (center[0]+zone, center[1]+zone), (0, 220, 220), 1)
    for box in detections:
        cv2.rectangle(color, (box.x1, box.y1), (box.x2, box.y2), (255, 120, 0), 1)
        cv2.putText(color, "{} {:.2f}".format(box.cls, box.score),
                    (max(0, box.x1), max(18, box.y1-4)), cv2.FONT_HERSHEY_SIMPLEX,
                    .5, (255, 180, 0), 1)
    error = None
    if tracking.bbox is not None:
        box = tracking.bbox
        point = tuple(int(value) for value in box.center)
        error = [round(box.center[0]-center[0], 1), round(box.center[1]-center[1], 1)]
        ink = (0, 255, 0) if tracking.motion_allowed else (0, 180, 255)
        cv2.rectangle(color, (box.x1, box.y1), (box.x2, box.y2), ink, 2)
        cv2.arrowedLine(color, center, point, ink, 2)
    depth_m = None if depth is None else depth.depth_m
    lines = [
        "{} | {} | target={} | frame {}".format(context.get("mode", "observe"),
            "DRY RUN" if context.get("dry_run", True) else "REAL ARM",
            config["target_tracker"]["target_class"], frame.frame_number),
        "YOLO {} fps | NPU {} ms | IO {}".format(context.get("yolo_fps", "-"),
            context.get("npu_ms", "-"), context.get("io_phase", "sync")),
        "track={} {} stable={}".format(tracking.track_id, tracking.status.value, tracking.stable),
        "error={} depth={}m".format(error, "-" if depth_m is None else
                                    "{:.3f}".format(depth_m)),
        "{} | {}".format(context.get("phase", "observing"),
                          "continuous" if context.get("remaining_s") is None else
                          "left={}s".format(context.get("remaining_s", "-"))),
        "PWM={}".format(context.get("actual_pwms_000_005", "-")),
        "next={} | CTRL {} Hz / {} ms".format(context.get("updates", {}),
            context.get("control_hz", "-"), context.get("control_period_ms", "-")),
        tracking.association_reason[:95],
        "R: relock / confirm recovery | Q / Esc: stop",
    ]
    # Keep diagnostics above the image instead of hiding the actual bottle.
    header = np.zeros((225, width, 3), dtype=np.uint8)
    for index, line in enumerate(lines):
        cv2.putText(header, line, (8, 22 + index*23), cv2.FONT_HERSHEY_SIMPLEX,
                    .48, (235, 235, 235), 1)
    return np.concatenate([header, color], axis=0)


class TrackingIO:
    """One pending serial operation, with no command queue or motion replay."""

    def __init__(self, arm, streaming=False):
        self.arm = arm
        self.streaming = bool(streaming)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="track-serial")
        self.stop_requested = threading.Event()
        self.future = None
        self.kind = "idle"
        self.generation = 0
        self.job_generation = 0
        self.last_write = None
        self.last_assignments = None
        self.last_duration_ms = 0

    @property
    def busy(self):
        return self.future is not None

    def invalidate(self):
        self.generation += 1

    def submit(self, kind, operation):
        if self.busy or self.stop_requested.is_set():
            raise RuntimeError("tracking serial operation already pending or stopped")
        self.kind = kind
        self.job_generation = self.generation
        self.future = self.executor.submit(operation)

    def query(self):
        self.submit("PRAD", self.arm.get_actual_pwm_snapshot)

    def move(self, updates, duration_ms, valid_until, stopped, snapshot=None,
             max_step=60, gripper_open_pwm=1112, earliest_send=0.):
        generation = self.generation
        assignments = dict(updates)
        def execute():
            if self.streaming:
                # Pace this single update on the IO thread; do not skip an
                # entire video frame merely because its result arrived a few
                # milliseconds before the next 14 Hz deadline.
                self.stop_requested.wait(max(0., min(earliest_send, valid_until) - time.monotonic()))
            # Check again on the serial thread, immediately before the old motion function.
            if (self.stop_requested.is_set() or stopped() or generation != self.generation
                    or time.monotonic() >= valid_until):
                return None
            if self.streaming:
                try:
                    receipt = self.arm.stream_tracking_assignments(assignments, duration_ms,
                        snapshot, max_step=max_step, gripper_open_pwm=gripper_open_pwm)
                except TrackingFeedbackExpired:
                    # No bytes were sent. Refresh state on the next iteration;
                    # a delayed local snapshot is not an uncertain motion.
                    return None
                self.last_write = receipt
                self.last_assignments = assignments
                self.last_duration_ms = duration_ms
                # Refresh six feedback values while interpolation is running.
                # These values establish current state, not target completion.
                return replace(receipt, readback_snapshot=self.arm.get_actual_pwm_snapshot())
            return self.arm.execute_assignments(assignments, duration_ms)
        self.submit("motion", execute)

    def poll(self):
        if self.future is None or not self.future.done():
            return None
        future, kind, generation = self.future, self.kind, self.job_generation
        self.future, self.kind = None, "idle"
        if future.cancelled():
            return None
        result = future.result()  # Propagate serial errors to the existing runtime error handler.
        if kind == "PRAD" and generation != self.generation:
            result = None
        return kind, result

    def finish(self, machine):
        if self.stop_requested.is_set():
            return
        self.stop_requested.set()
        if self.future is not None:
            self.future.cancel()
        # An already transmitted step must finish PRAD before the adapter is closed.
        self.executor.shutdown(wait=True)
        completed = self.poll()
        if (completed is not None and completed[0] == "motion" and completed[1] is not None
                and not self.streaming):
            machine._execute_motion(completed[1], "VISUAL_TRACK")
        if self.streaming and self.last_write is not None:
            # Wait only when exiting, then verify the last target with read-only
            # PRAD. Never release torque or replay a target on shutdown.
            time.sleep(max(0., self.last_write.sent_monotonic +
                           self.last_duration_ms / 1000. - time.monotonic()))
            snapshot = self.arm.get_actual_pwm_snapshot()
            mismatches = {servo_id: int(snapshot.pwms[servo_id])
                for servo_id, pwm in self.last_assignments.items()
                if abs(int(snapshot.pwms[servo_id]) - pwm) > self.arm.adapter.readback_tolerance_pwm}
            machine.logger.log({"event": "TRACK_STREAM_FINAL", "readback_reached": not mismatches,
                "readback_pwms": list(snapshot.ordered()), "mismatches": mismatches,
                "simulated": self.last_write.simulated, "motion_replay": False})
            if mismatches:
                raise RuntimeError("final tracking target PRAD mismatch: {}".format(mismatches))


def run_visual_tracking(live, arm, machine, config, duration_s, *, stop_event=None, dry_run=True,
                        auto_reacquire=True, async_io=False, streaming=False, control_rate_hz=14.):
    if streaming and (not async_io or not math.isfinite(control_rate_hz)
                      or not 1 <= control_rate_hz <= 14):
        raise ValueError("streaming requires async IO and a finite control rate in 1..14")
    io = (TrackingIO(arm, streaming=True) if streaming else TrackingIO(arm)) if async_io else None
    try:
        return _run_visual_tracking(live, arm, machine, config, duration_s, stop_event=stop_event,
                                    dry_run=dry_run, auto_reacquire=auto_reacquire, io=io,
                                    streaming=streaming, control_rate_hz=control_rate_hz)
    finally:
        if io is not None:
            io.finish(machine)


def _run_visual_tracking(live, arm, machine, config, duration_s, *, stop_event=None, dry_run=True,
                         auto_reacquire=True, io=None, streaming=False, control_rate_hz=14.):
    """Continuous image-space following; reacquisition never bypasses stable/PRAD gates."""
    duration = float(duration_s)
    if not math.isfinite(duration) or duration < 0:
        raise ValueError("track_duration_s must be finite and non-negative (0 = continuous)")
    values = config["visual_centering"]
    if not values.get("enabled", False):
        raise ValueError("visual_centering.enabled=false")
    centerer = PWMVisualCentering(CenteringConfig(**{
        name: values[name] for name in CenteringConfig.__dataclass_fields__ if name in values
    }))
    started = time.monotonic()
    deadline = started + duration if duration > 0 else float("inf")
    barrier = time.monotonic()
    locked_id = None
    latched_reason = ""
    iterations = 0
    last_reason = None
    reacquiring = False
    snapshot_ready = None
    next_io_time = 0.0
    fault_reason = ""
    rearm_required = False
    rearm_requested = False
    last_track_log = float("-inf")
    last_completion = None
    feedback_timeout = float(config["closed_loop"]["stale_frame_timeout_s"])
    if streaming:
        feedback_timeout = min(.25, feedback_timeout)
    minimum_period = 1. / control_rate_hz if streaming else 0.
    control_started, control_count = started, 0
    live.debug_context.update(mode="track", dry_run=bool(dry_run), phase="waiting for stable target")

    def stopped():
        return bool(stop_event is not None and stop_event.is_set())

    def collect_completed_io():
        nonlocal barrier, snapshot, snapshot_ready, fault_reason, rearm_required, rearm_requested
        nonlocal next_io_time, last_completion
        nonlocal control_count
        communication_reset = False
        pending_kind = io.kind
        try:
            completed = io.poll()
            if (completed is not None and completed[0] == "motion" and completed[1] is not None
                    and not streaming):
                machine._execute_motion(completed[1], "VISUAL_TRACK")
        except (RuntimeError, OSError, ValueError) as exc:
            # Only PRAD is retried; uncertain motion still requires R.
            fault_reason = "{}: {}".format(type(exc).__name__, exc)
            rearm_required = rearm_required or pending_kind == "motion"
            rearm_requested = False
            snapshot_ready = None
            io.invalidate()
            next_io_time = time.monotonic() + 2.0
            machine.logger.log({"event": "TRACK_IO_FAULT", "operation": pending_kind,
                "reason": fault_reason, "traceback": traceback.format_exc(),
                "motion_replay": False, "rearm_required": rearm_required,
                "monotonic_time": time.monotonic()})
            print("TRACK_IO_FAULT " + fault_reason, flush=True)
            completed = None
        if completed is not None:
            kind, result = completed
            if kind == "motion" and result is None and streaming:
                snapshot = snapshot_ready = None
                next_io_time = 0.
                live.debug_context.update(phase="refreshing feedback - previous update not sent",
                                          updates={}, motion_held=True)
            if kind == "PRAD" and result is not None:
                snapshot_ready = result
                barrier = max(barrier, float(result.monotonic_timestamp))
                live.debug_context["actual_pwms_000_005"] = list(result.ordered())
                if fault_reason:
                    next_io_time = time.monotonic() + 2.0
                    if not rearm_required or rearm_requested:
                        communication_reset = True
                        fault_reason = ""
                        rearm_required = rearm_requested = False
                        print("TRACK_IO_RECOVERED fresh_PRAD=true motion_replay=false", flush=True)
                        machine.logger.log({"event": "TRACK_IO_RECOVERED",
                            "motion_replay": False, "monotonic_time": time.monotonic()})
            elif kind == "motion" and result is not None:
                completed_at = result.sent_monotonic if streaming else time.monotonic()
                if last_completion is not None:
                    live.debug_context["control_period_ms"] = round(1000 * (completed_at - last_completion))
                last_completion = completed_at
                control_count += 1
                if streaming:
                    # For image-space tracking an in-motion frame is useful.
                    # Grasp still requires a frame AFTER motion/PRAD completion.
                    barrier = max(barrier, result.sent_monotonic)
                    next_io_time = result.sent_monotonic + minimum_period
                    machine.logger.log({"event": "TRACK_STREAM_WRITE", "command": result.command,
                        "sent_monotonic": result.sent_monotonic, "simulated": result.simulated,
                        "readback_reached": False, "interpolation_in_progress": True,
                        "readback_pwms": list(result.readback_snapshot.ordered())})
                else:
                    barrier = max(barrier, float(result.motion_end_monotonic))
                    next_io_time = time.monotonic() + float(values["interval_s"])
                if result.readback_snapshot is not None:
                    if not streaming:
                        barrier = max(barrier, float(result.readback_snapshot.monotonic_timestamp))
                    live.debug_context["actual_pwms_000_005"] = list(result.readback_snapshot.ordered())
                    if io.job_generation == io.generation:
                        # Reuse this full, verified current pose.
                        snapshot_ready = result.readback_snapshot
        return communication_reset

    while time.monotonic() < deadline and not stopped():
        if time.monotonic() - control_started >= 1.:
            live.debug_context["control_hz"] = round(control_count / (time.monotonic() - control_started), 1)
            control_started, control_count = time.monotonic(), 0
        live.debug_context["remaining_s"] = (round(max(0, deadline-time.monotonic()), 1)
                                             if duration > 0 else None)
        snapshot = None
        communication_reset = False
        if io is not None:
            communication_reset = collect_completed_io()
            if (snapshot_ready is not None and time.monotonic() -
                    float(snapshot_ready.monotonic_timestamp) > feedback_timeout):
                snapshot_ready = None
            if (not io.busy and time.monotonic() >= next_io_time and (
                    bool(fault_reason) or (snapshot_ready is None and locked_id is not None
                    and not latched_reason and live.tracker.last_result.motion_allowed))):
                io.query()
            snapshot = snapshot_ready
            if not streaming:
                snapshot_ready = None
            live.debug_context["io_phase"] = io.kind
        elif locked_id is not None and not latched_reason and live.tracker.last_result.motion_allowed:
            # Six PRAD queries take about 0.8 s on this arm. Read them before
            # acquiring the command image, so the query cannot age that image
            # beyond the existing 1 s freshness gate.
            snapshot = arm.get_actual_pwm_snapshot()
            barrier = max(barrier, float(snapshot.monotonic_timestamp))
            live.debug_context["actual_pwms_000_005"] = list(snapshot.ordered())
        if time.monotonic() >= deadline or stopped():
            break
        observation = live.next_observation(barrier, None, wait_stable=False)
        barrier = observation.acquired_monotonic
        if time.monotonic() >= deadline or stopped():
            break
        if io is not None:
            # IO may finish during capture/inference. Consume it now, rather
            # than throwing away this frame and waiting for another whole one.
            communication_reset = collect_completed_io() or communication_reset
            if snapshot_ready is not None and (observation.acquired_monotonic > (
                    last_completion if streaming and last_completion is not None
                    else float(snapshot_ready.monotonic_timestamp))):
                snapshot = snapshot_ready
                if not streaming:
                    snapshot_ready = None
            live.debug_context["io_phase"] = io.kind
        tracking = live.tracker.last_result
        manual_reset = getattr(live, "reset_requested", False) is True
        automatic_reset = bool(auto_reacquire and getattr(live, "reacquire_ready", False) is True
                               and tracking.status.value in ("expired", "track_switched"))
        if fault_reason:
            if manual_reset:
                live.reset_requested = False
                rearm_requested = True
                next_io_time = 0.0
            live.debug_context.update(phase="HOLD IO: " + fault_reason +
                (" | R after repair" if rearm_required else " | retrying PRAD"),
                updates={}, motion_held=True)
            # Rebuild the visual lock even while IO is held; never clear the fault
            # or the requirement to confirm an uncertain transmitted motion.
            if not automatic_reset:
                continue
        if manual_reset or automatic_reset or communication_reset:
            if io is not None:
                io.invalidate()
                snapshot_ready = None
            machine.logger.log({"event": "TRACK_REACQUIRE", "manual": manual_reset,
                "previous_track_id": locked_id, "tracking": tracking.as_dict(),
                "diagnostics": getattr(live, "last_tracking_diagnostics", {}),
                "monotonic_time": time.monotonic()})
            live.tracker.reset()
            live.reset_requested = False
            live.previous_depth_m = None
            locked_id = None
            machine.track_id = None
            latched_reason = ""
            last_reason = None
            reacquiring = True
            barrier = time.monotonic()
            live.debug_context.update(phase=("HOLD IO: " + fault_reason +
                (" | R after repair" if rearm_required else " | retrying PRAD")) if fault_reason
                else "REACQUIRE: waiting for stable clear target",
                                      updates={}, motion_held=True)
            print("TRACK_REACQUIRE manual={}".format(manual_reset), flush=True)
            continue
        if tracking.status.value in ("expired", "track_switched", "stale_observation"):
            latched_reason = tracking.association_reason
        if locked_id is not None and observation.track_id != locked_id:
            latched_reason = "locked target identity changed; restart required"
        # Pure yaw/pitch following uses the current RGB center. Depth quality
        # remains mandatory for approach/grasp in the separate state machine.
        reason = latched_reason or (tracking.association_reason if not tracking.motion_allowed else "")
        if reacquiring and getattr(live, "reacquire_ready", False) is not True:
            reason = reason or "reacquisition target selection is ambiguous"
        if reason:
            if io is not None:
                io.invalidate()
                if streaming:
                    snapshot_ready = None
            live.debug_context.update(phase="HOLD: " + reason, updates={}, motion_held=True)
            if reason != last_reason:
                machine.logger.log({"event": "TRACK_HOLD", "reason": reason,
                                    "tracking": tracking.as_dict(),
                                    "diagnostics": getattr(live, "last_tracking_diagnostics", {}),
                                    "monotonic_time": time.monotonic()})
                print("TRACK_HOLD " + reason, flush=True)
            last_reason = reason
            continue
        if locked_id is None:
            locked_id = observation.track_id
            machine.track_id = locked_id
            reacquiring = False
        if io is not None and (io.busy or (not streaming and time.monotonic() < next_io_time)):
            live.debug_context.update(phase="YOLO live - " + io.kind, updates={}, motion_held=True)
            continue
        if snapshot is None:
            # Initial acquisition or recovery from a brief missed frame:
            # obtain a fresh six-joint snapshot on the next iteration first.
            continue
        if time.monotonic() - float(snapshot.monotonic_timestamp) > feedback_timeout:
            continue
        age = time.monotonic() - observation.acquired_monotonic
        if age > feedback_timeout or (streaming and last_completion is not None
                                     and observation.acquired_monotonic <= last_completion):
            live.debug_context.update(phase="HOLD: observation became stale during processing",
                                      updates={}, motion_held=True)
            continue
        pwms = snapshot.ordered()
        if int(pwms[5]) != int(config["grasp"]["gripper_open_pwm"]):
            live.debug_context.update(phase="HOLD: gripper must already be open at PWM 1112",
                                      updates={}, motion_held=True)
            continue
        updates = centerer.command(observation.bbox, observation.image_shape_hw, pwms)
        if any(abs(pwm - int(pwms[servo_id])) > centerer.config.max_pwm_step
               for servo_id, pwm in updates.items()):
            # Clipping a reboot pose into the centering range must not create a large jump.
            live.debug_context.update(phase="HOLD: initialize observation pose first",
                                      updates={}, motion_held=True)
            continue
        aligned = not updates and all(abs(value) <= float(values["dead_zone_px"]) for value in (
            observation.bbox.center[0] - observation.image_shape_hw[1]/2,
            observation.bbox.center[1] - observation.image_shape_hw[0]/2))
        if not updates and not aligned:
            # Stay within the original limits, but continue observing so a
            # target returning inside the reachable range can be followed.
            live.debug_context.update(phase="HOLD: visual centering at joint limit",
                                      updates={}, motion_held=True)
            continue
        iterations += 1
        last_reason = None
        live.debug_context.update(phase="ALIGNED - continue following" if aligned else "adjusting 000/003",
            actual_pwms_000_005=list(pwms), updates=dict(updates), iterations=iterations, motion_held=False)
        record = dict(live.debug_context, event="TRACK", track_id=locked_id,
                      monotonic_time=time.monotonic())
        if (updates and not streaming) or time.monotonic() - last_track_log >= 1.0:
            machine.logger.log(record)
            print("TRACK " + json.dumps(record), flush=True)
            last_track_log = time.monotonic()
        if updates:
            if time.monotonic() >= deadline or stopped():
                break
            # Do not change the gripper or the initialization pose. ArmMotion
            # adds Servo004=1500 and requires all six PRAD values as before.
            if io is not None:
                valid_until = min(deadline, observation.acquired_monotonic + feedback_timeout)
                if streaming:
                    io.move(updates, int(values["duration_ms"]), valid_until, stopped,
                            snapshot=snapshot, max_step=centerer.config.max_pwm_step,
                            gripper_open_pwm=int(config["grasp"]["gripper_open_pwm"]),
                            earliest_send=(last_completion + minimum_period
                                           if last_completion is not None else 0.))
                else:
                    io.move(updates, int(values["duration_ms"]), valid_until, stopped)
            else:
                result = arm.execute_assignments(updates, int(values["duration_ms"]))
                machine._execute_motion(result, "VISUAL_TRACK")
                barrier = float(result.motion_end_monotonic)
                if result.readback_snapshot is not None:
                    live.debug_context["actual_pwms_000_005"] = list(result.readback_snapshot.ordered())
                time.sleep(float(values["interval_s"]))
    if io is not None:
        io.finish(machine)
    reason = "operator stopped tracking" if stopped() else "tracking duration complete"
    if fault_reason or latched_reason:
        return machine._fail(reason + "; motion held: " + (fault_reason or latched_reason))
    if locked_id is None:
        return machine._fail(reason + "; no stable target acquired")
    return machine.outcome(True, reason)
