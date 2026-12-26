"""Read-only checks of real bottle placements against a measured support plane."""
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from .external_plane_map import inside_quad, project


PLACEMENTS = {'near': (0., 0.), 'middle': (5.25, 0.),
              'far': (10.5, 0.), 'left': (5.25, 5.25)}


def bottle_bottom(boxes, shape):
    """Only an unambiguous bottle with its bottom and both sides in view.

    A cropped cap is allowed: the support-plane anchor is the bottom midpoint,
    not the top of the bottle. An occluded or inaccurate bottom still has to
    pass the independent physical-placement checks; this grants no motion.
    """
    candidates = [b for b in boxes if b.cls == 'bottle' and b.score >= .25]
    if len(candidates) != 1:
        raise ValueError('need one unambiguous bottle')
    box = candidates[0]
    values = (box.x1, box.y1, box.x2, box.y2, box.score)
    h, w = shape[:2]
    if (not all(math.isfinite(v) for v in values) or box.score < .45 or
            box.x1 <= 5 or box.x2 >= w-5 or box.y2 >= h-5 or
            box.y1 < 0 or box.x2-box.x1 < 8 or box.y2-box.y1 < 16):
        raise ValueError('need a clear bottle bottom, both sides and score >= 0.45')
    return box, np.array([(box.x1+box.x2)/2., float(box.y2)])


class BottleSampleWindow:
    def __init__(self, plane):
        self.plane = plane
        self.reset()

    def reset(self):
        self.rows = []

    def add(self, stamp, pixel, box, now=None):
        now = time.monotonic() if now is None else now
        pixel = np.asarray(pixel, float)
        if (not math.isfinite(stamp) or stamp <= 0 or not 0 <= now-stamp <= .35 or
                pixel.shape != (2,) or not np.isfinite(pixel).all() or
                not inside_quad(pixel, self.plane.corners)):
            self.reset()
            return False
        point = project(self.plane.matrix, pixel)
        size = np.array([box.x2-box.x1, box.y2-box.y1], float)
        if not np.isfinite(size).all() or np.any(size <= 0):
            self.reset()
            return False
        if self.rows:
            first = self.rows[0]
            if (not 0 < stamp-self.rows[-1][0] <= .3 or
                    np.linalg.norm(pixel-first[1]) > 2. or
                    np.linalg.norm(point-first[2]) > .4 or
                    np.max(np.abs(size/first[3]-1.)) > .06):
                self.reset()
        self.rows.append((stamp, pixel, point, size))
        if len(self.rows) > 90:
            self.rows.pop(1)  # Retain the first anchor: slow drift cannot slide through.
        return len(self.rows) >= 15 and stamp-self.rows[0][0] >= 1.5

    def evidence(self):
        if len(self.rows) < 15 or self.rows[-1][0]-self.rows[0][0] < 1.5:
            raise ValueError('bottle needs 15 fresh frames spanning 1.5 seconds')
        pixels = np.array([r[1] for r in self.rows])
        pixel = np.median(pixels, axis=0)
        points = np.array([r[2] for r in self.rows])
        point = project(self.plane.matrix, pixel)
        return dict(pixel=pixel.tolist(), plane_xy_cm=point.tolist(),
            valid_frames=len(self.rows), span_s=self.rows[-1][0]-self.rows[0][0],
            capture_stamp_start=self.rows[0][0], capture_stamp_end=self.rows[-1][0],
            max_pixel_jitter=float(np.max(np.linalg.norm(pixels-pixel, axis=1))),
            max_plane_jitter_cm=float(np.max(np.linalg.norm(points-point, axis=1))))


def checked_row(placement, evidence, plane):
    if placement not in PLACEMENTS:
        raise ValueError('unknown physical bottle placement')
    row = dict(evidence)
    expected = np.array(PLACEMENTS[placement])
    pixel = np.asarray(row['pixel'], float)
    point = np.asarray(row['plane_xy_cm'], float)
    start, end = row['capture_stamp_start'], row['capture_stamp_end']
    numbers = [start, end, row['span_s'], row['max_pixel_jitter'],
               row['max_plane_jitter_cm']]
    if (not all(math.isfinite(v) for v in numbers) or start <= 0 or
            end-start < 1.5 or abs(end-start-row['span_s']) > 1e-6 or
            type(row['valid_frames']) is not int or row['valid_frames'] < 15 or
            not 0 <= row['max_pixel_jitter'] <= 2. or
            not 0 <= row['max_plane_jitter_cm'] <= .4 or
            pixel.shape != (2,) or point.shape != (2,) or
            not np.isfinite(pixel).all() or not np.isfinite(point).all() or
            not inside_quad(pixel, plane.corners) or
            np.linalg.norm(point-project(plane.matrix, pixel)) > 1e-6):
        raise ValueError('invalid stationary bottle evidence')
    error = float(np.linalg.norm(point-expected))
    if error > .5:
        raise ValueError('real bottle placement error exceeds 5 mm; do not enable grasp')
    row.update(placement=placement, expected_xy_cm=expected.tolist(), error_cm=error)
    return row


def check_validation(data, plane_bytes, plane, camera, dependencies):
    if (data.get('schema_version') != 1 or
            data.get('plane_sha256') != hashlib.sha256(plane_bytes).hexdigest() or
            data.get('camera') != camera or data.get('dependencies') != dependencies):
        raise ValueError('bottle validation belongs to another plane/camera/manual setup')
    rows = data.get('placements', [])
    names = [r['placement'] for r in rows]
    if len(set(names)) != len(names):
        raise ValueError('duplicate bottle validation placement')
    for row in rows:
        checked_row(row['placement'], row, plane)
    return set(names) == set(PLACEMENTS)


def save_validation(path, placement, evidence, plane_bytes, plane, camera, dependencies):
    path = Path(path)
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        check_validation(data, plane_bytes, plane, camera, dependencies)
    else:
        data = dict(schema_version=1, plane_sha256=hashlib.sha256(plane_bytes).hexdigest(),
                    camera=camera, dependencies=dependencies, placements=[])
    if any(r['placement'] == placement for r in data['placements']):
        raise ValueError('placement already saved; use a new validation path to repeat')
    data['placements'].append(checked_row(placement, evidence, plane))
    complete = check_validation(data, plane_bytes, plane, camera, dependencies)
    data.update(readonly=True, motion_ready=False, bottle_validation_complete=complete,
                same_bottle_same_support_required=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix+'.tmp')
    with temporary.open('x', encoding='utf-8') as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
    temporary.replace(path)
    return complete
