"""Capture verified XVF3800 UART frames and reuse the Orange Pi local recognizer."""

import argparse
from contextlib import contextmanager, nullcontext
from pathlib import Path
import os
import select
import struct
import sys
import time
from zlib import crc32


MAGIC = b'XPCM'
FRAMES_PER_SECOND = 100
PCM_BYTES = 320
FRAME_BYTES = len(MAGIC) + 4 + PCM_BYTES + 4


class FrameDecoder:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        while True:
            start = self.buffer.find(MAGIC)
            if start < 0:
                del self.buffer[:-(len(MAGIC) - 1)]
                return
            if start:
                del self.buffer[:start]
            if len(self.buffer) < FRAME_BYTES:
                return
            body = self.buffer[4:FRAME_BYTES - 4]
            checksum, = struct.unpack_from('<I', self.buffer, FRAME_BYTES - 4)
            if crc32(body) != checksum:
                del self.buffer[0]
                continue
            sequence, = struct.unpack_from('<I', body)
            del self.buffer[:FRAME_BYTES]
            yield sequence, body[4:]


def collect_pcm(chunks, frame_count):
    """Return a contiguous clip. Start over if any frame is missing."""
    decoder = FrameDecoder()
    pcm = bytearray()
    expected = None
    for chunk in chunks:
        for sequence, samples in decoder.feed(chunk):
            if sequence != expected:
                pcm.clear()
            expected = (sequence + 1) & 0xffffffff
            pcm.extend(samples)
            if len(pcm) == frame_count * PCM_BYTES:
                return bytes(pcm)
    raise RuntimeError(
        f'Expected {frame_count} consecutive XVF3800 frames, received '
        f'{len(pcm) // PCM_BYTES} in the last segment')


@contextmanager
def open_uart(path):
    import fcntl
    import termios

    fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    exclusive = False
    try:
        fcntl.ioctl(fd, termios.TIOCEXCL)
        exclusive = True
        saved = termios.tcgetattr(fd)
        settings = saved.copy()
        settings[0:4] = [0, 0, termios.CLOCAL | termios.CREAD | termios.CS8, 0]
        settings[4:6] = [termios.B460800, termios.B460800]
        settings[6] = saved[6].copy()
        settings[6][termios.VMIN] = 0
        settings[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        try:
            termios.tcflush(fd, termios.TCIFLUSH)
            yield fd
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, saved)
    finally:
        try:
            if exclusive:
                fcntl.ioctl(fd, termios.TIOCNXCL)
        finally:
            os.close(fd)


def read_chunks(fd, timeout):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            continue
        if not chunk:
            return
        yield chunk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--device', help='Explicit Linux UART device')
    source.add_argument('--stdin', action='store_true', help='Read prerecorded protocol frames')
    parser.add_argument('--seconds', type=int, required=True, choices=range(1, 16))
    parser.add_argument('--raw', action='store_true', help='Write signed 16-bit little-endian PCM to stdout')
    args = parser.parse_args()

    reader = nullcontext(sys.stdin.fileno()) if args.stdin else open_uart(args.device)
    try:
        with reader as fd:
            pcm = collect_pcm(read_chunks(fd, args.seconds * 2 + 4),
                              args.seconds * FRAMES_PER_SECOND)
        if args.raw:
            sys.stdout.buffer.write(pcm)
            return

        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from voice_runtime import ASR_URL, recognize
        transcript = recognize(pcm, ASR_URL)
        if not transcript:
            raise RuntimeError('没有从 XVF3800 音频中识别出文字')
        print(transcript)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
