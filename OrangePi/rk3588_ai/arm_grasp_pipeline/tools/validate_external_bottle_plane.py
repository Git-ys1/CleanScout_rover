#!/usr/bin/env python3
"""Validate known bottle placements using USB/YOLO only; opens no arm serial."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline.usb_camera_source import USBCameraSource
from arm_grasp_pipeline.external_plane_map import capture_timestamp, ExternalPlaneMap
from arm_grasp_pipeline.external_bottle_validation import (PLACEMENTS, bottle_bottom,
    BottleSampleWindow, checked_row, save_validation)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--placement', choices=tuple(PLACEMENTS), required=True)
    parser.add_argument('--plane_profile', default=str(ROOT/'config/external_bottle_plane.json'))
    parser.add_argument('--validation', default=str(ROOT/'config/external_bottle_validation.json'))
    parser.add_argument('--device')
    parser.add_argument('--mount_id', default='external-fixed-v1')
    parser.add_argument('--check_config', action='store_true')
    parser.add_argument('--save_dir', default='')
    args = parser.parse_args(argv)
    profile_path = Path(args.plane_profile).expanduser()
    if not profile_path.is_file():
        raise ValueError('save the measured paper plane first; no camera or arm opened')
    plane_bytes = profile_path.read_bytes()
    profile = json.loads(plane_bytes.decode('utf-8'))
    dependencies = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (
        ROOT/'tools/manual_distance_grasp.py', ROOT/'config/manual_distance_grasp.json',
        ROOT/'config/arm_grasp_default.json')}
    plane = ExternalPlaneMap(profile, profile['camera'], dependencies)
    if args.check_config:
        print('CONFIG_OK '+json.dumps(dict(hardware_opened=False, motion_ready=False,
            live_camera_checked=False, placement=args.placement,
            expected_xy_cm=PLACEMENTS[args.placement], plane_profile=str(profile_path))))
        return 0
    import cv2
    from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector
    reference = cv2.imread(str(profile_path.with_suffix('.reference.jpg')))
    if reference is None or list(reference.shape[:2]) != profile['camera']['shape']:
        raise ValueError('missing or wrong-sized calibration reference image')
    reference_gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    anchors = np.asarray(profile['pixel_corners']+[profile['independent_center_pixel']],
                         np.float32).reshape(-1, 1, 2)
    config = json.loads((ROOT/'config/arm_grasp_default.json').read_text(encoding='utf-8'))
    detector = RknnYolo11Detector(str(ROOT.parent/'models/official_yolo11.rknn'),
        str(ROOT.parent/'rknn_model_zoo/examples/yolo11/python'),
        object_threshold=float(config.get('runtime', {}).get('confidence', .25)))
    source = USBCameraSource(args.device)
    stable = BottleSampleWindow(plane)
    run = Path(args.save_dir).expanduser() if args.save_dir else ROOT.parent/'debug_logs'/(
        'external-plane-validate-'+time.strftime('%Y%m%d-%H%M%S'))
    run.mkdir(parents=True, exist_ok=False)
    window = 'USB bottle placement check / READONLY / no arm'
    summary = dict(ok=False, readonly=True, serial_opened=False, motion_commands=0,
                   motion_ready=False, placement=args.placement)
    previous_stamp = None
    shape = None
    frames = 0
    try:
        source.start()
        detector.start()
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(window, 960, 520)
        print('BOTTLE_VALIDATION_LOG_DIR='+str(run), flush=True)
        print('Expected forward/left cm: '+repr(PLACEMENTS[args.placement])+'. '
              'Keep marked paper and camera fixed. S: save stable sample; Q/Esc: exit.', flush=True)
        while True:
            image, arrival = source.read()
            stamp = capture_timestamp(source.cap.get(cv2.CAP_PROP_POS_MSEC), arrival, previous_stamp)
            previous_stamp = stamp
            identity = dict(vid=source.device.vid, pid=source.device.pid,
                usb_path=source.device.usb_path, shape=list(image.shape[:2]), mount_id=args.mount_id)
            if identity != profile['camera']:
                raise ValueError('live camera identity/size/mount differs from plane profile')
            if shape is None:
                shape = image.shape
                cv2.imwrite(str(run/'sample.jpg'), image)
            if image.shape != shape:
                raise ValueError('image dimensions changed during validation')
            boxes, infer_ms = detector.infer(image)
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            tracked, ok, error = cv2.calcOpticalFlowPyrLK(reference_gray, gray, anchors, None,
                                                       winSize=(21, 21), maxLevel=2)
            reference_ok = (tracked is not None and ok is not None and error is not None and
                np.isfinite(tracked).all() and np.isfinite(error).all() and np.all(ok) and
                float(np.max(error)) <= 20 and
                float(np.max(np.linalg.norm(tracked-anchors, axis=2))) <= 2.)
            ready = False
            pixel = None
            status = 'Waiting for bottle'
            try:
                if not reference_ok:
                    raise ValueError('paper/camera reference changed or hidden; no sample')
                box, pixel = bottle_bottom(boxes, image.shape)
                ready = stable.add(stamp, pixel, box)
                if ready:
                    evidence = stable.evidence()
                    row = checked_row(args.placement, evidence, plane)
                    status = 'CHECK PASSED / error %.2f cm / S: save (no motion)' % row['error_cm']
                else:
                    estimate = plane.estimate(pixel)
                    status = 'Wait 1.5s: forward %.2f / left %.2f cm' % (
                        estimate.forward_from_near_cm, estimate.left_cm)
            except ValueError as exc:
                status = str(exc)
                if not ready:
                    stable.reset()
                ready = False
            if not 0 <= time.monotonic()-stamp <= .35:
                status = 'Stale capture: no sample'
                stable.reset()
                ready = False
            display = image.copy()
            for candidate in boxes:
                if candidate.cls == 'bottle':
                    cv2.rectangle(display, (candidate.x1, candidate.y1),
                                  (candidate.x2, candidate.y2), (0, 180, 255), 2)
            if pixel is not None:
                cv2.circle(display, tuple(np.rint(pixel).astype(int)), 5, (0, 255, 0), 2)
            cv2.putText(display, status[:100], (8, 25), cv2.FONT_HERSHEY_SIMPLEX,
                        .43, (0, 255, 255), 1)
            cv2.putText(display, '%s | USB 1908:2310 | %.1f ms | READONLY | Q/Esc: exit' % (
                args.placement, infer_ms), (8, image.shape[0]-10), cv2.FONT_HERSHEY_SIMPLEX,
                .42, (0, 255, 255), 1)
            cv2.imshow(window, display)
            frames += 1
            key = cv2.waitKey(1) & 0xff
            visible = cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE)
            closed = (cv2.getWindowProperty(window, cv2.WND_PROP_AUTOSIZE) < 0
                      if visible < 0 else visible == 0)
            if key in (27, ord('q'), ord('Q')) or closed:
                summary['reason'] = 'operator_stop'
                return 130
            if key in (ord('s'), ord('S')) and ready:
                if not 0 <= time.monotonic()-stamp <= .35:
                    stable.reset()
                    continue
                complete = save_validation(Path(args.validation).expanduser(), args.placement,
                    evidence, plane_bytes, plane, identity, dependencies)
                cv2.imwrite(str(run/'validated-bottle.jpg'), image)
                summary.update(ok=True, bottle_validation_complete=complete,
                               evidence=row, validation_path=args.validation)
                print('BOTTLE_PLACEMENT_SAVED '+json.dumps(summary, ensure_ascii=False), flush=True)
                return 0
    except KeyboardInterrupt:
        summary['reason'] = 'operator_stop'
        return 130
    except Exception as exc:
        summary['reason'] = str(exc)
        raise
    finally:
        source.stop()
        detector.close()
        cv2.destroyAllWindows()
        summary['frames'] = frames
        (run/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError) as exc:
        print('BOTTLE_PLANE_CHECK_ERROR '+str(exc), file=sys.stderr)
        raise SystemExit(2)
