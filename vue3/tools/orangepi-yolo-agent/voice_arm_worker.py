"""One confirmed local arm action. Only this process imports the motion stack."""
import argparse
from contextlib import redirect_stdout
import json
import math
import select
from subprocess import SubprocessError
import sys
import time
from pathlib import Path

from voice_scene import ROOT, current, ensure_preview
from voice_preset import PresetStopped, run_preset

ROVER = Path.home() / 'rk3588_ai'
sys.path.insert(0, str(ROVER))
from arm_grasp_pipeline import depth_preset_grasp as presets, visual_manual_grasp as vision
from arm_grasp_pipeline.target_depth import BBox
from arm_grasp_pipeline.target_tracker import TargetTracker
from arm_grasp_pipeline.tools import manual_distance_grasp as manual


class Refused(RuntimeError):
    """An actionable message for the operator."""


def emit(event):
    print(json.dumps(dict(event, at=time.strftime('%Y-%m-%d %H:%M:%S')), ensure_ascii=False),
          file=sys.stderr, flush=True)


def view_pose(base, pitch, config):
    if config['pitch_servo_id'] != 3 or not config['pitch_pwm_min'] <= pitch <= config['pitch_pwm_max']:
        raise Refused('这个方向超过了观察姿态的俯仰范围。')
    pose = list(presets.observation_pose(base))
    pose[3] = pitch
    return tuple(pose)


def view_config():
    return json.loads((ROVER/'arm_grasp_pipeline/config/arm_grasp_default.json').read_text())['visual_centering']


def pitch_step(arm, reference, pitch, config, stopped):
    target = view_pose(reference[0], pitch, config)
    step = manual.Step('VOICE_PITCH', target, config['duration_ms'], True, (3,))
    return vision.execute_step(arm, step, reference, emit, stopped,
                    validate_target=lambda pose: view_pose(pose[0], pose[3], config))


def tilt(arm, direction, stopped):
    if direction not in (-1, 1):
        raise Refused('俯仰只支持单步调整。')
    config = view_config()
    snapshot = arm.read_required_pwms(range(6))
    actual = vision.complete_snapshot(snapshot, arm.dry_run)
    reference = view_pose(actual[0], actual[3], config)
    try:
        manual.check_snapshot(snapshot, reference, dry_run=arm.dry_run)
    except RuntimeError:
        raise Refused('俯仰需要先处于开爪观察姿态。')
    # The existing centring profile increases wrist PWM for a target above image centre.
    step = min(30, config['max_pwm_step'])
    after = pitch_step(arm, reference, actual[3] + direction*step, config, stopped)
    if (after.ordered()[3] - actual[3])*direction <= 0:
        raise Refused('这一小步未读到相应方向的位移。')
    return '镜头已向{}转了一小步。'.format('上' if direction > 0 else '下')


def turn(arm, degrees, stopped):
    if not 1 <= abs(degrees) <= 90:
        raise Refused('每次转向支持一到九十度。')
    snapshot = arm.read_required_pwms(range(6))
    actual = vision.complete_snapshot(snapshot, arm.dry_run)
    target = actual[0] + round(degrees * presets.BASE_PWM_PER_DEG)
    if not manual.BASE_PWM_RANGE[0] <= target <= manual.BASE_PWM_RANGE[1]:
        raise Refused('这个角度会超过底座限位，请换个方向或缩小角度。')
    base = manual.checked_base_pwm(actual[0])
    # Only rotate the base in a known pose. Check all six channels before and after each step.
    config = view_config()
    poses = [manual.with_base(manual.SEARCH, base),
             manual.with_gripper(manual.with_base(manual.SEARCH, base), manual.CLOSED)]
    if config['pitch_pwm_min'] <= actual[3] <= config['pitch_pwm_max']:
        poses.append(view_pose(base, actual[3], config))
    for reference in poses:
        try:
            manual.check_snapshot(snapshot, reference, dry_run=arm.dry_run)
            break
        except RuntimeError:
            continue
    else:
        raise Refused('当前姿态不适合单独转底座。请先把机械臂置于检索或开爪观察姿态。')
    # Use the taught segmentation also at the raised pose, whose wrist is outside the folded envelope.
    steps = manual.base_turn_steps(manual.with_base(manual.SEARCH, base), target, 1500, 'VOICE_YAW')
    raised = reference[1] == presets.OBSERVATION[1]
    for part in steps:
        pose = (part.pwms[0],) + reference[1:]
        step = manual.Step(part.stage, pose, part.duration_ms, True, (0,))
        snapshot = vision.execute_step(arm, step, reference, emit, stopped,
                        validate_target=(lambda p: view_pose(p[0], p[3], config)) if raised else manual.validate_pose)
        reference = pose
    measured = (snapshot.ordered()[0] - base) / presets.BASE_PWM_PER_DEG
    if abs(measured) < .5:
        return '转向命令已结束，回读还没有显示明显转动。'
    return '底座回读约向{}转了{:g}度。'.format('左' if measured > 0 else '右', round(abs(measured), 1))


