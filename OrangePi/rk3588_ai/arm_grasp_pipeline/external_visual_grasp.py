"""Fixed-camera decision gates; reuse taught motion without editing its entry."""
from dataclasses import dataclass
import json
from pathlib import Path
import time

import numpy as np

from . import visual_manual_grasp as vision
from .external_plane_map import ExternalPlaneMap, project
from .external_bottle_validation import bottle_bottom, BottleSampleWindow, check_validation
from .tools import manual_distance_grasp as manual


def load_setup(plane_path, validation_path, dependencies):
    raw = Path(plane_path).read_bytes()
    data = json.loads(raw.decode('utf-8'))
    plane = ExternalPlaneMap(data, data['camera'], dependencies)
    validation = Path(validation_path)
    ready = validation.is_file() and check_validation(
        json.loads(validation.read_text(encoding='utf-8')), raw, plane,
        data['camera'], dependencies)
    return data, plane, bool(ready)


def yaw_target(actual, desired):
    if not np.isfinite(desired) or not 800 <= desired <= 2400:
        return None
    error = desired-actual
    if abs(error) <= 8:
        return None
    return manual.checked_base_pwm(round(actual+max(-20., min(20., error))))


@dataclass(frozen=True)
class Decision:
    status: str
    yaw_pwm: object = None
    distance_cm: object = None
    ready: bool = False
    point_m: object = None
    pixel: object = None


class ExternalGate:
    def __init__(self, plane, placements_validated):
        self.plane = plane
        self.placements_validated = placements_validated
        self.stable = BottleSampleWindow(plane)
        self.anchor = None

    def reset(self):
        self.stable.reset()
        self.anchor = None

    def update(self, boxes, shape, stamp, snapshot, track_id, locked, reference_ok,
               *, dry_run=False, now=None):
        now = time.monotonic() if now is None else now
        if snapshot is None or set(snapshot.pwms) != set(range(6)):
            self.reset()
            raise RuntimeError('missing complete six-axis PRAD; no motion')
        actual = vision.check_near(snapshot, dry_run=dry_run)
        if (not reference_ok or not locked or track_id is None or
                not 0 <= now-stamp <= vision.FRAME_MAX_AGE_S):
            self.reset()
            return Decision('WAIT / camera reference, identity or fresh frame')
        try:
            box, pixel = bottle_bottom(boxes, shape)
        except ValueError as exc:
            self.reset()
            return Decision('FOLLOW ONLY / '+str(exc))
        estimate = self.plane.estimate(pixel)
        point = tuple(np.r_[project(self.plane.matrix, pixel)/100., 0.])
        if not estimate.measured_area:
            self.reset()
            return Decision('FOLLOW ONLY / outside measured camera plane')
        yaw = yaw_target(actual[0], estimate.desired_base_pwm)
        decision = dict(yaw_pwm=yaw, distance_cm=estimate.distance_cm,
                        point_m=point, pixel=tuple(pixel))
        if yaw is not None:
            self.reset()
            return Decision('YAW FOLLOW / only servo 000', **decision)
        if not estimate.geometrically_reachable:
            self.reset()
            return Decision('FOLLOW ONLY / '+estimate.reason, **decision)
        if not self.placements_validated:
            self.reset()
            return Decision('FOLLOW ONLY / bottle placements not validated', **decision)
        anchor = (track_id, actual[0])
        if self.anchor is None or track_id != self.anchor[0] or abs(actual[0]-self.anchor[1]) > 2:
            self.reset()
            self.anchor = anchor
        ready = self.stable.add(stamp, pixel, box, now=now)
        return Decision('READY / stable in measured reach' if ready else
                        'WAIT STATIONARY / 15 frames and 1.5s', ready=ready, **decision)


class FixedBottleGuard(vision.IdentityGuard):
    """External camera stays fixed: reject target movement before EVERY approach."""
    def __init__(self):
        super().__init__()
        self.reference_point = None

    def arm(self, point_m):
        with self.lock:
            self.reference_point = tuple(point_m)

    def require(self, track_id, reference_point=None):
        super().require(track_id, self.reference_point)


def reference_visible(cv2, reference_gray, image, anchors):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    found, valid, error = cv2.calcOpticalFlowPyrLK(
        reference_gray, gray, anchors, None, winSize=(21, 21), maxLevel=2)
    return bool(found is not None and valid is not None and error is not None and
                np.isfinite(found).all() and np.isfinite(error).all() and np.all(valid) and
                float(np.max(error)) <= 20 and
                float(np.max(np.linalg.norm(found-anchors, axis=2))) <= 2.)


def run_cycle(adapter, distance, base_pwm, knots, transform_ms, emit, guard,
              track_id, point_m, stopped=lambda: False):
    # Only reuse the public taught plan/driver; never spawn its CLI (which opens
    # and folds to SEARCH). NEAR has already been physically checked here.
    guard.arm(point_m)
    plan = vision.grasp_plan(distance, base_pwm, knots, transform_ms)
    return vision.run_grasp(adapter, plan, base_pwm, emit, guard, track_id,
                            stopped, point_m)
