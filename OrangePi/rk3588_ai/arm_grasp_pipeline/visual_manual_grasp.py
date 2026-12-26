"""Vision gates for the independent taught-pose bottle grasp entry.

The reach map is measured in the NEAR camera frame. It deliberately does not
use the historical FK/hand-eye model or treat camera Z as manual distance.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import threading
import time

import numpy as np

from .tools import manual_distance_grasp as manual
from .bottle_demo import RGBIdentityGuard, BottleDemoStop, bbox_center_distance, bbox_size_ratio
from .target_tracker import bbox_iou, TrackingStatus


CALIBRATION_DISTANCES = (0.0, 5.25, 10.5)
FRAME_MAX_AGE_S = 0.35
YAW_DEADBAND_PX = 12
POSE_CALIBRATION_TOLERANCE = 5


def fingerprint(paths):
    return {Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
            for path in paths}


def near_pose(base_pwm):
    return manual.with_base(manual.NEAR, base_pwm)


def complete_snapshot(snapshot, dry_run=False):
    if snapshot is None or set(snapshot.pwms) != set(range(6)):
        raise RuntimeError('missing six-axis PRAD')
    return manual.check_snapshot(snapshot, snapshot.ordered(), dry_run=dry_run)


def check_near(snapshot, dry_run=False):
    actual = complete_snapshot(snapshot, dry_run)
    manual.checked_base_pwm(actual[0])
    manual.check_snapshot(snapshot, near_pose(actual[0]), dry_run=dry_run)
    return actual


def point_from_depth(frame, observation):
    """Use the current RGB ROI's quality-checked depth and aligned intrinsics."""
    observation.require_quality()
    intrinsics = frame.intrinsics_for_detection
    u, v = observation.pixel_xy
    z = float(observation.depth_m)
    point = np.array([(u-intrinsics.cx)*z/intrinsics.fx,
                      (v-intrinsics.cy)*z/intrinsics.fy, z], dtype=float)
    if not np.isfinite(point).all() or z < 0.17:
        raise ValueError('depth is outside the existing reliable near limit')
    return point


def full_box(box, shape, margin=5):
    height, width = shape[:2]
    return (box.width > 0 and box.height > 0 and
            box.x1 > margin and box.y1 > margin and
            box.x2 < width-margin and box.y2 < height-margin)


def track_bottle(tracker, boxes, stamp, shape, now, *, may_reacquire):
    result = tracker.update_result(boxes,stamp,image_shape=shape,now_monotonic_s=now)
    if may_reacquire and result.status in (TrackingStatus.EXPIRED,TrackingStatus.SWITCHED):
        # Only observation/read-only polling may start a new lock. The caller
        # discards its stationary window; an armed grasp must never use this.
        tracker.reset()
        return tracker.update_result(boxes,stamp,image_shape=shape,now_monotonic_s=now), True
    return result, False


