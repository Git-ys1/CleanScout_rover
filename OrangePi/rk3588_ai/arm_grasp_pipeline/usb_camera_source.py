"""Explicit Linux UVC selection for the independent, fixed external camera.

This source supplies BGR images only: arrival time is not a validated sensor
capture timestamp, and no depth or robot coordinates are synthesized.
"""
from dataclasses import asdict, dataclass
from pathlib import Path
import os
import struct
import time


@dataclass(frozen=True)
class USBCameraDevice:
    path: str
    name: str
    vid: str
    pid: str
    usb_path: str


def enumerate_usb_nodes(sys_root='/sys/class/video4linux', dev_root='/dev'):
    devices = []
    for node in sorted(Path(sys_root).glob('video*')):
        try:
            for parent in node.resolve().parents:
                if (parent/'idVendor').is_file() and (parent/'idProduct').is_file():
                    devices.append(USBCameraDevice(str(Path(dev_root)/node.name),
                        (node/'name').read_text().strip(),
                        (parent/'idVendor').read_text().strip().lower(),
                        (parent/'idProduct').read_text().strip().lower(), str(parent)))
                    break
        except FileNotFoundError:
            continue  # A disconnected node cannot be selected.
    return devices


def capture_capable(path):
    import fcntl  # Linux only; configuration tests need no device or ioctl.
    data = bytearray(104)  # struct v4l2_capability
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, 0x80685600, data, True)  # VIDIOC_QUERYCAP, read-only
    finally:
        os.close(fd)
    capabilities, device_caps = struct.unpack_from('=II', data, 84)
    caps = device_caps if capabilities & 0x80000000 else capabilities
    return bool(caps & 1)  # VIDEO_CAPTURE; exclude the UVC metadata node.


def select_usb_camera(devices, requested=None, probe=None):
    probe = probe or capture_capable
    matching = [d for d in devices if (d.vid, d.pid) == ('1908', '2310')]
    if requested is not None:
        matching = [d for d in matching if Path(d.path).resolve() == Path(requested).resolve()]
    candidates = [d for d in matching if probe(d.path)]
    if len(candidates) != 1:
        raise RuntimeError('USB_CAMERA_SELECT: expected one 1908:2310 capture node; '
                           'found %d. Check connection/permissions or use --device with '
                           'an enumerated path. No other camera will be used.' % len(candidates))
    return candidates[0]


class USBCameraSource:
    def __init__(self, requested=None, cv2_module=None, enumerate_nodes=None, probe=None):
        self.requested = requested
        self.cv2 = cv2_module
        self.enumerate_nodes = enumerate_nodes or enumerate_usb_nodes
        self.probe = probe
        self.device = None
        self.cap = None
        self.metadata = {}

    def start(self):
        if self.cap is not None:
            raise RuntimeError('USB camera already started')
        if self.cv2 is None:
            import cv2
            self.cv2 = cv2
        self.device = select_usb_camera(self.enumerate_nodes(), self.requested, self.probe)
        try:
            self.cap = self.cv2.VideoCapture(self.device.path, self.cv2.CAP_V4L2)
            if not self.cap.isOpened():
                raise RuntimeError('USB_CAMERA_OPEN: cannot open selected camera; '
                                   'check occupation, permission and connection')
            current = select_usb_camera(self.enumerate_nodes(), self.device.path, self.probe)
            if current != self.device:
                raise RuntimeError('USB camera identity changed while opening')
            buffer_set = bool(self.cap.set(self.cv2.CAP_PROP_BUFFERSIZE, 1))
            fourcc = int(self.cap.get(self.cv2.CAP_PROP_FOURCC))
            self.metadata = dict(device=asdict(self.device), backend='V4L2',
                reported_fps=float(self.cap.get(self.cv2.CAP_PROP_FPS)),
                fourcc=''.join(chr((fourcc >> (8*i)) & 255) for i in range(4)),
                buffer_size_one_accepted=buffer_set, timestamp_kind='host_read_return',
                capture_timestamp_validated=False, depth_available=False)
        except Exception:
            self.stop()
            raise

    def read(self):
        if self.cap is None:
            raise RuntimeError('USB camera not started')
        ok, image = self.cap.read()
        arrival = time.monotonic()
        if (not ok or image is None or image.ndim != 3 or image.shape[2] != 3
                or image.shape[0] <= 0 or image.shape[1] <= 0):
            raise RuntimeError('USB_CAMERA_FRAME: no valid BGR image; '
                               'camera disconnected, occupied or capture failed')
        return image, arrival

    def stop(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None
