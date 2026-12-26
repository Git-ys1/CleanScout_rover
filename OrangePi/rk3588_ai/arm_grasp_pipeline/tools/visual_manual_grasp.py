#!/usr/bin/env python3
"""Independent YOLO bottle following and taught-distance grasp coordinator."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import math
from pathlib import Path
import re
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline import visual_manual_grasp as vision
from arm_grasp_pipeline import depth_preset_grasp as presets
from arm_grasp_pipeline.tools import manual_distance_grasp as manual


def window_closed(cv2, name):
    # Same GTK fallback as the accepted continuous tracker: VISIBLE=-1 means
    # unsupported, while AUTOSIZE=0 is a live resizable window.
    try:
        visible = cv2.getWindowProperty(name, cv2.WND_PROP_VISIBLE)
        return (cv2.getWindowProperty(name, cv2.WND_PROP_AUTOSIZE) < 0
                if visible < 0 else visible == 0)
    except cv2.error:
        return True


def detection_status(boxes, tracked, fresh_frame, shape, map_reason):
    """Do not report missing detection when only the tracking gate rejected it."""
    if not boxes:
        return 'NO BOTTLE'
    if tracked.bbox is None:
        return 'BOTTLE DETECTED / waiting for lock: '+str(tracked.reason)
    if not tracked.motion_allowed:
        return 'LOCKING BOTTLE / wait for stable identity'
    if not fresh_frame:
        return 'FOLLOW ONLY / stale frame: waiting for new image'
    if not vision.full_box(tracked.bbox, shape):
        return 'PARTIAL BOTTLE / recognized; new grasp distance not locked'
    return 'FOLLOW ONLY / '+map_reason


def depth_status(estimate, ready=False, execute=False):
    z_cm = estimate.point_on_path[2] * 100
    # voice_preset.py consumes the DEPTH ... cm -> EST/OUTSIDE prefix.
    prefix = f'DEPTH {z_cm:.1f} cm ->'
    direction = f'000={estimate.aim_base_pwm} MAX {estimate.max_depth_cm:.2f}'
    if not estimate.in_range:
        return f'{prefix} OUTSIDE 23..{estimate.max_depth_cm:.2f} cm / {direction} / no grasp'
    if ready:
        label = 'READY GRASP' if execute else 'READY READONLY'
        prefix = f'{label} Z {z_cm:.2f}'
    center = '--' if estimate.center_execution_cm is None else f'{estimate.center_execution_cm:.2f}'
    return (f'{prefix} EST {estimate.distance_cm:.2f} / CENTER {center} '
            f'EXEC {presets.execution_distance(estimate.distance_cm):.2f} cm / '
            f'{direction} SIDE {estimate.side_reduction_cm:.2f}')


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--execute', action='store_true', help='现场确认后启用真实运动')
    mode.add_argument('--calibrate_distance_cm', type=float, choices=vision.CALIBRATION_DISTANCES,
                      help='只读采样：将同一瓶子放到已知点，稳定后在窗口按 S 保存')
    mode.add_argument('--check_config', action='store_true', help='不打开相机或串口')
    p.add_argument('--reach_profile', default=str(ROOT/'config/visual_manual_reach.json'))
    p.add_argument('--depth_preset', action='store_true',
                   help='新观察姿态，按对准时的000回读修正两侧抓取距离和相机深度上限')
    p.add_argument('--side_correction_cm', type=float, help='两侧最大缩短量及相机上限增量，默认2.5 cm，0关闭')
    p.add_argument('--side_start_pwm', type=int, help='离正中1500多少PWM开始渐变，默认50')
    p.add_argument('--side_full_pwm', type=int, help='离正中1500多少PWM达到最大修正，默认250')
    p.add_argument('--keep_observation_pose', action='store_true',
                   help='仅新分档真实模式：当前已恢复且开爪，只重新观察，不重复恢复/居中；姿态不符即退出')
    p.add_argument('--manual_profile', default=str(ROOT/'config/manual_distance_grasp.json'))
    p.add_argument('--config', default=str(ROOT/'config/arm_grasp_default.json'))
    p.add_argument('--mount_id', default='wrist-near-v1')
    p.add_argument('--serial_port', default='/dev/ttyUSB0')
    p.add_argument('--model', default=str(ROOT.parent/'models/official_yolo11.rknn'))
    p.add_argument('--yolo_dir', default=str(ROOT.parent/'rknn_model_zoo/examples/yolo11/python'))
    p.add_argument('--transform_ms',type=int,choices=(3000,5000),default=3000,
                   help='变形基准时长；新自动模式按2倍速度缩短，旧NEAR入口保持原时长')
    p.add_argument('--near_context_scale', type=float, default=2.,
                   help='近场输入留白比例；1为原输入，默认2，不补画被截断瓶身')
    p.add_argument('--save_dir', default='')
    p.add_argument('--max_frames', type=int, default=0, help='只读采集验证用；默认持续观察')
    p.add_argument('--no_window', action='store_true', help='只读检查用，不允许真实执行或采样')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.depth_preset and args.calibrate_distance_cm is not None:
        raise ValueError('depth presets cannot collect or reuse the old NEAR reach map')
    if args.keep_observation_pose and not (args.depth_preset and args.execute):
        raise ValueError('keep_observation_pose requires depth_preset and execute')
    side_options = {key: value for key, value in vars(args).items()
                    if key.startswith('side_') and value is not None}
    if side_options and not args.depth_preset:
        raise ValueError('side correction requires --depth_preset')
    depth_policy = presets.DepthPresets(**side_options) if args.depth_preset else None
    observation_pose = presets.observation_pose if args.depth_preset else vision.near_pose
    check_observation = depth_policy.check_pose if args.depth_preset else vision.check_near
    make_plan = presets.grasp_plan if args.depth_preset else vision.grasp_plan
    run_grasp = presets.run_grasp if args.depth_preset else vision.run_grasp
    mapping = presets.MAPPING if args.depth_preset else 'measured_camera_surface_point_same_bottle'
    window_name = ('Bottle: RAISED / continuous reach / yaw only' if args.depth_preset else
                   'Bottle: NEAR / yaw only / taught grasp')
    if not math.isfinite(args.near_context_scale) or not 1 <= args.near_context_scale <= 2.5:
        raise ValueError('near_context_scale must be 1..2.5')
    if (args.max_frames < 0 or (args.max_frames and args.execute) or
            (args.no_window and (args.execute or args.calibrate_distance_cm is not None))):
        raise ValueError('真实执行和距离采样必须显示 NoMachine 窗口；帧数不能为负')
    knots = manual.load_knots(args.manual_profile)
    dependencies = vision.fingerprint([Path(manual.__file__), args.manual_profile, args.config])
    config = json.loads(Path(args.config).read_text(encoding='utf-8'))
    confidence = float(config.get('runtime', {}).get('confidence', .25))
    if not math.isfinite(confidence) or not 0 < confidence <= 1:
        raise ValueError('runtime confidence must be a finite value in (0, 1]')
    if args.check_config:
        print('CONFIG_OK '+json.dumps(dict(hardware_opened=False, target='bottle',
            observation_pose=list(observation_pose(1500)), follow_command_axes=[0],
            reach_profile_exists=Path(args.reach_profile).exists(),
            reach_profile_validated=False, requires_live_camera_and_three_real_placements=not args.depth_preset,
            mapping=mapping, depth_preset=args.depth_preset,
            depth_preset_rules_scope='center_before_side_correction' if args.depth_preset else None,
            side_policy=asdict(depth_policy) if args.depth_preset else None,
            side_max_depth_cm=(presets.CENTER_MAX_DEPTH_CM + depth_policy.side_correction_cm
                               if args.depth_preset else None),
            depth_preset_rules_cm=([dict(min_depth_cm=23, max_depth_cm=24, min_inclusive=True,
                max_inclusive=True, manual_distance_cm=presets.MIN_ESTIMATE_CM),
                dict(min_depth_cm=24,max_depth_cm=26,min_inclusive=False,max_inclusive=False,
                     mapping='linear',min_manual_distance_cm=5.25,max_manual_distance_cm=10.5),dict(min_depth_cm=26,
                max_depth_cm=presets.CENTER_MAX_DEPTH_CM, min_inclusive=True, max_inclusive=True, manual_distance_cm=10.5)]
                if args.depth_preset else None),
            depth_preset_physically_verified=False,
            continuous_grasp_range_cm=[5.25,10.5] if args.depth_preset else None,
            execution_grasp_range_cm=[presets.execution_distance(5.25),manual.MAX_DISTANCE_CM] if args.depth_preset else None,
            extra_reach_cm=presets.EXTRA_REACH_CM if args.depth_preset else 0,
            extra_reach_cap_cm=manual.MAX_DISTANCE_CM if args.depth_preset else None,
            extra_reach_speed_relative_to_current=1./presets.EXTRA_REACH_TIME_MULTIPLIER if args.depth_preset else None,
            extra_reach_slow_stage=presets.EXTRA_REACH_STAGE if args.depth_preset else None,
            distance_execution_policy=presets.DISTANCE_EXECUTION_POLICY if args.depth_preset else 'unchanged',
            distance_lock_source='stationary_window_median_before_latch' if args.depth_preset else None,
            startup_restore_before_camera=args.depth_preset,
            startup_restore_ms=presets.INITIAL_RESTORE_MS if args.depth_preset else None,
            motion_speed_factor=presets.MOTION_SPEED_FACTOR if args.depth_preset else 1,
            minimum_motion_command_ms=presets.MIN_MOTION_COMMAND_MS if args.depth_preset else 20,
            per_axis_motion_times_scaled=bool(args.depth_preset),
            yaw_compensation_left_deg=presets.YAW_COMPENSATION_LEFT_DEG if args.depth_preset else 0,
            yaw_compensation_pwm=presets.YAW_COMPENSATION_PWM if args.depth_preset else 0,
            yaw_compensation_ms=presets.YAW_COMPENSATION_MS if args.depth_preset else None,
            yaw_compensation_tolerance_pwm=presets.YAW_COMPENSATION_TOLERANCE_PWM if args.depth_preset else None,
            held_return_route=presets.RETURN_ROUTE if args.depth_preset else 'reverse_approach',
            held_return_via_pose=list(presets.RETURN_VIA_CLOSED) if args.depth_preset else None,
            held_return_via_base='latched_base_pwm' if args.depth_preset else None,
            held_return_via_ms=presets.RETURN_VIA_MS if args.depth_preset else None,
            held_return_wrist_tolerance_pwm=(presets.RETURN_WRIST_TOLERANCE_PWM
                                            if args.depth_preset else manual.axis_tolerance(3)),
            held_return_tolerance_stages=sorted(presets.HELD_RETURN_STAGES) if args.depth_preset else [],
            near_context_scale=args.near_context_scale,
            manual_dependencies=dependencies), ensure_ascii=False))
        return 0

    # Imported only for the live path. Config checking needs no camera/NPU SDK.
    import cv2
    import serial
    from arm_grasp_pipeline.realsense_source import D435Source
    from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector
    from arm_grasp_pipeline.target_depth import observe_depth_from_frame
    from arm_grasp_pipeline.target_tracker import TargetTracker
    from arm_grasp_pipeline.near_bottle_detection import ContextDetector

    manual.require_free_port(args.serial_port)
    readonly = not args.execute
    original_write = serial.Serial.write
    query_count = 0

    def readonly_write(obj, payload):
        nonlocal query_count
        import re
        if not re.fullmatch(rb'#00[0-5]PRAD!', bytes(payload)):
            raise RuntimeError('READONLY: blocked non-PRAD serial write')
        query_count += 1
        return original_write(obj, payload)

    if readonly:
        serial.Serial.write = readonly_write
    adapter_type=presets.SpeedArmAdapter if args.depth_preset else manual.ManualDistanceArmAdapter
    arm = adapter_type(port=args.serial_port, baudrate=115200,
        dry_run=False, readback_tolerance_pwm=manual.TOLERANCE_PWM,
        readback_retries=3, readback_timeout_s=.8, motion_settle_s=.2,
        query_reconnect_retries=0, fixed_pwm_requirements={4:1500})
    if arm.dry_run:
        serial.Serial.write = original_write
        raise RuntimeError('ROBOT_DRY_RUN must not disguise physical observations as real PRAD')
    source = D435Source()
    detector = ContextDetector(RknnYolo11Detector(args.model, args.yolo_dir,
                                object_threshold=confidence), args.near_context_scale)
    tracker_cfg = dict(config.get('target_tracker', {}))
    tracker_cfg.update(target_class='bottle', use_depth_association=False,
                       stable_frames=5, max_observation_age_s=vision.FRAME_MAX_AGE_S)
    tracker = TargetTracker.from_config(tracker_cfg)
    depth_cfg = dict(config.get('depth_observation', {}))
    depth_cfg['min_depth_m'] = max(.17, depth_cfg.get('min_depth_m', .17))
    run = Path(args.save_dir).expanduser() if args.save_dir else ROOT.parent/'debug_logs'/(
        'visual-manual-'+time.strftime('%Y%m%d-%H%M%S'))
    run.mkdir(parents=True, exist_ok=False)
    print('VISUAL_MANUAL_LOG_DIR='+str(run), flush=True)
    stopped = threading.Event()
    guard = vision.IdentityGuard()
    continuation = vision.GraspBottleContinuation()
    grasp_motion_started = threading.Event()
    stable = presets.StationaryWindow() if args.depth_preset else vision.StationaryWindow()
    pool = ThreadPoolExecutor(max_workers=1)
    pending = None
    pending_kind = ''
    snapshot = None
    last_read = 0.
    barrier = 0.
    prepared = False
    latched_distance = None
    latched_image = None
    identity = None
    reach = None
    map_reason = 'no reach profile; FOLLOW ONLY'
    active_camera = False
    frames = 0
    valid_depth_frames = 0
    bottle_frames = 0
    inference_total_ms = 0.
    started = time.monotonic()
    summary = dict(ok=False, readonly=readonly, motion_commands=0, motion_steps_started=0,
                   continued_identity_frames=0, partial_identity_frames=0, cup_alias_frames=0,
                   mapping=mapping, observation_pose=list(observation_pose(1500)),
                   depth_preset_physically_verified=False,
                   automatic_retry=False, automatic_pdst=False, grasp_success_confirmed=False)
    log = (run/'events.jsonl').open('w', encoding='utf-8')
    log_lock = threading.Lock()

    def emit(event):
        event = dict(event, monotonic_time=time.monotonic())
        with log_lock:
            log.write(json.dumps(event, ensure_ascii=False)+'\n')
            log.flush()
            if event['event'] == 'STEP_START':
                summary['motion_steps_started'] += 1
                summary['last_motion_stage'] = event['stage']
                if event['stage'] in ('OBSERVATION_TO_SEARCH_OPEN','APPROACH','CLOSE'):
                    grasp_motion_started.set()
            if event['event'] == 'STEP_RESULT':
                summary['motion_commands'] += len(event.get('sent_frames', []))
        if event['event'] not in ('READBACK',):
            print(event['event']+' '+json.dumps(event, ensure_ascii=False), flush=True)

    def initialize(actual):
        return vision.execute_step(arm, manual.Step(
            'OBSERVE_RAISED_OPEN' if args.depth_preset else 'OBSERVE_NEAR_OPEN',
            presets.OBSERVATION if args.depth_preset else observation_pose(actual[0]),
            presets.INITIAL_RESTORE_MS if args.depth_preset else args.transform_ms),
            actual, emit, stopped.is_set,
            validate_target=presets.validate_observation_pose if args.depth_preset else None)

    last_status = None
    try:
        arm.connect()
        snapshot = arm.read_required_pwms(range(6))
        actual = vision.complete_snapshot(snapshot)
        if args.execute:
            manual.checked_base_pwm(actual[0])
            if any(not m.min_us <= actual[m.servo_id] <= m.max_us for m in arm.joint_maps):
                raise RuntimeError('current PRAD exceeds existing hardware limits')
            preparation = ('先用 '+str(presets.INITIAL_RESTORE_MS/1000)+' 秒恢复到 '+repr(presets.OBSERVATION)+
                           ' 并开爪（含 000 回 1500），回读确认后才启动 D435。'
                           if args.depth_preset else
                           '保持当前底座方向，必要时用 '+str(args.transform_ms/1000)+
                           ' 秒变到 '+repr(observation_pose(actual[0]))+' 并开爪。')
            if args.keep_observation_pose:
                preparation='保持已恢复的观察主体姿态及当前000方向，不重复恢复、居中或开爪；当前姿态不符则退出。'
            print(('新观察姿态深度候选规则（正中）23～24 cm→5.25 cm，'
                   '24～26 cm线性换算5.25～10.5 cm，26～26.8 cm→10.5 cm；'
                   f'对准时000偏离1500从{depth_policy.side_start_pwm}到{depth_policy.side_full_pwm} PWM逐渐修正，'
                   f'两侧识别距离最多减{depth_policy.side_correction_cm:g} cm，最低5.25 cm，'
                   f'相机上限逐渐升至{presets.CENTER_MAX_DEPTH_CM+depth_policy.side_correction_cm:g} cm。'
                   '使用静止窗深度中位数锁定一次，方向修正尚未实机标定；'
                   f'锁定识别距离后额外前伸{presets.EXTRA_REACH_CM:g} cm，执行距离最高10.5 cm，接近上限时补偿不足{presets.EXTRA_REACH_CM:g} cm。'
                   '先以当前速度到识别距离，再把额外前伸段速度减半；没有额外前伸则不添加慢段。'
                   f'触发后先仅000向左补偿{presets.YAW_COMPENSATION_LEFT_DEG:g}度（+{presets.YAW_COMPENSATION_PWM} PWM，{presets.YAW_COMPENSATION_MS} ms，仅一次，回读±2），'
                   '补偿越界或不到位则停止；随后沿补偿方向折回检索开爪、最近开爪、手动接近及闭爪。'
                   f'闭爪后保持当前000，{presets.RETURN_VIA_MS} ms到[当前000,1386,2000,1200,1500,1700]，'
                   '随后折回检索夹紧，最后000回1500；不再倒序逐点后退。'
                   '锁定方向和距离后不再读取图像/深度或检查瓶子身份，按固定点位盲抓；'
                   '串口、关节限位、到位及操作停止检查仍保留。'
                   '持物回程003到位允许±25 PWM，其他轴和其他阶段保持原门槛。'
                   '运动指令和阶段等待按2倍速度执行，协议最短20 ms；识别静止窗、帧间隔及到位确认不缩短。'
                   if args.depth_preset else '') +
                  '当前六轴：'+repr(actual)+'。本次将'+preparation+'随后仅 000 在 '
                  '800～2400 内朝向瓶子。'+('有效深度候选及静止检查' if args.depth_preset else '有效距离表及静止检查')+'通过后，自动执行一次 '+
                  ('5.75～10.5 cm 内接近、1700 闭爪、经过新持物中间姿态、折回检索并居中保持。'
                   if args.depth_preset else '0～10.5 cm 内接近、1700 闭爪、倒序回撤、折回检索并居中保持。')+
                  '无总流程时限。请确认没有悬空夹物、全部路径及线缆无干涉、手离开且可现场急停。'
                  'Q/Esc/Ctrl+C 只阻止后续动作，已发送的一步可能继续。')
            if input('现场安全并授权以上一次流程请输入 yes：').strip().lower() != 'yes':
                raise RuntimeError('onsite confirmation not granted; zero motion')
            fresh = arm.read_required_pwms(range(6))
            manual.check_snapshot(fresh, actual, dry_run=False)
            snapshot = fresh
            if args.depth_preset:
                # Restore all six axes, including base=1500, before opening
                # the camera. A failed/partial restore must never start it.
                if args.keep_observation_pose:
                    check_observation(snapshot)
                    emit(dict(event='RESTORE_SKIPPED',stage='OBSERVE_RAISED_OPEN',
                              reason='continue_current_verified_observation_no_motion'))
                else:
                    try:
                        manual.check_snapshot(snapshot, presets.OBSERVATION, dry_run=False)
                        check_observation(snapshot)
                    except RuntimeError:
                        snapshot = initialize(actual)
                    else:
                        emit(dict(event='RESTORE_SKIPPED', stage='OBSERVE_RAISED_OPEN',
                                  reason='already_at_exact_raised_reference'))
                actual = check_observation(snapshot)
                if not args.keep_observation_pose:
                    manual.check_snapshot(snapshot, presets.OBSERVATION, dry_run=False)
                prepared = True
                barrier = last_read = time.monotonic()
                summary['startup_restore_confirmed'] = True
                emit(dict(event='OBSERVATION_READY', actual_pwms=list(actual),
                          camera_started=False, duration_ms=presets.INITIAL_RESTORE_MS))
        source.start()
        active_camera = True
        emit(dict(event='CAMERA_STARTED', after_startup_restore=bool(args.depth_preset and prepared)))
        detector.start()
        snapshot = arm.read_required_pwms(range(6))
        if args.execute:
            manual.check_snapshot(snapshot, actual, dry_run=False)
        if not args.no_window:
            cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(window_name, 960, 520)
        while not stopped.is_set():
            if pending is not None and pending.done():
                result = pending.result()  # Any failure ends this run; no retry/resume.
                if pending_kind == 'grasp':
                    summary.update(result)
                    print('抓取与抓回指令已完成，保持夹紧；实际是否夹住请现场核实。', flush=True)
                    break
                snapshot = result
                last_read = time.monotonic()
                if pending_kind != 'read':
                    barrier = time.monotonic()
                    stable.reset()
                if pending_kind == 'initialize':
                    prepared = True
                pending = None
            if args.depth_preset and pending is not None and pending_kind == 'grasp':
                # The fixed plan is now owned by the serial worker. Keep the
                # NoMachine stop UI alive on the last image without reading
                # camera/depth/inference again; camera loss cannot abort it.
                if not args.no_window:
                    image = latched_image.copy()
                    cv2.putText(image, 'BLIND %.2f cm / '%latched_distance+
                                summary.get('last_motion_stage','LATCHED')+' / Q/Esc stop',
                                (8,25),cv2.FONT_HERSHEY_SIMPLEX,.48,(0,255,255),1)
                    cv2.imshow(window_name,image)
                    key=cv2.waitKey(30)&0xff
                    if key in (27,ord('q'),ord('Q')) or window_closed(cv2,window_name):
                        stopped.set()
                        break
                continue
            frame = source.read()
            frame.require_aligned_rgbd()
            now = time.monotonic()
            fresh_frame = (frame.monotonic_timestamp > barrier and
                           0 <= now-frame.monotonic_timestamp <= vision.FRAME_MAX_AGE_S)
            if identity is None:
                identity = vision.camera_identity(source, frame, args.mount_id)
                identity['near_context_scale'] = args.near_context_scale
                if args.depth_preset:
                    identity['observation_pose'] = list(presets.OBSERVATION)
                    identity['distance_mapping'] = presets.MAPPING
                    identity['side_policy'] = asdict(depth_policy)
                    reach = depth_policy
                    map_reason = presets.MAPPING
                elif Path(args.reach_profile).exists():
                    try:
                        reach = vision.ReachMap(json.loads(Path(args.reach_profile).read_text(
                            encoding='utf-8')), identity, dependencies)
                        map_reason = 'reach map ready'
                    except (ValueError, KeyError, TypeError) as exc:
                        map_reason = 'invalid reach map: '+str(exc)
                emit(dict(event='CAMERA_READY', camera=identity, reach_status=map_reason))
                cv2.imwrite(str(run/'sample.jpg'), frame.color_bgr)
            detections, infer_ms = detector.infer(frame.color_bgr)
            inference_total_ms += infer_ms
            # Inference time counts toward freshness, too.
            fresh_frame = fresh_frame and 0 <= time.monotonic()-frame.monotonic_timestamp <= vision.FRAME_MAX_AGE_S
            boxes = [b for b in detections if b.cls == 'bottle' and b.score >= confidence]
            previous_id = tracker.locked_track_id
            tracked,reacquired = vision.track_bottle(tracker,boxes,frame.monotonic_timestamp,
                frame.color_bgr.shape,time.monotonic(),
                may_reacquire=pending is None or pending_kind=='read')
            if reacquired:
                stable.reset()
                emit(dict(event='TRACK_REACQUIRE',old_track_id=previous_id,
                          new_track_id=tracked.track_id,stationary_lock_reset=True))
            box = tracked.bbox
            in_cycle = pending is not None and pending_kind == 'grasp'
            moving_grasp = in_cycle and grasp_motion_started.is_set()
            continued_box = (continuation.update(detections,frame.monotonic_timestamp,
                              frame.color_bgr.shape,confidence) if in_cycle else None)
            if moving_grasp and continued_box is not None:
                summary['continued_identity_frames'] += 1
                if continuation.partial:
                    summary['partial_identity_frames'] += 1
                if continued_box.cls == 'cup':
                    summary['cup_alias_frames'] += 1
                for key,condition in (('partial_identity_seen',continuation.partial),
                                      ('cup_alias_seen',continued_box.cls=='cup')):
                    if condition and not summary.get(key):
                        summary[key] = True
                        emit(dict(event='GRASP_IDENTITY',track_id=continuation.track_id,
                                  source_class=continued_box.cls,reason=continuation.reason,
                                  depth_refreshed=False))
            point = estimate = observation = None
            distance_ready = False
            pose_ok = False
            status = detection_status(boxes, tracked, fresh_frame, frame.color_bgr.shape, map_reason)
            if boxes:
                bottle_frames += 1
                if 'first_bottle' not in summary:
                    first = boxes[0]
                    summary['first_bottle'] = dict(bbox=[first.x1,first.y1,first.x2,first.y2], score=first.score)
                    cv2.imwrite(str(run/'bottle.jpg'), frame.color_bgr)
                    emit(dict(event='BOTTLE_SEEN', **summary['first_bottle']))
            try:
                actual = check_observation(snapshot)
                pose_ok = True
            except RuntimeError as exc:
                status = ('WAIT RAISED / ' if args.depth_preset else 'WAIT NEAR / ')+str(exc)
                stable.reset()
            if pose_ok and not prepared and args.execute and pending is None:
                prepared = True  # already NEAR, no initialization packet needed
            if box is not None:
                if (not moving_grasp and fresh_frame and tracked.motion_allowed and
                        vision.full_box(box, frame.color_bgr.shape)):
                    observation = observe_depth_from_frame(frame, box, depth_cfg)
                    if observation.ok:
                        point = vision.point_from_depth(frame, observation)
                        valid_depth_frames += 1
                        if reach is not None and pose_ok:
                            try:
                                reach.check_pose(snapshot)
                                if args.depth_preset:
                                    estimate = reach.estimate(point, actual[0])
                                    status = depth_status(estimate)
                                else:
                                    estimate = reach.estimate(point)
                                    status = estimate.reason+' / %.2f cm, offset %.1f mm' % (
                                        estimate.distance_cm, estimate.cross_track_m*1000)
                            except RuntimeError as exc:
                                status = str(exc)
                    else:
                        status = 'FOLLOW ONLY / invalid depth: '+observation.reason
            if moving_grasp:
                guard.update(continuation.track_id,frame.monotonic_timestamp,
                             bool(continued_box is not None and fresh_frame))
            else:
                guard.update(tracked.track_id, frame.monotonic_timestamp,
                             bool(tracked.motion_allowed and fresh_frame), point)
            # Once a grasp is underway, only the RGB guard above is updated.
            # Never interpret the moving wrist's frames in the old NEAR map.
            yaw = {}
            yaw_blocked = False
            if (pose_ok and box is not None and fresh_frame and tracked.motion_allowed
                    and not in_cycle):
                yaw = vision.yaw_assignment(box, frame.intrinsics_for_detection,
                                            actual[0], estimate)
                # At a base limit an empty assignment can also mean that the
                # bottle is still off-axis and no further turn is possible.
                if args.depth_preset and not yaw:
                    error_px = box.center[0] - frame.intrinsics_for_detection.cx
                    yaw_blocked = abs(error_px) > vision.YAW_DEADBAND_PX
                    if yaw_blocked:
                        status = 'FOLLOW ONLY / yaw limit, bottle off center'
                    elif readonly and actual[0] + presets.YAW_COMPENSATION_PWM > manual.BASE_PWM_RANGE[1]:
                        yaw_blocked = True
                        status = 'FOLLOW ONLY / left yaw correction exceeds limit'
            calibration = args.calibrate_distance_cm is not None
            valid_for_dwell = (pose_ok and fresh_frame and tracked.motion_allowed and point is not None
                and box.score >= max(.45, confidence)
                and (calibration or (estimate is not None and estimate.in_range and not yaw and not yaw_blocked))
                and (pending is None or pending_kind == 'read'))
            if valid_for_dwell:
                distance_ready = stable.add(tracked.track_id, frame.monotonic_timestamp,
                                            point, box, actual[0])
            else:
                stable.reset()
            stationary_evidence = None
            if args.depth_preset and distance_ready:
                # Map the median only before handoff. Small depth noise must
                # neither reset a valid dwell nor latch the last noisy frame.
                stationary_evidence = stable.evidence()
                estimate = reach.estimate(stationary_evidence['point_camera_m'], actual[0])
                # The stationary window permits 2 PWM of drift, enough to
                # change the depth limit near a transition.
                if not estimate.in_range:
                    stable.reset()
                    distance_ready = False
                    status = depth_status(estimate)
            if calibration:
                status = ('CALIBRATION %.2f cm / '%args.calibrate_distance_cm +
                          ('STABLE: press S' if distance_ready else 'wait for full stable bottle + reliable depth'))
            elif distance_ready:
                if args.depth_preset:
                    status = depth_status(estimate, ready=True, execute=args.execute)
                else:
                    status = 'READY %.2f cm / '%estimate.distance_cm + ('GRASP' if args.execute else 'READONLY: no motion')
            elif in_cycle:
                status = 'GRASP / '+(continuation.reason if moving_grasp else 'confirmed bottle lock')
            elif box is not None and box.score < max(.45, confidence):
                status = 'FOLLOW ONLY / low confidence for grasp'
            if args.execute and pending is None:
                if not prepared:
                    # This initial change was explicitly included in console confirmation.
                    initial = vision.complete_snapshot(snapshot)
                    pending = pool.submit(initialize, initial)
                    pending_kind = 'initialize'
                    stable.reset()
                elif distance_ready:
                    estimated_distance = vision.manual.checked_distance(estimate.distance_cm)
                    distance = presets.execution_distance(estimated_distance) if args.depth_preset else estimated_distance
                    distance_details=dict(estimated_distance_cm=estimated_distance,
                        extra_reach_requested_cm=presets.EXTRA_REACH_CM if args.depth_preset else 0,
                        extra_reach_applied_cm=distance-estimated_distance,
                        extra_reach_capped=bool(args.depth_preset and
                            estimated_distance+presets.EXTRA_REACH_CM>distance),
                        distance_execution_policy=presets.DISTANCE_EXECUTION_POLICY if args.depth_preset else 'unchanged')
                    if args.depth_preset:
                        distance_details.update(side_policy=asdict(depth_policy),
                            max_depth_cm=estimate.max_depth_cm,
                            center_execution_cm=estimate.center_execution_cm,
                            execution_reduction_cm=estimate.execution_reduction_cm,
                            side_correction_cm=estimate.side_correction_cm,
                            side_reduction_cm=estimate.side_reduction_cm)
                    plan = make_plan(distance,actual[0],knots,args.transform_ms,
                        **({'estimated_distance_cm':estimated_distance} if args.depth_preset else {}))
                    grasp_base = presets.compensated_base(actual[0]) if args.depth_preset else actual[0]
                    (run/'plan.json').write_text(json.dumps(dict(distance_cm=distance,**distance_details,
                        motion_speed_factor=presets.MOTION_SPEED_FACTOR if args.depth_preset else 1,
                        mapping=mapping, observation_pose=list(observation_pose(actual[0])),
                        held_return_route=presets.RETURN_ROUTE if args.depth_preset else 'reverse_approach',
                        execution_mode=('latched_taught_plan_no_visual_feedback' if args.depth_preset
                                        else 'continuous_same_bottle_rgb_guard'),
                        aim_base_pwm=actual[0],base_pwm=grasp_base,
                        yaw_compensation_pwm=presets.YAW_COMPENSATION_PWM if args.depth_preset else 0,
                        trigger=asdict(estimate),
                        stationary=stationary_evidence or stable.evidence(), steps=[asdict(s) for s in plan]), indent=2)+'\n')
                    emit(dict(event='GRASP_TRIGGER', distance_cm=distance,**distance_details,aim_base_pwm=actual[0],
                              base_pwm=grasp_base,
                              track_id=tracked.track_id, mapping=mapping, camera_depth_m=float(point[2]),
                              camera_depth_for_distance_m=(stationary_evidence['point_camera_m'][2]
                                                           if args.depth_preset else float(point[2]))))
                    if args.depth_preset:
                        latched_distance = distance
                        latched_image = frame.color_bgr.copy()
                        summary['execution_mode'] = 'latched_taught_plan_no_visual_feedback'
                        summary['latched_distance_cm'] = distance
                        summary['latched_estimated_distance_cm'] = estimated_distance
                        summary.update(distance_details)
                        summary['aim_base_pwm'] = actual[0]
                        summary['latched_base_pwm'] = grasp_base
                        summary['yaw_compensation_pwm'] = presets.YAW_COMPENSATION_PWM
                    else:
                        continuation.arm(tracked.track_id,box,frame.monotonic_timestamp,frame.color_bgr.shape)
                    grasp_motion_started.clear()
                    pending = pool.submit(run_grasp, arm, plan, actual[0], emit,
                                          guard, tracked.track_id, stopped.is_set, point,
                                          reach.check_pose)
                    pending_kind = 'grasp'
                    stable.reset()
                elif yaw and fresh_frame:
                    expected = observation_pose(actual[0])
                    target = observation_pose(yaw[0])
                    # Recheck NEAR against a new complete PRAD in the worker.
                    pending = pool.submit(vision.execute_step, arm,
                        manual.Step('YAW_FOLLOW', target,presets.YAW_FOLLOW_MS if args.depth_preset else 100,True,(0,)),
                        expected, emit, stopped.is_set, None, None,
                        presets.validate_observation_pose if args.depth_preset else None)
                    pending_kind = 'yaw'
                    stable.reset()
            if pending is None and time.monotonic()-last_read >= .3:
                pending = pool.submit(arm.read_required_pwms, range(6))
                pending_kind = 'read'
            if status != last_status:
                # Only log state changes at a limited rate, not each frame's distance.
                category = re.sub(r'[-+]?\d+(?:\.\d+)?', 'N', status.split(' / ')[0])
                if category != summary.get('last_category'):
                    emit(dict(event='STATE', status=status))
                    summary['last_category'] = category
                last_status = status
            if not args.no_window:
                image = frame.color_bgr.copy()
                display_boxes = boxes + ([continued_box] if continued_box is not None and continued_box not in boxes else [])
                for candidate in display_boxes:
                    color = (0,255,0) if candidate == continued_box or (candidate == box and tracked.motion_allowed) else (0,180,255)
                    cv2.rectangle(image, (candidate.x1, candidate.y1),
                                  (candidate.x2, candidate.y2), color, 2)
                    label_y = candidate.y1-6 if candidate.y1 > 45 else candidate.y1+44
                    label = 'same bottle (cup)' if candidate.cls=='cup' else 'bottle'
                    cv2.putText(image, '%s %.2f'%(label,candidate.score),
                                (max(2,candidate.x1), min(image.shape[0]-20,label_y)),
                                cv2.FONT_HERSHEY_SIMPLEX, .5, color, 1)
                cv2.putText(image, status[:93], (8,25), cv2.FONT_HERSHEY_SIMPLEX, .48, (0,255,255), 1)
                cv2.putText(image, 'D435 %s | bottles %d | %.1f ms | Q/Esc: stop | S: sample'%(
                    identity['serial'] if 'serial' in identity else 'test', len(display_boxes), infer_ms),
                            (8, image.shape[0]-12), cv2.FONT_HERSHEY_SIMPLEX, .43, (0,255,255), 1)
                cv2.imshow(window_name, image)
                key = cv2.waitKey(1) & 0xff
                if key in (27, ord('q'), ord('Q')):
                    stopped.set()
                    break
                if window_closed(cv2, window_name):
                    stopped.set()
                    break
                if calibration and key in (ord('s'), ord('S')) and distance_ready:
                    fresh = arm.read_required_pwms(range(6)) if pending is None else None
                    if fresh is None:
                        print('只读回读中，请稍后按 S。', flush=True)
                    else:
                        actual = vision.check_near(fresh)
                        complete = vision.save_sample(args.reach_profile, args.calibrate_distance_cm,
                            stable.evidence(), actual, identity, dependencies)
                        emit(dict(event='CALIBRATION_SAVED', distance_cm=args.calibrate_distance_cm,
                                  complete=complete, path=args.reach_profile))
                        summary.update(ok=True, calibration_complete=complete)
                        break
            frames += 1
            if args.max_frames and frames >= args.max_frames:
                summary['ok'] = True
                break
        if stopped.is_set():
            summary['reason'] = 'operator_stop'
        return 0 if summary['ok'] else 130
    except KeyboardInterrupt:
        stopped.set()
        summary['reason'] = 'operator_stop'
        return 130
    except Exception as exc:
        summary['reason'] = str(exc)
        emit(dict(event='STOP', reason=str(exc)))
        print('停止后续指令，保持姿态；不自动重发。', file=sys.stderr, flush=True)
        return 2
    finally:
        stopped.set()
        pool.shutdown(wait=True)
        # A sent step can still finish after Q. Preserve its failure/completion.
        if pending is not None and pending.done():
            try:
                pending.result()
            except Exception as exc:
                summary['pending_result'] = str(exc)
        arm.close()
        serial.Serial.write = original_write
        detector.close()
        if active_camera:
            try:
                source.stop()
            except Exception as exc:
                if not (args.depth_preset and latched_distance is not None):
                    raise
                # A camera disconnected during the blind phase must not
                # overwrite the completed serial result or prevent its log.
                summary['camera_cleanup_error'] = str(exc)
        cv2.destroyAllWindows()
        summary.update(frames=frames, bottle_frames=bottle_frames,
                       valid_depth_frames=valid_depth_frames,
                       average_inference_ms=round(inference_total_ms/max(frames,1), 3),
                       elapsed_s=round(time.monotonic()-started, 3),
                       readonly_query_count=query_count)
        (run/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        log.close()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print('VISUAL_MANUAL_ERROR '+str(exc), file=sys.stderr)
        raise SystemExit(2)
