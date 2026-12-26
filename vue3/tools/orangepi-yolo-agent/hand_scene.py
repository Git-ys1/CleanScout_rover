"""On-demand palm detection for the shared read-only D435 preview. No actuator imports."""
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUEST = ROOT/'run/hand-request.json'
FRAME = ROOT/'run/hand-frame.json'
MODEL = 'palm_detection_full_inf_post_192x192.onnx'
MIN_DEPTH = .30
MAX_DEPTH = 1.00
MIN_FOLLOW_DEPTH = .65
MAX_PALM_SIZE = .42
MAX_NEAR_SIZE = .55
MAX_AGE = .36


def write(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, allow_nan=False), encoding='utf8')
    tmp.replace(path)


class PalmDetector:
    def __init__(self):
        runtime = str(ROOT/'hand_runtime')
        if runtime not in sys.path:
            sys.path.insert(0, runtime)
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(ROOT/MODEL), options, providers=['CPUExecutionProvider'])
        self.input = self.session.get_inputs()[0].name

    def boxes(self, image):
        import cv2
        import numpy as np
        h, w = image.shape[:2]
        scale = 192 / max(h, w)
        a, b = round(w*scale), round(h*scale)
        x, y = (192-a)//2, (192-b)//2
        buf = np.zeros((192,192,3), np.uint8)
        buf[y:y+b,x:x+a] = cv2.resize(image, (a,b))[:,:,::-1]
        tensor = np.ascontiguousarray(buf.transpose(2,0,1)[None], dtype=np.float32) / 255.
        return self.session.run(None, {self.input:tensor})[0]

    def detect(self, frame):
        return locate(frame, self.boxes(frame.color_bgr))


def depth_issue(low, depth, high):
    if not (0 < low <= depth <= high and high-low <= .095):
        return 'depth'
    if low < MIN_DEPTH:
        return 'too_close'
    if high > MAX_DEPTH:
        return 'too_far'
    return ''


def locate(frame, boxes):
    """Palm centres use padded-square coordinates, depth uses aligned colour pixels."""
    import numpy as np
    rows = [r for r in boxes if r[0] >= .55]
    if not rows:
        return dict(reason='lost')
    if len(rows) != 1:
        return dict(reason='multiple')
    score, x, y, size, *_ = map(float, rows[0])
    if not all(map(math.isfinite, (x,y,size,score))) or score < .78 or not .035 <= size <= MAX_NEAR_SIZE:
        return dict(reason='uncertain')
    h, w = frame.color_bgr.shape[:2]
    side = max(w,h)
    x, y = x*side-(side-w)/2, y*side-(side-h)/2
    half = size*side/2
    if not (half < x < w-half and half < y < h-half):
        return dict(reason='edge')
    if not frame.depth_aligned_to_color or frame.depth_m.shape != (h,w):
        return dict(reason='depth')
    r = max(3, int(half*.40))
    u, v = round(x), round(y)
    z = frame.depth_m[v-r:v+r+1,u-r:u+r+1]
    valid = z[np.isfinite(z) & (z > 0)]
    if valid.size < .78*z.size:
        return dict(reason='depth')
    # Remove float32 conversion noise at the exact millimetre boundaries.
    low, depth, high = (round(float(v), 6) for v in np.percentile(valid, [5,50,95]))
    issue = depth_issue(low, depth, high)
    if issue:
        return dict(reason=issue)
    if size > MAX_PALM_SIZE and low >= MIN_FOLLOW_DEPTH:
        return dict(reason='uncertain')
    return dict(reason='', x=x/w, y=y/h, z=depth, low=low, high=high, size=size, score=score,
                view_only=low < MIN_FOLLOW_DEPTH)


class Publisher:
    def __init__(self):
        self.session = None
        self.detector = None
        self.seq = 0
        self.view_only = False

    def frame(self, frame):
        """No inference outside a bounded session. Only hand geometry leaves this process."""
        if not REQUEST.is_file():
            self.session = None
            return None
        try:
            job = json.loads(REQUEST.read_text())
            now = time.monotonic()
            if not 0 <= now-job['start'] < 65 or frame.monotonic_timestamp < job['start']:
                return None
            if self.session != job['id']:
                self.session, self.seq = job['id'], 0
                self.view_only = False
            if self.detector is None:
                self.detector = PalmDetector()
            sample = self.detector.detect(frame)
            if not sample['reason']:
                # Moving away again must not silently re-arm this session.
                self.view_only = self.view_only or sample['view_only']
                sample['view_only'] = self.view_only
            self.seq += 1
            sample.update(id=self.session, seq=self.seq, stamp=frame.monotonic_timestamp,
                          number=frame.frame_number)
            write(FRAME, sample)
            return sample
        except Exception as exc:
            # A failed inference must invalidate the old position even if the next frame is good.
            self.seq += 1
            print('Palm detection unavailable:',type(exc).__name__,flush=True)
            if self.session:
                try:
                    write(FRAME,dict(id=self.session,seq=self.seq,reason='fault',stamp=time.monotonic()))
                except OSError:
                    pass
            return None