class GraspBottleContinuation:
    """Continue an already measured bottle through close-up clipping/occlusion.

    Reuses the old RGB association guard. A cup label is only a spatial alias
    of the armed bottle; it cannot acquire a new target or provide new depth.
    """
    def __init__(self):
        self.guard = None
        self.track_id = None
        self.last_stamp = None
        self.last_match_stamp = None
        self.bbox = None
        self.partial = False
        self.reason = 'not armed'

    def arm(self, track_id, box, stamp, shape):
        if (type(track_id) is not int or track_id <= 0 or box.cls != 'bottle' or
                not math.isfinite(box.score) or box.score < .45 or not full_box(box, shape) or
                not 0 <= time.monotonic()-stamp <= FRAME_MAX_AGE_S):
            raise ValueError('continuation requires the fresh measured bottle lock')
        self.track_id = track_id
        self.guard = RGBIdentityGuard(('bottle','cup'), 90., 6., initial_bbox=box)
        self.last_stamp = stamp
        self.last_match_stamp = stamp
        self.bbox = box
        self.partial = False
        self.reason = 'measured bottle locked'

    def update(self, detections, stamp, shape, confidence=.25):
        self.bbox = None
        self.partial = False
        if self.guard is None:
            self.reason = 'no measured bottle lock'
            return None
        if (not 0 <= time.monotonic()-stamp <= FRAME_MAX_AGE_S or
                not 0 < stamp-self.last_stamp <= FRAME_MAX_AGE_S or
                stamp-self.last_match_stamp > FRAME_MAX_AGE_S):
            self.reason = 'stale or interrupted bottle observation'
            return None
        self.last_stamp = stamp
        previous = self.guard.last_bbox
        candidates = []
        for box in detections:
            if (box.cls not in ('bottle','cup') or not math.isfinite(box.score) or
                    box.score < max(confidence, .45 if box.cls=='cup' else 0)):
                continue
            intersection = max(0., min(previous.x2,box.x2)-max(previous.x1,box.x1))*max(
                0., min(previous.y2,box.y2)-max(previous.y1,box.y1))
            containment = intersection/max(1., min(previous.area,box.area))
            ratio = bbox_size_ratio(previous,box)
            jump = bbox_center_distance(previous,box)
            partial = (not full_box(box,shape) or
                       (containment >= .85 and box.area < previous.area/2.))
            width_ratio = box.width/max(1.,previous.width)
            # A cropped body can be a smaller subset of the last bottle. Do
            # not turn this into permission for any nearby vaguely similar box.
            compatible = ((bbox_iou(previous,box) >= .2 or containment >= .65) and
                ((ratio <= 2. and jump <= 90.) or
                 (partial and containment >= .65 and .5 <= width_ratio <= 2. and
                  ratio <= 6. and jump <= max(90.,previous.height*.5))))
            if compatible:
                candidates.append(box)
        # The detector may output bottle and cup for the very same image
        # region. Merge those cross-class duplicates, preserving the raw label.
        candidates.sort(key=lambda box:(box.cls=='bottle',box.score),reverse=True)
        unique = []
        for box in candidates:
            if not any(box.cls != kept.cls and bbox_iou(box,kept) >= .65 for kept in unique):
                unique.append(box)
        self.guard.max_center_jump_px = max(90., previous.height*.5)
        try:
            self.bbox = self.guard.associate(unique,confidence)
        except BottleDemoStop as exc:
            self.reason = str(exc)
            return None
        self.partial = (not full_box(self.bbox,shape) or
                        self.bbox.area < previous.area/2.)
        self.reason = ('same bottle / cup alias' if self.bbox.cls=='cup' else
                       'same bottle / partial body' if self.partial else
                       'same bottle / RGB confirmed')
        self.last_match_stamp = stamp
        return self.bbox


def camera_identity(source, frame, mount_id):
    intr = frame.intrinsics_for_detection
    device = source.pipeline.get_active_profile().get_device()
    return dict(serial=device.get_info(source.rs.camera_info.serial_number),
                shape=list(frame.color_bgr.shape[:2]), mount_id=str(mount_id),
                intrinsics=[round(float(getattr(intr, key)), 5)
                            for key in ('fx', 'fy', 'cx', 'cy')])


@dataclass(frozen=True)
class ReachEstimate:
    distance_cm: float
    cross_track_m: float
    in_range: bool
    reason: str
    point_on_path: tuple


