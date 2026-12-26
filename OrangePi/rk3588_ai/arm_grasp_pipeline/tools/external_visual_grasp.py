#!/usr/bin/env python3
"""Independent USB/YOLO yaw following and measured taught-pose grasp."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys
import threading
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline import external_visual_grasp as external
from arm_grasp_pipeline import visual_manual_grasp as vision
from arm_grasp_pipeline.tools import manual_distance_grasp as manual
from arm_grasp_pipeline.usb_camera_source import USBCameraSource
from arm_grasp_pipeline.external_plane_map import capture_timestamp, project
from arm_grasp_pipeline.external_bottle_validation import bottle_bottom


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execute', action='store_true')
    p.add_argument('--check_config', action='store_true')
    p.add_argument('--plane_profile', default=str(ROOT/'config/external_bottle_plane.json'))
    p.add_argument('--validation', default=str(ROOT/'config/external_bottle_validation.json'))
    p.add_argument('--device')
    p.add_argument('--mount_id', default='external-fixed-v1')
    p.add_argument('--serial_port', default='/dev/ttyUSB0')
    p.add_argument('--transform_ms', type=int, choices=(3000, 5000), default=3000)
    p.add_argument('--max_frames', type=int, default=0)
    p.add_argument('--no_window', action='store_true')
    p.add_argument('--save_dir', default='')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.max_frames < 0 or args.execute and (args.max_frames or args.no_window):
        raise ValueError('real motion needs a NoMachine window and no frame-count limit')
    dependencies = vision.fingerprint([Path(manual.__file__),
        ROOT/'config/manual_distance_grasp.json', ROOT/'config/arm_grasp_default.json'])
    plane_path = Path(args.plane_profile).expanduser()
    if args.check_config:
        ready = False
        reason = 'measured plane missing'
        if plane_path.is_file():
            try:
                profile, plane, ready = external.load_setup(plane_path, args.validation, dependencies)
                reason = 'live camera still needs verification' if ready else 'bottle placements incomplete'
            except (ValueError, KeyError, TypeError, OSError) as exc:
                reason = str(exc)
        print('CONFIG_OK '+json.dumps(dict(hardware_opened=False, follow_axes=[0],
            observation_pose=list(manual.NEAR), distance_from_near_cm=[0,10.5],
            profile_ready=ready, live_camera_checked=False, motion_ready=False, reason=reason)))
        return 0
    profile, plane, placements_validated = external.load_setup(
        plane_path, Path(args.validation).expanduser(), dependencies)
    knots = manual.load_knots(ROOT/'config/manual_distance_grasp.json')
    import cv2
    import serial
    from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector
    from arm_grasp_pipeline.target_tracker import TargetTracker
    from arm_grasp_pipeline.tools.visual_manual_grasp import window_closed
    reference = cv2.imread(str(plane_path.with_suffix('.reference.jpg')))
    if reference is None or list(reference.shape[:2]) != profile['camera']['shape']:
        raise ValueError('missing or wrong-sized measured plane reference image')
    reference_gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    anchors = np.asarray(profile['pixel_corners']+[profile['independent_center_pixel']],
                         np.float32).reshape(-1, 1, 2)
    config = json.loads((ROOT/'config/arm_grasp_default.json').read_text(encoding='utf-8'))
    confidence = float(config.get('runtime', {}).get('confidence', .25))
    detector = RknnYolo11Detector(str(ROOT.parent/'models/official_yolo11.rknn'),
        str(ROOT.parent/'rknn_model_zoo/examples/yolo11/python'), object_threshold=confidence)
    tracker_cfg = dict(config.get('target_tracker', {}))
    tracker_cfg.update(target_class='bottle', use_depth_association=False,
                       stable_frames=5, max_observation_age_s=vision.FRAME_MAX_AGE_S)
    tracker = TargetTracker.from_config(tracker_cfg)
    source = USBCameraSource(args.device)
    gate = external.ExternalGate(plane, placements_validated)
    guard = external.FixedBottleGuard()
    readonly = not args.execute
    manual.require_free_port(args.serial_port)
    original_write = serial.Serial.write
    query_count = 0

    def only_prad(obj, payload):
        nonlocal query_count
        if not re.fullmatch(rb'#00[0-5]PRAD!', bytes(payload)):
            raise RuntimeError('READONLY: rejected non-PRAD write')
        query_count += 1
        return original_write(obj, payload)

    if readonly:
        serial.Serial.write = only_prad
    arm = manual.ManualDistanceArmAdapter(port=args.serial_port, baudrate=115200,
        dry_run=False, readback_tolerance_pwm=manual.TOLERANCE_PWM,
        readback_retries=3, readback_timeout_s=.8, motion_settle_s=.2,
        query_reconnect_retries=0, fixed_pwm_requirements={4:1500})
    if arm.dry_run:
        serial.Serial.write = original_write
        raise RuntimeError('simulated serial cannot stand in for real camera/arm observations')
    run = Path(args.save_dir).expanduser() if args.save_dir else ROOT.parent/'debug_logs'/(
        'external-visual-grasp-'+time.strftime('%Y%m%d-%H%M%S'))
    run.mkdir(parents=True, exist_ok=False)
    stopped = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)
    pending = None
    kind = ''
    prepared = False
    barrier = 0.
    previous_stamp = None
    snapshot = None
    last_read = 0.
    frames = 0
    last_status = None
    cycle_id = None
    summary = dict(ok=False, readonly=readonly, motion_commands=0, automatic_retry=False,
                   automatic_pdst=False, grasp_success_confirmed=False,
                   placements_validated=placements_validated)
    log = (run/'events.jsonl').open('w', encoding='utf-8')
    log_lock = threading.Lock()
    window = 'USB bottle / NEAR / yaw only / taught grasp'

    def emit(event):
        with log_lock:
            log.write(json.dumps(dict(event, monotonic_time=time.monotonic()), ensure_ascii=False)+'\n')
            log.flush()
            if event['event'] == 'STEP_RESULT':
                summary['motion_commands'] += len(event.get('sent_frames', []))
        if event['event'] != 'READBACK':
            print(json.dumps(event, ensure_ascii=False), flush=True)

    try:
        # Validate the actual camera before opening the arm or asking for motion.
        source.start()
        first, arrival = source.read()
        identity = dict(vid=source.device.vid, pid=source.device.pid,
            usb_path=source.device.usb_path, shape=list(first.shape[:2]), mount_id=args.mount_id)
        if identity != profile['camera']:
            raise ValueError('actual camera identity/shape/mount does not match measured plane')
        if not external.reference_visible(cv2, reference_gray, first, anchors):
            raise ValueError('measured paper/camera reference moved or hidden; no motion')
        cv2.imwrite(str(run/'sample.jpg'), first)
        detector.start()
        arm.connect()
        snapshot = arm.read_required_pwms(range(6))
        actual = vision.complete_snapshot(snapshot)
        manual.checked_base_pwm(actual[0])
        if args.execute:
            if any(not m.min_us <= actual[m.servo_id] <= m.max_us for m in arm.joint_maps):
                raise RuntimeError('current PRAD outside existing joint limits')
            print('当前六轴 '+repr(actual)+'。本次必要时用3/5秒到中间开爪姿态，随后只转000，'
                '方向800～2400；有效位置验证且静止后自动接近、1700闭爪、倒序抓回检索并居中保持。'
                '不松爪、不另加抬升、不自动重复；没有总流程时限。请确认无悬空夹物、路径和线缆无干涉、'
                '手离开且可现场急停；Q/Esc只阻止后续指令。', flush=True)
            if input('现场安全并授权这一轮请输入 yes：').strip().lower() != 'yes':
                raise RuntimeError('onsite confirmation not granted; zero motion')
            snapshot = arm.read_required_pwms(range(6))
            manual.check_snapshot(snapshot, actual, dry_run=False)
        if not args.no_window:
            cv2.namedWindow(window, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(window, 960, 520)
        print('EXTERNAL_VISUAL_LOG_DIR='+str(run), flush=True)
        while not stopped.is_set():
            if pending is not None and pending.done():
                result = pending.result()
                if kind == 'grasp':
                    summary.update(result)
                    break
                snapshot = result
                last_read = time.monotonic()
                if kind != 'read':
                    barrier = time.monotonic()
                    gate.reset()
                if kind == 'initialize':
                    prepared = True
                pending = None
            image, arrival = source.read()
            stamp = capture_timestamp(source.cap.get(cv2.CAP_PROP_POS_MSEC), arrival, previous_stamp)
            previous_stamp = stamp
            if list(image.shape[:2]) != identity['shape']:
                raise RuntimeError('camera dimensions changed')
            boxes, infer_ms = detector.infer(image)
            reference_ok = external.reference_visible(cv2, reference_gray, image, anchors)
            bottles = [b for b in boxes if b.cls == 'bottle' and b.score >= confidence]
            in_cycle = pending is not None and kind == 'grasp'
            tracked, reacquired = vision.track_bottle(tracker, bottles, stamp, image.shape,
                time.monotonic(), may_reacquire=not in_cycle)
            if reacquired:
                gate.reset()
            valid = reference_ok and tracked.motion_allowed and stamp > barrier
            point = None
            pixel = None
            try:
                box, pixel = bottle_bottom(boxes, image.shape)
                estimate = plane.estimate(pixel)
                if not estimate.measured_area:
                    valid = False
                point = tuple(np.r_[project(plane.matrix, pixel)/100., 0.])
            except ValueError:
                valid = False
            guard.update(tracked.track_id, stamp, valid, point)
            status = 'GRASP / fixed-camera identity check' if in_cycle else 'WAIT NEAR'
            decision = None
            if not in_cycle:
                try:
                    decision = gate.update(boxes, image.shape, stamp, snapshot,
                        tracked.track_id, valid, reference_ok)
                    prepared = True
                    status = decision.status
                except RuntimeError as exc:
                    gate.reset()
                    status = 'WAIT NEAR / '+str(exc)
            if not in_cycle and pending is not None and kind != 'read':
                gate.reset()
            if args.execute and pending is None:
                actual = vision.complete_snapshot(snapshot)
                if not prepared:
                    # Observe the validated fixed reference once more before initialization.
                    if not reference_ok or not 0 <= time.monotonic()-stamp <= .35:
                        raise RuntimeError('camera reference lost before observation-pose motion')
                    pending = pool.submit(vision.execute_step, arm,
                        manual.Step('OBSERVE_NEAR_OPEN', vision.near_pose(actual[0]), args.transform_ms),
                        actual, emit, stopped.is_set)
                    kind = 'initialize'
                elif decision is not None and decision.ready:
                    cycle_id = tracked.track_id
                    plan = vision.grasp_plan(decision.distance_cm, actual[0], knots, args.transform_ms)
                    (run/'plan.json').write_text(json.dumps(dict(distance_cm=decision.distance_cm,
                        base_pwm=actual[0], stationary=gate.stable.evidence(),
                        steps=[asdict(s) for s in plan]), ensure_ascii=False, indent=2)+'\n')
                    emit(dict(event='GRASP_TRIGGER', distance_cm=decision.distance_cm,
                              base_pwm=actual[0], track_id=cycle_id))
                    pending = pool.submit(external.run_cycle, arm, decision.distance_cm,
                        actual[0], knots, args.transform_ms, emit, guard, cycle_id,
                        decision.point_m, stopped.is_set)
                    kind = 'grasp'
                    gate.reset()
                elif decision is not None and decision.yaw_pwm is not None:
                    # Recheck fresh image identity immediately before a yaw packet, too.
                    guard.arm(decision.point_m)
                    pending = pool.submit(vision.execute_step, arm,
                        manual.Step('YAW_FOLLOW', vision.near_pose(decision.yaw_pwm), 100, True, (0,)),
                        vision.near_pose(actual[0]), emit, stopped.is_set,
                        lambda tid=tracked.track_id: vision.IdentityGuard.require(guard, tid))
                    kind = 'yaw'
                    gate.reset()
            if pending is None and time.monotonic()-last_read >= .3:
                pending = pool.submit(arm.read_required_pwms, range(6))
                kind = 'read'
            if status != last_status:
                emit(dict(event='STATE', status=status))
                last_status = status
            if not args.no_window:
                display = image.copy()
                for box in bottles:
                    cv2.rectangle(display, (box.x1,box.y1), (box.x2,box.y2), (0,255,0), 2)
                cv2.putText(display, status[:95], (8,25), cv2.FONT_HERSHEY_SIMPLEX,.43,(0,255,255),1)
                label = ('READONLY' if readonly else 'REAL ARM')+' / USB 1908:2310 / Q: stop'
                if decision is not None and decision.distance_cm is not None:
                    label += ' / %.2f cm from NEAR' % decision.distance_cm
                cv2.putText(display,label,(8,image.shape[0]-12),cv2.FONT_HERSHEY_SIMPLEX,.4,(0,255,255),1)
                cv2.imshow(window, display)
                if cv2.waitKey(1) & 0xff in (27,ord('q'),ord('Q')) or window_closed(cv2,window):
                    stopped.set()
                    break
            frames += 1
            if args.max_frames and frames >= args.max_frames:
                summary['ok'] = True
                break
        return 0 if summary['ok'] else 130
    except KeyboardInterrupt:
        summary['reason'] = 'operator_stop'
        return 130
    except Exception as exc:
        summary['reason'] = str(exc)
        emit(dict(event='STOP', reason=str(exc)))
        return 2
    finally:
        stopped.set()
        pool.shutdown(wait=True)
        if pending is not None and pending.done():
            try:
                pending.result()
            except Exception as exc:
                summary['pending_result'] = str(exc)
        arm.close()
        serial.Serial.write = original_write
        source.stop()
        detector.close()
        cv2.destroyAllWindows()
        summary.update(frames=frames, readonly_query_count=query_count)
        (run/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
        log.close()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print('EXTERNAL_VISUAL_ERROR '+str(exc),file=sys.stderr)
        raise SystemExit(2)
