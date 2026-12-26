"""User-selected continuous reach at the raised observation pose (2026-10-25).

This interpolates user-selected depth bands, not a measured camera reach map.
The manual taught poses, limits and interpolation remain unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Optional

import numpy as np

from . import visual_manual_grasp as vision
from .tools import manual_distance_grasp as manual


OBSERVATION = (1500, 1909, 1968, 620, 1500, 1112)
MOTION_SPEED_FACTOR = 2
MIN_MOTION_COMMAND_MS = 20
INITIAL_RESTORE_MS = 5000 // MOTION_SPEED_FACTOR
RETURN_VIA_CLOSED = (1500, 1386, 2000, 1200, 1500, 1700)
RETURN_VIA_MS = 5000 // MOTION_SPEED_FACTOR
RETURN_ROUTE = 'user_return_via_1386_2000_1200_20261025'
MAPPING = 'aim_pwm_side_depth_20261213_unverified'
CENTER_MAX_DEPTH_CM = 26.8
MIN_ESTIMATE_CM = 5.25
EXTRA_REACH_CM = 0.5
EXTRA_REACH_TIME_MULTIPLIER = 2
EXTRA_REACH_STAGE = 'EXTRA_REACH_SLOW'
DISTANCE_EXECUTION_POLICY = 'estimated_plus_0p5cm_capped_10p5_20261025'
# Frozen Servo000 measured mapping: 2200 PWM / 270 degrees; +PWM = left/CCW.
BASE_PWM_PER_DEG = 2200.0 / 270.0
YAW_COMPENSATION_LEFT_DEG = 4.0
YAW_COMPENSATION_PWM = round(YAW_COMPENSATION_LEFT_DEG * BASE_PWM_PER_DEG)
YAW_COMPENSATION_MS = 100 // MOTION_SPEED_FACTOR
YAW_FOLLOW_MS = 100 // MOTION_SPEED_FACTOR
YAW_COMPENSATION_TOLERANCE_PWM = 2
RETURN_WRIST_TOLERANCE_PWM = 25
HELD_RETURN_STAGES = frozenset(('RETRACT','RETURN_VIA_CLOSED','RETURN_CLOSED','BASE_RECENTER_CLOSED'))


def fast_duration(duration_ms):
    if type(duration_ms) is not int or not 20<=duration_ms<=9999:
        raise ValueError('source motion duration must be an integer in 20..9999 ms')
    return max(MIN_MOTION_COMMAND_MS,duration_ms//MOTION_SPEED_FACTOR)


class SpeedArmAdapter(manual.ManualDistanceArmAdapter):
    """Only this visual mode halves both stage waits and actual servo times."""
    def pack_partial_pwm_command(self,assignments,duration_ms=1000):
        if getattr(self,'_manual_axis_durations',None) is not None:
            # Parent has validated the new six-axis motion reference. Recover
            # the old stage budget before its per-axis shortening, then scale
            # each resulting T value once. Scaling just the stage would leave
            # short-moving joints at their old speed.
            actual=self._manual_reference.ordered()
            extra_normal_ms=getattr(self,'_extra_reach_normal_ms',None)
            normal_ms=extra_normal_ms if extra_normal_ms is not None else int(duration_ms)
            original=manual.axis_durations(actual,self._normalize_assignments(assignments),
                                           normal_ms*MOTION_SPEED_FACTOR)
            multiplier=EXTRA_REACH_TIME_MULTIPLIER if extra_normal_ms is not None else 1
            self.last_axis_durations={axis:fast_duration(ms)*multiplier for axis,ms in original.items()}
            self._manual_axis_durations=self.last_axis_durations
        return super().pack_partial_pwm_command(assignments,duration_ms)


def observation_pose(base_pwm):
    return (manual.checked_base_pwm(base_pwm),) + OBSERVATION[1:]


def execution_distance(estimated_distance_cm):
    distance=manual.checked_distance(estimated_distance_cm)
    if distance < MIN_ESTIMATE_CM:
        raise ValueError('extra reach requires an in-range 5.25..10.5 cm estimate')
    # Never extend the taught envelope or invent a new 11.5 cm endpoint.
    return min(distance+EXTRA_REACH_CM,manual.MAX_DISTANCE_CM)


def compensated_base(base_pwm):
    # Refuse an incomplete correction at the mechanical direction boundary.
    return manual.checked_base_pwm(manual.checked_base_pwm(base_pwm)+YAW_COMPENSATION_PWM)


def check_compensated_snapshot(snapshot, expected, *, dry_run):
    actual=manual.check_snapshot(snapshot,expected,dry_run=dry_run)
    if abs(actual[0]-expected[0])>YAW_COMPENSATION_TOLERANCE_PWM:
        raise RuntimeError('Servo000 compensation not reached within 2 PWM; no grasp continuation')
    return actual


def validate_observation_pose(pose):
    if (len(pose) != 6 or any(type(p) is not int for p in pose) or
            tuple(pose) != observation_pose(pose[0])):
        raise ValueError('raised observation target must preserve axes 001..005')
    return tuple(pose)


@dataclass(frozen=True)
class DepthEstimate(vision.ReachEstimate):
    aim_base_pwm: int
    max_depth_cm: float
    side_correction_cm: float
    side_reduction_cm: float
    center_execution_cm: Optional[float]

    @property
    def execution_reduction_cm(self):
        if self.center_execution_cm is None:
            return None
        return self.center_execution_cm - execution_distance(self.distance_cm)


@dataclass(frozen=True)
class DepthPresets:
    # Provisional symmetric correction. Use the observed yaw before the
    # one-time camera mounting correction, so a centered aim stays centered.
    side_correction_cm: float = 2.5
    side_start_pwm: int = 50
    side_full_pwm: int = 250

    def __post_init__(self):
        if not math.isfinite(self.side_correction_cm) or not 0 <= self.side_correction_cm <= 3:
            raise ValueError('side_correction_cm must be finite and in 0..3')
        if (type(self.side_start_pwm) is not int or type(self.side_full_pwm) is not int
                or not 0 <= self.side_start_pwm < self.side_full_pwm <= 700):
            raise ValueError('require 0 <= side_start_pwm < side_full_pwm <= 700')

    def correction_cm(self, aim_base_pwm):
        offset = abs(manual.checked_base_pwm(aim_base_pwm) - OBSERVATION[0])
        fraction = (offset - self.side_start_pwm) / (self.side_full_pwm - self.side_start_pwm)
        return self.side_correction_cm * min(1., max(0., fraction))

    def check_pose(self, snapshot, dry_run=False):
        actual = vision.complete_snapshot(snapshot, dry_run)
        expected = observation_pose(actual[0])
        # This mode interpolates user-taught depth bands; it is not the
        # calibrated NEAR ReachMap, whose separate 5-PWM reference gate stays.
        # Use the same arrival bounds as the actual manual step executor, so a
        # confirmed restore is not contradicted by a second, tighter gate.
        return manual.check_snapshot(snapshot, expected, dry_run=dry_run)

    def estimate(self, point, aim_base_pwm=OBSERVATION[0]):
        point = np.asarray(point, dtype=float)
        if point.shape != (3,) or not np.isfinite(point).all() or point[2] < .17:
            raise ValueError('depth presets require a valid quality-checked camera point')
        z = float(point[2])
        correction = self.correction_cm(aim_base_pwm)
        max_depth_cm = CENTER_MAX_DEPTH_CM + correction
        # D435 converts integer depth units to float32 metres. For example
        # 293 mm becomes 0.2930000126 m. Compare at 0.0001 mm resolution,
        # retaining the unrounded Z for the estimate and the audit trail.
        in_range = z >= .23 and round(z, 7) <= round(max_depth_cm / 100, 7)
        distance = math.nan
        reduction = 0.
        center_execution = None
        if in_range:
            # Subtract in the manual reach coordinate. Subtracting 2.5 cm
            # from camera Z would amplify the error on the steep 24..26 ramp.
            fraction = min(1., max(0., (z - .24) / (.26 - .24)))
            nominal = MIN_ESTIMATE_CM + fraction * (manual.MAX_DISTANCE_CM - MIN_ESTIMATE_CM)
            # Compare final commands, including the slow extension and cap.
            # Outside the original band there was no center grasp to compare.
            if round(z, 7) <= CENTER_MAX_DEPTH_CM / 100:
                center_execution = execution_distance(nominal)
            # Continue from the corrected 26.8 cm endpoint to full reach at
            # the yaw-specific upper bound, with no jump at the old limit.
            beyond = max(0., z * 100 - CENTER_MAX_DEPTH_CM)
            reduction = min(nominal - MIN_ESTIMATE_CM, max(0., correction - beyond))
            distance = nominal - reduction
        return DepthEstimate(
            distance, 0., in_range, MAPPING if in_range else 'outside_directional_depth_range',
            (0., float(point[1]), z), aim_base_pwm, max_depth_cm, correction, reduction,
            center_execution)


class StationaryWindow(vision.StationaryWindow):
    """Continuous reach dwell: ignore the transparent bottle's unstable bottom.

    Keep actual camera points for evidence; test motion using quality depth,
    image centre-X, top-Y and width, never a synthetic box or invented depth.
    """
    def add(self, track_id, stamp, point, box, base_pwm):
        point = np.asarray(point,dtype=float)
        if point.shape!=(3,) or not np.isfinite(point).all():
            self.reset()
            return False
        center=np.array([box.center[0],box.y1],dtype=float)
        size=np.array([box.width],dtype=float)
        row=(float(stamp),point,center,size,int(base_pwm))
        if self.rows:
            anchor=self.rows[0]
            gap=stamp-self.rows[-1][0]
            if (track_id!=self.track_id or gap<=0 or gap>self.max_gap_s or
                    abs(base_pwm-anchor[4])>2 or abs(point[2]-anchor[1][2])>.004 or
                    np.linalg.norm(center-anchor[2])>4 or
                    abs(size[0]/anchor[3][0]-1)>.06):
                self.reset()
        self.track_id=track_id
        self.rows.append(row)
        if len(self.rows)>80:
            self.rows.pop(1)
        return len(self.rows)>=self.min_frames and stamp-self.rows[0][0]>=self.span_s

    def evidence(self):
        evidence=super().evidence()
        evidence['stationarity_rule']='depth_4mm_center_x_top_y_4px_width_6pct_base_2pwm'
        evidence['bbox_bottom_used_for_stationarity']=False
        return evidence


@dataclass(frozen=True)
class ExtraReachStep(manual.Step):
    normal_duration_ms: int = 0


def split_extra_reach(approach,estimated_distance_cm,base_pwm,knots):
    nominal=manual.with_base(manual.target_pose(estimated_distance_cm,knots),base_pwm)
    if not approach or approach[-1].pwms==nominal:
        return tuple(approach)  # No physically distinct additional target.
    result=[]
    reached_nominal=False
    for step in approach:
        before_nominal=all(min(manual.NEAR[axis],nominal[axis])<=step.pwms[axis]<=
                           max(manual.NEAR[axis],nominal[axis]) for axis in (1,2,3))
        if before_nominal and not reached_nominal:
            result.append(step)
            continue
        if not reached_nominal:
            if not result or result[-1].pwms!=nominal:
                result.append(replace(step,pwms=nominal))
            reached_nominal=True
        result.append(ExtraReachStep(EXTRA_REACH_STAGE,step.pwms,
                      step.duration_ms*EXTRA_REACH_TIME_MULTIPLIER,True,step.command_axes,
                      normal_duration_ms=step.duration_ms))
    return tuple(result)


def grasp_plan(distance_cm, base_pwm, knots, transform_ms=5000,*,estimated_distance_cm=None):
    # distance_cm is the final execution distance; never add the offset here.
    distance_cm = manual.checked_distance(distance_cm)
    if not MIN_ESTIMATE_CM <= distance_cm <= manual.MAX_DISTANCE_CM:
        raise ValueError('continuous reach only accepts 5.25..10.5 cm')
    grasp_base = compensated_base(base_pwm)
    correction = manual.Step('YAW_COMPENSATE_OPEN',observation_pose(grasp_base),
                             YAW_COMPENSATION_MS,True,(0,))
    original = tuple(replace(step,duration_ms=fast_duration(step.duration_ms)) for step in
                     manual.build_plan(distance_cm, knots, transform_ms, grasp_base))
    # Reuse the original approach/close exactly. The user supplied a held
    # return waypoint, replacing the reverse approach for this mode only.
    start = next(i for i, step in enumerate(original) if step.stage == 'NEAR_OPEN')
    close = next(i for i, step in enumerate(original) if step.stage == 'CLOSE')
    folded = next(i for i, step in enumerate(original) if step.stage == 'RETURN_CLOSED')
    outward=original[start:close+1]
    if estimated_distance_cm is not None:
        estimated_distance_cm=manual.checked_distance(estimated_distance_cm)
        if not math.isclose(distance_cm,execution_distance(estimated_distance_cm),rel_tol=0.,abs_tol=1e-9):
            raise ValueError('final distance must match the locked estimate plus bounded extra reach')
        if estimated_distance_cm<distance_cm:
            approach=tuple(s for s in original[start:close] if s.stage=='APPROACH')
            outward=(original[start],)+split_extra_reach(approach,estimated_distance_cm,grasp_base,knots)+(original[close],)
    via = manual.Step('RETURN_VIA_CLOSED',manual.with_base(RETURN_VIA_CLOSED,grasp_base),RETURN_VIA_MS)
    return ((correction,manual.Step('OBSERVATION_TO_SEARCH_OPEN',
                        manual.with_base(manual.SEARCH, grasp_base), fast_duration(transform_ms)))
            + outward + (via,) + original[folded:])


def check_return_snapshot(snapshot, expected, *, dry_run):
    """Only the closed-gripper return phase gets Servo003 +/-25 PWM.

    Keep the actual six-axis snapshot unchanged and check every other joint
    against the original manual bounds, including the closed-gripper range.
    """
    if len(expected)!=6 or expected[5]!=manual.CLOSED:
        raise ValueError('return tolerance requires a complete closed-gripper target')
    actual=vision.complete_snapshot(snapshot,dry_run)
    for axis,(value,target) in enumerate(zip(actual,expected)):
        low,high = ((target-RETURN_WRIST_TOLERANCE_PWM,target+RETURN_WRIST_TOLERANCE_PWM)
                    if axis==3 else manual.axis_readback_bounds(axis,target))
        if not low<=value<=high:
            raise RuntimeError('Servo%03d 回读 %d，持物回程要求 %d～%d；停止，未重发。'%
                               (axis,value,low,high))
    return actual


def accept_return_result(result, expected, *, dry_run):
    # Never promote an I/O fault, partial/failed write, missing readback or an
    # unclassified error. Only an explicitly reported wrist mismatch qualifies.
    if (not result.command_packed or not (result.command_written or (dry_run and result.simulated))
            or not result.mismatches or 3 not in result.mismatches or result.snapshot is None):
        return result,None
    try:
        actual=check_return_snapshot(result.snapshot,expected,dry_run=dry_run)
    except (RuntimeError,ValueError):
        return result,None
    details=dict(scope='new_depth_preset_held_return_only',axis=3,
                 previous_tolerance_pwm=manual.axis_tolerance(3,expected[3]),
                 tolerance_pwm=RETURN_WRIST_TOLERANCE_PWM,expected_pwm=expected[3],
                 actual_pwm=actual[3],original_reason=result.reason,
                 original_mismatches=dict(result.mismatches))
    # Preserve the exact real snapshot, raw command, write flags and timing.
    return replace(result,readback_reached=True,mismatches={},reason=''),details


def execute_grasp_step(adapter, step, expected, emit, stopped=lambda:False, start_validator=None):
    held_return=step.stage in HELD_RETURN_STAGES and step.pwms[5]==manual.CLOSED
    compensation=step.stage=='YAW_COMPENSATE_OPEN'
    if compensation and (step.command_axes!=(0,) or step.duration_ms!=YAW_COMPENSATION_MS or
            not step.bounded_step or tuple(expected)!=observation_pose(expected[0]) or
            step.pwms!=observation_pose(compensated_base(expected[0]))):
        raise ValueError('invalid one-time yaw compensation step')
    extra=step.stage==EXTRA_REACH_STAGE
    normal_ms=getattr(step,'normal_duration_ms',0)
    if extra and (type(normal_ms) is not int or normal_ms<20 or
            step.duration_ms!=normal_ms*EXTRA_REACH_TIME_MULTIPLIER or not step.bounded_step or
            step.command_axes!=tuple(range(6)) or expected[5]!=manual.OPEN or step.pwms[5]!=manual.OPEN or
            step.pwms[0]!=expected[0] or step.pwms[4]!=expected[4]):
        raise ValueError('invalid slow extra-reach step')
    adapter._extra_reach_normal_ms=normal_ms if extra else None
    try:
        return vision.execute_step(adapter,step,expected,emit,stopped,None,start_validator,
            validate_target=validate_observation_pose if compensation else None,
            readback_before=(check_compensated_snapshot if compensation else
                             check_return_snapshot if held_return else None),
            readback_after=(check_compensated_snapshot if compensation else
                            check_return_snapshot if held_return else None),
            result_policy=(lambda result:accept_return_result(result,step.pwms,dry_run=adapter.dry_run))
                          if held_return else None)
    finally:
        adapter._extra_reach_normal_ms=None


def run_grasp(adapter, plan, base_pwm, emit, guard, track_id, stopped=lambda: False,
              reference_point=None, start_validator=None):
    if stopped():
        raise RuntimeError('operator_stop; no next command')
    # Confirm the selected bottle once at handoff, before transport waits.
    # Thereafter the taught plan is latched: no RGB or depth feedback gates.
    guard.require(track_id, reference_point)
    emit(dict(event='BLIND_GRASP_LATCHED', track_id=track_id, aim_base_pwm=base_pwm,
              base_pwm=compensated_base(base_pwm),yaw_compensation_pwm=YAW_COMPENSATION_PWM,
              yaw_compensation_left_deg=YAW_COMPENSATION_LEFT_DEG,
              visual_feedback_after_latch=False, distance_refreshed_after_latch=False))
    expected = observation_pose(base_pwm)
    initial = adapter.read_required_pwms(range(6))
    DepthPresets().check_pose(initial, dry_run=adapter.dry_run)
    manual.check_snapshot(initial, expected, dry_run=adapter.dry_run)
    for index, step in enumerate(plan):
        # Retain fresh six-axis PRAD, original step/arrival limits and stop.
        # Camera clipping, loss, depth changes or a disconnect cannot replan
        # or abort the already confirmed approach/close/via/fold sequence.
        final = execute_grasp_step(adapter, step, expected, emit, stopped,
                                   start_validator if index == 0 else None)
        expected = step.pwms
    return dict(ok=True, status='cycle_command_confirmed_grasp_unverified',
                execution_mode='latched_taught_plan_no_visual_feedback',
                grasp_success_confirmed=False, final_pwms=list(final.ordered()),
                steps_completed=len(plan))