def startup_pose(actual):
    # Only the centred power-on pose can use the taught open-claw recovery.
    return (actual[0] == actual[4] == 1500 and
            all(abs(actual[i] - 1500) <= 10 for i in (1, 2, 3, 5)))


def check_search(arm):
    actual = vision.complete_snapshot(arm.read_required_pwms(range(6)), arm.dry_run)
    base = manual.checked_base_pwm(actual[0])
    folded = manual.with_base(manual.SEARCH, base)
    if manual.readback_matches(5, actual[5], manual.CLOSED):
        folded = manual.with_gripper(folded, manual.CLOSED)
    if startup_pose(actual):
        mode = 'startup'
    elif all(manual.readback_matches(i, value, folded[i]) for i, value in enumerate(actual)):
        mode = 'folded'
    elif all(manual.readback_matches(i, value, target)
             for i, (value, target) in enumerate(zip(actual, presets.observation_pose(base)))):
        mode = 'observation'
    else:
        raise Refused('当前姿态不在已知的回位起点，机械臂没有动作。')
    return dict(mode=mode, pose=list(actual))


def return_to_search(arm, stopped, *, approval):
    if stopped():
        raise Refused('已取消返回检索位。')
    current_pose = check_search(arm)
    mode, actual = current_pose['mode'], current_pose['pose']
    if (not isinstance(approval, dict) or mode != approval.get('mode')
            or not isinstance(approval.get('pose'), list) or len(approval['pose']) != 6
            or any(type(target) is not int or not manual.readback_matches(i, actual[i], target)
                   for i, target in enumerate(approval['pose']))):
        raise Refused('起始姿态未确认或已经改变，请重新说回到原位。')
    if mode == 'startup':
        def require_startup(snapshot):
            if not startup_pose(vision.complete_snapshot(snapshot, arm.dry_run)):
                raise Refused('机械臂已离开上电中位，归位取消。')
        step = manual.Step('VOICE_RESTORE_SEARCH_OPEN', manual.SEARCH, manual.DURATION_MS, False)
        vision.execute_step(arm, step, actual, emit, stopped, validate_before=require_startup)
        return '已回到检索姿态，夹爪已打开。'
    base = actual[0]
    folded = manual.with_base(manual.SEARCH, base)
    if mode == 'folded' and manual.readback_matches(5, actual[5], manual.CLOSED):
        folded = manual.with_gripper(folded, manual.CLOSED)
    reference = folded
    steps = []
    if mode == 'observation':
        reference = presets.observation_pose(base)
        # Reuse the open observation-to-search route. Leave base and gripper alone while folding.
        steps = [manual.Step('VOICE_FOLD_SEARCH', folded, manual.DURATION_MS, False, (1, 2, 3))]
    steps += manual.base_turn_steps(folded, manual.SEARCH[0], manual.DURATION_MS, 'VOICE_RECENTER_SEARCH')
    for step in steps:
        vision.execute_step(arm, step, reference, emit, stopped)
        reference = step.pwms
    return '已回到检索姿态。' if steps else '机械臂已经在检索姿态。'


