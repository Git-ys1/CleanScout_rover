"""One-shot RGB-D requests across the voice, preview and relay processes."""
import base64
import json
import os
import re
import subprocess
import time
import unicodedata
import uuid
from pathlib import Path

import voice_scene

RUN = voice_scene.ROOT / 'run'
REQUEST = RUN / 'photo-request.json'
RESULT = RUN / 'photo-result.json'
LATEST = RUN / 'photo-voice.json'
ACK = RUN / 'photo-ack'
TTL = 600

_TARGET = r'(?:(?:面前|前面|前方|眼前|中间|正中间)的?)?(?:这[个件块只]?|那个)?(?:物品|零件|物体|东西|工件|配件|螺丝|瓶子)?'
_DEST = r'(?:给我|回来|到(?:手机|app|应用|网页|云端|平台)(?:上|里|端)?)?'
_RETURN = rf'(?:回传|传回|发回|上传|发送|发|传){_DEST}'
_PHOTO = re.compile(
    rf'(?:再)?(?:拍(?:摄)?(?:一?个|一?张|一下|一张新的)?(?:现场)?(?:照(?:片儿?)?|相片?|图片|图)|拍一张|拍下来)'
    rf'(?:(?:并且?|然后|再)?(?:{_RETURN}|给我(?:看看)?|回来))?'
    rf'|(?:把)?(?:照片|图片|画面|现场照片)(?:给我)?(?:回传|上传|传回|发回|发|传){_DEST}'
    rf'|(?:回传|上传|发给我|发我|发来|传回)(?:一?张|一下|一个)?(?:现场|当前|前方|现在)?的?(?:照片|图片|画面|图)')
_MEASURE = re.compile(
    rf'(?:测量|测|量|量量|测测|识别|看|检测)(?:一下|一测|一量)?{_TARGET}的?(?:尺寸|大小|长宽|有多大|多大)'
    rf'|{_TARGET}(?:有多大|多大|的?(?:尺寸|大小|长宽)(?:是|有)?多少)'
    rf'|(?:测量|测一下|量一下)(?:这个)?(?:零件|物体|物品|工件)')


def photo_intent(text, *, spoken=False):
    s = re.sub(r'[\s，。,.！!？?、]', '', unicodedata.normalize('NFKC', text).lower())
    s = re.sub(r'^(?:(?:爱丽丝|艾丽丝)(?:01|零一|零幺)?|小车|机器人|麻烦你|请你|请问|请|帮我|给我|现在|你)+', '', s)
    s = re.sub(r'(?:吧|呀|呢|啊|好吗|可以吗)$', '', s)
    if spoken:
        # Observed ASR homophones. Only normalize within an explicit camera phrase.
        s = re.sub(r'^派(?=(?:一?[张格个])?(?:照|图片))', '拍', s)
        s = re.sub(r'^拍格(?=照)', '拍个', s)
        s = re.sub(r'^拍照照片', '拍照片', s)
        s = re.sub(r'(?<=照)篇(?=[发法]给我$)', '片', s)
        s = re.sub(r'(照片?)法给我$', r'\1发给我', s)
        s = re.sub(r'(?<=照片)回转(?=$|给我|到)', '回传', s)
        s = re.sub(r'^回转(?=图片|照片|画面)', '回传', s)
        if s in ('拍招', '拍照回船'):
            return 'photo'
        # The onboard recognizer confuses the syllables of 测量、零件、尺寸.
        # Require a complete request, including 尺寸, before accepting these.
        if s == '测量零坚存' or re.fullmatch(r'[测侧色克][量良](?:零[件间])?尺[寸存]', s):
            return 'measure'
    if _PHOTO.fullmatch(s):
        return 'photo'
    if len(s) >= 4 and _MEASURE.fullmatch(s):
        return 'measure'
    return None


def _write(path, value):
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf8', opener=lambda p, f: os.open(p, f, 0o600)) as out:
        out.write(value)
    tmp.replace(path)


