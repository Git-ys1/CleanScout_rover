"""Bounded latest-frame publisher. Reads existing YOLO output; never opens a camera."""
import base64
import io
import time
from pathlib import Path


class YoloLivePublisher:
    def __init__(self, config, send, discover):
        self.config, self.send, self.discover = config, send, discover
        self.path = None
        self.scanned = 0.0
        self.last_sent = None
        self.last_fault = 0.0

    def read(self):
        now = time.monotonic()
        if now - self.scanned >= 2:
            self.scanned = now
            roots = [Path('/home/orangepi/Agent/data/yolo')] + self.config['debug_roots']
            newest = self.discover(roots)
            self.path = newest[1] if newest else None
        if self.path is None:
            raise RuntimeError('YOLO 尚未输出画面')
        before = self.path.stat()
        if time.time() - before.st_mtime > 4:
            raise RuntimeError('YOLO 画面超过4秒未更新，请检查识别程序和相机')
        identity = (str(self.path), before.st_mtime_ns)
        if identity == self.last_sent:
            return None
        if before.st_size > 5 * 1024 * 1024:
            raise RuntimeError('YOLO 图像过大')
        raw = self.path.read_bytes()
        after = self.path.stat()
        if before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size:
            return None
        if not raw.startswith(b'\xff\xd8\xff') or not raw.endswith(b'\xff\xd9'):
            return None  # Writer may not use atomic replacement; try next tick.
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            image = image.convert('RGB')
            image.thumbnail((800, 600))
            output = io.BytesIO()
            image.save(output, 'JPEG', quality=65)
            encoded = base64.b64encode(output.getvalue()).decode('ascii')
            width, height = image.size
        if len(encoded) > 600000:
            raise RuntimeError('YOLO 直播图像超过传输上限')
        return identity, {'type': 'YOLO_LIVE_FRAME', 'ok': True,
                          'imageBase64': encoded, 'capturedAtMs': round(before.st_mtime*1000),
                          'width': width, 'height': height, 'maxFps': 4}

    def run(self, stop):
        while not stop.is_set():
            started = time.monotonic()
            try:
                frame = self.read()
                if frame:
                    identity, payload = frame
                    self.send(payload)
                    self.last_sent = identity
            except Exception as exc:
                if time.monotonic() - self.last_fault > 2:
                    try:
                        self.send({'type': 'YOLO_LIVE_FRAME', 'ok': False, 'error': str(exc)[:300]})
                    except Exception:
                        pass
                    self.last_fault = time.monotonic()
            stop.wait(max(0.02, 0.25 - (time.monotonic()-started)))
