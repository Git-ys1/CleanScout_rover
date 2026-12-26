"""Run an offline Mandarin voice in the existing sherpa-onnx environment."""

import array
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import wave


SCRIPT = Path(__file__).resolve()
AGENT = SCRIPT.parents[1]
MODEL = SCRIPT.parent / 'models' / 'vits-piper-zh_CN-huayan-medium'
MAX_TEXT_LENGTH = 200


class FastTTS:
    worker_module = 'voice_tts.fast_tts'

    def __init__(self):
        self._process = None
        self._start()

    def _start(self):
        python = AGENT / 'voice_asr/.venv/bin/python'
        self._process = subprocess.Popen(
            [str(python), '-B', '-u', '-m', self.worker_module, '--worker'],
            cwd=str(AGENT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )
        try:
            self._receive(timeout=15)
        except (OSError, ValueError, RuntimeError):
            self.close()
            raise

    def _receive(self, timeout):
        stdout = self._process.stdout
        if not select.select([stdout], [], [], timeout)[0]:
            raise TimeoutError('Offline speech synthesis timed out')
        line = os.read(stdout.fileno(), 4096)
        if not line:
            raise RuntimeError('Offline speech synthesis process exited')
        reply = json.loads(line)
        if not reply.get('ok'):
            raise RuntimeError(reply['error'])

    def synthesize(self, text, path):
        text = text.strip()
        if not text or len(text) > MAX_TEXT_LENGTH:
            raise ValueError(f'Expected 1–{MAX_TEXT_LENGTH} characters for speech')
        if self._process is None:
            self._start()
        request = json.dumps({'text': text, 'path': str(Path(path).resolve())})
        try:
            self._process.stdin.write((request + '\n').encode('utf-8'))
            self._receive(timeout=8)
        except (OSError, ValueError, RuntimeError):
            self.close()
            raise

    def close(self):
        process = self._process
        if process is None:
            return
        self._process = None
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        process.stdin.close()
        process.stdout.close()


def _load_voice():
    import sherpa_onnx

    onnx = MODEL / 'zh_CN-huayan-medium.onnx'
    tokens = MODEL / 'tokens.txt'
    data_dir = MODEL / 'espeak-ng-data'
    for path in (onnx, tokens, data_dir):
        if not path.exists():
            raise FileNotFoundError(f'Missing offline speech asset {path.name}')

    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(onnx), tokens=str(tokens), data_dir=str(data_dir)
            ),
            num_threads=min(3, len(os.sched_getaffinity(0))),
        ),
        max_num_sentences=1,
        silence_scale=0.3,
    )
    if not config.validate():
        raise RuntimeError('Invalid offline speech synthesis configuration')
    voice = sherpa_onnx.OfflineTts(config)
    voice.generate('你好。')
    return voice


def _write_wav(voice, text, path):
    audio = voice.generate(text, speed=1.04)
    samples = array.array('h', (
        max(-32768, min(32767, round(sample * 32768))) for sample in audio.samples
    ))
    if not samples:
        raise RuntimeError('Offline speech synthesis produced no samples')
    if sys.byteorder == 'big':
        samples.byteswap()
    with wave.open(path, 'wb') as output:
        output.setparams((1, 2, audio.sample_rate, 0, 'NONE', ''))
        output.writeframes(samples.tobytes())


def _reply(error=None):
    reply = {'ok': True} if error is None else {'ok': False, 'error': str(error)[:500]}
    os.write(sys.stdout.fileno(), (json.dumps(reply) + '\n').encode('utf-8'))


def _run_worker(load_voice=_load_voice):
    try:
        voice = load_voice()
    except (OSError, RuntimeError, TypeError, ImportError) as error:
        _reply(error)
        return

    _reply()
    for line in sys.stdin:
        request = json.loads(line)
        try:
            _write_wav(voice, request['text'], request['path'])
        except (OSError, RuntimeError, ValueError, wave.Error) as error:
            _reply(error)
        else:
            _reply()


if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    _run_worker()
