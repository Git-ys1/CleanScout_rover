"""Send 16 kHz speech to the XVF3800 speaker receiver on the existing I²C bus."""

import audioop
from contextlib import contextmanager
import errno
import os
import struct
import subprocess
import time

from .device_audio import speaker_enabled, speaker_volume


BUS = '/dev/i2c-4'
RECEIVER = 0x2D
CODEC = 0x18
I2C_SLAVE = 0x0703
SAMPLES_PER_PACKET = 128
PCM_BYTES_PER_PACKET = 2 * SAMPLES_PER_PACKET
PREFILL_SAMPLES = 2048
VOLUME_RANGE_DB = 30
DATA, START, ABORT, EOF = b'\x01', b'\x02', b'\x03', b'\x04'
PLAYING, ENDING, FAULT = 1, 2, 4
STATUS = struct.Struct('<BBHHH')
RETRY_DELAYS = (.003, .008, .018, .035)
TRANSIENT = {errno.ENXIO, errno.ETIMEDOUT, getattr(errno, 'EREMOTEIO', 121)}


@contextmanager
def bus_connection():
    fd = os.open(BUS, os.O_RDWR | os.O_CLOEXEC)
    try:
        yield fd
    finally:
        os.close(fd)


def select_slave(fd, address):
    import fcntl

    fcntl.ioctl(fd, I2C_SLAVE, address)


def transmit(fd, data):
    for delay in (*RETRY_DELAYS, None):
        try:
            if os.write(fd, data) != len(data):
                raise RuntimeError('Incomplete XVF3800 I²C write')
            return
        except OSError as error:
            if delay is None or error.errno not in TRANSIENT:
                raise
            time.sleep(delay)
            # ABORT and two-byte codec register assignments are idempotent.
            # For audio, an I/O error does not prove the packet was lost.
            if data == ABORT or len(data) == 2:
                continue
            flags, _, queued, sequence = receiver_status(fd)
            if flags & FAULT:
                raise
            if data.startswith(DATA):
                sent = struct.unpack_from('<H', data, 1)[0]
                if sequence == sent + 1:
                    return
                if sequence != sent or flags & ENDING:
                    raise
            elif data == START:
                if flags & PLAYING:
                    return
                if not queued or flags & ENDING:
                    raise
            elif data == EOF:
                if flags & ENDING:
                    return
                if not flags & PLAYING:
                    raise
            else:
                raise


def receiver_status(fd):
    for delay in (*RETRY_DELAYS, None):
        try:
            data = os.read(fd, STATUS.size)
            break
        except OSError as error:
            if delay is None or error.errno not in TRANSIENT:
                raise
            time.sleep(delay)
    if len(data) != STATUS.size:
        raise RuntimeError('Incomplete XVF3800 I²C status')
    magic, flags, free, queued, sequence = STATUS.unpack(data)
    if magic != 0xA7 or flags & ~(PLAYING | ENDING | FAULT) or free + queued != 4096:
        raise RuntimeError('XVF3800 playback firmware is unavailable')
    return flags, free, queued, sequence


def configure_codec(fd, attenuation_db):
    select_slave(fd, CODEC)
    transmit(fd, bytes((0, 0)))  # Page zero
    transmit(fd, bytes((1, 0x80)))  # Reset while the amplifier is disabled
    time.sleep(0.02)
    volume = 2 * attenuation_db
    settings = {
        0: 0, 2: 0, 3: 0x21, 7: 0x0A, 8: 0, 9: 0x30,
        101: 1, 102: 0, 41: 0, 43: 0x80 | volume, 44: 0x80 | volume,
        82: 0x80, 92: 0x80, 86: 0x09, 93: 0x09, 37: 0xC0,
    }
    # 24.576 MHz MCLK / (128 × 4), stereo I²S slave with 32-bit slots.
    for register, value in settings.items():
        transmit(fd, bytes((register, value)))
    time.sleep(0.03)
    for register in (43, 44):
        transmit(fd, bytes((register, volume)))
    select_slave(fd, RECEIVER)