class ReachMap:
    """Same bottle, support surface and unchanged wrist/camera installation.

    Three known placements validate both the scale and the midpoint. A narrow
    3-D tube rejects lateral/height offsets. This is a local camera map, not a
    replacement for arm calibration or a claim of Cartesian interpolation.
    """
    def __init__(self, profile, identity, dependencies):
        if profile.get('schema_version') != 1 or profile.get('camera') != identity:
            raise ValueError('reach-map camera/mount/intrinsics do not match')
        if profile.get('dependencies') != dependencies:
            raise ValueError('manual script/point table changed; recollect reach map')
        rows = sorted(profile.get('samples', []), key=lambda row: row['distance_cm'])
        if tuple(row['distance_cm'] for row in rows) != CALIBRATION_DISTANCES:
            raise ValueError('need real 0, 5.25 and 10.5 cm placements')
        self.points = np.array([row['point_camera_m'] for row in rows], dtype=float)
        if self.points.shape != (3, 3) or not np.isfinite(self.points).all():
            raise ValueError('invalid camera points')
        self.reference = tuple(rows[0]['actual_pwms'])
        manual.validate_pose(near_pose(self.reference[0]))
        for row in rows:
            if (row.get('valid_frames', 0) < 15 or not math.isfinite(row.get('span_s', math.nan)) or
                    not math.isfinite(row.get('max_jitter_m', math.nan)) or row.get('span_s', 0) < 1.5 or
                    row.get('max_jitter_m', math.inf) > 0.004):
                raise ValueError('reach samples need fresh, stationary depth evidence')
            pose = row['actual_pwms']
            if len(pose) != 6 or any(abs(pose[i]-self.reference[i]) >
                                    POSE_CALIBRATION_TOLERANCE for i in range(6)):
                raise ValueError('camera moved between calibration placements')
            if any(abs(pose[i]-manual.NEAR[i]) > manual.axis_tolerance(i)
                   for i in range(1, 6)):
                raise ValueError('calibration was not collected at NEAR/open')
        lengths = np.linalg.norm(np.diff(self.points, axis=0), axis=1)
        full_span = float(np.linalg.norm(self.points[-1]-self.points[0]))
        if (np.any(self.points[:, 2] < 0.17) or np.any(lengths < 0.043) or
                np.any(lengths > 0.063) or not 0.095 <= full_span <= 0.118):
            raise ValueError('measured half-span must agree with the physical 5.25 cm placement')
        if np.linalg.norm(self.points[1]-(self.points[0]+self.points[2])/2) > 0.008:
            raise ValueError('measured midpoint is inconsistent with a straight reach')
        self.cross_limit_m = 0.008

    def check_pose(self, snapshot, dry_run=False):
        actual = check_near(snapshot, dry_run)
        if any(abs(actual[i]-self.reference[i]) > POSE_CALIBRATION_TOLERANCE
               for i in range(1, 6)):
            raise RuntimeError('NEAR readback differs from camera-map reference; follow only')
        return actual

    def estimate(self, point):
        point = np.asarray(point, dtype=float)
        if point.shape != (3,) or not np.isfinite(point).all():
            raise ValueError('invalid target point')
        candidates = []
        for i in range(2):
            start, end = self.points[i:i+2]
            delta = end-start
            t = float(np.dot(point-start, delta) / np.dot(delta, delta))
            clipped = np.clip(t, 0., 1.)
            # Project on the finite segment to select it, but retain signed
            # endpoint distance so an outside point is never clamped into reach.
            cost = float(np.linalg.norm(point-(start+clipped*delta)))
            candidates.append((cost, i, t, start+t*delta))
        _, i, t, nearest = min(candidates, key=lambda row: row[0])
        cm = CALIBRATION_DISTANCES[i] + 5.25*t
        cross = float(np.linalg.norm(point-nearest))
        reason = ('outside_0_to_10.5_cm' if not 0 <= cm <= 10.5 else
                  'lateral_or_height_offset' if cross > self.cross_limit_m else 'in_reach')
        return ReachEstimate(cm, cross, reason == 'in_reach', reason, tuple(nearest))


