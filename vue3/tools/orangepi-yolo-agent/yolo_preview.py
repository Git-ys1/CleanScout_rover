"""Read-only D435 + existing RKNN detector preview. No serial or motion imports."""
import json
import signal
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROVER = Path('/home/orangepi/rk3588_ai')
sys.path.insert(0, str(ROVER))
import cv2
from item_memory import ItemMemory, detection_records
import voice_scene
from photo_capture import handle_frame
from hand_scene import Publisher
from arm_grasp_pipeline.realsense_source import D435Source
from arm_grasp_pipeline.rknn_yolo_detector import RknnYolo11Detector


def main():
    cv2.setNumThreads(2)
    output = ROOT / 'data/yolo'
    output.mkdir(parents=True, exist_ok=True)
    detector = RknnYolo11Detector(str(ROVER/'models/official_yolo11.rknn'),
                                str(ROVER/'rknn_model_zoo/examples/yolo11/python'), object_threshold=0.35)
    running = True
    def stop(*_):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    sequence = 0
    photo_samples = []
    hands = Publisher()
    memory = None
    last_sighting = 0
    try:
        cfg = json.loads((ROVER/'arm_grasp_pipeline/config/arm_grasp_default.json').read_text())
        depth_config = dict(cfg['depth_observation'])
        depth_config['min_depth_m'] = max(.17, depth_config.get('min_depth_m', .17))
        voice_scene.SCENE.parent.mkdir(exist_ok=True)
    except (OSError, ValueError, KeyError, TypeError):
        depth_config = None
    frames = voice_scene.preview_frames(D435Source, lambda: running)
    try:
        detector.start()
        for frame in frames:
            started = time.monotonic()
            captured_at = time.time()
            palm = hands.frame(frame)
            try:
                if sequence >= 3:  # Let auto-exposure settle on a cold start.
                    handle_frame(frame, photo_samples)
            except Exception as exc:
                # A cancelled request or photo error must not stop the live stream.
                photo_samples.clear()
                print('Photo unavailable:', type(exc).__name__, flush=True)
            detections, elapsed = detector.infer(frame.color_bgr)
            image = frame.color_bgr.copy()
            if palm and not palm['reason']:
                h,w = image.shape[:2]
                center = round(w*palm['x']), round(h*palm['y'])
                color = (0,190,255) if palm['view_only'] else (245,215,0)
                label = 'PALM %.2f m' % palm['z']
                if palm['view_only']:
                    label += ' | VIEW ONLY'
                cv2.circle(image, center, max(8,round(palm['size']*max(h,w)/2)), color, 2)
                cv2.putText(image, label, (14,h-18), cv2.FONT_HERSHEY_SIMPLEX,.65,color,2)
            for box in detections:
                cv2.rectangle(image, (box.x1, box.y1), (box.x2, box.y2), (0, 220, 100), 2)
                cv2.putText(image, '{} {:.0%}'.format(box.cls, box.score), (max(0,box.x1), max(18,box.y1-6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 240, 130), 2)
            cv2.putText(image, 'YOLO11 | {:.0f} ms | LIVE PREVIEW - NO ARM'.format(elapsed),
                        (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 240, 150), 1)
            ok, jpeg = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if not ok: raise RuntimeError('JPEG encoding failed')
            temp = output/'latest_debug.jpg.tmp'
            image_bytes = jpeg.tobytes()
            temp.write_bytes(image_bytes)
            temp.replace(output/'latest_debug.jpg')
            if depth_config is not None:
                try:
                    voice_scene.publish(frame, detections, depth_config)
                except (OSError, ValueError, RuntimeError, ImportError) as error:
                    if sequence % 50 == 0:
                        print('Voice scene unavailable: {}'.format(error), flush=True)
            if detections and started - last_sighting >= 3:
                last_sighting = started
                height, width = image.shape[:2]
                records = list(detection_records(detections, width, height))
                if records:
                    try:
                        if memory is None:
                            memory = ItemMemory()
                        memory.save('', records, captured_at, image_bytes)
                    except (OSError, sqlite3.Error) as error:
                        print('Item memory unavailable: {}'.format(error), flush=True)
            sequence += 1
            if sequence % 50 == 1:
                print(json.dumps({'frame': sequence, 'objects': len(detections), 'infer_ms': round(elapsed,1)}), flush=True)
            del frame
            time.sleep(max(0, (.15 if palm else .2) - (time.monotonic()-started)))
    finally:
        frames.close()
        detector.close()

if __name__ == '__main__': main()