def one_bottle(row):
    boxes = [b for b in row['boxes'] if b['label'] == 'bottle']
    if len(boxes) != 1:
        raise Refused('请把一个瓶子单独放在相机前，再让我抓取。')
    box = boxes[0]
    bbox = BBox(*box['xy'], score=box['score'], cls='bottle')
    if bbox.score < .45 or not vision.full_box(bbox, (row['height'], row['width'])):
        raise Refused('瓶子识别还不够清楚，请让整个瓶身入镜。')
    return bbox


def scene_observation(observe):
    try:
        return observe(vision.FRAME_MAX_AGE_S)
    except (OSError, ValueError, TypeError, KeyError):
        raise Refused('没有读到新的相机画面，请检查预览后重试。') from None


def reachable_bottle(row, reach):
    box = one_bottle(row)
    point = row['bottle_point']
    try:
        estimate = reach.estimate(point)
    except (ValueError, TypeError):
        raise Refused('没有测到可靠的瓶子深度，不能抓取。请让整个瓶身入镜。') from None
    if not estimate.in_range:
        raise Refused(f'瓶子距相机约 {point[2]*100:.1f} 厘米，超出了二十三到二十六点八厘米的抓取范围。')
    return box, point


def grasp_observation_pose(arm, reach):
    snapshot = arm.read_required_pwms(range(6))
    try:
        return reach.check_pose(snapshot, arm.dry_run)
    except (RuntimeError, ValueError):
        raise Refused('请先把机械臂置于开爪观察姿态，才能测量抓取距离。') from None


def aim_offset(error):
    return 0 if abs(error) <= 12 else max(-20, min(20, round(-error*.3)))


def validate_preset_start(actual):
    """Check the script's read-only snapshot. Only the script may move the arm."""
    if len(actual) != 6:
        raise Refused('六轴读数不完整，本次抓取已取消。')

    base = manual.checked_base_pwm(actual[0])
    if startup_pose(actual):
        return
    via = manual.with_base(presets.RETURN_VIA_CLOSED, base)
    folded = manual.with_base(manual.SEARCH, base)
    if not any(all(manual.readback_matches(i, actual[i], pose[i]) for i in range(5))
               for pose in (via, folded)):
        raised = view_pose(base, actual[3], view_config())
        unexpected = [i for i in range(5) if not manual.readback_matches(i, actual[i], raised[i])]
        if unexpected:
            raise Refused(f'{unexpected[0]}号关节位置不符合测距姿态，本次未启动，请检查机械臂。')
    if not any(manual.readback_matches(5, actual[5], pos) for pos in (manual.OPEN, manual.CLOSED)):
        raise Refused('夹爪位置异常，本次抓取已取消。')


def inspect_held_via(target, stopped):
    """Worker holds the arm lock. Read two new snapshots after the launcher exits."""
    if (not isinstance(target, list) or len(target) != 6
            or any(type(value) is not int for value in target)):
        return False
    try:
        expected = manual.with_base(presets.RETURN_VIA_CLOSED, target[0])
        if tuple(target) != expected or stopped():
            return False
        port = '/dev/ttyUSB0'
        manual.require_free_port(port)
        arm = presets.SpeedArmAdapter(port=port, baudrate=115200, dry_run=False,
                                      readback_retries=1, readback_timeout_s=.2,
                                      query_reconnect_retries=0)
        if arm.dry_run:
            return False
        try:
            arm.connect()
            for index in range(2):
                if index:
                    time.sleep(.35)
                if stopped():
                    return False
                snap = arm.read_required_pwms(range(6))
                actual = presets.check_return_snapshot(snap, expected, dry_run=False)
                emit(dict(event='VOICE_VIA_OBSERVATION', sample=index+1, pwms=list(actual)))
                if index and (snap.monotonic_timestamp <= previous.monotonic_timestamp
                              or max(abs(x-y) for x, y in zip(actual, previous.ordered())) > 3):
                    return False
                previous = snap
            return not stopped()
        finally:
            arm.close()
    except Refused:
        raise
    except (OSError, RuntimeError, ValueError, SubprocessError) as error:
        emit(dict(event='VOICE_VIA_UNVERIFIED', reason=str(error)))
        return False


