"""Run the onboard voice assistant and its speech recognizer on the Orange Pi."""

import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
from urllib import request
import wave
import sqlite3

from patrol import Journal
from patrol_dialog import PatrolDialog
from thermal_runtime import ThermalMonitor
from voice_runtime import (RATE, XVF_CAPTURE, VoiceRuntime, _stop_process,
                           boost_quiet_speech, recognize)


ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'run'
CONFIG = ROOT / 'voice_local' / 'config.json'
ASR_ORIGIN = 'http://127.0.0.1:17011'


@contextmanager
def offline_asr():
    directory = ROOT / 'voice_asr'
    process = subprocess.Popen([str(directory / '.venv/bin/python'), '-B',
                                str(directory / 'server.py'), '--port', '17011'], cwd=directory)
    try:
        client = request.build_opener(request.ProxyHandler({}))
        deadline = time.monotonic() + 15
        while process.poll() is None and time.monotonic() < deadline:
            try:
                with client.open(ASR_ORIGIN + '/health', timeout=1) as response:
                    if json.load(response).get('success') is True:
                        break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError('Offline speech recognition did not become available')
        yield ASR_ORIGIN + '/recognize', process
    finally:
        _stop_process(process)


class OfflineVoice:
    def __init__(self):
        from voice_tts.fast_tts import FastTTS

        self.engine = FastTTS()
        self.name = 'huayan'

    def synthesize(self, text, destination):
        self.engine.synthesize(text, destination)

    def close(self):
        self.engine.close()


def verify(reply, voice, asr_url):
    fixture = next((ROOT / 'voice_asr' / 'models').glob('*/test_wavs/0.wav'))
    with wave.open(str(fixture), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, RATE):
            raise RuntimeError('Unexpected ASR fixture format')
        pcm = source.readframes(source.getnframes())
    started = time.monotonic()
    transcript = recognize(boost_quiet_speech(pcm), asr_url)
    if not transcript:
        raise RuntimeError('Offline ASR returned no text')
    recognized = time.monotonic()
    question = '我该怎么称呼你？'
    name = reply.answer([], question)
    if '爱丽丝01' not in name:
        raise RuntimeError('Offline Agent did not identify itself as Alice 01')
    history = [{'role': 'user', 'content': question}, {'role': 'assistant', 'content': name}]
    started_reply = time.monotonic()
    answer = reply.answer(history, transcript)
    answered = time.monotonic()
    if not answer or '爱丽丝01' in answer:
        raise RuntimeError('Offline Agent did not answer the conversation prompt')
    with tempfile.TemporaryDirectory(prefix='voice-check-', dir=RUN) as directory:
        wav = Path(directory) / 'alice.wav'
        voice.synthesize(answer, wav)
        with wave.open(str(wav), 'rb') as audio:
            if audio.getnframes() <= 0 or audio.getsampwidth() != 2:
                raise RuntimeError('Offline voice returned no 16-bit PCM')
    elapsed = time.monotonic() - answered
    print(f'Offline checks passed. ASR {recognized - started:.2f}s, '
          f'follow-up {answered - started_reply:.2f}s, {voice.name} TTS {elapsed:.2f}s.', flush=True)


@contextmanager
def active_session():
    from voice_local.speaker_i2c import BUS, I2cSpeaker

    capture = Path(XVF_CAPTURE['capture_device'])
    if not stat.S_ISCHR(capture.stat().st_mode) or not os.access(capture, os.R_OK):
        raise RuntimeError('XVF3800 capture UART is unavailable')
    config = json.loads(CONFIG.read_text(encoding='utf-8'))
    output = I2cSpeaker(config.get('attenuation_db', 24))
    with (RUN / 'headset.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                output.check()
                break
            except (OSError, RuntimeError):
                print('ReSpeaker 0x2D unavailable; temperature monitor running, voice disabled.', flush=True)
                time.sleep(5)
        settings = dict(XVF_CAPTURE, chat_enabled=True, alarm_enabled=config.get('alarm_enabled') is True,
                        emergency_alarm=True, short_replies=True, playback_device=BUS, speaker_volume_control=True,
                        automatic_bottle_grasp=True)
        yield settings, output


def serve(reply, voice, asr_url, asr_process, settings, output, monitor, patrol):
    settings['asr_url'] = asr_url
    if patrol:
        patrol.classify = reply.classify_inspection
    runtime = VoiceRuntime(settings, monitor.snapshot, lambda history, message: reply.answer(
        history, message['content']), synthesize=voice.synthesize, playback=output,
        warm_history=reply.warm_history, patrol=patrol)
    runtime.start()
    print(f'Offline voice assistant ready ({voice.name}).', flush=True)
    asr_process.wait()
    raise RuntimeError('Offline speech recognition exited; restarting the assistant')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('verify', 'serve'))
    args = parser.parse_args()
    RUN.mkdir(exist_ok=True)
    from voice_local.reply import LocalReply

    if args.mode == 'serve':
        try:
            patrol = PatrolDialog(Journal())
        except (sqlite3.Error, OSError) as exc:
            print(f'Patrol journal unavailable ({type(exc).__name__})', flush=True)
            patrol = None
        monitor = ThermalMonitor(observe=patrol.observe if patrol else None)
    session = active_session() if args.mode == 'serve' else nullcontext((None, None))
    with session as (settings, output), offline_asr() as (asr_url, asr_process):
        reply = LocalReply()
        try:
            voice = OfflineVoice()
            try:
                if args.mode == 'verify':
                    verify(reply, voice, asr_url)
                else:
                    serve(reply, voice, asr_url, asr_process, settings, output, monitor, patrol)
            finally:
                voice.close()
        finally:
            reply.close()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
