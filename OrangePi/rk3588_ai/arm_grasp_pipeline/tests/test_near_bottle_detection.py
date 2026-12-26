from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline.near_bottle_detection import ContextDetector,context_image,infer_context
from arm_grasp_pipeline.target_depth import BBox


class NearBottleTests(unittest.TestCase):
    def test_wrapper_keeps_lifecycle_and_exactly_one_inference(self):
        calls=[]
        d=SimpleNamespace(start=lambda:calls.append('start'),close=lambda:calls.append('close'),
            infer=lambda image:(calls.append(image.shape) or ([],31.)))
        wrapper=ContextDetector(d,1.5);wrapper.start()
        self.assertEqual(wrapper.infer(np.zeros((40,60,3),np.uint8)),([],31.))
        wrapper.close();self.assertEqual(calls,['start',(60,90,3),'close'])
    def test_real_pixels_are_preserved_in_center(self):
        image=np.arange(30*40*3,dtype=np.uint8).reshape(30,40,3)
        padded,(x,y)=context_image(image,2.)
        np.testing.assert_array_equal(padded[y:y+30,x:x+40],image)
        self.assertEqual(padded.shape,(60,80,3))

    def test_coordinates_and_raw_class_scores_map_back(self):
        det=SimpleNamespace(infer=lambda image:([BBox(25,20,55,40,.71,'bottle'),
            BBox(25,20,55,40,.68,'cup')],32.))
        boxes,ms=infer_context(det,np.zeros((30,40,3),np.uint8),2.)
        self.assertEqual(boxes,[BBox(5,5,35,25,.71,'bottle'),BBox(5,5,35,25,.68,'cup')])
        self.assertEqual(ms,32.)

    def test_padding_detections_are_not_real_targets(self):
        det=SimpleNamespace(infer=lambda image:([BBox(0,0,10,10,.99,'bottle')],30.))
        self.assertEqual(infer_context(det,np.zeros((30,40,3),np.uint8),2.)[0],[])

    def test_clip_partial_boxes_without_creating_outside_pixels(self):
        det=SimpleNamespace(infer=lambda image:([BBox(10,10,60,55,.6,'bottle')],30.))
        self.assertEqual(infer_context(det,np.zeros((30,40,3),np.uint8),2.)[0],
                         [BBox(0,0,40,30,.6,'bottle')])

    def test_original_mode_does_not_change_detector_output(self):
        image=np.zeros((30,40,3),np.uint8);output=([BBox(1,2,20,25,.5,'bottle')],30.)
        det=SimpleNamespace(infer=lambda frame:output)
        self.assertIs(infer_context(det,image,1.),output)

    def test_invalid_scale_rejected(self):
        for scale in (.5,3.,float('nan')):
            with self.assertRaises(ValueError):context_image(np.zeros((30,40,3),np.uint8),scale)


if __name__=='__main__':unittest.main()