def check_grasp(arm, stopped, *, observe=current):
    if stopped():
        raise Refused('抓取已取消。')
    reach = presets.DepthPresets()
    pose = grasp_observation_pose(arm, reach)
    row = scene_observation(observe)
    box, point = reachable_bottle(row, reach)
    offset = aim_offset(box.center[0]-row['cx'])
    try:
        if offset:
            presets.observation_pose(pose[0] + offset)
        else:
            presets.compensated_base(pose[0])
    except ValueError:
        raise Refused('抓取需要转过底座限位，请把瓶子移到可抓取的位置。') from None
    if stopped():
        raise Refused('抓取已取消。')
    return dict(pose=list(pose), box=[box.x1, box.y1, box.x2, box.y2], z=point[2])


def same_bottle(box, point, previous_box, previous_depth):
    if vision.bbox_iou(box, previous_box) < .65 or abs(point[2]-previous_depth) > .01:
        raise Refused('瓶子的位置变了，请重新下达抓取指令。')


def grasp(arm, stopped, *, observe=current, profile_root=None, approval=None):
    cfg_dir = profile_root or ROVER/'arm_grasp_pipeline/config'
    config = json.loads((cfg_dir/'arm_grasp_default.json').read_text())
    knots = manual.load_knots(cfg_dir/'manual_distance_grasp.json')
    tracker_cfg = dict(config['target_tracker'], target_class='bottle', use_depth_association=False,
                       stable_frames=5, max_observation_age_s=vision.FRAME_MAX_AGE_S)
    tracker = TargetTracker.from_config(tracker_cfg)
    window = presets.StationaryWindow()
    reach = presets.DepthPresets()
    if stopped():
        raise Refused('抓取已取消。')
    actual = grasp_observation_pose(arm, reach)
    base = manual.checked_base_pwm(actual[0])
    reference = presets.observation_pose(base)
    box, point = reachable_bottle(scene_observation(observe), reach)
    if approval is not None:
        if max(abs(a-b) for a, b in zip(actual, approval['pose'])) > 2:
            raise Refused('机械臂姿态发生了变化，请重新下达抓取指令。')
        same_bottle(box, point, BBox(*approval['box']), approval['z'])
    barrier = time.monotonic()
    deadline = barrier + 20
    # Read this posture again after each yaw. Frames captured during a move cannot advance the dwell.
    seen = barrier
    guard = vision.IdentityGuard()
    reference_box, reference_depth = box, point[2]
    track_id = None
    while time.monotonic() < deadline:
        if stopped():
            raise Refused('抓取已取消。')
        row = scene_observation(observe)
        stamp = row['stamp']
        if stamp <= seen:
            time.sleep(.025)
            continue
        seen = stamp
        box, point = reachable_bottle(row, reach)
        if reference_box is not None:
            same_bottle(box, point, reference_box, reference_depth)
        track = tracker.update_result([box], stamp, image_shape=(row['height'], row['width']),
                                      now_monotonic_s=time.monotonic())
        if not track.motion_allowed:
            window.reset()
            continue
        if track_id is not None and track.track_id != track_id:
            raise Refused('没有持续锁定原来的瓶子，请重新下达抓取指令。')
        track_id = track.track_id
        # Retain the original 12px centring gate even when the base is at its limit.
        error = box.center[0] - row['cx']
        offset = aim_offset(error)
        if offset:
            try:
                next_pose = presets.observation_pose(base + offset)
            except ValueError:
                raise Refused('朝向瓶子需要超过底座限位。')
            def still_same_bottle():
                fresh = scene_observation(observe)
                other, depth = reachable_bottle(fresh, reach)
                same_bottle(other, depth, box, point[2])
                if (other.center[0]-fresh['cx'])*error <= 0:
                    raise Refused('瓶子的位置变了，请重新下达抓取指令。')
            step = manual.Step('VOICE_AIM', next_pose, presets.YAW_FOLLOW_MS, True, (0,))
            arrived = vision.execute_step(arm, step, reference, emit, stopped,
                       pre_send=still_same_bottle, validate_target=presets.validate_observation_pose)
            reached = arrived.ordered()[0]
            if (reached-base)*offset <= 0:
                raise Refused('底座还没有朝瓶子方向转到位，请现场核对。')
            base = reached
            reference = presets.observation_pose(base)
            seen = time.monotonic()
            reference_box = None  # The image coordinates shift when the wrist camera turns.
            window.reset()
            continue
        if not window.add(track.track_id, stamp, point, box, base):
            continue
        estimate = reach.estimate(window.evidence()['point_camera_m']).distance_cm
        try:
            plan = presets.grasp_plan(presets.execution_distance(estimate), base, knots, 5000,
                                      estimated_distance_cm=estimate)
        except ValueError:
            raise Refused('当前瓶子的位置无法生成限位内的抓取动作，请调整后再试。') from None
        def verify_start(snapshot):
            reach.check_pose(snapshot, arm.dry_run)
            fresh = scene_observation(observe)
            other, depth = reachable_bottle(fresh, reach)
            same_bottle(other, depth, box, point[2])
            if aim_offset(other.center[0]-fresh['cx']):
                raise Refused('瓶子已经偏离抓取方向，本次抓取已取消。')
        guard.update(track.track_id, stamp, True, point)
        presets.run_grasp(arm, plan, base, emit, guard, track.track_id, stopped, point, verify_start)
        return '抓取和收回动作已完成，夹爪保持夹紧。请看一下瓶子是否夹稳。'
    raise Refused('瓶子没有稳定居中，本次抓取已取消。')


