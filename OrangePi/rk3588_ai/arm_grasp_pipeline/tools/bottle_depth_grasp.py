#!/usr/bin/env python3
"""Reuse the existing bottle demo with OpenCV preview and explicit depth evidence."""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys
import threading
import time
import traceback

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline.arm_motion import ArmMotion
from arm_grasp_pipeline.bottle_demo import (
    BottleDemoConfig, BottleDemoStop, BottleDemoVision, BottleGraspDemo,
    RGBIdentityGuard, require_safe_close,
)
from arm_grasp_pipeline.geometry import FrameTransforms
from arm_grasp_pipeline.grasp_state_machine import DynamicGraspStateMachine, JsonlGraspLogger
from arm_grasp_pipeline.official_kinematics import OfficialArmKinematics
from arm_grasp_pipeline.realsense_source import D435Source
from arm_grasp_pipeline.serial_servo_adapter import SerialServoArmAdapter
from arm_grasp_pipeline.target_tracker import TargetTracker
from arm_grasp_pipeline.visual_tracking_debug import run_visual_tracking
from d435_yolo_grasp import LiveObservationSource, cv2, draw_depth, str2bool


class Preview:
    def __init__(self, config, frames, save_dir, *, show=True, size=(960, 520)):
        self.config, self.frames, self.save_dir = config, frames, Path(save_dir)
        self.show, self.size, self.ready = show, size, False
        # RealSense freshness checks require a finite capture barrier, including
        # the first preview frame while a serial query is still in progress.
        self.last_bbox, self.last_capture = None, time.monotonic()
        self.target, self.target_stamp = None, None
        self.context = dict(mode='grasp', phase='starting', dry_run=True)
        self.started, self.frame_count, self.last_save = time.monotonic(), 0, float('-inf')

    def observe(self, frame, detections, bbox, depth, infer_ms):
        self.last_bbox, self.last_capture = bbox, frame.monotonic_timestamp
        self.frame_count += 1
        elapsed = time.monotonic() - self.started
        if elapsed >= 1:
            self.context['yolo_fps'] = round(self.frame_count / elapsed, 1)
            self.started, self.frame_count = time.monotonic(), 0
        self.context['npu_ms'] = round(infer_ms, 1)
        if not self.show and time.monotonic() - self.last_save < 1:
            return
        color = frame.color_bgr.copy()
        center = (color.shape[1]//2, color.shape[0]//2)
        cv2.drawMarker(color, center, (255, 255, 255), cv2.MARKER_CROSS, 24, 2)
        for box in detections:
            cv2.rectangle(color, (box.x1, box.y1), (box.x2, box.y2), (255, 120, 0), 1)
            cv2.putText(color, '{} {:.2f}'.format(box.cls, box.score), (max(0, box.x1), max(18, box.y1-4)),
                        cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 180, 0), 1)
        if bbox is not None:
            cv2.rectangle(color, (bbox.x1, bbox.y1), (bbox.x2, bbox.y2), (0, 255, 0), 2)
            cv2.arrowedLine(color, center, tuple(int(v) for v in bbox.center), (0, 255, 0), 2)
        measured = None if depth is None else depth.depth_m
        lines = ['GRASP {} | YOLO {} fps | NPU {} ms'.format(
                    'DRY RUN' if self.context['dry_run'] else
                    ('READ ONLY' if self.context.get('observe_only') else 'REAL ARM'),
                    self.context.get('yolo_fps', '-'), self.context['npu_ms']),
                 self.context['phase'],
                 'camera depth={}m (not TCP distance)'.format('-' if measured is None else round(measured, 3)),
                 'PWM={}'.format(self.context.get('actual_pwms_000_005', '-')),
                 depth.reason[:85] if depth is not None and not depth.ok else
                 'Near field: stationary bottle + retained target estimate',
                 'Q / Esc: no further moves; an already sent move finishes']
        header = np.zeros((150, color.shape[1], 3), dtype=np.uint8)
        for index, line in enumerate(lines):
            cv2.putText(header, line, (8, 22+23*index), cv2.FONT_HERSHEY_SIMPLEX,
                        .46, (235, 235, 235), 1)
        color = np.concatenate((header, color), axis=0)
        depth_image = draw_depth(frame.depth_m)
        depth_image = cv2.copyMakeBorder(depth_image, color.shape[0]-depth_image.shape[0],
                                        0, 0, 0, cv2.BORDER_CONSTANT, value=(0, 0, 0))
        canvas = np.concatenate((color, depth_image), axis=1)
        if time.monotonic() - self.last_save >= 1:
            cv2.imwrite(str(self.save_dir/'latest_debug.jpg'), canvas)
            self.last_save = time.monotonic()
        if not self.show:
            return
        name = 'Bottle Grasp - RGB and Depth'
        if not self.ready:
            cv2.namedWindow(name, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
            cv2.resizeWindow(name, *self.size)
            self.ready = True
        cv2.imshow(name, canvas)
        key = cv2.waitKey(1) & 255
        visible = cv2.getWindowProperty(name, cv2.WND_PROP_VISIBLE)
        closed = (cv2.getWindowProperty(name, cv2.WND_PROP_AUTOSIZE) < 0
                  if visible < 0 else visible == 0)
        if key in (27, ord('q'), ord('Q')) or closed:
            raise KeyboardInterrupt('operator stopped grasp')

    def status(self, row):
        stage = row.get('demo_stage', 'INIT')
        self.context['phase'] = stage + ': ' + row.get('event', '')
        if 'grasp_point_base' in row:
            self.target = np.array(row['grasp_point_base'], dtype=float)
            self.target_stamp = row['monotonic_time']
        pwms = row.get('actual_pwms') or row.get('readback_pwms')
        if pwms is not None:
            self.context['actual_pwms_000_005'] = list(pwms)
        if self.target is not None and pwms is not None:
            wrist = self.kin.forward_wrist_matrix_from_pwm(pwms[:4])
            tcp = self.frames.base_tcp(wrist, 'closed')[:3, 3]
            gap_mm = float(np.linalg.norm(self.target-tcp))*1000
            age = time.monotonic()-self.target_stamp
            label = 'DEPTH LOCK' if age < .25 else 'TARGET ESTIMATE'
            self.context['phase'] = '{} | {} estimated TCP gap {:.1f}mm | lock age {:.1f}s'.format(stage, label, gap_mm, age)
            print('GRASP_DISTANCE ' + json.dumps(dict(stage=stage, tcp_gap_mm=round(gap_mm, 1),
                source=label, gap_is_estimate=True, depth_lock_age_s=round(age, 2))), flush=True)


class PreviewLogger(JsonlGraspLogger):
    def __init__(self, path, preview):
        super().__init__(path)
        self.records = deque(maxlen=256)
        self.preview = preview

    def log(self, row):
        super().log(row)
        self.preview.status(row)


class GraspSerialAdapter(SerialServoArmAdapter):
    """Keep slow pregrasp, but give its small yaw move a usable duration."""
    def __init__(self, *args, gripper_open_pwm=1112, **kwargs):
        super().__init__(*args, **kwargs)
        self.gripper_open_pwm = int(gripper_open_pwm)
        self.pregrasp_snapshot = None

    def read_required_pwms(self, *args, **kwargs):
        snapshot = super().read_required_pwms(*args, **kwargs)
        if set(snapshot.pwms) == set(range(6)):
            self.pregrasp_snapshot = snapshot
        return snapshot

    def pack_partial_pwm_command(self, assignments, duration_ms=1000):
        normalized = self._normalize_assignments(assignments)
        command = super().pack_partial_pwm_command(normalized, duration_ms)
        if (int(duration_ms) != 5000 or set(normalized) != set(range(6))
                or normalized[5] != self.gripper_open_pwm):
            return command
        snapshot = self.pregrasp_snapshot
        age = float('inf') if snapshot is None else time.monotonic()-snapshot.monotonic_timestamp
        if not np.isfinite(age) or not -.01 <= age <= 1.:
            raise ValueError('pregrasp requires a fresh complete PRAD snapshot')
        delta = abs(normalized[0]-snapshot.pwms[0])
        if not 0 < delta <= 60:
            return command
        # The 26-PWM / 5000-ms yaw move stayed short on this installation;
        # the same endpoint reached PRAD with one authorised 400-ms probe.
        # Change only yaw timing. Keep every other axis at the original 5 s,
        # all endpoints unchanged, and the existing TCP arrival gate intact.
        yaw_ms = max(100, min(400, 20*int(delta/1.05)))
        return command.replace('#000P{:04d}T5000!'.format(normalized[0]),
                               '#000P{:04d}T{:04d}!'.format(normalized[0], yaw_ms))


class PreviewArm(ArmMotion):
    """One serial operation with grasp-specific TCP arrival verification."""
    def __init__(self, *args, frames=None, arrival_tolerance_m=.005,
                 arrival_angle_tolerance_deg=2., **kwargs):
        super().__init__(*args, **kwargs)
        self.frames = frames
        self.arrival_tolerance_m = float(arrival_tolerance_m)
        self.arrival_angle_tolerance_deg = float(arrival_angle_tolerance_deg)
        self.pump = None
        self.owner = threading.get_ident()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='grasp-serial')

    def _with_preview(self, call, *args, **kwargs):
        if self.pump is None or threading.get_ident() != self.owner:
            return call(*args, **kwargs)
        job = self.worker.submit(call, *args, **kwargs)
        try:
            while not job.done():
                self.pump()
            return job.result()
        finally:
            # Already transmitted motion cannot be cancelled by a host GUI.
            # Finish this finite operation; never enqueue another or send PDST.
            if not job.done():
                job.result()

    def get_actual_pwm_snapshot(self):
        return self._with_preview(super().get_actual_pwm_snapshot)

    def execute_assignments(self, assignments, duration_ms, ik=None):
        result = self._with_preview(super().execute_assignments, assignments, duration_ms, ik=ik)
        if result.ok and ik is not None and self.frames is not None:
            actual = self.frames.base_tcp(self.kin.forward_wrist_matrix_from_pwm(
                result.readback_snapshot.ordered(range(4))), ik.tcp_name)
            expected = np.asarray(ik.tool_matrix)
            position_error = float(np.linalg.norm(actual[:3, 3]-expected[:3, 3]))
            rotation = actual[:3, :3].T @ expected[:3, :3]
            angle_error = float(np.degrees(np.arccos(np.clip((np.trace(rotation)-1)/2, -1., 1.))))
            if (position_error > self.arrival_tolerance_m
                    or angle_error > self.arrival_angle_tolerance_deg):
                return replace(result, ok=False, reason=(
                    'TCP arrival error {:.1f} mm / {:.1f} deg exceeds {:.1f} mm / {:.1f} deg; '
                    'hold without resend; PRAD={}'.format(position_error*1000, angle_error,
                        self.arrival_tolerance_m*1000, self.arrival_angle_tolerance_deg,
                        list(result.readback_snapshot.ordered()))))
        return result

    def finish(self):
        self.worker.shutdown(wait=True)