def encode_packets(pcm):
    state = (0, 0)
    for offset in range(0, len(pcm), PCM_BYTES_PER_PACKET):
        block = pcm[offset:offset + PCM_BYTES_PER_PACKET].ljust(PCM_BYTES_PER_PACKET, b'\0')
        sequence = offset // PCM_BYTES_PER_PACKET
        header = struct.pack('<HhB', sequence, *state)
        encoded, state = audioop.lin2adpcm(block, 2, state)
        yield DATA + header + encoded


def playback_pcm(wav):
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-loglevel', 'error', '-i', str(wav), '-t', '30',
         '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1'],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=5)
    if not result.stdout or len(result.stdout) % 2:
        raise RuntimeError('No 16 kHz speech data for the XVF3800')
    return result.stdout


def scale_playback_volume(pcm, volume):
    if volume == 100:
        return pcm
    if volume == 0:
        return bytes(len(pcm))
    attenuation_db = VOLUME_RANGE_DB * (100 - volume) / 100
    return audioop.mul(pcm, 2, 10 ** (-attenuation_db / 20))


class I2cSpeaker:
    def __init__(self, attenuation_db=24):
        if type(attenuation_db) is not int or not 0 <= attenuation_db <= 60:
            raise ValueError('attenuation_db must be an integer from 0 to 60')
        self.attenuation_db = attenuation_db

    def check(self):
        with bus_connection() as fd:
            select_slave(fd, RECEIVER)
            receiver_status(fd)

    def __call__(self, wav, interrupt, *, on_start=None, emergency=False):
        def cancelled():
            return interrupt.is_set() or not speaker_enabled()

        if cancelled():
            return
        volume = 100 if emergency else speaker_volume()
        if not volume:
            return
        try:
            pcm = playback_pcm(wav)
        except subprocess.SubprocessError as error:
            raise RuntimeError('Unable to resample speaker audio') from error
        pcm = scale_playback_volume(pcm, volume)
        if cancelled():
            return
        with bus_connection() as fd:
            select_slave(fd, RECEIVER)
            receiver_status(fd)
            transmit(fd, ABORT)
            try:
                configure_codec(fd, self.attenuation_db)
                return self._stream(fd, pcm, interrupt, cancelled, on_start)
            finally:
                select_slave(fd, RECEIVER)
                transmit(fd, ABORT)

    def _stream(self, fd, pcm, interrupt, cancelled, on_start):
        _, free, _, _ = receiver_status(fd)
        sent = 0
        started = False
        deadline = time.monotonic() + len(pcm) / 32000 + 3

        def start():
            transmit(fd, START)
            if on_start is not None:
                on_start()

        for packet in encode_packets(pcm):
            while free < SAMPLES_PER_PACKET:
                if interrupt.wait(0.004) or cancelled():
                    return
                flags, free, _, _ = receiver_status(fd)
                if flags & FAULT or time.monotonic() >= deadline:
                    # An underrun needs a full reset, not a continuation at the
                    # last packet. Only a pending pre-motion notice may replay.
                    raise TimeoutError('XVF3800 playback buffer stopped accepting audio')
            if cancelled():
                return
            transmit(fd, packet)
            sent += 1
            free -= SAMPLES_PER_PACKET
            if not started and sent * SAMPLES_PER_PACKET >= PREFILL_SAMPLES:
                if cancelled():
                    return
                start()
                started = True
        if cancelled():
            return
        if not started:
            start()
        transmit(fd, EOF)
        while not interrupt.wait(0.008) and time.monotonic() < deadline:
            if cancelled():
                return
            flags, _, queued, sequence = receiver_status(fd)
            if flags & FAULT or sequence != sent:
                raise RuntimeError('XVF3800 rejected one or more speech packets')
            if not (flags & PLAYING) and queued == 0:
                return True
        if not cancelled():
            raise TimeoutError('XVF3800 playback did not finish')
