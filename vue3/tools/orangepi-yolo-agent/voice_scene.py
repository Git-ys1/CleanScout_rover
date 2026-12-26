"""Share the current preview observation with local voice clients."""
import json
import os
import subprocess
import time
from pathlib import Path

from item_memory import ALIASES, ZONES

ROOT = Path(__file__).resolve().parent
SCENE = ROOT / 'run' / 'voice-scene.json'
LABELS = {value: key for key, value in reversed(list(ALIASES.items()))}
LABELS.update(person='人', chair='椅子', **{'dining table': '桌子', 'tv': '显示器',
              'bench': '长椅', 'potted plant': '盆栽', 'book': '书', 'bottle': '瓶子'})

# The standalone tools open the D435 themselves, after checking the arm pose.
# Match their executable/script argument, never grep commands or the voice worker.
CAMERA_PROGRAMS = {
    b'run_depth_preset_grasp.sh', b'run_visual_manual_grasp.sh', b'visual_manual_grasp.py',
    b'run_bottle_tracking.sh', b'd435_yolo_grasp.py', b'yolo_arm_track.py',
    b'run_bottle_grasp.sh', b'bottle_depth_grasp.py', b'bottle_grasp_demo.py',
    b'run_bottle_cartesian_grasp.sh', b'bottle_cartesian_grasp.py',
    b'external_visual_grasp.py', b'd435_near_bottle_preview.py', b'external_bottle_preview.py',
    b'calibrate_external_plane.py', b'validate_external_bottle_plane.py', b'realsense-viewer',
}


def camera_owner(proc='/proc'):
    with os.scandir(proc) as processes:
        for process in processes:
            if not process.name.isdigit():
                continue
            try:
                with open(process.path + '/cmdline', 'rb') as cmd:
                    args = cmd.read(512).split(b'\0')
            except OSError:
                continue  # Process exited or is not visible to the Agent.
            program = os.path.basename(args[0])
            if program.startswith(b'python') or program in (b'bash', b'sh', b'dash'):
                for arg in args[1:]:
                    if arg in (b'-c', b'-m'):
                        break
                    if not arg.startswith(b'-'):
                        program = os.path.basename(arg)
                        break
            if program in CAMERA_PROGRAMS and b'--check_config' not in args:
                return program.decode('ascii')
    return None


def preview_frames(make_camera, running):
    """Yield the USB device to the standalone tool, then open a fresh pipeline."""
    while running():
        owner = camera_owner()
        if owner:
            print('YOLO_PREVIEW_WAIT owner=' + owner, flush=True)
            while running() and camera_owner():
                time.sleep(.25)
            time.sleep(.3)  # Allow USB teardown and recheck before reopening.
            continue
        camera = make_camera()
        camera.start()
        try:
            print('YOLO_PREVIEW_READY camera=D435 serial=DISABLED motion=DISABLED max_fps=5', flush=True)
            while running() and not camera_owner():
                yield camera.read()
        finally:
            camera.stop()
            del camera


def publish(frame, detections, depth_config, path=SCENE):
    from arm_grasp_pipeline.target_depth import observe_depth_from_frame
    from arm_grasp_pipeline.geometry import depth_pixel_to_camera

    height, width = frame.color_bgr.shape[:2]
    boxes = [dict(label=b.cls, score=float(b.score), xy=[int(b.x1), int(b.y1), int(b.x2), int(b.y2)])
             for b in detections]
    bottles = [b for b in detections if b.cls == 'bottle']
    point = None
    if len(bottles) == 1 and bottles[0].score >= .45 and frame.depth_aligned_to_color:
        try:
            depth = observe_depth_from_frame(frame, bottles[0], depth_config)
            if depth.ok and depth.depth_m >= .17:
                point = depth_pixel_to_camera(depth.pixel_xy, depth.depth_m, frame.intrinsics_for_detection).tolist()
        except (RuntimeError, ValueError):
            pass  # Keep RGB labels available when aligned depth is unusable.
    observation = dict(stamp=frame.monotonic_timestamp, wall=time.time(), width=width, height=height,
                       cx=frame.intrinsics_for_detection.cx, boxes=boxes, bottle_point=point)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(observation, allow_nan=False), encoding='utf-8')
    temp.replace(path)


def current(max_age=2., path=SCENE):
    row = json.loads(path.read_text(encoding='utf-8'))
    if not (0 <= time.monotonic() - row['stamp'] <= max_age and
            0 <= time.time() - row['wall'] <= max_age):
        raise ValueError('相机画面未更新')
    return row


def ensure_preview(wait_ready=True):
    """Cold-start only the Agent's read-only preview when a user explicitly asks to look."""
    try:
        current()
        return
    except (OSError, ValueError, TypeError, KeyError):
        pass
    script = ROOT/'start_yolo_preview.sh'
    if not script.is_file():
        return
    import fcntl
    with (ROOT/'run/voice-camera.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not camera_owner():
            args = ['bash', str(script)] + ([] if wait_ready else ['--no-wait'])
            subprocess.run(args, cwd=str(ROOT), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)


def describe():
    try:
        ensure_preview()
        row = current()
        labels = {}
        for box in sorted(row['boxes'], key=lambda item: item['score'], reverse=True):
            if box['score'] < .45:
                continue
            x1, y1, x2, y2 = box['xy']
            col = min(2, max(0, int((x1+x2)*1.5/row['width'])))
            line = min(2, max(0, int((y1+y2)*1.5/row['height'])))
            labels.setdefault(box['label'], ZONES[3*line+col])
        objects = [zone + '有' + LABELS.get(name, name) for name, zone in list(labels.items())[:5]]
        return '我看到' + '，'.join(objects) + '。' if objects else '相机有新画面，这一帧我还没认出明确的物品。'
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, ImportError):
        return '我现在没有读到新画面，等相机预览恢复后再问我吧。'
