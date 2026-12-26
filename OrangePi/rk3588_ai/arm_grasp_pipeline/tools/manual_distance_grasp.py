#!/usr/bin/env python3
"""A single manual-distance grasp using the user's 2026-10-07 taught poses.

No camera or legacy IK is used. Interior distances are a PWM interpolation
estimate, not measured Cartesian positions or a collision-free path proof.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline.serial_servo_adapter import SerialServoArmAdapter

SEARCH = (1500, 2299, 2450, 910, 1500, 1112)
NEAR = (1500, 800, 2400, 2400, 1500, 1112)
FAR = (1500, 700, 1700, 1850, 1500, 1112)
MAX_DISTANCE_CM = 10.5
BASE_PWM_RANGE = (800, 2400)
OPEN, CLOSED = 1112, 1700
DURATION_MS = 5000
TRANSFORM_DURATION_MS = 3000
TOLERANCE_PWM = 20
SHOULDER_TOLERANCE_PWM = 35  # User-approved manual-grasp tolerance, not calibration.
ELBOW_TOLERANCE_PWM = 35
GRIPPER_CLOSED_SHORTFALL_PWM = 80  # Only accept bounded under-travel when holding at 1700.
MAX_SEGMENT_PWM = 85  # 85 + 35 readback deviation <= original 120-step bound.
BASE_SEGMENT_PWM = 100  # Base retains its 20-PWM tolerance and 120-step bound.
MIN_INCREMENT_PER_TICK = 1.5
MOTION_FRAME_GAP_S = 0.04
ARRIVAL_CONFIRMATION_S = 3.0
ARRIVAL_POLL_S = 0.2
ARRIVAL_STABLE_READS = 2
# Scoped only to these explicitly taught poses, never the original tracking config.
LIMITS = tuple((min(a, b, c), max(a, b, c))
               for a, b, c in zip(SEARCH, NEAR, FAR))[:-1] + ((OPEN, CLOSED),)
LIMITS = (BASE_PWM_RANGE,) + LIMITS[1:]


def checked_distance(value):
    distance = float(value)
    if not math.isfinite(distance) or not 0 <= distance <= MAX_DISTANCE_CM:
        raise ValueError('距离必须是 0～10.5 cm 的有限数字，不能超范围。')
    return distance


def checked_base_pwm(value):
    if type(value) not in (int, str):
        raise ValueError('0 号方向必须是 800～2400 的整数 PWM。')
    pwm = int(value)
    if not BASE_PWM_RANGE[0] <= pwm <= BASE_PWM_RANGE[1]:
        raise ValueError('0 号方向必须是 800～2400 的整数 PWM。')
    return pwm


def validate_pose(values):
    if len(values) != 6 or any(type(pwm) is not int for pwm in values):
        raise ValueError('点位必须包含六个整数 PWM。')
    pose = tuple(values)
    if any(not lo <= pwm <= hi for pwm, (lo, hi) in zip(pose, LIMITS)):
        raise ValueError('点位超过本入口的用户指定范围：' + repr(pose))
    if pose[4] != 1500 or pose[5] not in (OPEN, CLOSED):
        raise ValueError('004 必须保持 1500，005 仅允许 1112 或 1700。')
    return pose


def load_knots(path):
    profile = json.loads(Path(path).expanduser().read_text(encoding='utf-8'))
    if profile.get('schema_version') != 1:
        raise ValueError('不支持的距离点位表版本。')
    knots = [(checked_distance(row['distance_cm']), validate_pose(row['pwms']))
             for row in profile['knots']]
    if len(knots) < 2 or knots[0] != (0.0, NEAR) or knots[-1] != (10.5, FAR):
        raise ValueError('距离表必须以原最近 0 cm 和最远 10.5 cm 点位为两端。')
    for index, (distance, pose) in enumerate(knots):
        if pose[5] != OPEN or any(not min(a, b) <= p <= max(a, b)
                                 for p, a, b in zip(pose, NEAR, FAR)):
            raise ValueError('中间点必须保持开爪，且在近、远点位的 PWM 范围内。')
        if index and distance <= knots[index - 1][0]:
            raise ValueError('距离表必须按厘米数严格递增，不能有重复点。')
    return tuple(knots)


def target_pose(distance, knots):
    distance = checked_distance(distance)
    for cm, pose in knots:
        if distance == cm:
            return pose
    for (left_cm, left), (right_cm, right) in zip(knots, knots[1:]):
        if left_cm < distance < right_cm:
            fraction = (distance - left_cm) / (right_cm - left_cm)
            return validate_pose([round(a + (b - a) * fraction)
                                  for a, b in zip(left, right)])
    raise ValueError('距离没有对应的点位区间。')


def with_gripper(pose, pwm):
    return validate_pose(list(pose[:5]) + [pwm])


def with_base(pose, pwm):
    return validate_pose([checked_base_pwm(pwm)] + list(pose[1:]))


@dataclass(frozen=True)
class Step:
    stage: str
    pwms: tuple
    duration_ms: int
    bounded_step: bool = False
    command_axes: tuple = tuple(range(6))


def base_turn_steps(pose, target_pwm, duration_ms, stage):
    """Turn only the base while folded, with the existing 120-PWM actual gate."""
    target_pwm = checked_base_pwm(target_pwm)
    count = math.ceil(abs(target_pwm - pose[0]) / BASE_SEGMENT_PWM)
    if not count:
        return []
    step_ms = max(600, math.ceil(duration_ms / count))
    return [Step(stage, with_base(pose, round(pose[0] + (target_pwm-pose[0])*i/count)),
                 step_ms, True, (0,)) for i in range(1,count+1)]


def build_plan(distance, knots, transform_ms=TRANSFORM_DURATION_MS, base_pwm=1500):
    """Always reach NEAR before outward motion; reverse the same route to retract."""
    distance = checked_distance(distance)
    base_pwm = checked_base_pwm(base_pwm)
    if transform_ms not in (3000, 5000):
        raise ValueError('变形时间仅允许 3000 或 5000 ms。')
    target = target_pose(distance, knots)
    # Include taught intermediate knots when travelling to the requested position.
    anchors = [pose for cm, pose in knots if 0 < cm < distance]
    if distance > 0:
        anchors.append(target)
    outward = []
    current = NEAR
    for anchor in anchors:
        count = math.ceil(max(abs(a - b) for a, b in zip(current, anchor))
                          / MAX_SEGMENT_PWM)
        if count:
            for i in range(1, count + 1):
                pose = validate_pose([round(a + (b - a) * i / count)
                                      for a, b in zip(current, anchor)])
                outward.append(pose)
        current = anchor
    segment_ms = max(600, math.ceil(DURATION_MS / len(outward))) if outward else DURATION_MS
    plan = base_turn_steps(SEARCH, base_pwm, transform_ms, 'BASE_TURN_OPEN')
    plan.append(Step('NEAR_OPEN', with_base(NEAR, base_pwm), transform_ms))
    plan += [Step('APPROACH', with_base(pose, base_pwm), segment_ms, True) for pose in outward]
    plan.append(Step('CLOSE', with_gripper(with_base(target, base_pwm), CLOSED), DURATION_MS))
    # The first reversed point is before the target; NEAR is mandatory on return.
    returning = list(reversed([NEAR] + outward[:-1])) if outward else []
    plan += [Step('RETRACT', with_gripper(with_base(pose, base_pwm), CLOSED), segment_ms, True)
             for pose in returning]
    folded_closed = with_gripper(with_base(SEARCH, base_pwm), CLOSED)
    plan.append(Step('RETURN_CLOSED', folded_closed, transform_ms))
    plan += base_turn_steps(folded_closed, 1500, transform_ms, 'BASE_RECENTER_CLOSED')
    return tuple(plan)


def axis_tolerance(axis, expected_pwm=1500):
    return 0 if axis == 4 or (axis == 0 and expected_pwm == 1500) else (10 if axis == 5 else
           SHOULDER_TOLERANCE_PWM if axis == 1 else
           ELBOW_TOLERANCE_PWM if axis == 2 else TOLERANCE_PWM)


def axis_readback_bounds(axis, expected_pwm):
    tolerance = axis_tolerance(axis, expected_pwm)
    shortfall = (GRIPPER_CLOSED_SHORTFALL_PWM
                 if axis == 5 and expected_pwm == CLOSED else tolerance)
    return expected_pwm-shortfall, expected_pwm+tolerance


def readback_matches(axis, actual_pwm, expected_pwm):
    low, high = axis_readback_bounds(axis, expected_pwm)
    return low <= actual_pwm <= high


def check_snapshot(snapshot, expected, *, dry_run):
    if snapshot is None or set(snapshot.pwms) != set(range(6)):
        raise RuntimeError('六轴回读不完整，停止后续动作。')
    if snapshot.simulated and not dry_run:
        raise RuntimeError('模拟回读不能用于真实运动。')
    if not 0 <= time.monotonic() - snapshot.monotonic_timestamp <= 1.0:
        raise RuntimeError('回读已过期。')
    actual = snapshot.ordered()
    for index, (pwm, target) in enumerate(zip(actual, expected)):
        tolerance = axis_tolerance(index, target)
        if not readback_matches(index, pwm, target):
            if index == 5 and target == CLOSED:
                low, high = axis_readback_bounds(index, target)
                raise RuntimeError('Servo005 回读 {}，要求闭爪回读范围 {}～{}（指令仍为 {}）；停止，未重发。'
                                   .format(pwm, low, high, CLOSED))
            raise RuntimeError('Servo{:03d} 回读 {}，要求 {} ±{}；停止，未重发。'
                               .format(index, pwm, target, tolerance))
    return actual


def axis_durations(actual, assignments, stage_ms):
    """Avoid sub-PWM interpolation increments; retain the original stage wait."""
    durations = {}
    for axis, target in assignments.items():
        delta = abs(int(target) - actual[axis])
        # Unchanged axes keep their target. Shorten only a changing axis;
        # each command remains in the protocol's existing 20..9999 ms range.
        limit = max(20, int(delta * 20 / MIN_INCREMENT_PER_TICK) // 20 * 20)
        durations[axis] = min(stage_ms, limit) if delta else stage_ms
    return durations


class ManualDistanceArmAdapter(SerialServoArmAdapter):
    """Timing and individual motion frames scoped only to this entry."""

    def set_motion_reference(self, snapshot):
        self._manual_reference = snapshot

    def confirm_delayed_arrival(self, result, expected, required_ids, timeout_s):
        # A complete first PRAD can still precede arrival under load. Only
        # position mismatches on the moving arm joints qualify for read-only
        # confirmation; a missing reply, write fault or fixed-axis error stops.
        if (self.dry_run or result.ok or not result.command_written
                or not result.mismatches
                or set(expected) != set(range(6)) or result.snapshot is None
                or set(result.snapshot.pwms) != set(range(6))):
            return result
        before = result.snapshot
        check_snapshot(before, before.ordered(), dry_run=False)
        unresolved = {axis for axis, target in expected.items()
                      if not readback_matches(axis, before.pwms[axis], target)}
        if not unresolved or not unresolved <= {1, 2, 3}:
            return result
        if any(not readback_matches(axis, before.pwms[axis], expected[axis])
               for axis in (0, 4, 5)):
            return result
        trace = dict(timeout_s=ARRIVAL_CONFIRMATION_S,
                     initial_readback=before.as_dict(), initial_reason=result.reason,
                     readbacks=[], confirmed=False)
        self.arrival_confirmation = trace
        deadline = time.monotonic() + ARRIVAL_CONFIRMATION_S
        stable = 0
        latest = before
        while time.monotonic() < deadline:
            time.sleep(min(ARRIVAL_POLL_S, max(0., deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                break
            try:
                previous_stamp = latest.monotonic_timestamp
                latest = self.read_required_pwms(required_ids, retries=1, timeout_s=timeout_s)
                if set(latest.pwms) != set(range(6)):
                    raise RuntimeError('arrival confirmation needs a complete six-axis read')
                check_snapshot(latest, latest.ordered(), dry_run=False)
                if latest.monotonic_timestamp <= previous_stamp:
                    raise RuntimeError('arrival confirmation received a reused readback')
            except Exception as exc:
                trace['error'] = str(exc)
                return replace(result, snapshot=None, reason='arrival confirmation: ' + str(exc))
            trace['readbacks'].append(latest.as_dict())
            # An out-of-range fixed joint or gripper is not an arrival delay.
            if any(not readback_matches(axis, latest.pwms[axis], expected[axis])
                   for axis in (0, 4, 5)):
                return replace(result, snapshot=latest,
                               reason='arrival confirmation: fixed joint/gripper mismatch')
            try:
                check_snapshot(latest, tuple(expected[axis] for axis in range(6)), dry_run=False)
            except RuntimeError:
                stable = 0
            else:
                stable += 1
            if stable >= ARRIVAL_STABLE_READS and time.monotonic() <= deadline:
                trace['confirmed'] = True
                return replace(result, snapshot=latest, readback_reached=True,
                               mismatches={}, reason='')
        mismatches = {axis: dict(expected_pwm=target, actual_pwm=latest.pwms[axis],
                                delta_pwm=abs(latest.pwms[axis] - target))
                      for axis, target in expected.items()
                      if not readback_matches(axis, latest.pwms[axis], target)}
        return replace(result, snapshot=latest, mismatches=mismatches,
                       reason='PRAD did not remain within original tolerance for two reads '
                              'during %.1fs read-only arrival confirmation' % ARRIVAL_CONFIRMATION_S)

    def pack_partial_pwm_command(self, assignments, duration_ms=1000):
        timings = getattr(self, '_manual_axis_durations', None)
        if timings is None:
            return super().pack_partial_pwm_command(assignments, duration_ms)
        normalized = self._normalize_assignments(assignments)
        base_pack = super().pack_partial_pwm_command
        frames = [base_pack({axis: target}, timings[axis])
                  for axis, target in normalized.items()]
        return frames[0] if len(frames) == 1 else '{' + ''.join(frames) + '}'

    def _write_exact_locked(self, payload):
        # PRAD and other entry points retain the common adapter's transport.
        if getattr(self, '_manual_axis_durations', None) is None:
            return super()._write_exact_locked(payload)
        frames = re.findall(rb'#\d{3}P\d{4}T\d{4}!', payload)
        if not frames:
            return super()._write_exact_locked(payload)
        expected = frames[0] if len(frames) == 1 else b'{' + b''.join(frames) + b'}'
        if payload != expected:
            raise RuntimeError('机械臂运动帧格式不完整，拒绝发送。')
        # Validate the entire sequence before writing its first frame.
        for index, frame in enumerate(frames):
            self.last_motion_attempted_frames.append(frame.decode('ascii'))
            super()._write_exact_locked(frame)
            self.last_motion_sent_frames.append(frame.decode('ascii'))
            self._ser.flush()
            if index + 1 < len(frames):
                time.sleep(MOTION_FRAME_GAP_S)

    def send_and_wait_readback(self, assignments, duration_ms, **kwargs):
        reference = getattr(self, '_manual_reference', None)
        if reference is None or set(reference.pwms) != set(range(6)):
            raise RuntimeError('缺少本段新完整回读，不能计算运动时长。')
        actual = check_snapshot(reference, reference.ordered(), dry_run=self.dry_run)
        normalized = self._normalize_assignments(assignments)
        # Validate the original stage duration before shortening any frame.
        super().pack_partial_pwm_command(normalized, duration_ms)
        self.last_axis_durations = axis_durations(actual, normalized, duration_ms)
        self._manual_axis_durations = self.last_axis_durations
        self.last_motion_attempted_frames = []
        self.last_motion_sent_frames = []
        self.arrival_confirmation = None
        self.tolerance_acceptance = None
        try:
            # Base implementation still waits duration_ms and requires PRAD.
            result = super().send_and_wait_readback(normalized, duration_ms, **kwargs)
            # Keep the common driver's 20-PWM checks. Reassess only a complete,
            # successfully written manual step's position mismatch using this
            # entry's explicitly approved per-axis tolerances, never a write fault.
            if (not result.ok and result.command_written and result.mismatches
                    and set(normalized) == set(range(6)) and result.snapshot is not None):
                try:
                    check_snapshot(result.snapshot,
                                   tuple(normalized[axis] for axis in range(6)),
                                   dry_run=self.dry_run)
                except RuntimeError:
                    pass
                else:
                    self.tolerance_acceptance = dict(
                        original_reason=result.reason,
                        original_mismatches=dict(result.mismatches),
                        readback_bounds_by_axis=[axis_readback_bounds(i, normalized[i]) for i in range(6)],
                        tolerance_pwm_by_axis=[axis_tolerance(i, normalized[i]) for i in range(6)])
                    result = replace(result, readback_reached=True, mismatches={}, reason='')
            result = self.confirm_delayed_arrival(
                result, normalized, kwargs.get('required_ids', range(6)), kwargs.get('timeout_s'))
            if not self.dry_run and self.last_motion_attempted_frames:
                # A later frame may fail after earlier joints have begun moving.
                # Preserve this fact instead of reporting zero motion on failure.
                result = replace(result,
                    command=' '.join(self.last_motion_attempted_frames),
                    command_written=result.command_written or bool(self.last_motion_sent_frames))
            return result
        finally:
            self._manual_reference = None
            self._manual_axis_durations = None


def restore_search(adapter, emit, confirm=None, transform_ms=TRANSFORM_DURATION_MS):
    """Recover once from a fresh readable pose before the original cycle."""
    if transform_ms not in (3000, 5000):
        raise ValueError('变形时间仅允许 3000 或 5000 ms。')
    emit(dict(event='RESTORE_CHECK', stage='RESTORE_SEARCH_OPEN'))
    initial = adapter.read_required_pwms(range(6))
    if initial is None or set(initial.pwms) != set(range(6)):
        raise RuntimeError('六轴回读不完整，不能自动恢复。')
    actual = check_snapshot(initial, initial.ordered(), dry_run=adapter.dry_run)
    maps = {mapping.servo_id: mapping for mapping in adapter.joint_maps}
    if any(not maps[axis].min_us <= value <= maps[axis].max_us
           for axis, value in enumerate(actual)):
        raise RuntimeError('当前回读超出既有舵机范围，不能自动恢复。')
    try:
        check_snapshot(initial, SEARCH, dry_run=adapter.dry_run)
    except RuntimeError:
        pass
    else:
        emit(dict(event='RESTORE_SKIPPED', stage='RESTORE_SEARCH_OPEN',
                  actual_pwms=list(actual), reason='already_search_open'))
        return
    if not adapter.dry_run:
        # A closed gripper can hold an object. Never automatically drop it or
        # infer a clear folding path from PWM alone; confirm the current scope.
        if confirm is None or not confirm(actual):
            raise RuntimeError('检索恢复未获现场确认，未发送恢复或抓取指令。')
        initial = adapter.read_required_pwms(range(6))
        actual = check_snapshot(initial, actual, dry_run=False)
    emit(dict(event='RESTORE_START', stage='RESTORE_SEARCH_OPEN',
              before_pwms=list(actual), pwms=list(SEARCH), duration_ms=transform_ms))
    set_reference = getattr(adapter, 'set_motion_reference', None)
    if callable(set_reference):
        set_reference(initial)
    result = adapter.send_and_wait_readback(dict(enumerate(SEARCH)), transform_ms,
                                           required_ids=range(6), tolerance_pwm=TOLERANCE_PWM)
    emit(dict(event='RESTORE_RESULT', stage='RESTORE_SEARCH_OPEN',
              command=result.command, command_written=result.command_written,
              simulated=result.simulated, ok=result.ok, reason=result.reason,
              axis_duration_ms=getattr(adapter, 'last_axis_durations', None),
              attempted_frames=getattr(adapter, 'last_motion_attempted_frames', []),
              sent_frames=getattr(adapter, 'last_motion_sent_frames', []),
              arrival_confirmation=getattr(adapter, 'arrival_confirmation', None),
              tolerance_acceptance=getattr(adapter, 'tolerance_acceptance', None),
              readback=None if result.snapshot is None else result.snapshot.as_dict()))
    if not result.ok:
        raise RuntimeError('检索恢复未到位或通信失败：' + result.reason)
    check_snapshot(result.snapshot, SEARCH, dry_run=adapter.dry_run)
    emit(dict(event='RESTORE_CONFIRMED', stage='RESTORE_SEARCH_OPEN'))


def confirm_search_restore(actual, transform_ms=TRANSFORM_DURATION_MS):
    print('当前六轴 {}；将用 {} 秒回检索 {}，并打开夹爪到 1112。'
          .format(list(actual), transform_ms // 1000, list(SEARCH)), flush=True)
    return input('确认物体已取下或稳妥支撑、恢复及后续抓取路径和线缆无干涉、'
                 '手已离开、现场可急停；输入 yes 继续：').strip().lower() == 'yes'


def run_cycle(adapter, plan, emit, *, start_pose=SEARCH):
    # A separately authorized diagnostic may continue from a freshly verified
    # NEAR pose. The public CLI always starts at SEARCH and never auto-resumes.
    if tuple(start_pose) not in (SEARCH, NEAR):
        raise ValueError('起点仅允许检索或已完成的最近开爪姿态。')
    expected = tuple(start_pose)
    emit(dict(event='SEARCH_CHECK', stage='SEARCH_CHECK'))
    initial = adapter.read_required_pwms(range(6))
    actual = check_snapshot(initial, expected, dry_run=adapter.dry_run)
    final_snapshot = initial
    emit(dict(event='SEARCH_READY', actual_pwms=list(actual)))
    # No movement from an unknown start pose and no automatic release of a held object.
    for index, step in enumerate(plan, 1):
        before = adapter.read_required_pwms(range(6))
        actual = check_snapshot(before, expected, dry_run=adapter.dry_run)
        if step.bounded_step and max(abs(a - b) for a, b in zip(actual, step.pwms)) > 120:
            raise RuntimeError('接近/返回一步超过 120 PWM，停止。')
        emit(dict(event='STEP_START', index=index, **asdict(step),
                  before_pwms=list(actual)))
        set_reference = getattr(adapter, 'set_motion_reference', None)
        if callable(set_reference):
            set_reference(before)
        assignments = {axis: step.pwms[axis] for axis in step.command_axes}
        result = adapter.send_and_wait_readback(assignments,
                                               step.duration_ms, required_ids=range(6),
                                               tolerance_pwm=TOLERANCE_PWM)
        emit(dict(event='STEP_RESULT', index=index, stage=step.stage,
                  command=result.command, command_written=result.command_written,
                  simulated=result.simulated, ok=result.ok, reason=result.reason,
                  axis_duration_ms=getattr(adapter, 'last_axis_durations', None),
                  motion_frame_gap_s=MOTION_FRAME_GAP_S,
                  attempted_frames=getattr(adapter, 'last_motion_attempted_frames', []),
                  sent_frames=getattr(adapter, 'last_motion_sent_frames', []),
                  arrival_confirmation=getattr(adapter, 'arrival_confirmation', None),
                  tolerance_acceptance=getattr(adapter, 'tolerance_acceptance', None),
                  readback=None if result.snapshot is None else result.snapshot.as_dict()))
        if not result.ok:
            raise RuntimeError(step.stage + ' 未到位或通信失败：' + result.reason)
        check_snapshot(result.snapshot, step.pwms, dry_run=adapter.dry_run)
        final_snapshot = result.snapshot
        emit(dict(event='STEP_CONFIRMED', index=index, stage=step.stage))
        expected = step.pwms
    return dict(ok=True, status='cycle_command_confirmed_grasp_unverified',
                grasp_success_confirmed=False, final_pwms=list(final_snapshot.ordered()),
                final_target_pwms=list(expected),
                steps_completed=len(plan), simulated=adapter.dry_run)


def require_free_port(port):
    probe = subprocess.run(['fuser', port], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True)
    if probe.returncode == 0 or probe.stdout.strip():
        raise RuntimeError('串口正被占用，请先退出舵机工具/追踪窗口：' + probe.stdout.strip())
    if probe.returncode != 1:
        raise RuntimeError('无法核对串口占用：' + probe.stderr.strip())
    if not Path(port).exists():
        raise RuntimeError('串口不存在，请检查 CH340 USB 数据线：' + port)


def prompt_value(message, validator, default=None):
    """Validate console values before opening hardware; invalid input may retry."""
    while True:
        value = input(message).strip()
        if not value and default is not None:
            value = default
        try:
            return validator(value)
        except (ValueError, TypeError) as exc:
            print('输入无效，请重新输入：' + str(exc), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('distance_cm', nargs='?', type=checked_distance)
    parser.add_argument('--base_pwm', type=checked_base_pwm, default=None,
                        help='0 号方向 PWM：800～2400；无距离参数时交互输入，显式距离默认 1500')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--execute', action='store_true', help='执行一次真实抓取，须现场确认安全')
    modes.add_argument('--dry_run', action='store_true', help='完整模拟，不打开真实串口')
    modes.add_argument('--check_arm', action='store_true', help='只读六轴 PRAD 检查，不运动、不要求输入距离')
    parser.add_argument('--profile', default=str(ROOT / 'config/manual_distance_grasp.json'))
    parser.add_argument('--serial_port', default='/dev/ttyUSB0')
    parser.add_argument('--save_dir', default='')
    parser.add_argument('--transform_ms', type=int, choices=(3000, 5000),
                        default=TRANSFORM_DURATION_MS,
                        help='检索恢复、最近变形与最后回检索的时间；默认 3000，旧速度 5000')
    args = parser.parse_args(argv)
    if args.check_arm and (args.distance_cm is not None or args.base_pwm not in (None,1500)):
        parser.error('--check_arm 只检查通信，不接收抓取距离或方向。')
    if args.check_arm:
        args.base_pwm = 1500
        distance = None
    else:
        if args.base_pwm is None:
            args.base_pwm = prompt_value('请输入方向 PWM（800～2400，回车为 1500）：',
                                         checked_base_pwm, default='1500') if args.distance_cm is None else 1500
        distance = prompt_value('请输入本方向最近抓取点前方的距离 cm（0～10.5）：',
                                checked_distance) if args.distance_cm is None else args.distance_cm
    knots = () if args.check_arm else load_knots(args.profile)
    plan = () if args.check_arm else build_plan(distance, knots, args.transform_ms, args.base_pwm)
    if not args.check_arm:
        print('DISTANCE_PLAN ' + json.dumps(dict(distance_cm=distance,
              distance_mapping='measured_knots_with_unverified_PWM_interpolation',
              start_required=list(SEARCH), target_open=list(with_base(target_pose(distance, knots),args.base_pwm)),
              base_pwm=args.base_pwm, sector_cartesian_calibration_confirmed=False,
              preparation=dict(stage='RESTORE_SEARCH_OPEN', pwms=list(SEARCH),
                               duration_ms=args.transform_ms, skip_if_search_open=True,
                               onsite_confirmation_if_motion=True),
              interior_cartesian_calibration_confirmed=False,
              tolerance_pwm_by_axis=[axis_tolerance(i,args.base_pwm) for i in range(6)],
              gripper_closed_readback_range_pwm=axis_readback_bounds(5,CLOSED),
              nominal_motion_seconds=sum(s.duration_ms for s in plan) / 1000.,
              steps=[asdict(s) for s in plan]), ensure_ascii=False), flush=True)
    if not args.execute and not args.dry_run and not args.check_arm:
        print('仅预览，未打开设备。模拟加 --dry_run；现场安全后真实运行加 --execute。')
        return 0
    adapter = ManualDistanceArmAdapter(port=args.serial_port, baudrate=115200,
        dry_run=args.dry_run, initial_pwms=SEARCH, readback_tolerance_pwm=TOLERANCE_PWM,
        readback_retries=3, readback_timeout_s=.8, motion_settle_s=.2,
        query_reconnect_retries=0, fixed_pwm_requirements={4:1500})
    if (args.execute or args.check_arm) and adapter.dry_run:
        raise RuntimeError('ROBOT_DRY_RUN 已设置；拒绝把模拟结果当作真实执行。')
    if args.execute or args.check_arm:
        require_free_port(args.serial_port)
    run = Path(args.save_dir).expanduser() if args.save_dir else ROOT.parent / 'debug_logs' / (
        'manual-distance-' + time.strftime('%Y%m%d-%H%M%S'))
    run.mkdir(parents=True, exist_ok=False)
    (run / 'plan.json').write_text(json.dumps(dict(distance_cm=distance,
        base_pwm=args.base_pwm, sector_cartesian_calibration_confirmed=False,
        knots=[dict(distance_cm=cm, pwms=pose) for cm, pose in knots],
        preparation=None if args.check_arm else dict(stage='RESTORE_SEARCH_OPEN',
            pwms=list(SEARCH), duration_ms=args.transform_ms, skip_if_search_open=True),
        steps=[asdict(step) for step in plan]), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('MANUAL_GRASP_LOG_DIR=' + str(run), flush=True)
    summary = dict(ok=False, grasp_success_confirmed=False, automatic_pdst=False,
                   automatic_retry=False, distance_cm=distance, simulated=adapter.dry_run,
                   mode='check_arm' if args.check_arm else 'grasp',
                   base_pwm=args.base_pwm,
                   tolerance_pwm_by_axis=[axis_tolerance(i,args.base_pwm) for i in range(6)],
                   gripper_closed_readback_range_pwm=axis_readback_bounds(5,CLOSED),
                   preparation_steps_completed=0,
                   transform_duration_ms=args.transform_ms,
                   last_stage='CONNECT', steps_completed=0)
    with (run / 'events.jsonl').open('w', encoding='utf-8') as log:
        def emit(event):
            if 'stage' in event:
                summary['last_stage'] = event['stage']
            if event['event'] == 'STEP_CONFIRMED':
                summary['steps_completed'] = event['index']
            if event['event'] == 'RESTORE_CONFIRMED':
                summary['preparation_steps_completed'] = 1
            if event['event'] == 'RESTORE_SKIPPED':
                summary['preparation_skipped'] = True
            event['monotonic_time'] = time.monotonic()
            log.write(json.dumps(event, ensure_ascii=False) + '\n')
            log.flush()
            if event['event'] in ('SEARCH_CHECK', 'SEARCH_READY', 'STEP_START', 'STEP_RESULT', 'ARM_CHECK',
                                  'RESTORE_CHECK', 'RESTORE_START', 'RESTORE_RESULT', 'RESTORE_SKIPPED'):
                print(event['event'] + ' ' + json.dumps(event, ensure_ascii=False), flush=True)
        try:
            print('正在连接串口并检查六轴回读；尚未发送运动。', flush=True)
            adapter.connect()
            if args.check_arm:
                emit(dict(event='SEARCH_CHECK', stage='READONLY_PRAD'))
                snapshot = adapter.read_required_pwms(range(6))
                actual = check_snapshot(snapshot, snapshot.ordered(), dry_run=False)
                start_reason = ''
                try:
                    check_snapshot(snapshot, SEARCH, dry_run=False)
                except RuntimeError as exc:
                    start_reason = str(exc)
                emit(dict(event='ARM_CHECK', stage='READONLY_PRAD', actual_pwms=list(actual),
                          search_pose_matches=not start_reason, start_mismatch=start_reason))
                summary.update(ok=True, status='readonly_prad_complete',
                               actual_pwms=list(actual), search_pose_matches=not start_reason,
                               start_mismatch=start_reason)
                print('六轴通信检查通过，未发送运动。起点' + ('符合检索姿态。' if not start_reason else '不符合检索姿态；不要直接运行抓取。'), flush=True)
                return 0
            restore_search(adapter, emit,
                           lambda actual: confirm_search_restore(actual, args.transform_ms),
                           transform_ms=args.transform_ms)
            summary.update(run_cycle(adapter, plan, emit))
            if adapter.dry_run:
                print('模拟流程完成，未打开物理串口；真实夹持尚未验证。')
            else:
                print('已完成抓取指令并抓回，保持闭爪指令 1700；实际回读见 summary。是否夹稳仍需现场核实。')
            return 0
        except KeyboardInterrupt:
            summary['reason'] = 'operator_stop'
            emit(dict(event='STOP', reason='operator_stop'))
            print('已停止后续指令；已发送的一步可能继续完成，保持姿态。')
            return 130
        except Exception as exc:
            summary['reason'] = str(exc)
            emit(dict(event='STOP', reason=str(exc)))
            print('GRASP_STOP ' + str(exc), file=sys.stderr, flush=True)
            print('停止阶段：{}，已确认完成 {} 段。保持当前姿态；不要重复运行或跳过回读检查。'
                  .format(summary['last_stage'], summary['steps_completed']), file=sys.stderr, flush=True)
            print('仅检查通信可运行：bash ~/rk3588_ai/scripts/run_manual_distance_grasp.sh --check_arm',
                  file=sys.stderr, flush=True)
            return 2
        finally:
            adapter.close()
            (run / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)
                                              + '\n', encoding='utf-8')


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print('GRASP_ERROR ' + str(exc), file=sys.stderr)
        raise SystemExit(2)
    except (EOFError, KeyboardInterrupt):
        print('输入已取消，未发送抓取指令。', file=sys.stderr)
        raise SystemExit(130)
