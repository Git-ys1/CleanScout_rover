"""Mock SDK tests: fallback must be narrow and output actual BGR pixels."""
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arm_grasp_pipeline.realsense_source import RealSenseSource


class ColorFallbackTests(unittest.TestCase):
    def source(self):
        source = RealSenseSource.__new__(RealSenseSource)
        source.enable_color = True
        source.width, source.height, source.fps = 640, 480, 15
        source.rs = types.SimpleNamespace(stream=types.SimpleNamespace(color="color"), format=types.SimpleNamespace(bgr8="bgr8", yuyv="yuyv"))
        source.config, source.pipeline = mock.Mock(), mock.Mock()
        source.pipeline.start.return_value.get_device.return_value.first_depth_sensor.return_value.get_depth_scale.return_value = .001
        return source

    def test_resolver_format_failure_retries_native_format(self):
        source = self.source()
        profile = source.pipeline.start.return_value
        source.pipeline.start.side_effect = [RuntimeError("Failed to resolve the request: Format: BGR8 Into: Formats: YUYV"), profile]
        source.start()
        source.config.disable_stream.assert_called_once_with("color")
        source.config.enable_stream.assert_called_once_with("color", 640, 480, "yuyv", 15)
        self.assertEqual(source.pipeline.start.call_count, 2)
        self.assertEqual(source.depth_scale, .001)

    def test_disconnect_and_timeout_never_trigger_format_retry(self):
        for message in ("No device connected", "Frame didn't arrive within 5000", "Failed to resolve unsupported depth"):
            source = self.source()
            source.pipeline.start.side_effect = RuntimeError(message)
            with self.assertRaises(RuntimeError): source.start()
            source.pipeline.start.assert_called_once()
            source.config.enable_stream.assert_not_called()

    def test_depth_only_mode_does_not_retry_color(self):
        source = self.source()
        source.enable_color = False
        source.pipeline.start.side_effect = RuntimeError("Failed to resolve BGR8 YUYV")
        with self.assertRaises(RuntimeError): source.start()
        source.config.enable_stream.assert_not_called()

    def test_yuyv_conversion_handles_uint16_and_padded_byte_rows(self):
        source = self.source()
        packed = np.array([[[81, 90], [81, 240]], [[145, 54], [145, 34]]], dtype=np.uint8)
        expected = cv2.cvtColor(packed, cv2.COLOR_YUV2BGR_YUY2)
        for data, stride in ((packed, 4), (packed.view(np.uint16).reshape(2, 2), 4), (np.pad(packed.reshape(2, 4), ((0, 0), (0, 2))), 6)):
            frame = mock.Mock()
            frame.get_data.return_value = data
            frame.profile.format.return_value = "yuyv"
            frame.get_width.return_value = frame.get_height.return_value = 2
            frame.get_stride_in_bytes.return_value = stride
            np.testing.assert_array_equal(source._color_bgr(frame), expected)
        self.assertGreater(int(expected[0, 0, 2]), int(expected[0, 0, 0]))

    def test_bad_buffers_and_unknown_formats_fail(self):
        source = self.source()
        frame = mock.Mock()
        frame.get_data.return_value = np.zeros((2, 2), dtype=np.uint8)
        frame.profile.format.return_value = "yuyv"
        frame.get_width.return_value = frame.get_height.return_value = 2
        frame.get_stride_in_bytes.return_value = 4
        with self.assertRaises(RuntimeError): source._color_bgr(frame)
        frame.profile.format.return_value = "rgb8"
        with self.assertRaises(RuntimeError): source._color_bgr(frame)


if __name__ == "__main__":
    unittest.main()
