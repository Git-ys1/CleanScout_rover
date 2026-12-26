import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline.usb_camera_source import USBCameraDevice, USBCameraSource, select_usb_camera


USB = USBCameraDevice('/dev/video6','USB2.0 PC CAMERA','1908','2310','/sys/usb7/7-1')
META = USBCameraDevice('/dev/video7',USB.name,USB.vid,USB.pid,USB.usb_path)
D435 = USBCameraDevice('/dev/video0','Intel RealSense','8086','0b07','/sys/usb6/6-1')


class SelectionTests(unittest.TestCase):
    def test_selects_target_capture_not_d435_or_metadata(self):
        self.assertEqual(select_usb_camera([D435,META,USB],probe=lambda p:p==USB.path),USB)

    def test_missing_target_never_probes_other_camera(self):
        probe=mock.Mock()
        with self.assertRaisesRegex(RuntimeError,'found 0'):
            select_usb_camera([D435],probe=probe)
        probe.assert_not_called()

    def test_explicit_wrong_device_cannot_override_vid_pid(self):
        with self.assertRaisesRegex(RuntimeError,'found 0'):
            select_usb_camera([D435,USB],D435.path,probe=lambda p:True)

    def test_two_target_devices_require_explicit_choice(self):
        other=USBCameraDevice('/dev/video8',USB.name,USB.vid,USB.pid,'/sys/usb7/7-2')
        with self.assertRaisesRegex(RuntimeError,'found 2'):
            select_usb_camera([USB,other],probe=lambda p:True)
        self.assertEqual(select_usb_camera([USB,other],other.path,probe=lambda p:True),other)

    def test_permission_failure_is_not_a_fallback(self):
        def denied(_):raise PermissionError('camera permission denied')
        with self.assertRaises(PermissionError):select_usb_camera([USB],probe=denied)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.cap=mock.Mock()
        self.cap.isOpened.return_value=True
        self.cap.get.return_value=30.
        self.cv=SimpleNamespace(CAP_V4L2=200,CAP_PROP_BUFFERSIZE=38,CAP_PROP_FOURCC=6,
            CAP_PROP_FPS=5,VideoCapture=mock.Mock(return_value=self.cap))
        self.enumerate=mock.Mock(return_value=[USB])
        self.source=USBCameraSource(cv2_module=self.cv,enumerate_nodes=self.enumerate,probe=lambda p:True)

    def test_uses_explicit_v4l2_path_and_marks_arrival_not_sensor_timestamp(self):
        self.source.start()
        self.cv.VideoCapture.assert_called_once_with(USB.path,200)
        self.assertFalse(self.source.metadata['capture_timestamp_validated'])
        self.assertFalse(self.source.metadata['depth_available'])
        self.source.stop()
        self.cap.release.assert_called_once()

    def test_busy_or_open_failure_releases_without_fallback(self):
        self.cap.isOpened.return_value=False
        with self.assertRaisesRegex(RuntimeError,'USB_CAMERA_OPEN'):self.source.start()
        self.assertIsNone(self.source.cap)
        self.cap.release.assert_called_once()
        self.assertEqual(self.cv.VideoCapture.call_count,1)

    def test_hotplug_identity_change_releases_camera(self):
        self.enumerate.side_effect=[[USB],[D435]]
        with self.assertRaisesRegex(RuntimeError,'USB_CAMERA_SELECT'):self.source.start()
        self.assertIsNone(self.source.cap)
        self.cap.release.assert_called_once()

    def test_empty_unplugged_frame_cannot_return_cached_image(self):
        self.source.start()
        self.cap.read.side_effect=[(True,np.zeros((480,640,3),np.uint8)),(False,None)]
        image,stamp=self.source.read()
        self.assertEqual(image.shape,(480,640,3))
        self.assertGreater(stamp,0)
        with self.assertRaisesRegex(RuntimeError,'USB_CAMERA_FRAME'):self.source.read()
        self.source.stop()

    def test_rejects_empty_and_non_bgr_frames(self):
        self.source.start()
        for image in (None,np.empty((0,640,3)),np.zeros((480,640))):
            self.cap.read.return_value=(True,image)
            with self.assertRaisesRegex(RuntimeError,'USB_CAMERA_FRAME'):self.source.read()
        self.source.stop()


if __name__=='__main__':unittest.main()
