"""Serve one Windows headset client over its authenticated SSH connection."""

import base64
from array import array
from collections import deque
import fcntl
from functools import partial
import json
import os
from pathlib import Path
import queue
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib import request

from voice_local.device_audio import HEADSET_SESSION_LOCK, headset_enabled, headset_volume
from voice_actions import VoiceActions, short_command
from voice_runtime import (ASR_URL, RATE, SAMPLES, XVF_CAPTURE as CAPTURE, _capture,
                           boost_quiet_speech, is_voice_turn, recognize, render_speech, spoken_reply)


ROOT = Path(__file__).resolve().parents[1]
MAX_WAV_BYTES = 3 * 1024 * 1024 - 1024
CONTROL_BYTES = 2048
LISTEN_MODES = (b'listen', b'listen-local', b'listen-neural', b'listen-local-neural')


def send(event, **fields):
    print(json.dumps({'event': event, **fields}), flush=True)


def read_controls(commands, closed):
    pending = bytearray()
    try:
        while True:
            chunk = os.read(sys.stdin.fileno(), CONTROL_BYTES)
            if not chunk:
                return
            pending.extend(chunk)
            while b'\n' in pending:
                line, _, pending = pending.partition(b'\n')
                if len(line) > CONTROL_BYTES or (
                        line not in (b'probe', b'played', b'failed', b'voice-failed') + LISTEN_MODES
                        and not line.startswith(b'answer ')):
                    return
                commands.put_nowait(bytes(line))
            if len(pending) > CONTROL_BYTES:
                return
    except (OSError, queue.Full):
        pass
    finally:
        closed.set()


def receive(commands, closed, timeout):
    deadline = time.monotonic() + timeout
    while not closed.is_set() and time.monotonic() < deadline:
        try:
            return commands.get(timeout=0.25)
        except queue.Empty:
            pass
    try:
        return commands.get_nowait()
    except queue.Empty:
        return b''


def prepare_capture():
    device = Path(CAPTURE['capture_device'])
    if not stat.S_ISCHR(device.stat().st_mode) or not os.access(str(device), os.R_OK):
        raise RuntimeError('XVF3800 UART cannot be opened by the Agent user')
    subprocess.run(['bash', str(ROOT / 'voice_asr' / 'start.sh'), '--background'],
                   check=True, timeout=5, stdout=sys.stderr)
    opener = request.build_opener(request.ProxyHandler({}))
    health_url = ASR_URL.rsplit('/', 1)[0] + '/health'
    for attempt in range(5):
        try:
            with opener.open(health_url, timeout=1) as response:
                if json.load(response).get('success') is True:
                    return
        except OSError:
            if attempt < 4:
                time.sleep(0.5)
    raise RuntimeError('Local recognition service is unavailable')


def trailing_silence_ms(pcm):
    samples = array('h', pcm)
    threshold_energy = CAPTURE['vad_rms_threshold'] ** 2 * SAMPLES
    end = len(samples)
    while end >= SAMPLES:
        if sum(value * value for value in samples[end - SAMPLES:end]) >= threshold_energy:
            break
        end -= SAMPLES
    return (len(samples) - end) * 1000 // RATE


def request_windows_answer(commands, closed, index, system_prompt, history, message):
    messages = [{'role': 'system', 'content': system_prompt}] + history + [message]
    send('answer_request', index=index, messages=messages)
    line = receive(commands, closed, 2.5)
    if line.startswith(b'answer '):
        try:
            result = json.loads(line[7:])
            if result['index'] == index and isinstance(result['text'], str):
                return result['text'].strip()[:200]
        except (UnicodeError, ValueError, TypeError, KeyError):
            pass
    return ''


def playback_confirmation(commands, closed):
    ack = receive(commands, closed, 65)
    if ack.startswith(b'answer '):
        # A timed-out Windows answer can arrive before the cloud reply is played.
        ack = receive(commands, closed, 65)
    return ack


def headset_level():
    return headset_volume() if headset_enabled() else 0