class GraspTrackingSource(LiveObservationSource):
    """The finished tracker, sharing the grasp camera, detector and window."""
    def __init__(self, vision, config, preview):
        tracker = TargetTracker.from_config(config['target_tracker'],
            max_observation_age_s=config['closed_loop']['stale_frame_timeout_s'])
        super().__init__(vision.source, vision.detector, tracker, config, vision.confidence)
        self.preview, self.last_observation = preview, None

    def next_observation(self, *args, **kwargs):
        self.last_observation = super().next_observation(*args, **kwargs)
        return self.last_observation

    def _save_debug(self, frame, detections, tracking, depth):
        self.preview.context.update(self.debug_context)
        self.preview.context['phase'] = 'TRACK_LOCATE: ' + self.debug_context.get('phase', tracking.status.value)
        self.preview.observe(frame, detections,
            tracking.bbox if tracking.motion_allowed else None, depth,
            self.debug_context.get('npu_ms', 0.))


class CenteringReady:
    """Stop following only after the old controller accepts stable alignment."""
    def __init__(self, live, stable_frames, dead_zone_px):
        self.live, self.stable_frames, self.dead_zone = live, stable_frames, dead_zone_px
        self.owner, self.ready = threading.get_ident(), False
        self.iteration, self.hits, self.track_id = 0, 0, None

    def is_set(self):
        if self.ready or threading.get_ident() != self.owner:
            return self.ready
        observation, context = self.live.last_observation, self.live.debug_context
        if observation is None:
            return False
        box = observation.bbox
        height, width = observation.image_shape_hw
        valid = (self.live.tracker.last_result.motion_allowed and box is not None
            and observation.track_id is not None
            and 0 <= time.monotonic()-observation.acquired_monotonic <= .25
            and abs(box.center[0]-width/2) <= self.dead_zone
            and abs(box.center[1]-height/2) <= self.dead_zone
            and context.get('phase') == 'ALIGNED - continue following'
            and context.get('motion_held') is False)
        if not valid:
            self.hits = 0
            return False
        iteration = context.get('iterations', 0)
        if iteration == self.iteration:
            return False  # The old loop/IO thread can poll this several times per frame.
        self.iteration = iteration
        if observation.track_id != self.track_id:
            self.track_id, self.hits = observation.track_id, 0
        self.hits += 1
        self.ready = self.hits >= self.stable_frames
        return self.ready


