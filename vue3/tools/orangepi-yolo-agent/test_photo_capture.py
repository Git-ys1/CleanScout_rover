import json
import tempfile
import time
import unittest
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import photo_capture as photos


class TestPhoto(unittest.TestCase):
    def test_spoken_camera_variants_only(self):
        for phrase, mode in [('克量尺寸', 'measure'), ('派张照篇法给我', 'photo'),
                             ('克良尺寸', 'measure'), ('测量零间尺寸', 'measure'),
                             ('色良零件尺存', 'measure'), ('测量零件尺存', 'measure'),
                             ('拍招', 'photo'), ('拍照回船', 'photo'), ('派张图片', 'photo')]:
            self.assertEqual(photos.photo_intent(phrase, spoken=True), mode)
            self.assertIsNone(photos.photo_intent(phrase))
            for other in ('不要' + phrase, phrase + '后抓瓶子', '你会' + phrase + '吗'):
                self.assertIsNone(photos.photo_intent(other, spoken=True), other)

    def test_commands(self):
        for phrase in ['派张照片', '拍格照', '拍格照片回传', '派照法给我', '派照照片发给我',
                       '拍个照片回转', '照片回转', '帮我拍张照片回转', '回转图片']:
            self.assertEqual(photos.photo_intent(phrase, spoken=True), 'photo', phrase)
            self.assertIsNone(photos.photo_intent(phrase))
        for phrase in ['拍照', '爱丽丝01，帮我拍个照片回传', '拍个照', '拍张照片发给我',
                       '拍张照传到APP上', '拍一张照片', '回传图片', '给我拍张照片']:
            self.assertEqual(photos.photo_intent(phrase), 'photo', phrase)
        for phrase in ['测量零件尺寸', '测量尺寸', '测一下这个零件有多大', '这个零件有多大', '这个零件多大', '量一下物品大小']:
            self.assertEqual(photos.photo_intent(phrase), 'measure', phrase)
        for phrase in ['别拍照', '不要拍照', '你会拍照吗', '温度检测', '现在音量有多大', '抓住你面前的瓶子',
                       '机械臂回转', '不要拍照片回转', '不要测量尺寸', '照片回转十五度', '现在音量是多少',
                       '我确认安全抓取', '拍照后抓瓶子', '我的照片在哪里', '拍到什么了',
                       '太吵', '太照', '拍场', '侧下尺', '不需要测两尺寸']:
            self.assertIsNone(photos.photo_intent(phrase), phrase)
            self.assertIsNone(photos.photo_intent(phrase, spoken=True), phrase)

    def test_runtime_routes_only_photo_before_chat(self):
        import voice_runtime as voice
        from unittest.mock import Mock
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True,
                                          asr_url='test', short_replies=True), Mock(), Mock())
        self.addCleanup(runtime.chat_pool.shutdown)
        def wait(done):
            while not done():
                time.sleep(.01)
        with patch.object(voice, '_capture', side_effect=[bytes(32000), StopIteration]), \
                patch.object(voice, 'recognize', return_value='拍照'), \
                patch.object(voice, 'voice_photo', return_value='已回传') as photo, \
                patch.object(runtime, '_listen_priority', side_effect=wait), \
                patch.object(runtime.speaker, 'enqueue_reply') as respond, \
                patch.object(runtime.actions, 'handle') as motion:
            with self.assertRaises(StopIteration):
                runtime._chat_loop()
            photo.assert_called_once_with('photo')
            motion.assert_not_called()
            runtime.generate_reply.assert_not_called()
            respond.assert_called_once_with('已回传')

    @patch('voice_scene.camera_owner', return_value='tracking')
    def test_busy(self, _owner):
        with tempfile.TemporaryDirectory() as d, patch.object(photos, 'RUN', Path(d)):
            with self.assertRaisesRegex(RuntimeError, '其他任务'):
                photos.capture('photo')

    def test_relay_and_ack(self):
        with tempfile.TemporaryDirectory() as d, patch.multiple(photos, LATEST=Path(d)/'latest', ACK=Path(d)/'ack'):
            stop = threading.Event()
            def send(data, expected_socket):
                self.assertEqual(data['type'], 'VOICE_PHOTO')
                self.assertEqual(expected_socket, 'ws')
                photos.acknowledge(data['id'])
                stop.set()
            with patch.object(photos, 'capture', return_value={'id': 'f'*32, 'message': ''}):
                worker = threading.Thread(target=photos.publish_photos, args=(send, 'ws', stop), daemon=True)
                worker.start()
                try:
                    self.assertIn('已回传', photos.voice_photo('photo'))
                finally:
                    stop.set()
                    worker.join(1)