def capture(mode):
    if mode not in ('photo', 'measure'):
        raise ValueError('未知拍摄方式')
    if voice_scene.camera_owner():
        raise RuntimeError('相机正在执行其他任务，稍后再拍吧。')
    import fcntl
    RUN.mkdir(exist_ok=True)
    with (RUN / 'photo.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('正在拍摄，请稍后再试。')
        start = time.monotonic()
        job = dict(id=uuid.uuid4().hex, start=start, mode=mode)
        _write(REQUEST, json.dumps(job))
        try:
            voice_scene.ensure_preview(wait_ready=False)
            while time.monotonic() - start < 14:
                if RESULT.exists():
                    value = json.loads(RESULT.read_text(encoding='utf8'))
                    if value['id'] == job['id']:
                        if value.get('error'):
                            raise RuntimeError(value['error'])
                        return value
                if voice_scene.camera_owner():
                    raise RuntimeError('相机已让给其他任务，这次没有拍照。')
                time.sleep(.06)
            raise RuntimeError('没有收到新的相机画面，请检查相机连接。')
        finally:
            REQUEST.unlink(missing_ok=True)
            RESULT.unlink(missing_ok=True)


def handle_frame(frame, samples):
    """Called by the only D435 owner. No capture, encoding or measurement when idle."""
    if not REQUEST.exists():
        samples.clear()
        return
    job = json.loads(REQUEST.read_text(encoding='utf8'))
    stamp = frame.monotonic_timestamp
    age = time.monotonic() - stamp
    if not 0 <= age < 1.5 or not 0 < stamp - job['start'] < 14:
        return
    if samples and samples[0][0] != job['id']:
        samples.clear()
    if samples and samples[-1][1] >= stamp:
        return
    import cv2
    image = frame.color_bgr
    reply = '已拍摄现场照片。'
    if job['mode'] == 'measure':
        try:
            from part_size import estimate, annotate
            samples.append((job['id'], stamp, estimate(frame)))
            if len(samples) < 3:
                return
            image, reply = annotate(image, [s[2] for s in samples])
        except ValueError as exc:
            reply = '无法估算尺寸。' + str(exc)
        except Exception as exc:
            print('Size unavailable:', type(exc).__name__, flush=True)
            reply = '无法估算尺寸，请检查深度相机。'
    ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 92])
    result = dict(id=job['id'], mode=job['mode'], capturedAtMs=round((time.time() - (time.monotonic()-stamp))*1000),
                  message=reply)
    if ok:
        result['imageBase64'] = base64.b64encode(data).decode('ascii')
    else:
        result['error'] = '相机编码失败，请重试。'
    if REQUEST.exists() and json.loads(REQUEST.read_text())['id'] == job['id']:
        _write(RESULT, json.dumps(result))
        REQUEST.unlink(missing_ok=True)
    samples.clear()


def voice_photo(mode):
    try:
        print('[voice] camera request', mode, flush=True)
        value = capture(mode)
        _write(LATEST, json.dumps(value))
        deadline = time.monotonic() + 2.5
        detail = value['message'] if mode == 'measure' else ''
        while time.monotonic() < deadline:
            if ACK.exists() and ACK.read_text() == value['id']:
                print('[voice] photo acknowledged', value['id'][:8], flush=True)
                return '照片已回传，请在应用里查看。' + detail
            time.sleep(.08)
        print('[voice] photo acknowledgement pending', flush=True)
        return '拍好了，暂时没收到回传确认。' + detail
    except RuntimeError as exc:
        print('[voice] camera busy or frame unavailable', flush=True)
        return str(exc)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print('[voice] camera request failed', type(exc).__name__, flush=True)
        return '拍照没有完成，请检查相机和预览服务。'


def publish_photos(send, ws, stop):
    """Only the most recent onsite capture is shared, including after reconnect."""
    sent = None
    retry = 0
    while not stop.wait(.2):
        try:
            if not LATEST.exists():
                continue
            stat = LATEST.stat()
            if time.time() - stat.st_mtime > TTL:
                continue
            if sent == stat.st_mtime_ns:
                if retry is None or time.monotonic() < retry:
                    continue
                if ACK.exists() and ACK.read_text() == current_id:
                    retry = None
                    continue
            photo = json.loads(LATEST.read_text(encoding='utf8'))
            current_id = photo['id']
            send(dict(type='VOICE_PHOTO', **photo), expected_socket=ws)
            sent, retry = stat.st_mtime_ns, time.monotonic() + 2.
        except (OSError, ValueError, KeyError, RuntimeError):
            stop.wait(1.)


def acknowledge(photo_id):
    if isinstance(photo_id, str) and re.fullmatch('[0-9a-f]{32}', photo_id):
        _write(ACK, photo_id)