class TrackingBottleGraspDemo(BottleGraspDemo):
    """Track -> same-bottle fresh depth -> unchanged old approach/close flow."""
    def __init__(self, *args, tracking_live, **kwargs):
        super().__init__(*args, **kwargs)
        self.tracking_live, self.handover_guard = tracking_live, None

    def _center(self):
        self.stage = 'TRACK_LOCATE'
        live = self.tracking_live
        ready = CenteringReady(live, int(self.config['visual_centering']['stable_frames']),
                              float(self.config['visual_centering']['dead_zone_px']))
        machine = DynamicGraspStateMachine(self.arm, self.frames, self.config,
                                           logger=self.logger, allow_motion=True)
        self._log('tracking_started', control_rate_hz=14,
                  max_pwm_step=self.config['visual_centering']['max_pwm_step'],
                  pitch_pwm_per_px=self.config['visual_centering']['pitch_pwm_per_px'])
        pump, self.arm.pump = self.arm.pump, None
        try:
            outcome = run_visual_tracking(live, self.arm, machine, self.config,
                self.demo.centering_timeout_s, stop_event=ready,
                dry_run=self.arm.adapter.dry_run, auto_reacquire=True,
                async_io=True, streaming=True, control_rate_hz=14.)
        finally:
            self.arm.pump = pump
        if not outcome.ok or not ready.ready:
            raise BottleDemoStop('tracking did not reach stable alignment: ' + outcome.reason)
        # run_visual_tracking has joined its IO worker and verified the final
        # interpolation. Never reuse an in-motion image as the depth lock.
        self.last_motion_end = time.monotonic()
        self.handover_guard = RGBIdentityGuard(self.demo.target_class_aliases,
            self.demo.rgb_max_center_jump_px, self.demo.rgb_max_size_ratio,
            live.last_observation.bbox)
        self._log('tracking_handover', track_id=ready.track_id,
                  bbox=asdict(live.last_observation.bbox), stable_frames=ready.hits)

    def _move_pregrasp(self, lock):
        if self.handover_guard is None:
            raise BottleDemoStop('no tracked bottle for pregrasp')
        # A close-up of the already locked bottle can be classified as cup.
        # Initial selection and far-depth acquisition still require bottle.
        self.handover_guard.aliases = ('bottle', 'cup')
        super()._move_pregrasp(lock)

    def _reacquire_after_pregrasp(self, previous):
        lock, guard, sample = super()._reacquire_after_pregrasp(previous)
        guard.aliases = self.handover_guard.aliases
        self.handover_guard = guard
        return lock, guard, sample

    def _snapshot_then_initial_sample(self):
        if self.handover_guard is None:
            raise BottleDemoStop('no tracked bottle for depth acquisition')
        snapshot = self._snapshot()
        barrier = max(snapshot.monotonic_timestamp, self.last_motion_end)
        required = int(self.demo.detection_stable_frames)
        aligned_frames = 0
        far = self.stage == 'FAR_DEPTH_LOCK'
        # A transient YOLO box shift after tracking is not a motion failure.
        # Hold the arm and wait for consecutive fresh aligned frames of the
        # same identity. Persistent misalignment still stops before approach.
        for attempt in range(max(12, required) if far else required):
            if far and attempt:
                snapshot = self._snapshot()
                barrier = max(barrier, snapshot.monotonic_timestamp)
            sample = self.vision.read_guarded(barrier, self.handover_guard)
            aligned = True
            if far:
                height, width = sample.frame.color_bgr.shape[:2]
                zone = float(self.config['visual_centering']['dead_zone_px'])
                error = (sample.bbox.center[0]-width/2, sample.bbox.center[1]-height/2)
                aligned = max(abs(value) for value in error) <= zone
                if not aligned:
                    self._log('handover_wait_alignment', error_px=error,
                              bbox=asdict(sample.bbox), observation_attempt=attempt+1,
                              real_motion_sent=False)
            aligned_frames = aligned_frames+1 if aligned else 0
            if aligned_frames >= required:
                return snapshot, sample
            barrier = sample.frame.monotonic_timestamp
        raise BottleDemoStop('tracked bottle remained out of alignment before depth lock')