class StationaryWindow:
    def __init__(self, span_s=1.5, min_frames=15, max_gap_s=0.3):
        self.span_s, self.min_frames, self.max_gap_s = span_s, min_frames, max_gap_s
        self.reset()

    def reset(self):
        self.rows = []
        self.track_id = None

    def add(self, track_id, stamp, point, box, base_pwm):
        point = np.asarray(point, dtype=float)
        if not np.isfinite(point).all():
            self.reset()
            return False
        row = (float(stamp), point, np.array(box.center, dtype=float),
               np.array([box.width, box.height], dtype=float), int(base_pwm))
        if self.rows:
            gap = stamp-self.rows[-1][0]
            if (track_id != self.track_id or gap <= 0 or gap > self.max_gap_s or
                    abs(base_pwm-self.rows[0][4]) > 2 or
                    np.linalg.norm(point-self.rows[0][1]) > 0.004 or
                    np.linalg.norm(row[2]-self.rows[0][2]) > 4 or
                    np.max(np.abs(row[3]/self.rows[0][3]-1)) > 0.06):
                self.reset()
        self.track_id = track_id
        self.rows.append(row)
        if len(self.rows) > 80:
            self.rows.pop(1)  # Keep the stationary anchor, bound long preview memory.
        # Retain the anchor for the entire dwell: slow drift must not pass a
        # window that repeatedly slides along with a moving bottle.
        return (len(self.rows) >= self.min_frames and
                stamp-self.rows[0][0] >= self.span_s)

    def evidence(self):
        points = np.array([r[1] for r in self.rows])
        median = np.median(points, axis=0)
        return dict(point_camera_m=median.tolist(), valid_frames=len(points),
                    span_s=self.rows[-1][0]-self.rows[0][0],
                    max_jitter_m=float(np.max(np.linalg.norm(points-median, axis=1))))


def yaw_assignment(box, intrinsics, actual_base, estimate=None):
    aim_x = intrinsics.cx
    if estimate is not None:
        x, _, z = estimate.point_on_path
        if z > 0:
            aim_x = intrinsics.fx*x/z + intrinsics.cx
    error = box.center[0]-aim_x
    if abs(error) <= YAW_DEADBAND_PX:
        return {}
    step = max(-20, min(20, round(-error*0.3)))
    target = max(800, min(2400, int(actual_base)+step))
    return {} if target == actual_base else {0: target}


def grasp_plan(distance_cm, base_pwm, knots, transform_ms=3000):
    plan = manual.build_plan(distance_cm, knots, transform_ms, base_pwm)
    index = next(i for i, step in enumerate(plan) if step.stage == 'NEAR_OPEN')
    return plan[index+1:]  # NEAR is the measured starting pose, not a new command.


def execute_step(adapter, step, expected, emit, stopped=lambda: False, pre_send=None,
                 validate_before=None, validate_target=None, *,
                 readback_before=None, readback_after=None, result_policy=None):
    if stopped():
        raise RuntimeError('operator_stop; no next command')
    (validate_target or manual.validate_pose)(step.pwms)
    before = adapter.read_required_pwms(range(6))
    actual = (readback_before or manual.check_snapshot)(before, expected, dry_run=adapter.dry_run)
    if validate_before is not None:
        validate_before(before)
    if step.bounded_step and max(abs(a-b) for a, b in zip(actual, step.pwms)) > 120:
        raise RuntimeError('actual step exceeds the original 120 PWM limit')
    if stopped():
        raise RuntimeError('operator_stop; no next command')
    if pre_send is not None:
        pre_send()  # Recheck live RGB after serial queries, immediately before motion.
    emit(dict(event='STEP_START', **asdict(step), before_pwms=list(actual)))
    adapter.set_motion_reference(before)
    result = adapter.send_and_wait_readback(
        {axis: step.pwms[axis] for axis in step.command_axes}, step.duration_ms,
        required_ids=range(6), tolerance_pwm=manual.TOLERANCE_PWM)
    entry_acceptance = None
    if not result.ok and result_policy is not None:
        result, entry_acceptance = result_policy(result)
    emit(dict(event='STEP_RESULT', stage=step.stage, ok=result.ok,
              command=result.command, command_written=result.command_written,
              reason=result.reason, readback=None if result.snapshot is None else result.snapshot.as_dict(),
              sent_frames=getattr(adapter, 'last_motion_sent_frames', []),
              attempted_frames=getattr(adapter, 'last_motion_attempted_frames', []),
              axis_duration_ms=getattr(adapter, 'last_axis_durations', None),
              arrival_confirmation=getattr(adapter, 'arrival_confirmation', None),
              tolerance_acceptance=getattr(adapter, 'tolerance_acceptance', None)))
    if entry_acceptance is not None:
        emit(dict(event='ENTRY_TOLERANCE_ACCEPTED', stage=step.stage, **entry_acceptance))
    if not result.ok:
        raise RuntimeError(step.stage + ': ' + result.reason)
    (readback_after or manual.check_snapshot)(result.snapshot, step.pwms, dry_run=adapter.dry_run)
    emit(dict(event='STEP_CONFIRMED', stage=step.stage))
    return result.snapshot


