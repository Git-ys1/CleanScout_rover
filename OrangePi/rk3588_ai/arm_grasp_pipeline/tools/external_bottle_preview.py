#!/usr/bin/env python3
"""Read-only external USB camera + existing YOLO11; opens no arm serial port."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
import math
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
from arm_grasp_pipeline.usb_camera_source import enumerate_usb_nodes, USBCameraSource


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true', help='只枚举，不采图或加载模型')
    parser.add_argument('--device', help='已核对的设备路径；仍须匹配 1908:2310')
    parser.add_argument('--duration', type=float, default=30., help='实测采集秒数，0 为持续预览')
    parser.add_argument('--no_window', action='store_true')
    parser.add_argument('--save_dir', default='')
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or args.duration < 0:
        raise ValueError('duration must be finite and nonnegative')
    if args.list:
        print(json.dumps([asdict(d) for d in enumerate_usb_nodes()], ensure_ascii=False, indent=2))
        return 0
    import cv2
    from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector

    source = USBCameraSource(args.device)
    config = json.loads((ROOT/'config/arm_grasp_default.json').read_text(encoding='utf-8'))
    detector = RknnYolo11Detector(str(ROOT.parent/'models/official_yolo11.rknn'),
        str(ROOT.parent/'rknn_model_zoo/examples/yolo11/python'),
        object_threshold=float(config.get('runtime', {}).get('confidence', .25)))
    run = Path(args.save_dir).expanduser() if args.save_dir else ROOT.parent/'debug_logs'/(
        'external-bottle-'+time.strftime('%Y%m%d-%H%M%S'))
    run.mkdir(parents=True, exist_ok=False)
    print('EXTERNAL_BOTTLE_LOG_DIR='+str(run), flush=True)
    summary = dict(ok=False, readonly=True, serial_opened=False, motion_commands=0,
                   automatic_grasp_enabled=False, coordinates_created=False)
    frames = bottle_frames = 0
    first = last = None
    total_inference = 0.
    shape = None
    counts = Counter()
    image = None
    window = 'External USB / YOLO bottle / READONLY'
    inspection_requested = False

    def request_inspection(signum=None, frame=None):
        nonlocal inspection_requested
        inspection_requested = True

    old_inspection_handler = signal.signal(signal.SIGUSR1, request_inspection)
    print('INSPECTION_SIGNAL_READY: S or SIGUSR1 saves a new frame without restarting', flush=True)
    try:
        source.start()
        summary['camera'] = source.metadata
        if shutil.which('v4l2-ctl'):
            formats = subprocess.run(['v4l2-ctl', '--device='+source.device.path,
                                      '--list-formats-ext'], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, timeout=10)
            (run/'supported-formats.txt').write_bytes(formats.stdout)
        detector.start()
        if not args.no_window:
            cv2.namedWindow(window, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(window, 960, 520)
        while True:
            image, arrival = source.read()
            if first is None:
                first = arrival
                shape = image.shape
                if not cv2.imwrite(str(run/'sample.jpg'), image):
                    raise RuntimeError('cannot save real camera sample')
            if image.shape != shape:
                raise RuntimeError('USB image size changed; restart and recheck source')
            last = arrival
            boxes, infer_ms = detector.infer(image)
            total_inference += infer_ms
            bottles = [b for b in boxes if b.cls == 'bottle']
            counts.update(b.cls for b in boxes)
            if bottles:
                if not bottle_frames:
                    cv2.imwrite(str(run/'bottle.jpg'), image)
                    summary['first_bottle'] = asdict(bottles[0])
                bottle_frames += 1
            frames += 1
            if inspection_requested:
                path = run/('inspection-'+str(time.time_ns())+'.jpg')
                if not cv2.imwrite(str(path), image):
                    raise RuntimeError('cannot save requested live sample')
                evidence = dict(path=str(path), read_return_monotonic_s=arrival,
                    saved_monotonic_s=time.monotonic(), frame_index=frames,
                    boxes=[asdict(b) for b in boxes], camera=source.metadata,
                    readonly=True, serial_opened=False, motion_commands=0)
                (run/'latest-inspection.json').write_text(json.dumps(evidence, indent=2)+'\n')
                print('INSPECTION_SAVED '+str(path), flush=True)
                inspection_requested = False
            if not args.no_window:
                display = image.copy()
                for b in bottles:
                    cv2.rectangle(display, (b.x1,b.y1), (b.x2,b.y2), (0,255,0), 2)
                    cv2.putText(display, 'bottle %.2f'%b.score, (max(2,b.x1),max(50,b.y1-5)),
                                cv2.FONT_HERSHEY_SIMPLEX, .5, (0,255,0), 1)
                cv2.putText(display, 'USB 1908:2310 | bottles %d | READONLY | S: sample'%len(bottles),
                            (8,25), cv2.FONT_HERSHEY_SIMPLEX, .45, (0,255,255), 1)
                cv2.imshow(window, display)
                key = cv2.waitKey(1) & 0xff
                if key in (ord('s'), ord('S')):
                    request_inspection()
                if key in (27, ord('q'), ord('Q')):
                    summary['reason'] = 'operator_stop'
                    break
                visible = cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE)
                closed = (cv2.getWindowProperty(window, cv2.WND_PROP_AUTOSIZE) < 0
                          if visible < 0 else visible == 0)
                if closed:
                    summary['reason'] = 'window_closed'
                    break
            if args.duration and last-first >= args.duration:
                summary['ok'] = True
                break
        return 0
    except KeyboardInterrupt:
        summary['reason'] = 'operator_stop'
        return 130
    except Exception as exc:
        summary['reason'] = str(exc)
        print('ERROR '+str(exc), file=sys.stderr, flush=True)
        return 2
    finally:
        signal.signal(signal.SIGUSR1, old_inspection_handler)
        source.stop()
        detector.close()
        if not args.no_window:
            cv2.destroyAllWindows()
        if image is not None:
            cv2.imwrite(str(run/'last.jpg'), image)
        span = last-first if first is not None and last is not None else 0.
        summary.update(valid_frames=frames, bottle_frames=bottle_frames,
            actual_shape=list(shape) if shape is not None else None,
            capture_window_s=span, measured_processing_fps=(frames-1)/span if span else 0.,
            average_inference_ms=total_inference/frames if frames else None,
            class_counts=dict(counts))
        (run/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
        print('SUMMARY '+json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
