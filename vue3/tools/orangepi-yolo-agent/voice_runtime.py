"""Opt-in device playback, conversation, and onsite ReSpeaker commands."""

import io
import errno
import json
import math
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from operator import mul
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit

from thermal_runtime import thermal_scene_text
from patrol import label, valid
from patrol_dialog import spoken_time, temperature
from photo_capture import photo_intent, voice_photo
from voice_actions import (HAND_STOP, PRESET_NOTICE, PRESET_RETRY, PRIORITY_BOTTLE, VoiceActions, cancels_preset,
                           normalize, priority_grasp, short_command)


CONFIG_PATH = Path(__file__).resolve().with_name('.voice.json')
ASR_URL = 'http://127.0.0.1:17001/recognize'
TTS_COMMAND = ['sh', str(CONFIG_PATH.parent / 'voice_tts' / 'speak.sh'),
               '-v', 'cmn', '-s', '150', '-w', '{wav}', '--stdin']
NEURAL_REPLY_TTS = [sys.executable, str(CONFIG_PATH.parent / 'voice_tts' / 'neural.py'), '-w', '{wav}']
VOICE_STYLE = (
    '这是现场口语对话。表述自然、友好，允许稍微活泼。先理解这句话和前文，第一句直接回答。'
    '闲聊用一两句，普通问题用两三句，尽量控制在九十个汉字以内。'
    '用户低落或遇到麻烦时，先接住情绪，再给建议。说完即可，无需每次反问。'
    '用纯口语和自然标点。不用标题、列表、舞台动作、恭维或模板式自我介绍。'
    '用户追问时沿用前文已经明确的信息。信息不足且影响答案时，只问一个具体问题。'
    '把必要的专业词讲清楚。涉及物理量就说准确的名称，例如用“密度更小”，不要用“变轻”代替。'
    '因果条件要准确，不把有前提的结论说成普遍规律。'
    '只聊天，不执行车、机械臂或相机动作。不声称已执行动作，也不编造实时传感器读数。'
)
ALSA_NAMED_PCM = re.compile(r'(?:plug)?hw:CARD=[A-Za-z_][A-Za-z0-9_]*,DEV=\d+')
UART_DEVICE = re.compile(r'/dev/ttyS[0-9]+')
RATE = 16000
BLOCK_MS = 20
SAMPLES = RATE * BLOCK_MS // 1000
XVF_CAPTURE = {'capture_source': 'xvf3800_uart', 'capture_device': '/dev/ttyS4',
               'capture_gain': 48, 'vad_rms_threshold': 110, 'minimum_capture_blocks': 75,
               'end_silence_blocks': 24}
SHORT_GREETINGS = frozenset(('你好', '嗨', '在吗', '谢谢', '早安', '晚安', '再见'))
WARNINGS = {
    'warning': '温度异常预警。请周围人员检查异常热源。',
    'danger': '高温风险警报。请周围人员立即检查异常热源。',
}
DANGER_CALL = '请注意！检测到危险高温！请附近人员立即过来检查热源！'
DANGER_LISTEN_SECONDS = 4
GRASP_CHECK = '正在启动脚本，确认后会开爪回位。'
INCIDENT_QUESTION = re.compile(
    r'怎么回事|怎么了|什么情况|出了?什么事|发生.{0,3}什么|有什么危险|哪里.{0,4}(?:异常|高温)'
    r'|(?:为什么|怎么|为何).{0,6}(?:报警|警报|呼救)|报什么警|报警原因'
    r'|(?:现在|现场|当前).{0,8}温度|温度.{0,7}(?:多少|多高|怎样|怎么样|异常|检测|情况)'
    r'|(?:多少度|多高的温度|汇报.{0,4}情况|报告.{0,4}情况|热点在哪|热源在哪|还在[升降]温)'
)
THERMAL_QUESTION = re.compile(r'温度检测|温度.{0,5}(?:多少|多高|趋势)|热点在哪|热源在哪|还在[升降]温|现在多少度|当前温度')


def _log(message):
    print(f'[voice] {message}', file=sys.stderr, flush=True)


def _named_pcm(value, key):
    if not isinstance(value, str) or not ALSA_NAMED_PCM.fullmatch(value):
        raise ValueError(f'{key} must be an explicit named ALSA PCM, e.g. plughw:CARD=Array,DEV=0')
    return value