def track_hand(arm):
    import hand_follow as hand

    def snapshot():
        frame = arm.read_required_pwms(range(6), retries=1, timeout_s=.14)
        return frame, vision.complete_snapshot(frame, arm.dry_run)

    config = view_config()
    if config['yaw_servo_id'] != 0 or config['pitch_servo_id'] != 3:
        raise Refused('镜头跟随配置不匹配。')
    current, initial = snapshot()
    base = manual.checked_base_pwm(initial[0])
    if startup_pose(initial):
        raise Refused('现在是上电姿态，请先安全归位，再说跟踪我的手。')
    try:
        manual.check_snapshot(current,manual.with_base(manual.SEARCH,base),dry_run=False)
        pitch = False
    except RuntimeError:
        try:
            manual.check_snapshot(current,view_pose(base,initial[3],config),dry_run=False)
        except RuntimeError:
            raise Refused('请先让机械臂处于开爪检索位或开爪观察位。')
        pitch = True

    def read_pose():
        sample, actual = snapshot()
        base = manual.checked_base_pwm(actual[0])
        expected = view_pose(base,actual[3],config) if pitch else manual.with_base(manual.SEARCH,base)
        manual.check_snapshot(sample,expected,dry_run=False)
        return actual

    if any(abs(a-b)>6 for a,b in zip(initial,read_pose())):
        raise Refused('机械臂姿态还不稳定，请检查后再试。')
    try:
        hand.follow(arm,read_pose,hand.View(initial,config,pitch),emit,hand.ListenGate())
    except hand.End as error:
        return f'{error}，已停止追踪。'