class IdentityGuard:
    """Only camera/main thread updates this; serial worker reads it."""
    def __init__(self):
        self.lock = threading.Lock()
        self.latest = None

    def update(self, track_id, stamp, allowed, point=None):
        with self.lock:
            self.latest = (track_id, stamp, allowed, None if point is None else tuple(point))

    def require(self, track_id, reference_point=None):
        with self.lock:
            latest = self.latest
        if (latest is None or latest[0] != track_id or not latest[2] or
                not 0 <= time.monotonic()-latest[1] <= FRAME_MAX_AGE_S):
            raise RuntimeError('locked bottle is missing/ambiguous/stale before grasp motion')
        if reference_point is not None and (latest[3] is None or
                np.linalg.norm(np.asarray(latest[3])-reference_point) > 0.004):
            raise RuntimeError('bottle moved since the stationary NEAR lock')


def run_grasp(adapter, plan, base_pwm, emit, guard, track_id, stopped=lambda: False,
              reference_point=None, start_validator=None):
    expected = near_pose(base_pwm)
    snapshot = adapter.read_required_pwms(range(6))
    manual.check_snapshot(snapshot, expected, dry_run=adapter.dry_run)
    for index, step in enumerate(plan):
        # The camera moves with the wrist, so initial NEAR distance is never
        # reinterpreted as a fresh distance during approach. Keep fresh RGB
        # identity through approach/close. After closing, retract and hold.
        pre_send = (lambda: guard.require(track_id, reference_point if index == 0 else None)
                    ) if step.stage in ('APPROACH', 'CLOSE') else None
        snapshot = execute_step(adapter, step, expected, emit, stopped, pre_send,
                                start_validator if index == 0 else None)
        expected = step.pwms
    return dict(ok=True, status='cycle_command_confirmed_grasp_unverified',
                grasp_success_confirmed=False, final_pwms=list(snapshot.ordered()),
                steps_completed=len(plan))


def save_sample(path, distance_cm, evidence, actual, identity, dependencies):
    distance_cm = manual.checked_distance(distance_cm)
    if distance_cm not in CALIBRATION_DISTANCES:
        raise ValueError('only 0, 5.25 and 10.5 cm calibration placements are accepted')
    path = Path(path)
    if path.exists():
        profile = json.loads(path.read_text(encoding='utf-8'))
        if profile.get('camera') != identity or profile.get('dependencies') != dependencies:
            raise ValueError('existing reach profile belongs to another setup; use a new path')
    else:
        profile = dict(schema_version=1, camera=identity, dependencies=dependencies,
                       same_bottle_same_support_required=True, samples=[])
    if any(row['distance_cm'] == distance_cm for row in profile['samples']):
        raise ValueError('sample already exists; use a new profile for recalibration')
    profile['samples'].append(dict(distance_cm=distance_cm, actual_pwms=list(actual), **evidence))
    if len(profile['samples']) == 3:
        ReachMap(profile, identity, dependencies)  # Reject inconsistent final point before writing.
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix+'.tmp')
    with temporary.open('x', encoding='utf-8') as out:
        out.write(json.dumps(profile, ensure_ascii=False, indent=2)+'\n')
    temporary.replace(path)
    return len(profile['samples']) == 3