try:
    import cv2
    import numpy as np
    from part_size import estimate, annotate
except ImportError:
    cv2 = None


@unittest.skipIf(cv2 is None, 'requires camera environment')
class TestSize(unittest.TestCase):
    def setUp(self):
        self.frame = SimpleNamespace(
            depth_aligned_to_color=True, depth_m=np.full((480, 640), .5, dtype='float32'),
            color_bgr=np.full((480, 640, 3), 220, dtype='uint8'),
            intrinsics_for_detection=SimpleNamespace(fx=500., fy=500.))
        corners = cv2.boxPoints(((320, 240), (120, 60), 27)).astype('int32')
        cv2.fillConvexPoly(self.frame.color_bgr, corners, (15, 15, 15))

    def test_rotated(self):
        row = estimate(self.frame)
        np.testing.assert_allclose(row[0][:2], [120, 60], atol=2)
        self.assertIn('毫米', annotate(self.frame.color_bgr, [row]*3)[1])
        with self.assertRaises(ValueError):
            annotate(self.frame.color_bgr, [row, row, (row[0]+10, row[1])])

    def test_bad_depth(self):
        for value in [0, np.nan, 3.]:
            self.frame.depth_m[:] = value
            with self.assertRaises(ValueError):
                estimate(self.frame)

    def test_two_parts(self):
        self.frame.color_bgr[120:180, 150:200] = 0
        with self.assertRaises(ValueError):
            estimate(self.frame)

    def test_scale_and_depth_alignment(self):
        self.frame.depth_aligned_to_color = False
        with self.assertRaises(ValueError):
            estimate(self.frame)
        self.frame.depth_aligned_to_color = True
        self.frame.color_bgr[:] = 235
        self.frame.color_bgr[210:271, 245:396] = 15
        self.frame.depth_m[:] = .4
        self.frame.intrinsics_for_detection.fy = 600
        np.testing.assert_allclose(estimate(self.frame)[0][:2], [120, 40], atol=1)

    def test_measurement_needs_three_distinct_frames(self):
        with tempfile.TemporaryDirectory() as d, patch.multiple(photos, REQUEST=Path(d)/'req', RESULT=Path(d)/'res'):
            start = time.monotonic() - .7
            photos.REQUEST.write_text(json.dumps(dict(id='a'*32, start=start, mode='measure')))
            samples = []
            for offset in [.1, .1, .3]:
                self.frame.monotonic_timestamp = start + offset
                photos.handle_frame(self.frame, samples)
                self.assertFalse(photos.RESULT.exists())
            self.frame.monotonic_timestamp = start + .5
            photos.handle_frame(self.frame, samples)
            result = json.loads(photos.RESULT.read_text())
            self.assertEqual(result['mode'], 'measure')
            self.assertIn('毫米', result['message'])
            self.assertTrue(result['imageBase64'].startswith('/9j/'))

    def test_capture_only_new_frame(self):
        with tempfile.TemporaryDirectory() as d, patch.multiple(photos, REQUEST=Path(d)/'req', RESULT=Path(d)/'res'):
            # Use distinct timestamps even on platforms with a coarse monotonic clock.
            start = time.monotonic() - .05
            photos.REQUEST.write_text(json.dumps(dict(id='a'*32, start=start, mode='photo')))
            self.frame.monotonic_timestamp = start - .2
            photos.handle_frame(self.frame, [])
            self.assertFalse(photos.RESULT.exists())
            self.frame.monotonic_timestamp = start
            photos.handle_frame(self.frame, [])
            self.assertFalse(photos.RESULT.exists())
            self.frame.monotonic_timestamp = start + .04
            photos.handle_frame(self.frame, [])
            self.assertTrue(json.loads(photos.RESULT.read_text())['imageBase64'].startswith('/9j/'))


if __name__ == '__main__':
    unittest.main()