def serve(commands, closed, fast_tts=None, windows_answers=False, windows_voice=False, actions=None):
    from agent import VOICE_SYSTEM_PROMPT, generate_reply

    cloud_answer = partial(generate_reply, voice_fast=True)
    history = deque(maxlen=8)
    index = 0
    next_check = 0
    audible = True

    def stop_capture():
        nonlocal next_check, audible
        now = time.monotonic()
        if now >= next_check:
            audible = headset_level() > 0
            next_check = now + 0.25
        return closed.is_set() or not audible

    send('ready')
    with tempfile.TemporaryDirectory(prefix='headset-', dir=str(ROOT / 'run')) as directory:
        path = Path(directory) / 'reply.wav'
        while not closed.is_set():
            if stop_capture():
                closed.wait(0.25)
                continue
            start = time.monotonic()
            outcome = actions.collect() if actions else None
            if outcome:
                transcript = None
            else:
                pcm = _capture(CAPTURE, lambda: stop_capture() or bool(actions and actions.finished()))
                if not pcm or stop_capture():
                    continue
                start = time.monotonic()
                send('processing', seconds=round(len(pcm) / (2 * RATE), 2),
                     silence_ms=trailing_silence_ms(pcm))
                transcript = recognize(boost_quiet_speech(pcm), ASR_URL)
            recognized = time.monotonic()
            if (not outcome and not is_voice_turn(transcript) and not short_command(transcript)) or closed.is_set():
                if not closed.is_set():
                    send('unclear')
                    send('ready')
                continue
            index += 1
            reply = outcome or (actions.handle(transcript) if actions else '')
            answer_engine = 'device' if reply else 'cloud'
            if not reply and windows_answers:
                answer = partial(request_windows_answer, commands, closed, index, VOICE_SYSTEM_PROMPT)
                reply = spoken_reply(answer, history, transcript, short=True)
                if reply:
                    answer_engine = 'local'
            if not reply and not closed.is_set():
                reply = spoken_reply(cloud_answer, history, transcript, short=True)
            if not reply or closed.is_set():
                continue
            volume = headset_level()
            if not volume:
                send('ready')
                continue
            answered = time.monotonic()
            timings = {'asr_ms': round((recognized - start) * 1000),
                       'answer_ms': round((answered - recognized) * 1000),
                       'answer_engine': answer_engine}
            if windows_voice:
                send('speech_request', text=reply, volume=volume, **timings)
                ack = playback_confirmation(commands, closed)
                if ack == b'played':
                    if transcript:
                        history.extend(({'role': 'user', 'content': transcript},
                                        {'role': 'assistant', 'content': reply}))
                    send('ready')
                    continue
                if ack != b'voice-failed':
                    return
                answered = time.monotonic()
            tts_engine = 'fallback'
            if windows_voice and fast_tts is not None:
                try:
                    fast_tts.synthesize(reply, path)
                    tts_engine = 'local'
                except (OSError, ValueError, RuntimeError):
                    print('Fast voice unavailable; using the previous voice', file=sys.stderr, flush=True)
                    path.unlink(missing_ok=True)
            if not path.is_file():
                if not render_speech(reply, path, {'reply_voice': 'xiaoyi'}, closed, is_reply=True):
                    return
                tts_engine = 'orange-pi'
            if closed.is_set():
                return
            volume = headset_level()
            if not volume:
                path.unlink()
                send('ready')
                continue
            if path.stat().st_size > MAX_WAV_BYTES:
                raise RuntimeError('The synthesized reply exceeded the headset audio limit')
            send('reply', wav=base64.b64encode(path.read_bytes()).decode('ascii'), volume=volume,
                 tts_ms=round((time.monotonic() - answered) * 1000),
                 tts_engine=tts_engine, **timings)
            path.unlink()
            if playback_confirmation(commands, closed) != b'played':
                return
            if transcript:
                history.extend(({'role': 'user', 'content': transcript},
                                {'role': 'assistant', 'content': reply}))
            send('ready')


def main():
    from agent import VOICE_SYSTEM_PROMPT

    if sys.argv[1:]:
        raise RuntimeError('The headset service takes no command-line arguments')
    commands = queue.Queue(maxsize=4)
    closed = threading.Event()
    threading.Thread(target=read_controls, args=(commands, closed), daemon=True).start()
    send('hello', protocol=3, voice_persona=VOICE_SYSTEM_PROMPT)
    command = receive(commands, closed, 12)
    if command != b'probe' and command not in LISTEN_MODES:
        return
    prepare_capture()
    if command == b'probe':
        send('ready')
        return

    lock_path = ROOT / 'run' / 'headset.lock'
    with lock_path.open('a') as lock, HEADSET_SESSION_LOCK.open('a') as headset_lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(headset_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fast_tts = None
        try:
            from voice_tts.fast_tts import FastTTS

            fast_tts = FastTTS()
        except (ImportError, OSError, ValueError, RuntimeError):
            print('Fast voice could not start; using the previous voice', file=sys.stderr, flush=True)
        actions = VoiceActions()
        try:
            serve(commands, closed, fast_tts, windows_answers=b'-local' in command,
                  windows_voice=b'-neural' in command, actions=actions)
        finally:
            actions.cancel()
            if fast_tts is not None:
                fast_tts.close()


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'Headset session ended ({type(error).__name__})', file=sys.stderr, flush=True)
        sys.exit(1)
