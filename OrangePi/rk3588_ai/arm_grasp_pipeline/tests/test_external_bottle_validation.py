import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline.external_plane_map import ExternalPlaneMap, plane_evidence, project
from arm_grasp_pipeline.external_bottle_validation import (PLACEMENTS, bottle_bottom,
    BottleSampleWindow, checked_row, check_validation, save_validation)
from arm_grasp_pipeline.tools import validate_external_bottle_plane as entry


def box(x1=200, y1=100, x2=300, y2=350, score=.8, cls='bottle'):
    return SimpleNamespace(x1=x1, y1=y1, x2=x2, y2=y2, score=score, cls=cls)


class BottleValidationTests(unittest.TestCase):
    def setUp(self):
        # A test rectangle extends behind NEAR so test uncertainty isn't an edge.
        data = plane_evidence([[100,400],[520,400],[520,100],[100,100]],
            [[-2,10.5],[-2,-10.5],[27.7,-10.5],[27.7,10.5]], [310,250],[12.85,0])
        data.update(schema_version=1,camera={'test':'fixed'},dependencies={'manual':'frozen'},
            near_radius_cm=10.5,yaw_zero_pwm=1500,yaw_pwm_per_deg=8.148148148,
            yaw_sign=1)
        self.raw = json.dumps(data).encode()
        self.camera = data['camera']
        self.dependencies = data['dependencies']
        self.plane = ExternalPlaneMap(data,self.camera,self.dependencies)

    def evidence(self, name='middle', offset=(0,0)):
        point = np.asarray(PLACEMENTS[name])+offset
        pixel = project(np.linalg.inv(self.plane.matrix),point)
        return dict(pixel=pixel.tolist(), plane_xy_cm=point.tolist(),valid_frames=20,
                    span_s=1.9,capture_stamp_start=100.,capture_stamp_end=101.9,
                    max_pixel_jitter=.3,max_plane_jitter_cm=.03)

    def test_cap_may_be_cropped_when_bottom_and_sides_are_clear(self):
        candidate = box(y1=0)
        actual, pixel = bottle_bottom([candidate],(480,640,3))
        self.assertIs(actual,candidate)
        np.testing.assert_equal(pixel,[250,350])

    def test_bottom_side_crops_low_confidence_and_cup_cannot_start_sample(self):
        for candidate in (box(y2=479),box(x1=0),box(score=.3),box(cls='cup'),box(y2=110)):
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError):bottle_bottom([candidate],(480,640,3))

    def test_second_bottle_is_ambiguous_even_if_one_is_partial(self):
        with self.assertRaises(ValueError):bottle_bottom([box(),box(x1=0)],(480,640,3))

    def test_dwell_requires_new_frames_and_real_span(self):
        window = BottleSampleWindow(self.plane)
        pixel = self.evidence()['pixel']
        for i in range(20):
            ready = window.add(100+i*.1,pixel,box(),now=100.04+i*.1)
            if i<15:self.assertFalse(ready)
        self.assertTrue(ready)
        self.assertEqual(window.evidence()['valid_frames'],20)
        self.assertFalse(window.add(101.9,pixel,box(),now=101.94))
        with self.assertRaises(ValueError):window.evidence()

    def test_stale_gap_and_outside_paper_discard_dwell(self):
        for stamp, now, pixel in ((100,101,self.evidence()['pixel']),
                                  (100,100.04,[1,1]),(float('nan'),100,[250,300])):
            window = BottleSampleWindow(self.plane)
            self.assertFalse(window.add(stamp,pixel,box(),now=now))
            self.assertFalse(window.rows)
        window = BottleSampleWindow(self.plane)
        window.add(100,self.evidence()['pixel'],box(),now=100.04)
        window.add(100.4,self.evidence()['pixel'],box(),now=100.44)
        self.assertEqual(len(window.rows),1)

    def test_slow_drift_cannot_slide_through_a_window(self):
        window = BottleSampleWindow(self.plane)
        pixel = np.array(self.evidence()['pixel'])
        for i in range(60):
            self.assertFalse(window.add(100+i*.1,pixel+[i*.3,0],box(),now=100.04+i*.1))

    def test_three_center_points_do_not_complete_asymmetric_direction_check(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'validation.json'
            for name in ('near','middle','far'):
                self.assertFalse(save_validation(path,name,self.evidence(name),self.raw,
                    self.plane,self.camera,self.dependencies))
            self.assertTrue(save_validation(path,'left',self.evidence('left'),self.raw,
                self.plane,self.camera,self.dependencies))
            data=json.loads(path.read_text())
            self.assertTrue(data['bottle_validation_complete'])
            self.assertFalse(data['motion_ready'])

    def test_wrong_left_right_direction_or_large_offset_is_rejected(self):
        for name,offset in (('left',(0,-10.5)),('middle',(.51,0))):
            with self.assertRaisesRegex(ValueError,'placement error'):
                checked_row(name,self.evidence(name,offset),self.plane)

    def test_profile_hash_and_dependencies_bind_every_saved_row(self):
        data=dict(schema_version=1,plane_sha256=hashlib.sha256(self.raw).hexdigest(),
                  camera=self.camera,dependencies=self.dependencies,placements=[])
        self.assertFalse(check_validation(data,self.raw,self.plane,self.camera,self.dependencies))
        for raw,camera,deps in ((self.raw+b' ',self.camera,self.dependencies),
                               (self.raw,{'test':'another'},self.dependencies),
                               (self.raw,self.camera,{'manual':'changed'})):
            with self.assertRaises(ValueError):check_validation(data,raw,self.plane,camera,deps)

    def test_invented_geometry_or_unstable_evidence_rejected(self):
        for key,value in (('plane_xy_cm',[0,0]),('span_s',2.5),
                          ('capture_stamp_start',float('nan')),('valid_frames',2),
                          ('max_plane_jitter_cm',.5),('max_pixel_jitter',3)):
            evidence=self.evidence();evidence[key]=value
            with self.subTest(key=key):
                with self.assertRaises(ValueError):checked_row('middle',evidence,self.plane)

    def test_duplicate_placement_does_not_overwrite_previous_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'validation.json'
            args=(path,'middle',self.evidence(),self.raw,self.plane,self.camera,self.dependencies)
            save_validation(*args);before=path.read_bytes()
            with self.assertRaisesRegex(ValueError,'already saved'):save_validation(*args)
            self.assertEqual(path.read_bytes(),before)

    def test_missing_plane_stops_entry_before_opening_camera(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(entry,'USBCameraSource') as source:
            with self.assertRaisesRegex(ValueError,'save the measured paper plane first'):
                entry.main(['--placement','middle','--plane_profile',str(Path(folder)/'missing.json')])
            source.assert_not_called()


if __name__=='__main__':unittest.main()