def read_preview(vision, after, last_bbox, guard=None):
    if guard is None:
        if last_bbox is None:
            return vision.read_initial(after)
        demo = vision.demo
        guard = RGBIdentityGuard(demo.target_class_aliases, demo.rgb_max_center_jump_px,
                                 demo.rgb_max_size_ratio, last_bbox)
    # Update the same identity guard during the move, so reacquisition compares
    # adjacent frames rather than the much smaller pre-move detection box.
    return vision.read_guarded(after, guard)


def runtime_config(config):
    # Only this grasp process uses these overrides; the tracking files/config stay frozen.
    config = json.loads(json.dumps(config))
    config['demo_grasp']['target_class_aliases'] = ['bottle']
    # _target_lock projects the bbox centre. Use depth from the same region;
    # cap depth belongs to a different ray on this tilted camera installation.
    config['depth_observation']['sample_pixel_y_ratio'] = 0.5
    # RGB retention after a 15 mm test lift is only a candidate attachment.
    # Do not turn that into permission for the legacy additional full lift.
    config['demo_grasp']['full_lift_enabled'] = False
    center = config['visual_centering']
    center.update(dead_zone_px=18., max_pwm_step=60, duration_ms=100, interval_s=0.)
    center['yaw_pwm_per_px'] *= 2
    center['pitch_pwm_per_px'] *= 2
    config['target_tracker'].update(target_class='bottle', stable_frames=2,
        recovery_stable_frames=1, use_depth_association=False)
    return config


