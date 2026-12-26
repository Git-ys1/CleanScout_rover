"""Measured fixed-camera support plane; no arm I/O and no historical FK."""
from dataclasses import dataclass
import math
import numpy as np


def capture_timestamp(position_msec, arrival_s, previous_s=None):
    # OpenCV 4.2 V4L2 exposes v4l2_buffer.timestamp through POS_MSEC:
    # https://github.com/opencv/opencv/blob/4.2.0/modules/videoio/src/cap_v4l.cpp
    stamp = float(position_msec)/1000.
    if (not math.isfinite(stamp) or stamp <= 0 or
            not math.isfinite(arrival_s) or not 0 <= arrival_s-stamp <= .35 or
            (previous_s is not None and stamp <= previous_s)):
        raise ValueError('missing, stale, repeated or non-monotonic UVC capture timestamp')
    return stamp


def project(matrix, point):
    result = np.asarray(matrix, dtype=float) @ np.r_[point, 1.]
    if not np.isfinite(result).all() or abs(result[2]) < 1e-9:
        raise ValueError('point projects to the plane horizon')
    return result[:2]/result[2]


def inside_quad(point, corners):
    point, corners = np.asarray(point), np.asarray(corners)
    edges = np.roll(corners, -1, axis=0)-corners
    delta = point-corners
    cross = edges[:,0]*delta[:,1]-edges[:,1]*delta[:,0]
    return bool(np.all(cross >= -1e-8) or np.all(cross <= 1e-8))


def fit_plane(pixels, world_cm):
    pixels, world = np.asarray(pixels, float), np.asarray(world_cm, float)
    if (pixels.shape != (4,2) or world.shape != (4,2) or
            not np.isfinite(pixels).all() or not np.isfinite(world).all()):
        raise ValueError('four finite ordered plane corners are required')
    for quad in (pixels,world):
        edges = np.roll(quad,-1,axis=0)-quad
        cross = edges[:,0]*np.roll(edges[:,1],-1)-edges[:,1]*np.roll(edges[:,0],-1)
        if not (np.all(cross > 1e-6) or np.all(cross < -1e-6)):
            raise ValueError('plane corners must form a convex quadrilateral in order')
    # Normalize both coordinate systems before the eight-parameter solve.
    transforms=[]; normalized=[]
    for points in (pixels,world):
        center=points.mean(axis=0)
        scale=math.sqrt(2)/float(np.sqrt(np.mean(np.sum((points-center)**2,axis=1))))
        transform=np.array([[scale,0,-scale*center[0]],[0,scale,-scale*center[1]],[0,0,1.]])
        transforms.append(transform)
        normalized.append((points-center)*scale)
    a=[];b=[]
    for (u,v),(x,y) in zip(*normalized):
        a += [[u,v,1,0,0,0,-x*u,-x*v],[0,0,0,u,v,1,-y*u,-y*v]]
        b += [x,y]
    if np.linalg.cond(a) > 1e8:
        raise ValueError('plane projection is ill-conditioned')
    h=np.r_[np.linalg.solve(a,b),1.].reshape(3,3)
    matrix=np.linalg.inv(transforms[1]) @ h @ transforms[0]
    return matrix/np.linalg.norm(matrix)


def plane_evidence(pixels, world_cm, center_pixel, center_world_cm):
    matrix=fit_plane(pixels,world_cm)
    error=float(np.linalg.norm(project(matrix,center_pixel)-center_world_cm))
    if error > .4:
        raise ValueError('independent center check exceeds 4 mm')
    uncertainty=0.
    for p in list(pixels)+[center_pixel]:
        p=np.asarray(p,float);reference=project(matrix,p)
        for delta in ((2,0),(-2,0),(0,2),(0,-2)):
            uncertainty=max(uncertainty,float(np.linalg.norm(project(matrix,p+delta)-reference)))
    if uncertainty > .8:
        raise ValueError('2-pixel uncertainty exceeds 8 mm; improve plane view')
    return dict(pixel_to_plane_cm=matrix.tolist(),pixel_corners=np.asarray(pixels).tolist(),
        world_corners_cm=np.asarray(world_cm).tolist(),independent_center_pixel=list(center_pixel),
        independent_center_world_cm=list(center_world_cm),independent_error_cm=error,
        two_pixel_uncertainty_cm=uncertainty)


@dataclass(frozen=True)
class PlaneEstimate:
    forward_from_near_cm: float
    left_cm: float
    radius_cm: float
    distance_cm: float
    desired_base_pwm: float
    measured_area: bool
    geometrically_reachable: bool
    reason: str


class ExternalPlaneMap:
    def __init__(self, profile, camera, dependencies):
        if profile.get('schema_version') != 1 or profile.get('camera') != camera:
            raise ValueError('fixed camera identity/shape/mount does not match')
        if profile.get('dependencies') != dependencies:
            raise ValueError('manual/config dependency changed')
        self.radius=float(profile['near_radius_cm'])
        if not math.isfinite(self.radius) or self.radius <= 0:
            raise ValueError('near radius must be measured and positive')
        self.zero=float(profile['yaw_zero_pwm'])
        self.per_degree=float(profile['yaw_pwm_per_deg'])
        self.sign=profile['yaw_sign']
        if (self.zero != 1500 or not math.isfinite(self.per_degree) or
                self.per_degree <= 0 or self.sign not in (-1,1)):
            raise ValueError('invalid existing yaw calibration')
        evidence=plane_evidence(profile['pixel_corners'],profile['world_corners_cm'],
            profile['independent_center_pixel'],profile['independent_center_world_cm'])
        self.matrix=np.asarray(evidence['pixel_to_plane_cm'])
        self.corners=np.asarray(evidence['pixel_corners'])
        self.bottle_validation=profile.get('bottle_validation',[])

    def estimate(self, pixel):
        x,y=project(self.matrix,pixel)
        radius=float(math.hypot(self.radius+x,y))
        distance=radius-self.radius
        # Only remove floating-point roundoff, never clamp a physical offset.
        if abs(distance)<1e-9:distance=0.
        if abs(distance-10.5)<1e-9:distance=10.5
        pwm=self.zero+self.sign*self.per_degree*math.degrees(math.atan2(y,self.radius+x))
        area=inside_quad(pixel,self.corners)
        reason=('outside_measured_plane' if not area else
                'outside_base_800_to_2400' if not 800 <= pwm <= 2400 else
                'outside_0_to_10.5_cm' if not 0 <= distance <= 10.5 else 'in_measured_reach')
        return PlaneEstimate(float(x),float(y),radius,distance,float(pwm),area,
                             reason=='in_measured_reach',reason)
