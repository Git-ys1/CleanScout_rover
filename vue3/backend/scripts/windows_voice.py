"""Synthesize to a temporary WAV and play only on the chosen Windows endpoint."""
import argparse
from array import array
from collections import deque
import ctypes as c
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave


class WaveFormat(c.Structure):
    _pack_ = 1
    _fields_ = [('tag', c.c_uint16), ('channels', c.c_uint16), ('rate', c.c_uint32),
                ('bytes_per_second', c.c_uint32), ('block_align', c.c_uint16),
                ('bits', c.c_uint16), ('extra', c.c_uint16)]


class WaveHeader(c.Structure):
    _fields_ = [('data', c.c_void_p), ('length', c.c_uint32), ('recorded', c.c_uint32),
                ('user', c.c_size_t), ('flags', c.c_uint32), ('loops', c.c_uint32),
                ('next', c.c_void_p), ('reserved', c.c_size_t)]


def winmm():
    lib = c.WinDLL('winmm')
    lib.waveOutMessage.argtypes = [c.c_void_p, c.c_uint, c.c_size_t, c.c_size_t]
    lib.waveOutOpen.argtypes = [c.POINTER(c.c_void_p), c.c_uint, c.POINTER(WaveFormat),
                               c.c_size_t, c.c_size_t, c.c_uint]
    for name in ('waveOutPrepareHeader', 'waveOutWrite', 'waveOutUnprepareHeader'):
        getattr(lib, name).argtypes = [c.c_void_p, c.POINTER(WaveHeader), c.c_uint]
    lib.waveOutClose.argtypes = [c.c_void_p]
    lib.waveOutReset.argtypes = [c.c_void_p]
    return lib


def outputs(lib):
    # DRV_QUERYFUNCTIONINSTANCEID and DRV_QUERYFUNCTIONINSTANCEIDSIZE.
    for number in range(lib.waveOutGetNumDevs()):
        size = c.c_uint32()
        if lib.waveOutMessage(number, 0x812, c.addressof(size), 0) or not 2 <= size.value <= 4096:
            continue
        endpoint = c.create_unicode_buffer(size.value // c.sizeof(c.c_wchar))
        if not lib.waveOutMessage(number, 0x811, c.addressof(endpoint), size.value):
            yield number, endpoint.value


def require_output(lib, endpoint):
    for number, candidate in outputs(lib):
        if endpoint.casefold() == candidate.casefold():
            return number
    raise RuntimeError('Configured Bluetooth output is not available')


def require_ok(result, action):
    if result:
        raise RuntimeError(f'{action} failed (WinMM {result})')


def play(lib, endpoint, source, on_start=None, *, volume=100):
    with wave.open(str(source) if isinstance(source, Path) else source, 'rb') as audio:
        channels, rate, width = audio.getnchannels(), audio.getframerate(), audio.getsampwidth()
        data = audio.readframes(audio.getnframes())
    play_pcm(lib, endpoint, (data,), rate=rate, channels=channels, width=width,
             on_start=on_start, volume=volume)


def scale_pcm16(data, volume):
    if volume == 100:
        return data
    gain = volume / 100
    samples = array('h', data)
    return array('h', (round(sample * gain) for sample in samples)).tobytes()


def play_pcm(lib, endpoint, blocks, *, rate=24000, channels=1, width=2, on_start=None, on_gap=None, volume=100):
    """Queue consecutive PCM blocks and keep every buffer alive through playback."""
    if type(volume) is not int or not 0 <= volume <= 100 or (width != 2 and volume != 100):
        raise ValueError('Volume requires a percentage and 16-bit PCM')
    blocks = iter(blocks)
    first = next(blocks, None)
    if not first:
        raise RuntimeError('No speech audio to play')
    fmt = WaveFormat(1, channels, rate, channels*rate*width, channels*width, width*8, 0)
    handle = c.c_void_p()
    queued = deque()
    header_size = c.sizeof(WaveHeader)

    def release_finished():
        while queued and queued[0][1].flags & 1:  # WHDR_DONE
            _, header = queued[0]
            require_ok(lib.waveOutUnprepareHeader(handle, c.byref(header), header_size), 'Releasing played audio')
            queued.popleft()

    def submit(data):
        if not data or len(data) % fmt.block_align:
            raise ValueError('Invalid PCM block length')
        data = scale_pcm16(data, volume)
        pcm = c.create_string_buffer(data)
        header = WaveHeader(c.addressof(pcm), len(data))
        require_ok(lib.waveOutPrepareHeader(handle, c.byref(header), header_size), 'Preparing speech')
        queued.append((pcm, header))
        require_ok(lib.waveOutWrite(handle, c.byref(header), header_size), 'Playing speech')

    # A concrete waveform device ID is always used. WAVE_MAPPER is never used.
    require_ok(lib.waveOutOpen(c.byref(handle), require_output(lib, endpoint), c.byref(fmt), 0, 0, 0), 'Opening Bluetooth output')
    try:
        submit(first)
        if on_start:
            on_start()
        for data in blocks:
            release_finished()
            if not queued and on_gap:
                on_gap()
            submit(data)
        remaining = sum(header.length for _, header in queued) / fmt.bytes_per_second
        deadline = time.monotonic() + remaining + 3
        while queued:
            release_finished()
            if not queued:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('Bluetooth playback did not finish')
            time.sleep(0.02)
    finally:
        if queued:
            lib.waveOutReset(handle)
            for _, header in queued:
                lib.waveOutUnprepareHeader(handle, c.byref(header), header_size)
        lib.waveOutClose(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--endpoint')
    parser.add_argument('--wav-file', type=Path, help='Play an existing PCM WAV on this endpoint')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args()
    lib = winmm()
    if args.list:
        print(json.dumps(list(outputs(lib))))
        return
    if not args.endpoint:
        raise RuntimeError('A specific endpoint is required')
    require_output(lib, args.endpoint)
    if args.check:
        print('Bluetooth endpoint ready')
        return
    if args.wav_file:
        play(lib, args.endpoint, args.wav_file)
        return
    text = sys.stdin.buffer.read(4097).decode('utf-8').strip()
    if not text or len(text) > 420:
        raise RuntimeError('Speech must contain 1 to 420 characters')
    with tempfile.TemporaryDirectory(prefix='cleanscout-voice-') as temp:
        wav = Path(temp) / 'speech.wav'
        script = Path(__file__).with_name('synthesize-windows.ps1')
        command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                   '-File', str(script), '-OutputFile', str(wav)]
        subprocess.run(command, input=text.encode('utf-8'), check=True, timeout=12,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        play(lib, args.endpoint, wav)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