def main():
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('turn', 'tilt', 'check-search', 'search', 'check-grasp', 'grasp',
                                           'auto-grasp', 'hand', 'check-hand'))
    parser.add_argument('degrees', type=int, nargs='?', default=0)
    parser.add_argument('--approval', type=json.loads)
    args = parser.parse_args()
    emit(dict(event='VOICE_ARM_START', action=args.action))
    # Parent closes its pipe on cancellation, headset disconnect or voice process exit.
    def stopped():
        if select.select([sys.stdin], [], [], 0)[0]:
            return True
        try:
            status = json.loads((ROOT/'thermal/latest.json').read_text())
            if status.get('level') == 'danger' and 0 <= time.time()*1000-status['capturedAtMs'] <= 15000:
                raise Refused('检测到危险温度，机械臂停止后续动作，请先检查热源。')
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return False
    try:
        if args.action == 'grasp':
            approval = args.approval
            if (not isinstance(approval, dict) or not {'pose', 'box', 'z'} <= approval.keys()
                    or len(approval['pose']) != 6 or len(approval['box']) != 4
                    or not math.isfinite(approval['z'])):
                raise Refused('请先完成抓取范围检查，再确认抓取。')
        (ROOT/'run').mkdir(exist_ok=True)
        with (ROOT/'run/voice-arm.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action == 'check-hand':
                from hand_follow import inspect_palm
                print(inspect_palm(stopped),flush=True)
                return
            try:
                manual.require_free_port('/dev/ttyUSB0')
            except RuntimeError as error:
                raise Refused(str(error).split('：', 1)[0] + '。') from None
            if args.action == 'auto-grasp':
                reply = run_preset(ROVER, stopped, emit, validate_preset_start,
                                   inspect_via=inspect_held_via)
                emit(dict(event='VOICE_ARM_DONE', action=args.action))
                print(reply, flush=True)
                return
            if args.action == 'check-grasp':
                ensure_preview()
            cls = presets.SpeedArmAdapter if args.action == 'grasp' else manual.ManualDistanceArmAdapter
            arm = cls(port='/dev/ttyUSB0', baudrate=115200, dry_run=False,
                      readback_tolerance_pwm=manual.TOLERANCE_PWM, readback_timeout_s=.8,
                      readback_retries=3, query_reconnect_retries=0, motion_settle_s=.2)
            if arm.dry_run or (args.action != 'hand' and stopped()):
                raise Refused('本次动作未启动。')
            try:
                with redirect_stdout(sys.stderr):
                    arm.connect()
                    if args.action == 'hand':
                        reply = track_hand(arm)
                    elif args.action == 'grasp':
                        reply = grasp(arm, stopped, approval=args.approval)
                    elif args.action == 'check-grasp':
                        reply = json.dumps(check_grasp(arm, stopped), allow_nan=False)
                    elif args.action == 'tilt':
                        reply = tilt(arm, args.degrees, stopped)
                    elif args.action == 'check-search':
                        approval = check_search(arm)
                        if approval['mode'] == 'folded' and approval['pose'][0] == manual.SEARCH[0]:
                            reply = '机械臂已经在检索姿态。'
                        else:
                            reply = json.dumps(approval)
                    elif args.action == 'search':
                        reply = return_to_search(arm, stopped, approval=args.approval)
                    else:
                        reply = turn(arm, args.degrees, stopped)
            finally:
                arm.close()
    except (Refused, PresetStopped) as error:
        reply = str(error)
        emit(dict(event='VOICE_ARM_REFUSED', action=args.action, reason=reply))
    except BlockingIOError:
        reply = '机械臂正忙，请等当前操作结束。'
        emit(dict(event='VOICE_ARM_BUSY', action=args.action))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, SubprocessError) as error:
        emit(dict(event='VOICE_ARM_ERROR', action=args.action, reason=str(error)))
        reply = '已停止后续动作，请检查机械臂串口、姿态和到位回读。'
    else:
        emit(dict(event='VOICE_ARM_DONE', action=args.action))
    print(reply, flush=True)


if __name__ == '__main__':
    main()