def _load_settings(config_path):
    try:
        config = json.loads(Path(config_path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    alarm = config.get('alarm_enabled') is True
    chat = config.get('chat_enabled') is True
    if not (alarm or chat):
        return None
    if not sys.platform.startswith('linux'):
        raise ValueError('ALSA voice runtime is Linux-only')
    playback_device = _named_pcm(config.get('playback_device'), 'playback_device')
    tts = config.get('tts_command', TTS_COMMAND)
    if (not isinstance(tts, list) or not tts or not all(isinstance(item, str) and item for item in tts)
            or sum(part.count('{wav}') for part in tts) != 1 or '{wav}' in tts[0]):
        raise ValueError('tts_command must contain argv and one {wav} output placeholder')
    source = config.get('capture_source', 'alsa')
    reply_voice = config.get('reply_voice', 'local')
    if chat and reply_voice not in ('local', 'xiaoyi'):
        raise ValueError('reply_voice must be local or xiaoyi')
    for program in ('aplay', tts[0], *(['arecord'] if chat and source == 'alsa' else [])):
        if not shutil.which(program):
            raise ValueError(f'Executable unavailable: {program}')
    settings = {'alarm_enabled': alarm, 'chat_enabled': chat, 'playback_device': playback_device,
                'tts_command': tts, 'reply_voice': reply_voice}
    if chat:
        capture_device = config.get('capture_device')
        capture_gain = 1
        if source == 'alsa':
            capture_device = _named_pcm(capture_device, 'capture_device')
            channels = config.get('capture_channels', 2)
            channel = config.get('capture_channel', 0)
            if type(channels) is not int or type(channel) is not int or not 0 <= channel < channels <= 8:
                raise ValueError('capture_channel must be within capture_channels (1–8)')
        elif source == 'xvf3800_uart':
            if not isinstance(capture_device, str) or not UART_DEVICE.fullmatch(capture_device):
                raise ValueError('XVF3800 capture_device must name a Linux port, e.g. /dev/ttyS4')
            channels, channel = 1, 0
            capture_gain = config.get('capture_gain', 48)
            if type(capture_gain) is not int or not 1 <= capture_gain <= 128:
                raise ValueError('XVF3800 capture_gain must be an integer between 1 and 128')
        else:
            raise ValueError('capture_source must be alsa or xvf3800_uart')
        threshold = config.get('vad_rms_threshold', 400)
        if type(threshold) is not int or not 1 <= threshold <= 20000:
            raise ValueError('vad_rms_threshold must be between 1 and 20000')
        asr_url = config.get('asr_url', ASR_URL)
        address = urlsplit(asr_url)
        if (address.hostname not in ('127.0.0.1', '::1', 'localhost') or address.scheme != 'http'
                or address.username or address.password or address.path != '/recognize'
                or address.query or address.fragment):
            raise ValueError('asr_url must be a loopback /recognize URL')
        settings.update(capture_source=source, capture_device=capture_device, capture_channels=channels,
                        capture_channel=channel, capture_gain=capture_gain,
                        vad_rms_threshold=threshold, asr_url=asr_url)
    return settings


def _mono_block(raw, channels, channel, gain=1):
    samples = array('h')
    samples.frombytes(raw)
    if sys.byteorder != 'little':
        samples.byteswap()
    mono = samples[channel::channels]
    if gain != 1:
        mono = array('h', (max(-32768, min(32767, sample * gain)) for sample in mono))
    level = math.sqrt(sum(sample * sample for sample in mono) / len(mono))
    if sys.byteorder != 'little':
        mono.byteswap()
    return mono.tobytes(), level


class Utterance:
    """Energy gate for a mono 16 kHz PCM stream with a short pre-roll."""

    def __init__(self, threshold, minimum_blocks=0, silence_blocks=33):
        self.threshold = threshold
        self.minimum_blocks = minimum_blocks
        self.silence_blocks = silence_blocks
        self.pre_roll = deque(maxlen=15)
        self.blocks = None
        self.voiced_run = 0
        self.voiced_total = 0
        self.silent_run = 0

    def feed(self, pcm, level):
        voiced = level >= self.threshold
        if self.blocks is None:
            self.pre_roll.append(pcm)
            self.voiced_run = self.voiced_run + 1 if voiced else 0
            if self.voiced_run == 4:
                self.blocks = list(self.pre_roll)
                self.voiced_total = self.voiced_run
            return None
        self.blocks.append(pcm)
        self.voiced_total += int(voiced)
        self.silent_run = 0 if voiced else self.silent_run + 1
        if (len(self.blocks) < self.minimum_blocks
                or (self.silent_run < self.silence_blocks and len(self.blocks) < 600)):
            return None
        audio = b''.join(self.blocks) if self.voiced_total >= 9 else b''
        self.__init__(self.threshold, self.minimum_blocks, self.silence_blocks)
        return audio


class _NoRedirects(request.HTTPRedirectHandler):
    # The recorder is scoped to loopback, including after a server redirect.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def recognize(pcm, url):
    wav = io.BytesIO()
    with wave.open(wav, 'wb') as stream:
        stream.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        stream.writeframes(pcm)
    boundary = 'cleanscout-' + uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
             'Content-Type: audio/wav\r\n\r\n',
             f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="lang"\r\n\r\nzh\r\n--{boundary}--\r\n']
    body = parts[0].encode() + wav.getvalue() + parts[1].encode()
    req = request.Request(url, data=body, method='POST', headers={
        'Content-Type': f'multipart/form-data; boundary={boundary}', 'Accept': 'application/json',
    })
    opener = request.build_opener(request.ProxyHandler({}), _NoRedirects())
    with opener.open(req, timeout=30) as response:
        result = json.loads(response.read(256 * 1024))
    if result.get('success') is not True or not isinstance(result.get('data', {}).get('text'), str):
        raise RuntimeError('Local speech recognizer returned no transcript')
    return result['data']['text'].strip()[:1200]


def boost_quiet_speech(pcm):
    samples = array('h', pcm)
    if not samples:
        return pcm
    peak = max(max(samples), -min(samples))
    if peak >= 25000:
        return pcm
    blocks = (samples[offset:offset + SAMPLES] for offset in range(0, len(samples), SAMPLES))
    levels = sorted(sum(map(mul, block, block)) / SAMPLES for block in blocks)
    active_level = math.sqrt(sum(levels[-12:]) / min(12, len(levels)))
    gain = min(12, 25000 / max(1, peak),
               2300 / max(1, active_level))
    return array('h', (round(value * gain) for value in samples)).tobytes() if gain > 1 else pcm


def is_voice_turn(text):
    words = ''.join(char for char in text if char.isalnum())
    return len(words) >= 3 or words in SHORT_GREETINGS


def recognize_pending(pcm, url):
    """A second pass on short, unclear audio may only cancel, never confirm."""
    # The 15-block pre-roll includes the four blocks that triggered VAD.
    # Restore 80 ms of context for the streaming recognizer without waiting.
    text = recognize(bytes(4 * SAMPLES * 2) + pcm, url)
    if is_voice_turn(text) or cancels_preset(text):
        return text
    if len(pcm) <= 2 * RATE * 2:
        alternate = recognize(bytes(RATE // 4) + pcm + bytes(RATE // 2), url)
        if cancels_preset(alternate):
            return '取消'
    return ''


def spoken_reply(generate_reply, history, text, *, short=False):
    content = text if short else VOICE_STYLE + '\n\n用户说：' + text
    message = {'role': 'user', 'content': content}
    return generate_reply(list(history), message).strip()[:400]


def _fresh_thermal_status(status, now_ms):
    captured = status.get('capturedAtMs')
    return isinstance(captured, (int, float)) and 0 <= now_ms - captured <= 15000


def alert_message(status, seen, now_ms):
    """Return one phrase for a fresh, unseen warning/danger event."""
    level = status.get('level')
    alert_id = status.get('alertId')
    if (level not in WARNINGS or not isinstance(alert_id, str) or not alert_id or alert_id in seen
            or not _fresh_thermal_status(status, now_ms)):
        return None
    seen.append(alert_id)
    return level, WARNINGS[level]


def _incident_report(incident, current, now_ms):
    trigger = f"触发警报时，相机朝向的区域测到最高 {incident['maxC']:.1f} 摄氏度。"
    return trigger + _current_temperature_reply(current, now_ms) + '请检查现场热源。'


def _current_temperature_reply(current, now_ms):
    result = {
        'danger': '目前仍是高温风险。',
        'warning': '目前处于预警级别。',
        'normal': '目前低于预警阈值。',
    }.get(current.get('level'))
    maximum = current.get('maxC')
    if (not result or not _fresh_thermal_status(current, now_ms)
            or not isinstance(maximum, (int, float)) or not math.isfinite(maximum)):
        return '目前没有最新测温数据。'
    return (spoken_time(current['capturedAtMs']) + f'，最新最高温度是 {maximum:.1f} 摄氏度，{result}'
            + thermal_scene_text(current))


def _stop_process(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _audio_command(argv, interrupt, timeout, input_bytes=None):
    with subprocess.Popen(argv, stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        deadline = time.monotonic() + timeout
        try:
            while not interrupt.is_set() and time.monotonic() < deadline:
                try:
                    process.communicate(input=input_bytes, timeout=0.05)
                    if process.returncode:
                        raise RuntimeError(f'{Path(argv[0]).name} exited {process.returncode}')
                    return False
                except subprocess.TimeoutExpired:
                    input_bytes = None
            if interrupt.is_set():
                return True
            raise RuntimeError(f'{Path(argv[0]).name} timed out')
        finally:
            _stop_process(process)


def render_speech(text, path, config, interrupt, is_reply=False):
    speech = text.encode('utf-8')
    commands = [config.get('tts_command', TTS_COMMAND)]
    if is_reply and config.get('reply_voice') == 'xiaoyi':
        commands.insert(0, NEURAL_REPLY_TTS)
    for template in commands:
        command = [part.replace('{wav}', str(path)) for part in template]
        try:
            timeout = 18 if template is NEURAL_REPLY_TTS else 15
            if _audio_command(command, interrupt, timeout, speech) or interrupt.is_set():
                return False
            if path.stat().st_size <= 44:
                raise RuntimeError('TTS produced an empty WAV')
            return True
        except (OSError, RuntimeError) as error:
            if template is not NEURAL_REPLY_TTS:
                raise
            _log(f'neural reply unavailable ({type(error).__name__}); using local voice')
            path.unlink(missing_ok=True)


class _Speaker:
    def __init__(self, config, synthesize=None, playback=None):
        self.config = config
        self.synthesize = synthesize
        self.playback = playback
        self.condition = threading.Condition()
        self.alarm = None
        self.reply = None
        self.playing = None
        self.playing_text = ''
        self.last_finished = 0
        self.rearm_delay = .45
        self.interrupt = threading.Event()
        self.fixed_audio = {}

    def prepare_arm_prompts(self):
        """Cache only fixed local speech, before the playback thread starts."""
        if not self.synthesize:
            return
        with tempfile.TemporaryDirectory(prefix='arm-speech-') as directory:
            for i, text in enumerate((GRASP_CHECK, PRESET_NOTICE, PRESET_RETRY)):
                path = Path(directory) / f'{i}.wav'
                try:
                    self.synthesize(text, path)
                    audio = path.read_bytes()
                    if len(audio) > 44 and audio.startswith(b'RIFF'):
                        self.fixed_audio[text] = audio
                except (OSError, ValueError, RuntimeError):
                    _log('fixed speech unavailable, will synthesize on demand')
                    break
        _log(f'prepared {len(self.fixed_audio)} arm prompts')

    def busy(self):
        with self.condition:
            return bool(self.alarm or self.reply or self.playing or time.monotonic() - self.last_finished < self.rearm_delay)

    def ordinary_playback(self):
        with self.condition:
            # Never listen for our own instructions, e.g. the spoken command guide.
            return (not self.alarm and self.playing in ('reply', 'arm_result')
                    and self.playing_text not in (GRASP_CHECK, PRESET_NOTICE, PRESET_RETRY)
                    and PRIORITY_BOTTLE not in normalize(self.playing_text)
                    and '停止抓取' not in normalize(self.playing_text))

    def interrupt_ordinary(self):
        with self.condition:
            if self.alarm or self.playing not in (None, 'reply', 'arm_result'):
                return
            if self.reply and self.reply[0] in ('reply', 'arm_result') and self.reply[3] is None:
                self.reply = None
            if self.playing:
                self.interrupt.set()
                self.condition.wait_for(lambda: not self.playing or self.alarm, timeout=2)

    def enqueue_alarm(self, level, text, *, quiet_seconds=0):
        with self.condition:
            if quiet_seconds and (self.alarm or self.reply or self.playing
                                  or time.monotonic() - self.last_finished < quiet_seconds):
                return
            if self.alarm and self.alarm[0] == 'danger' and level == 'warning':
                return
            self.alarm = (level, text)
            if level == 'danger' and self.config.get('emergency_alarm'):
                self.reply = None
            if self.playing in ('reply', 'arm_result') or (level == 'danger' and self.playing in ('warning', 'incident_report')):
                self.interrupt.set()
            self.condition.notify()

    def enqueue_reply(self, text, on_start=None, *, arm_result=False):
        with self.condition:
            self.reply = ('arm_result' if arm_result else 'reply', text, on_start, None)
            self.condition.notify()

    def announce_grasp(self, preflight=None, *, text=GRASP_CHECK):
        # Suppress motion if the speaker is muted, interrupted or cannot finish the warning.
        done = threading.Event()
        started = threading.Event()
        def mark_started():
            with self.condition:
                started.set()
                self.condition.notify_all()
        notice = ('reply', text, mark_started, done)
        with self.condition:
            if self.alarm or self.playing or self.reply:
                return False
            self.reply = notice
            self.condition.notify_all()
            deadline = time.monotonic() + 10
            def finished():
                return self.reply is not notice and not self.playing
            self.condition.wait_for(lambda: started.is_set() or finished(), timeout=10)
            if preflight and started.is_set() and not self.alarm and not self.interrupt.is_set():
                preflight()
            completed = self.condition.wait_for(finished, timeout=max(0, deadline-time.monotonic()))
            if self.reply is notice:
                self.reply = None
            return completed and done.is_set() and not self.alarm

    def report_incident(self, text):
        with self.condition:
            self.alarm = None
            if self.playing == 'danger':
                self.interrupt.set()
            self.reply = ('incident_report', text, None, None)
            self.condition.notify()

    def run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.alarm or self.reply)
                on_start = done = None
                if self.alarm:
                    self.playing, text = self.alarm
                    self.alarm = None
                else:
                    self.playing, text, on_start, done = self.reply
                    self.reply = None
                self.playing_text = text
                self.interrupt.clear()
            try:
                emergency = self.config.get('emergency_alarm') and self.playing in ('danger', 'incident_report')
                try:
                    complete = self.speak(text, is_reply=self.playing in ('reply', 'arm_result'),
                                          on_start=on_start, emergency=emergency)
                except OSError as error:
                    # Only retry an interrupted notice or result. Never invoke
                    # the recognizer, worker or motion program a second time.
                    transient = isinstance(error, TimeoutError) or error.errno in (
                        errno.ENXIO, getattr(errno, 'EREMOTEIO', 121))
                    retryable = done is not None or self.playing == 'arm_result'
                    if not retryable or not transient or self.interrupt.wait(.12):
                        raise
                    _log('arm speech interrupted, replaying once')
                    complete = self.speak(text, is_reply=True)
                if done is not None and complete is True and not self.interrupt.is_set():
                    done.set()
            except (OSError, ValueError, RuntimeError) as error:
                _log(f'{self.playing} playback unavailable ({error})')
            finally:
                with self.condition:
                    self.playing = None
                    self.playing_text = ''
                    self.last_finished = time.monotonic()
                    # Spoken instructions contain the actual passphrase. Let echoes die
                    # away before open_uart flushes the input and starts a fresh capture.
                    self.rearm_delay = .08 if done and done.is_set() and text == GRASP_CHECK else .45
                    self.condition.notify_all()

    def speak(self, text, is_reply=False, on_start=None, emergency=False):
        with tempfile.TemporaryDirectory(prefix='cleanscout-voice-') as directory:
            path = Path(directory) / 'speech.wav'
            if text in self.fixed_audio:
                path.write_bytes(self.fixed_audio[text])
            elif self.synthesize is None:
                if not render_speech(text, path, self.config, self.interrupt, is_reply):
                    return
            else:
                self.synthesize(text, path)
            if self.interrupt.is_set():
                return
            if self.playback is not None:
                options = {'on_start': on_start} if on_start else {}
                if self.config.get('capture_source') == 'xvf3800_uart':
                    def stream_started():
                        _log('speaker stream started')
                        if on_start:
                            on_start()
                    options['on_start'] = stream_started
                if emergency:
                    options['emergency'] = True
                return self.playback(path, self.interrupt, **options)
            else:
                _audio_command(['aplay', '-q', '-D', self.config['playback_device'], str(path)], self.interrupt, 60)


def _capture_uart(device, threshold, gain, interrupted, minimum_blocks=0, silence_blocks=33,
                  finish_when_idle=None, hand_audio=None):
    from voice_gpio.xvf_uart.capture import FrameDecoder, open_uart

    decoder = FrameDecoder()
    detector = Utterance(threshold, minimum_blocks, silence_blocks)
    expected = None
    previous_half = b''
    with open_uart(device) as fd:
        last_frame = time.monotonic()
        while not interrupted():
            if finish_when_idle and detector.blocks is None and finish_when_idle():
                break
            if time.monotonic() - last_frame >= 3:
                raise RuntimeError('XVF3800 UART has not returned valid audio frames')
            if not select.select([fd], [], [], 0.05)[0]:
                continue
            try:
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                continue
            if not chunk:
                raise RuntimeError('XVF3800 UART capture has ended')
            for sequence, samples in decoder.feed(chunk):
                if expected is None:
                    _log('XVF3800 UART received valid audio')
                last_frame = time.monotonic()
                if expected is not None and sequence != expected:
                    detector = Utterance(threshold, minimum_blocks, silence_blocks)
                    previous_half = b''
                expected = (sequence + 1) & 0xffffffff
                if not previous_half:
                    previous_half = samples
                    continue
                mono, level = _mono_block(previous_half + samples, 1, 0, gain)
                previous_half = b''
                pcm = detector.feed(mono, level)
                if hand_audio:
                    hand_audio(detector.blocks is None and not pcm)
                if pcm and not interrupted():
                    return pcm
    return b''


def _capture(config, interrupted):
    threshold = config['vad_rms_threshold']
    if config.get('capture_source') == 'xvf3800_uart':
        return _capture_uart(config['capture_device'], threshold, config.get('capture_gain', 1), interrupted,
                             config.get('minimum_capture_blocks', 0), config.get('end_silence_blocks', 33),
                             config.get('finish_when_idle'), config.get('hand_audio'))

    detector = Utterance(threshold)
    channels = config['capture_channels']
    channel = config['capture_channel']
    block_bytes = SAMPLES * 2 * channels
    command = ['arecord', '-q', '-D', config['capture_device'], '-t', 'raw', '-f', 'S16_LE',
               '-r', str(RATE), '-c', str(channels)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0) as process:
        try:
            buffer = bytearray()
            last_audio = time.monotonic()
            while not interrupted():
                if not select.select([process.stdout], [], [], 0.05)[0]:
                    if time.monotonic() - last_audio >= 3:
                        raise RuntimeError('ALSA capture has not returned audio')
                    continue
                raw = os.read(process.stdout.fileno(), block_bytes)
                if not raw:
                    raise RuntimeError(f'ALSA capture has ended ({process.poll()})')
                last_audio = time.monotonic()
                buffer.extend(raw)
                while len(buffer) >= block_bytes:
                    mono, level = _mono_block(buffer[:block_bytes], channels, channel)
                    del buffer[:block_bytes]
                    pcm = detector.feed(mono, level)
                    if pcm and not interrupted():
                        return pcm
        finally:
            _stop_process(process)
    return b''


class VoiceRuntime:
    def __init__(self, settings, snapshot, generate_reply, *, synthesize=None, playback=None,
                 warm_history=None, patrol=None):
        self.settings = settings
        self.patrol = patrol
        self.patrol_notice = None
        self.snapshot = snapshot
        self.generate_reply = generate_reply
        self.speaker = _Speaker(settings, synthesize, playback)
        self.warm_history = warm_history
        self.incident_lock = threading.Lock()
        self.incident = None
        self.reported_danger_id = None
        self.actions = (VoiceActions(speaker_volume_control=settings.get('speaker_volume_control', False),
                                     announce_grasp=self._announce_grasp if settings.get('automatic_bottle_grasp') else None)
                        if settings.get('capture_source') == 'xvf3800_uart' else None)
        # Only the chat loop owns the UART and routes commands. The model thread
        # can finish a discarded answer but cannot speak or control a device.
        self.chat_pool = (ThreadPoolExecutor(max_workers=1, thread_name_prefix='voice-answer')
                          if self.actions and self.actions.announce_grasp else None)

    def _announce_grasp(self, preflight=None, *, text=GRASP_CHECK):
        with self.incident_lock:
            if self.incident is not None:
                return False
        if not self.speaker.announce_grasp(preflight, text=text):
            return False
        with self.incident_lock:
            return self.incident is None

    def _listen_priority(self, finished):
        """A restricted listen during chat. Never accept a yes during playback."""
        config = dict(self.settings, minimum_capture_blocks=45, end_silence_blocks=18,
                      finish_when_idle=finished)
        pcm = _capture(config, lambda: self.incident is not None or self.actions.finished())
        if not pcm or self.incident is not None:
            return None
        text = recognize(boost_quiet_speech(pcm), config['asr_url'])
        if self.incident is not None:
            return None
        if (priority_grasp(text) or normalize(text) in ('停止抓取', '停止机械臂', '取消抓取')
                or (self.actions.hand and normalize(text) in HAND_STOP)):
            return text
        return None

    def _handle_interruption(self, text):
        # Close the old command pipe before waiting for speaker output to drain.
        self.actions.cancel()
        self.speaker.interrupt_ordinary()
        if self.incident is not None:
            return
        reply = self.actions.handle(text)
        if reply and not self._play_confirmation_cue(reply) and self.incident is None:
            self.speaker.enqueue_reply(reply, arm_result=True)

    def _play_confirmation_cue(self, result):
        # A prompt may arrive during capture or while ASR is processing a turn.
        # In either case finish the cue before listening for a fresh response.
        if result not in (PRESET_NOTICE, PRESET_RETRY) or not self.actions or not self.actions.preset:
            return False
        if not self._announce_grasp(text=result):
            self.actions.cancel()
            _log('confirmation cue failed, cancelling preset grasp')
        else:
            _log('onsite confirmation cue completed')
        return True

    def _update_emergency_alarm(self, status, now_ms):
        with self.incident_lock:
            alert_id, maximum = status.get('alertId'), status.get('maxC')
            if (status.get('level') == 'danger' and isinstance(alert_id, str) and alert_id
                    and alert_id != self.reported_danger_id and _fresh_thermal_status(status, now_ms)
                    and isinstance(maximum, (int, float)) and math.isfinite(maximum)
                    and (self.incident is None or self.incident['alertId'] != alert_id)):
                self.incident = {'alertId': alert_id, 'maxC': maximum}
                extra = status.get('patrol') or {}
                if extra:
                    self.incident['location'] = label(extra['point'])
                    self.incident['captured'] = status['capturedAtMs']
                self.speaker.enqueue_alarm('danger', self._danger_call())
            elif self.incident is not None:
                self.speaker.enqueue_alarm('danger', self._danger_call(), quiet_seconds=DANGER_LISTEN_SECONDS)

    def _danger_call(self):
        if 'location' in self.incident:
            return (DANGER_CALL + self.incident['location'] + '，' + spoken_time(self.incident['captured'])
                    + '测到' + temperature(self.incident['maxC']) + '。')
        return DANGER_CALL

    def _reply_to_incident(self, text):
        with self.incident_lock:
            if self.incident is None:
                return False
            if (INCIDENT_QUESTION.search(''.join(char for char in text if char.isalnum()))
                    or re.search(r'巡检.*(?:发现|异常|问题|情况|总结)|(?:总结|汇报).*巡检', text)):
                report = _incident_report(self.incident, self.snapshot(), time.time() * 1000)
                if 'location' in self.incident:
                    report = ('报警位置是' + self.incident['location'] + '，触发时间是'
                              + spoken_time(self.incident['captured']) + '。' + report)
                self.reported_danger_id = self.incident['alertId']
                self.incident = None
                self.speaker.report_incident(report)
            return True

    def _patrol_notices(self, status, now_ms, seen):
        expired = self.patrol.poll_timeout()
        if self.incident is not None:
            self.patrol_notice = None
            return
        if expired:
            self.patrol_notice = (now_ms, '这次没有收到有效的新读数，请检查测温模块和本地存储。')
        meta = status.get('patrol') or {}
        if valid(status, now_ms):
            point = label(meta['point']) if meta else '当前视野'
            frame = status['capturedAtMs']
            value = temperature(status['maxC'])
            key = (status.get('alertId'), point)
            auto_retest = meta.get('kind') == 'retest' and meta.get('point', 0)>0 and not meta.get('explicit')
            title = '自动复测' if auto_retest else {'first':'首测', 'retest':'复测'}.get(meta.get('kind'), '测温')
            if (status['level'] == 'warning' and status['maxC'] >= status['warningC']
                    and key not in seen):
                seen.append(key)
                seen.append(frame)
                self.patrol_notice = None
                saved = '已记录。' if meta else ''
                self.speaker.enqueue_alarm('warning', f'{point}达到预警线。{spoken_time(frame)}，{title}最高{value}。{saved}请检查热源。')
            elif (meta.get('explicit') or auto_retest) and frame not in seen and status['level'] != 'danger':
                seen.append(frame)
                self.patrol_notice = (frame, f'{point}，{spoken_time(frame)}，{title}{value}，已记录。')
        if self.patrol_notice:
            at, note = self.patrol_notice
            if now_ms-at > 12000 or (self.actions and (self.actions.child or self.actions.pending)):
                self.patrol_notice = None
            elif not self.speaker.busy():
                self.speaker.enqueue_reply(note)
                self.patrol_notice = None

    def _alarm_loop(self):
        seen = deque(maxlen=128)
        while True:
            status = self.snapshot()
            now_ms = time.time() * 1000
            if self.settings.get('emergency_alarm'):
                self._update_emergency_alarm(status, now_ms)
                if self.patrol:
                    self._patrol_notices(status, now_ms, seen)
            else:
                alarm = alert_message(status, seen, now_ms)
                if alarm:
                    self.speaker.enqueue_alarm(*alarm)
            time.sleep(0.2)

    def _chat_loop(self):
        history = deque(maxlen=8)
        short_replies = self.settings.get('short_replies', False)
        answer = None
        while True:
            stage = 'action status'
            try:
                if self.incident is not None and self.actions and self.actions.replace_until is not None:
                    self.actions.cancel()
                if self.speaker.busy():
                    if answer is not None:
                        answer.cancel()
                        answer = None
                    if (self.chat_pool and self.incident is None and self.speaker.ordinary_playback()
                            and not self.actions.finished()):
                        stage = 'capture'
                        priority = self._listen_priority(lambda: not self.speaker.ordinary_playback())
                        if priority:
                            self._handle_interruption(priority)
                    else:
                        time.sleep(0.1)
                    continue
                if self.actions:
                    if answer is not None and self.actions.finished():
                        answer.cancel()
                        answer = None
                    result = self.actions.collect()
                    if result:
                        if self._play_confirmation_cue(result):
                            continue
                        if self.incident is None:
                            self.speaker.enqueue_reply(result, arm_result=True)
                        else:
                            self.actions.cancel()
                        continue
                if answer is not None:
                    if not answer.done():
                        stage = 'capture'
                        priority = self._listen_priority(answer.done)
                        if priority:
                            answer.cancel()
                            answer = None
                            self._handle_interruption(priority)
                        continue
                    stage = 'conversation'
                    completed, answer = answer, None
                    self._queue_answer(history, question, completed.result(), stage)
                    continue
                stage = 'capture'
                capture_settings = self.settings
                awaiting_grasp = bool(self.actions and self.actions.preset and self.actions.pending)
                if awaiting_grasp:
                    # Short confirmation/stop utterances only. Keep conversational VAD unchanged.
                    # Allow a brief pause between “我确认” and “安全抓取”.
                    capture_settings = dict(self.settings, minimum_capture_blocks=45, end_silence_blocks=24)
                elif self.actions and self.actions.hand:
                    capture_settings = dict(self.settings, minimum_capture_blocks=22, end_silence_blocks=12,
                                            hand_audio=self.actions.hand_audio)
                pcm = _capture(capture_settings, lambda: self.speaker.busy() or
                               bool(self.actions and self.actions.finished()))
                if not pcm:
                    continue
                stage = 'recognition'
                if short_replies:
                    pcm = boost_quiet_speech(pcm)
                transcribe = recognize_pending if awaiting_grasp else recognize
                text = transcribe(pcm, self.settings['asr_url'])
                if awaiting_grasp:
                    if not text:
                        _log('unclear response, no authorization; keeping original deadline')
                elif not text or (short_replies and not is_voice_turn(text) and
                                  not (self.actions and (short_command(text) or photo_intent(text, spoken=True)))):
                    _log('recognition returned no usable speech')
                    continue
                stage = 'command'
                if self._reply_to_incident(text):
                    if self.actions:
                        self.actions.cancel()
                    continue
                photo = photo_intent(text, spoken=True) if self.actions and not awaiting_grasp else None
                if photo:
                    if self.actions.child or self.actions.pending or self.actions.replace_until is not None:
                        self.speaker.enqueue_reply('请等机械臂任务结束后再拍照。')
                    elif self.chat_pool:
                        question = None
                        answer = self.chat_pool.submit(voice_photo, photo)
                    else:
                        self._queue_answer(history, None, voice_photo(photo), 'photo')
                    continue
                query = self.patrol.parse(text) if self.patrol and not awaiting_grasp else None
                if query and not (self.actions and self.actions.pending):
                    stage = 'inspection'
                    if query[0] == 'semantic' and self.chat_pool:
                        question = None
                        answer = self.chat_pool.submit(self.patrol.answer, query, text)
                        continue
                    reply = self.patrol.answer(query, text)
                elif self.settings.get('emergency_alarm') and THERMAL_QUESTION.search(text):
                    reply = _current_temperature_reply(self.snapshot(), time.time() * 1000)
                else:
                    reply = self.actions.handle(text) if self.actions else None
                    if self._play_confirmation_cue(reply):
                        continue
                    if reply is None:
                        if awaiting_grasp:
                            continue
                        stage = 'conversation'
                        if self.chat_pool:
                            question = text
                            answer = self.chat_pool.submit(spoken_reply, self.generate_reply,
                                                           tuple(history), text, short=short_replies)
                            continue
                        reply = spoken_reply(self.generate_reply, history, text, short=short_replies)
                self._queue_answer(history, text, reply, stage)
            except (OSError, ValueError, RuntimeError) as error:
                # Do not write captured audio, transcript or generated answer to the log.
                if (stage in ('capture', 'recognition') and self.actions
                        and (self.actions.preset or self.actions.hand or self.actions.replace_until is not None)
                        and self.actions.child):
                    # The operator can no longer stop this voice-started cycle by voice.
                    self.actions.cancel()
                    _log('voice stop channel lost, cancelling arm task')
                _log(f'voice chat unavailable at {stage} ({type(error).__name__}); retrying')
                time.sleep(3)

    def _queue_answer(self, history, text, reply, stage):
        with self.incident_lock:
            if not reply or self.incident is not None:
                return
            if stage == 'inspection' or text is None:
                # Keep sensor values out of general-purpose chat memory.
                self.speaker.enqueue_reply(reply)
                return
            history.extend([{'role': 'user', 'content': text}, {'role': 'assistant', 'content': reply}])
            on_start = partial(self.warm_history, tuple(history)) if self.warm_history else None
            _log(f'{stage} reply queued')
            self.speaker.enqueue_reply(reply, on_start)

    def start(self):
        if self.actions and self.actions.announce_grasp:
            self.speaker.prepare_arm_prompts()
        loops = [('voice-speaker', self.speaker.run)]
        if self.settings['alarm_enabled']:
            loops.append(('voice-thermal-alarm', self._alarm_loop))
        if self.settings['chat_enabled']:
            loops.append(('voice-chat', self._chat_loop))
        for name, target in loops:
            threading.Thread(name=name, target=target, daemon=True).start()
        _log(f"local playback configured for {self.settings['playback_device']}")


def start_voice_runtime(snapshot, generate_reply, config_path=CONFIG_PATH):
    """Enable the configured local voice paths without blocking the cloud Agent."""
    try:
        settings = _load_settings(config_path)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        _log(f'local voice disabled ({error})')
        return None
    if settings is None:
        return None
    if settings['chat_enabled'] and settings['asr_url'] == ASR_URL:
        script = CONFIG_PATH.parent / 'voice_asr' / 'start.sh'
        try:
            subprocess.run(['bash', str(script), '--background'], check=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            _log(f'local speech recognition startup failed ({type(error).__name__})')
    runtime = VoiceRuntime(settings, snapshot, generate_reply)
    runtime.start()
    return runtime