def main(argv=None, controller_type=TrackingBottleGraspDemo,
         max_stages=('center', 'pregrasp', 'approach', 'close', 'lift'),
         vision_type=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(ROOT/'config/arm_grasp_default.json'))
    parser.add_argument('--max_stage', choices=max_stages, default='approach')
    parser.add_argument('--test_close_pwm', type=int, default=None,
                        help='explicit trial of the configured close candidate; close-and-hold only')
    parser.add_argument('--dry_run', type=str2bool, default=True)
    parser.add_argument('--enable_arm', action='store_true')
    parser.add_argument('--check_config', action='store_true')
    parser.add_argument('--observe_only', action='store_true', help='only camera and PRAD; never send motion')
    parser.add_argument('--max_observations', type=int, default=0, help='observe-only: 0 runs until Q')
    parser.add_argument('--save_dir', default='')
    parser.add_argument('--serial_port', default='/dev/ttyUSB0')
    parser.add_argument('--no_show', action='store_true')
    parser.add_argument('--window_width', type=int, default=960)
    parser.add_argument('--window_height', type=int, default=520)
    args = parser.parse_args(argv)
    if args.window_width < 320 or args.window_height < 240:
        raise ValueError('window must be at least 320 x 240')
    if args.max_observations < 0:
        raise ValueError('max_observations must be non-negative')
    if args.test_close_pwm is not None and (args.max_stage != 'close' or args.observe_only):
        raise ValueError('--test_close_pwm requires --max_stage close without --observe_only')
    config = runtime_config(json.loads(Path(args.config).expanduser().read_text(encoding='utf-8')))
    demo = BottleDemoConfig.from_mapping(config['demo_grasp'])
    frames = FrameTransforms.from_config(config, require_calibrated=True)
    kin = OfficialArmKinematics.from_config(config['kinematics'], config['joint_pwm_calibration'])
    if not args.dry_run:
        if not args.enable_arm and not args.observe_only:
            raise ValueError('real motion requires --enable_arm')
        from bottle_grasp_demo import require_real_calibration
        require_real_calibration(config, frames)
        if args.max_stage in ('close', 'lift') and not args.observe_only:
            require_safe_close(config, test_close_pwm=args.test_close_pwm)
    if args.test_close_pwm is not None:
        require_safe_close(config, test_close_pwm=args.test_close_pwm)
        print('EXPERIMENTAL_CLOSE ' + json.dumps(dict(pwm=args.test_close_pwm,
              calibration_changed=False, lift_allowed=False)), flush=True)
    if args.check_config:
        print('CONFIG_OK ' + json.dumps(dict(dry_run=args.dry_run, max_stage=args.max_stage,
            safe_close_ready=bool(config['grasp'].get('gripper_close_calibrated', False)),
            near_depth_policy='retained base target + RGB guard', hardware_opened=False)))
        return 0
    if cv2 is None:
        raise RuntimeError('OpenCV is required')
    from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector
    rs, serial = config['realsense'], config['serial']
    initial = list(serial['initial_dry_run_pwms'])
    initial[5] = demo.gripper_open_pwm
    adapter = GraspSerialAdapter(port=args.serial_port, baudrate=serial['baudrate'],
        gripper_open_pwm=demo.gripper_open_pwm,
        dry_run=args.dry_run, initial_pwms=initial, readback_retries=serial['readback_retries'],
        readback_timeout_s=serial['readback_timeout_s'], readback_tolerance_pwm=serial['readback_tolerance_pwm'],
        motion_settle_s=serial['motion_settle_s'])
    arm = PreviewArm(adapter, kin, wrist_fixed_pwm=demo.wrist_fixed_pwm,
                     servo_pwm_limits=config['grasp']['servo_pwm_limits'], frames=frames,
                     arrival_tolerance_m=demo.near_final_tolerance_m,
                     arrival_angle_tolerance_deg=config['closed_loop']['final_tool_pitch_tolerance_deg'])
    run = Path(args.save_dir).expanduser() if args.save_dir else Path.home()/('rk3588_ai/debug_logs/grasp-'+time.strftime('%Y%m%d-%H%M%S'))
    run.mkdir(parents=True, exist_ok=True)
    preview = Preview(config, frames, run, show=not args.no_show, size=(args.window_width, args.window_height))
    preview.kin = kin
    preview.context['dry_run'] = args.dry_run
    preview.context['observe_only'] = args.observe_only
    logger = PreviewLogger(str(run/'events.jsonl'), preview)
    camera = D435Source(rs['width'], rs['height'], rs['fps'], serial_number=rs.get('serial_number') or None)
    detector = RknnYolo11Detector(str(Path.home()/'rk3588_ai/models/official_yolo11.rknn'),
        str(Path.home()/'rk3588_ai/rknn_model_zoo/examples/yolo11/python'), target='rk3588',
        object_threshold=config['runtime']['confidence'])
    vision = (vision_type or BottleDemoVision)(camera, detector, config, demo, config['runtime']['confidence'],
                             observer=preview.observe, require_complete_bbox=True)
    options = dict(max_stage=args.max_stage, prepare_pose=False, acquisition_scan=False,
                   depth_lock_frames=5, preflight_profile=True, test_close_pwm=args.test_close_pwm)
    if args.observe_only:
        controller = BottleGraspDemo(arm, frames, config, vision, logger, **options)
    else:
        live = GraspTrackingSource(vision, config, preview)
        controller = controller_type(arm, frames, config, vision, logger,
                                     tracking_live=live, **options)
    def pump():
        try:
            read_preview(vision, preview.last_capture, preview.last_bbox,
                         getattr(controller, 'handover_guard', None))
        except BottleDemoStop:
            # A preview failure never authorises motion. The controller must
            # reacquire after the completed serial operation with a newer frame.
            preview.context['phase'] = controller.stage + ': waiting for bottle'
    try:
        print('GRASP_LOG_DIR='+str(run), flush=True)
        detector.start()
        camera.start()
        camera.read_fresh_after(time.monotonic(), max_age_s=vision.stale_timeout_s, require_aligned_rgbd=True)
        if not args.dry_run:
            adapter.connect()
        arm.pump = pump
        if args.observe_only:
            controller.stage = 'OBSERVE_ONLY'
            count = 0
            while args.max_observations == 0 or count < args.max_observations:
                try:
                    snapshot = controller._snapshot()
                    controller._log('readonly_pwm', actual_pwms=list(snapshot.ordered()))
                    sample = vision.read_initial(max(snapshot.monotonic_timestamp, controller.last_motion_end))
                    controller._target_lock(snapshot, sample)
                except BottleDemoStop as exc:
                    logger.log(dict(demo_stage=controller.stage, event='DEPTH_UNAVAILABLE', detail=str(exc)))
                count += 1
            print('OBSERVE_COMPLETE motion_commands=0', flush=True)
            return 0
        result = controller.run()
        summary = asdict(result)
        summary['grasp_success_confirmed'] = False
        (run/'summary.json').write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')
        print('GRASP_SUMMARY '+json.dumps(summary), flush=True)
        return 0 if result.ok else 2
    except KeyboardInterrupt:
        logger.log(dict(demo_stage=controller.stage, event='OPERATOR_STOP', automatic_pdst=False))
        return 130
    except Exception as exc:
        logger.log(dict(demo_stage=controller.stage, event='RUNTIME_ERROR', detail=str(exc), traceback=traceback.format_exc()))
        print('GRASP_ERROR '+str(exc), file=sys.stderr, flush=True)
        return 2
    finally:
        for name, close in (('serial worker', arm.finish), ('serial', adapter.close),
                            ('camera', camera.stop), ('NPU', detector.close), ('log', logger.close)):
            try:
                close()
            except Exception as exc:
                print('GRASP_CLEANUP_ERROR {}: {}'.format(name, exc), file=sys.stderr, flush=True)
        if preview.ready:
            try:
                cv2.destroyWindow('Bottle Grasp - RGB and Depth')
            except cv2.error:
                pass  # The operator may already have closed this window.
        print('ARM_HOLD_LAST_POSE automatic_PDST=false', flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
