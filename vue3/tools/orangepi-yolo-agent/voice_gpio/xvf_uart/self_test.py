"""Verify the C encoder, serial frame receiver and existing ASR with a fixture."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import os
import pty
import subprocess
import sys
import termios
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
import wave

from capture import FRAME_BYTES, FRAMES_PER_SECOND, PCM_BYTES, collect_pcm, open_uart, read_chunks


FOLDER = Path(__file__).resolve().parent
AGENT = FOLDER.parents[1]
TEST_ENCODER = r"""
#include <assert.h>
#include <stdio.h>
#include "xvf_pcm_frame.h"

int main(void)
{
    int32_t channels[XVF_MIC_CHANNELS * XVF_PCM_FRAME_SAMPLES] = {0};
    int16_t samples[XVF_PCM_FRAME_SAMPLES];
    uint8_t frame[XVF_PCM_FRAME_BYTES];
    uint32_t sequence = UINT32_MAX - 1;
    for (unsigned channel = 0; channel < XVF_MIC_CHANNELS; ++channel) {
        unsigned first = channel * XVF_PCM_FRAME_SAMPLES;
        channels[first] = INT32_MIN;
        channels[first + 1] = INT32_MAX;
        channels[first + 2] = channel == 0 ? 65536 * 400 : 0;
    }
    xvf_pcm_mix(channels, samples);
    assert(samples[0] == INT16_MIN);
    assert(samples[1] == INT16_MAX);
    assert(samples[2] == 100);
    while (fread(samples, sizeof(samples[0]), XVF_PCM_FRAME_SAMPLES, stdin)
           == XVF_PCM_FRAME_SAMPLES) {
        for (unsigned channel = 0; channel < XVF_MIC_CHANNELS; ++channel) {
            for (unsigned sample = 0; sample < XVF_PCM_FRAME_SAMPLES; ++sample)
                channels[channel * XVF_PCM_FRAME_SAMPLES + sample] = (int32_t)samples[sample] * 65536;
        }
        xvf_pcm_mix(channels, samples);
        xvf_pcm_pack(frame, sequence++, samples);
        if (fwrite(frame, 1, sizeof(frame), stdout) != sizeof(frame))
            return 1;
    }
    return ferror(stdin) || fflush(stdout) == EOF;
}
"""


def verify_decoder(encoded, pcm):
    chunks = (encoded[i:i + 113] for i in range(0, len(encoded), 113))
    assert collect_pcm(chunks, len(pcm) // PCM_BYTES) == pcm

    corrupted = bytearray(encoded)
    corrupted[FRAME_BYTES + 14] ^= 1
    assert collect_pcm([b'garbage', corrupted], 2) == pcm[2 * PCM_BYTES:4 * PCM_BYTES]
    try:
        collect_pcm([corrupted[:3 * FRAME_BYTES]], 2)
    except RuntimeError:
        return
    raise AssertionError('Receiver joined audio across a missing frame')


def verify_uart(encoded, pcm):
    master, slave = pty.openpty()
    try:
        original = termios.tcgetattr(slave)
        with open_uart(os.ttyname(slave)) as fd:
            assert termios.tcgetattr(fd)[4:6] == [termios.B460800] * 2
            os.write(master, encoded[:2 * FRAME_BYTES])
            assert collect_pcm(read_chunks(fd, 1), 2) == pcm[:2 * PCM_BYTES]
        assert termios.tcgetattr(slave) == original
    finally:
        os.close(master)
        os.close(slave)


def verify_voice_runtime(encoder, runtime_path):
    sys.path.insert(0, str(AGENT))
    from voice_gpio.xvf_uart import capture as uart

    spec = spec_from_file_location('xvf_voice_runtime_test', runtime_path)
    voice = module_from_spec(spec)
    spec.loader.exec_module(voice)
    speech = b'\x15\x00' * 4800
    pcm = bytes(9600) + speech + bytes(22400)
    encoded = subprocess.run([encoder], input=pcm, stdout=subprocess.PIPE,
                             check=True, timeout=10).stdout
    master, slave = pty.openpty()
    ready = Event()
    stop = Event()

    @contextmanager
    def open_test_uart(path):
        with open_uart(path) as fd:
            ready.set()
            yield fd

    try:
        config = {'capture_source': 'xvf3800_uart', 'capture_device': os.ttyname(slave), 'capture_gain': 48,
                  'vad_rms_threshold': 400}
        with patch.object(uart, 'open_uart', open_test_uart), ThreadPoolExecutor(1) as executor:
            capture = executor.submit(voice._capture, config, stop.is_set)
            try:
                assert ready.wait(2), 'Runtime did not open the test UART'
                for i in range(0, len(encoded), FRAME_BYTES * 2):
                    if capture.done():
                        break
                    os.write(master, encoded[i:i + FRAME_BYTES * 2])
                assert b'\xf0\x03' * 4800 in capture.result(timeout=5)
            finally:
                stop.set()
    finally:
        os.close(master)
        os.close(slave)
    print('Agent voice runtime accepted a UART utterance via the existing voice activity detector',
          flush=True)


def main():
    fixture = next((AGENT / 'voice_asr/models').glob('*/test_wavs/0.wav'))
    with wave.open(str(fixture), 'rb') as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        pcm = wav.readframes(wav.getnframes())
    bytes_per_second = PCM_BYTES * FRAMES_PER_SECOND
    seconds = (len(pcm) + bytes_per_second - 1) // bytes_per_second
    pcm = pcm.ljust(seconds * bytes_per_second, b'\0')

    with TemporaryDirectory(dir=FOLDER, prefix='frame-test-') as directory:
        encoder = str(Path(directory) / 'fixture_encoder')
        subprocess.run(
            ['gcc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-I', str(FOLDER),
             str(FOLDER / 'xvf_pcm_frame.c'), '-x', 'c', '-', '-o', encoder],
            input=TEST_ENCODER.encode(), check=True, timeout=15)
        encoded = subprocess.run([encoder], input=pcm, stdout=subprocess.PIPE,
                                 check=True, timeout=10).stdout
        if len(sys.argv) > 1:
            verify_voice_runtime(encoder, Path(sys.argv[1]))
    verify_decoder(encoded, pcm)
    verify_uart(encoded, pcm)
    print('C mixer and encoder, CRC, sequence wrap, frame loss and Linux UART setup passed', flush=True)

    command = [sys.executable, '-B', str(FOLDER / 'capture.py'), '--stdin', '--seconds', str(seconds)]
    reply = subprocess.run(command, input=encoded, stdout=subprocess.PIPE, check=True, timeout=35)
    assert reply.stdout.decode('utf-8').strip().startswith('对我做了介绍')
    print('Existing local Mandarin recognizer accepted the protocol fixture', flush=True)


if __name__ == '__main__':
    main()
