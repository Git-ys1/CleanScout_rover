import sys
from pathlib import Path
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline.external_plane_map import (capture_timestamp,fit_plane,project,
    plane_evidence,ExternalPlaneMap)


WORLD=np.array([[0,10.5],[0,-10.5],[29.7,-10.5],[29.7,10.5]])
PIXELS=np.array([[100,400],[520,400],[520,100],[100,100]])


def profile():
    data=plane_evidence(PIXELS,WORLD,[310,250],[14.85,0])
    data.update(schema_version=1,camera={'test':'fixed'},dependencies={'manual':'frozen'},
        near_radius_cm=10.5,yaw_zero_pwm=1500,yaw_pwm_per_deg=8.148148148148149,
        yaw_sign=1,bottle_validation=[])
    return data


class PlaneMapTests(unittest.TestCase):
    def setUp(self):self.map=ExternalPlaneMap(profile(),{'test':'fixed'},{'manual':'frozen'})

    def pixel(self,x,y):return project(np.linalg.inv(self.map.matrix),[x,y])

    def test_metric_origin_midpoint_and_far_distance(self):
        for cm in (0.,.01,5.25,10.49,10.5):
            r=self.map.estimate(self.pixel(cm,0))
            self.assertAlmostEqual(r.distance_cm,cm)
            self.assertAlmostEqual(r.desired_base_pwm,1500)
            self.assertTrue(r.geometrically_reachable)

    def test_radial_distance_is_not_forward_coordinate_off_axis(self):
        r=self.map.estimate(self.pixel(5.25,5.25))
        self.assertAlmostEqual(r.distance_cm,np.hypot(15.75,5.25)-10.5)
        self.assertGreater(r.desired_base_pwm,1500)

    def test_far_and_behind_near_are_not_clamped_into_reach(self):
        for x in (-.1,10.6,20):
            r=self.map.estimate(self.pixel(x,0))
            self.assertFalse(r.geometrically_reachable)

    def test_outside_measured_quad_cannot_be_declared_reachable(self):
        r=self.map.estimate(self.pixel(2,10.6))
        self.assertFalse(r.measured_area)
        self.assertFalse(r.geometrically_reachable)

    def test_paper_calibration_alone_does_not_invent_bottle_validation(self):
        self.assertEqual(self.map.bottle_validation,[])

    def test_camera_or_dependency_changes_rejected(self):
        for camera,deps in (({'test':'moved'},{'manual':'frozen'}),({'test':'fixed'},{'manual':'changed'})):
            with self.assertRaises(ValueError):ExternalPlaneMap(profile(),camera,deps)

    def test_independent_center_error_rejected(self):
        with self.assertRaisesRegex(ValueError,'independent'):
            plane_evidence(PIXELS,WORLD,[310,260],[14.85,0])

    def test_foreshortened_view_rejected_for_metric_uncertainty(self):
        pixels=np.array([[100,400],[520,400],[520,360],[100,360]])
        with self.assertRaisesRegex(ValueError,'uncertainty'):
            plane_evidence(pixels,WORLD,[310,380],[14.85,0])

    def test_crossed_or_collinear_corners_rejected(self):
        for pixels in (PIXELS[[0,2,1,3]],np.array([[0,0],[1,0],[2,0],[3,0]])):
            with self.assertRaises(ValueError):fit_plane(pixels,WORLD)

    def test_projective_not_only_affine_mapping(self):
        h=np.array([[.05,.01,-2],[.002,-.08,30],[.0001,.0003,1]])
        world=[project(h,p) for p in PIXELS]
        fitted=fit_plane(PIXELS,world)
        np.testing.assert_allclose(project(fitted,[300,270]),project(h,[300,270]),atol=1e-8)


class CaptureTimestampTests(unittest.TestCase):
    def test_matches_host_monotonic_and_advances(self):
        self.assertAlmostEqual(capture_timestamp(100000,100.04,99.9),100.)

    def test_zero_missing_future_stale_repeated_and_wrong_clock_rejected(self):
        for msec,arrival,previous in ((0,100,None),(float('nan'),100,None),
            (101000,100,None),(99000,100,None),(100000,100.04,100.),
            (100000,100.04,100.1),(1700000000000,100,None)):
            with self.subTest(msec=msec,previous=previous):
                with self.assertRaises(ValueError):capture_timestamp(msec,arrival,previous)


if __name__=='__main__':unittest.main()
