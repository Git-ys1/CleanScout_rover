"""Authenticated cloud worker for the Orange Pi YOLO chat agent."""
import base64
import json
import queue
import sqlite3
import ssl
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import websocket

from agent import generate_reply, load_config
from item_memory import ItemMemory, command as item_command, describe as describe_sighting
from thermal_runtime import ThermalMonitor, thermal_scene_text
from patrol_sync import patrol_batch
from photo_capture import acknowledge, capture, photo_intent, publish_photos
from voice_local.device_audio import controls as control_audio_device
from voice_runtime import start_voice_runtime
from yolo_live import YoloLivePublisher


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / '.cloud-agent.json'
TOKEN_PATH = ROOT / '.cloud-agent-token'
MAX_USER_IMAGE_BYTES = 10 * 1024 * 1024
USER_IMAGE_MIME_TYPES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp'}


def read_config():
    raw = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    return {
        'cloud_ws_url': str(raw.get('cloud_ws_url', 'wss://api.hzhhds.top/ws/agents')).strip(),
        'device_id': str(raw.get('device_id', 'cleanscout-001')).strip(),
        'agent_id': str(raw.get('agent_id', 'orangepi-rk3588-main')).strip(),
        'agent_type': 'orangepi-yolo-agent',
        'heartbeat_seconds': max(3.0, float(raw.get('heartbeat_seconds', 10))),
        'reconnect_seconds': max(1.0, float(raw.get('reconnect_seconds', 3))),
        'max_frame_age_seconds': max(1.0, float(raw.get('max_frame_age_seconds', 10))),
        'fresh_frame_wait_seconds': max(0.0, float(raw.get('fresh_frame_wait_seconds', 5))),
        'debug_roots': [Path(value).expanduser() for value in raw.get(
            'debug_roots', ['/home/orangepi/rk3588_ai/debug_logs'])] + [ROOT / 'data/yolo'],
    }


def model_status():
    config = load_config()
    return bool(config['AGNES_API_KEY']), config['AGNES_MODEL']


def newest_yolo_frame(roots):
    newest = None
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob('latest_debug.jpg'):
            try:
                stat = path.stat()
            except OSError:
                continue
            if newest is None or stat.st_mtime > newest[0]:
                newest = (stat.st_mtime, path)
    return newest


def frame_status(config):
    newest = newest_yolo_frame(config['debug_roots'])
    if newest is None:
        return {'yoloReachable': False, 'latestFrameAt': '', 'imageAgeMs': 0}
    modified, _path = newest
    age = max(0.0, time.time() - modified)
    return {
        'yoloReachable': age <= config['max_frame_age_seconds'],
        'latestFrameAt': datetime.fromtimestamp(modified, timezone.utc).isoformat(),
        'imageAgeMs': round(age * 1000),
    }


def read_fresh_frame(config):
    deadline = time.monotonic() + config['fresh_frame_wait_seconds']
    while True:
        newest = newest_yolo_frame(config['debug_roots'])
        if newest is not None:
            modified, path = newest
            age = max(0.0, time.time() - modified)
            if age <= config['max_frame_age_seconds']:
                raw = path.read_bytes()
                if not raw.startswith(b'\xff\xd8\xff') or not raw.endswith(b'\xff\xd9'):
                    time.sleep(0.15)
                    raw = path.read_bytes()
                if not raw or len(raw) > 5 * 1024 * 1024:
                    raise RuntimeError('YOLO 截图为空或超过 5 MB')
                if not raw.startswith(b'\xff\xd8\xff') or not raw.endswith(b'\xff\xd9'):
                    raise RuntimeError('YOLO 截图写入未完成')
                return path, raw, modified, round(age * 1000)
        if time.monotonic() >= deadline:
            raise RuntimeError('没有找到 10 秒内更新的 YOLO 画面，请确认 YOLO 正在运行')
        time.sleep(0.25)


def text_content(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return '\n'.join(str(item.get('text', '')).strip() for item in value
                         if isinstance(item, dict) and item.get('text')).strip()
    return ''


def decode_user_image(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise RuntimeError('用户图片数据格式无效')
    mime_type = str(value.get('mimeType', '')).strip().lower()
    encoded = str(value.get('imageBase64', '')).strip()
    if mime_type not in USER_IMAGE_MIME_TYPES:
        raise RuntimeError('用户图片仅支持 JPEG、PNG、GIF 或 WebP')
    if not encoded:
        raise RuntimeError('用户图片为空')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise RuntimeError('用户图片 Base64 无效') from exc
    if not raw or len(raw) > MAX_USER_IMAGE_BYTES:
        raise RuntimeError('用户图片为空或超过 10 MB')
    valid_signature = (
        # Some phone and browser JPEG exports append metadata after the EOI marker.
        # The JPEG magic bytes are sufficient here; the model still performs decoding.
        (mime_type == 'image/jpeg' and raw.startswith(b'\xff\xd8\xff'))
        or (mime_type == 'image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n'))
        or (mime_type == 'image/gif' and raw[:6] in (b'GIF87a', b'GIF89a'))
        or (mime_type == 'image/webp' and raw.startswith(b'RIFF') and raw[8:12] == b'WEBP')
    )
    if not valid_signature:
        raise RuntimeError('用户图片内容与声明格式不一致')
    return {
        'data_url': 'data:{};base64,{}'.format(mime_type, encoded),
        'mime_type': mime_type,
        'image_name': str(value.get('imageName', '')).strip(),
    }


class CloudAgent:
    def __init__(self, config, token):
        self.config = config
        self.token = token
        self.socket = None
        self.send_lock = threading.Lock()
        self.stop_heartbeat = threading.Event()
        self.tasks = queue.Queue()
        self.audio_tasks = queue.Queue(maxsize=4)
        self.thermal = ThermalMonitor()
        self.voice = start_voice_runtime(self.thermal.snapshot, generate_reply)
        threading.Thread(target=self.task_loop, daemon=True).start()
        threading.Thread(target=self.audio_task_loop, daemon=True).start()

    def send(self, payload, expected_socket=None):
        raw = json.dumps(payload, ensure_ascii=False)
        with self.send_lock:
            if (not self.socket or not self.socket.sock or not self.socket.sock.connected
                    or (expected_socket is not None and self.socket is not expected_socket)):
                raise ConnectionError('cloud websocket is not connected')
            self.socket.send(raw)

    def health_payload(self):
        ready, model = model_status()
        return dict(frame_status(self.config), modelReady=ready, model=model)

    def register(self):
        health = self.health_payload()
        self.send({
            'type': 'AGENT_REGISTER',
            'token': self.token,
            'agentType': self.config['agent_type'],
            'deviceId': self.config['device_id'],
            'agentId': self.config['agent_id'],
            'capabilities': ['chat', 'yolo.snapshot', 'yolo.live', 'vision.analysis', 'thermal.snapshot',
                             'thermal.alert', 'voice.device', 'patrol.history', 'camera.photo'],
            'version': '1.0.0',
            **health,
            'ts': int(time.time() * 1000),
        })

    def heartbeat_loop(self):
        while not self.stop_heartbeat.wait(self.config['heartbeat_seconds']):
            try:
                self.send({
                    'type': 'AGENT_HEARTBEAT',
                    'deviceId': self.config['device_id'],
                    'agentId': self.config['agent_id'],
                    **self.health_payload(),
                    'ts': int(time.time() * 1000),
                })
            except Exception as exc:
                print('[cloud-agent] heartbeat failed: {}'.format(exc), flush=True)
                return

    def thermal_loop(self, stop):
        while not stop.is_set():
            try:
                self.send({'type': 'THERMAL_STATUS', 'thermal': self.thermal.snapshot()})
            except Exception:
                pass
            stop.wait(2)

    def on_open(self, ws):
        self.socket = ws
        self.stop_heartbeat.clear()
        self.register()
        threading.Thread(target=self.heartbeat_loop, daemon=True).start()
        self.thermal_stop = threading.Event()
        threading.Thread(target=self.thermal_loop, args=(self.thermal_stop,), daemon=True).start()
        self.live_stop = threading.Event()
        threading.Thread(target=publish_photos, args=(self.send, ws, self.live_stop), daemon=True).start()
        publisher = YoloLivePublisher(self.config, self.send, newest_yolo_frame)
        threading.Thread(target=publisher.run, args=(self.live_stop,), daemon=True).start()
        print('[cloud-agent] connected {}'.format(self.config['cloud_ws_url']), flush=True)

    def on_message(self, ws, raw):
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        message_type = payload.get('type')
        if message_type == 'AGENT_REGISTER_ACK':
            print('[cloud-agent] registered device={} agent={}'.format(
                payload.get('deviceId', ''), payload.get('agentId', '')), flush=True)
        elif message_type == 'AGENT_ERROR':
            print('[cloud-agent] server error {}: {}'.format(
                payload.get('code', ''), payload.get('message', '')), flush=True)
        elif message_type == 'VOICE_PHOTO_ACK':
            acknowledge(payload.get('id'))
        elif message_type == 'PATROL_PULL':
            try:
                self.send(patrol_batch(payload.get('cursor')), expected_socket=ws)
            except Exception as error:
                print('[cloud-agent] patrol sync unavailable ({})'.format(type(error).__name__), flush=True)
        elif message_type == 'ORANGEPI_CHAT_REQUEST':
            self.tasks.put(payload)
            print('[cloud-agent] queued request={}'.format(payload.get('requestId', '')), flush=True)
        elif message_type == 'task.audio.device':
            request_id = payload.get('requestId')
            if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
                return
            try:
                self.audio_tasks.put_nowait((ws, payload))
            except queue.Full:
                self.send_audio_result(ws, request_id, ok=False, error='音频设备忙，请稍后重试')

    def on_close(self, _ws, code, reason):
        self.stop_heartbeat.set()
        if hasattr(self, 'thermal_stop'):
            self.thermal_stop.set()
        if hasattr(self, 'live_stop'):
            self.live_stop.set()
        print('[cloud-agent] disconnected code={} reason={}'.format(code, reason), flush=True)

    def on_error(self, _ws, error):
        print('[cloud-agent] websocket error: {}'.format(error), flush=True)

    def task_loop(self):
        while True:
            payload = self.tasks.get()
            try:
                self.process_task(payload)
            except Exception as exc:
                print('[cloud-agent] task fatal: {}'.format(exc), flush=True)
            finally:
                self.tasks.task_done()

    def send_audio_result(self, ws, request_id, **fields):
        try:
            self.send({'type': 'task.audio.device.result', 'requestId': request_id, **fields},
                      expected_socket=ws)
        except (OSError, websocket.WebSocketException):
            print('[cloud-agent] unable to send audio device result', flush=True)

    def audio_task_loop(self):
        while True:
            ws, payload = self.audio_tasks.get()
            try:
                if self.socket is ws:
                    self.process_audio_task(ws, payload)
            finally:
                self.audio_tasks.task_done()

    def process_audio_task(self, ws, payload):
        request_id = payload['requestId']
        try:
            status = control_audio_device(payload.get('action'), payload.get('enabled'), payload.get('volume'))
        except (RuntimeError, ValueError) as error:
            self.send_audio_result(ws, request_id, ok=False, error=str(error))
        except OSError:
            self.send_audio_result(ws, request_id, ok=False, error='无法读取或保存香橙派音频设置')
        else:
            self.send_audio_result(ws, request_id, ok=True, status=status)

    def item_result(self, item_request, user_id):
        action, name, zone = item_request
        owner = str(user_id or '')
        fields = {'reply': '', 'visionSource': 'item_memory'}
        try:
            memory = ItemMemory()
            if action == 'record':
                if not owner:
                    return dict(fields, reply='请登录后标记你的物品。')
                try:
                    _, image, captured_at, _ = read_fresh_frame(self.config)
                except (OSError, RuntimeError):
                    return dict(fields, reply='暂时没有实时 YOLO 画面，等画面更新后再标记物品。')
                name = name.strip()
                storage_name = name[2:] if name.startswith('我的') else name
                if not storage_name.strip():
                    return dict(fields, reply='请提供要标记的物品名称，例如「记住我的手表在画面右侧」。')
                memory.save(owner, [(storage_name.strip().lower(), zone, None, 1)], captured_at, image)
                sighting = memory.find(owner, name)
                reply = f'已标记「{name}」在这张画面的{zone}。以后可发「找物品：{name}」查看这张记录。'
            else:
                sighting = memory.find(owner, name)
                if sighting is None:
                    return dict(fields, reply=f'目前没有「{name}」的历史记录。如果你能在实时画面看到它，可以说「记住{name}在画面右侧」，把方位换成实际位置。')
                reply = describe_sighting(name, sighting)
        except (OSError, sqlite3.Error):
            return dict(fields, reply='物品记录暂时无法读取或保存，请稍后再试。')
        timestamp = sighting['captured_at']
        return dict(fields, reply=reply, imageBase64=base64.b64encode(sighting['jpeg']).decode('ascii'),
                    imageName='last-seen.jpg', visionUsed=True,
                    capturedAt=datetime.fromtimestamp(timestamp, timezone.utc).isoformat())

    def process_task(self, payload):
        request_id = str(payload.get('requestId', '')).strip()
        try:
            messages = payload.get('messages') if isinstance(payload.get('messages'), list) else []
            history = []
            for item in messages[:-1][-20:]:
                content = text_content(item.get('content')) if isinstance(item, dict) else ''
                if content:
                    history.append({'role': 'assistant' if item.get('role') == 'assistant' else 'user',
                                    'content': content})
            prompt = text_content(messages[-1].get('content')) if messages else ''
            if not prompt:
                raise RuntimeError('云端消息为空')
            photo = photo_intent(prompt) if not payload.get('userImage') else None
            if photo:
                value = capture(photo)
                taken = datetime.fromtimestamp(value['capturedAtMs']/1000, timezone.utc)
                self.send({'type': 'ORANGEPI_CHAT_RESULT', 'requestId': request_id,
                           'conversationId': payload.get('conversationId', ''), 'ok': True,
                           'visionSource': 'photo', 'visionUsed': True, 'reply': value['message'],
                           'imageBase64': value['imageBase64'], 'imageName': 'd435-' + value['id'] + '.jpg',
                           'capturedAt': taken.isoformat(), **frame_status(self.config)})
                return
            item_request = item_command(prompt) if not payload.get('userImage') else None
            if item_request:
                self.send({'type': 'ORANGEPI_CHAT_RESULT', 'requestId': request_id,
                           'conversationId': payload.get('conversationId', ''), 'ok': True,
                           **frame_status(self.config), **self.item_result(item_request, payload.get('userId'))})
                return
            if any(word in prompt.lower() for word in ('温度', '热成像', '热像', '热点在哪', '热源在哪',
                                                       '还在升温吗', '还在降温吗', 'thermal', 'temperature')) and not payload.get('userImage'):
                status = self.thermal.snapshot()
                if status['level'] == 'fault':
                    reply = '温度传感器当前不可用：' + status.get('error', '采集失败') + '。不能提供当前温度或热像。'
                else:
                    reply = ('当前热像最高温度 {:.1f}°C，最低 {:.1f}°C，平均 {:.1f}°C。{}\n{}\n采集时间：{}。'
                             .format(status['maxC'], status['minC'], status['meanC'], thermal_scene_text(status),
                                     status['assessment'], status['capturedAt']))
                self.send({'type': 'ORANGEPI_CHAT_RESULT', 'requestId': request_id,
                           'conversationId': payload.get('conversationId', ''), 'ok': True, 'reply': reply,
                           'visionSource': 'thermal', 'visionUsed': bool(status.get('imageBase64')),
                           'imageBase64': status.get('imageBase64', ''), 'imageName': 'thermal.jpg',
                           'capturedAt': status.get('capturedAt', ''), **frame_status(self.config)})
                return
            uploaded_image = decode_user_image(payload.get('userImage'))
            include_vision = payload.get('includeVision') is True and uploaded_image is None
            path = None
            raw = None
            modified = None
            age_ms = 0
            if uploaded_image:
                user_message = {'role': 'user', 'content': [
                    {'type': 'text', 'text': (
                        '云端用户消息：' + prompt + '\n'
                        '以下是用户主动上传的图片。请分析这张图片并结合用户问题回答。')},
                    {'type': 'image_url', 'image_url': {'url': uploaded_image['data_url']}},
                ]}
            elif include_vision:
                path, raw, modified, age_ms = read_fresh_frame(self.config)
                image_data_url = 'data:image/jpeg;base64,' + base64.b64encode(raw).decode('ascii')
                user_message = {'role': 'user', 'content': [
                    {'type': 'text', 'text': (
                        '云端用户消息：' + prompt + '\n'
                        '以下是香橙派当前 YOLO 调试画面。请结合画面回答，并说明可见目标、检测框和关键信息。')},
                    {'type': 'image_url', 'image_url': {'url': image_data_url}},
                ]}
            else:
                user_message = {'role': 'user', 'content': prompt}
            reply = generate_reply(history, user_message)
            ready, model = model_status()
            result = {
                'type': 'ORANGEPI_CHAT_RESULT',
                'requestId': request_id,
                'conversationId': payload.get('conversationId', ''),
                'ok': True,
                'reply': reply,
                'visionUsed': bool(uploaded_image or include_vision),
                'visionSource': 'upload' if uploaded_image else ('yolo' if include_vision else 'none'),
                'modelReady': ready,
                'model': model,
                **frame_status(self.config),
            }
            if include_vision:
                result.update({
                    'imageBase64': base64.b64encode(raw).decode('ascii'),
                    'imageName': path.name,
                    'capturedAt': datetime.fromtimestamp(modified, timezone.utc).isoformat(),
                    'imageAgeMs': age_ms,
                    'yoloReachable': True,
                })
            self.send(result)
            print('[cloud-agent] completed request={} visionSource={} imageAgeMs={}'.format(
                request_id, result['visionSource'], age_ms), flush=True)
        except Exception as exc:
            ready, model = model_status()
            health = frame_status(self.config)
            try:
                self.send({
                    'type': 'ORANGEPI_CHAT_RESULT',
                    'requestId': request_id,
                    'conversationId': payload.get('conversationId', ''),
                    'ok': False,
                    'error': {'code': 'ORANGEPI_PROCESS_FAILED', 'message': str(exc)[:1000]},
                    'modelReady': ready,
                    'model': model,
                    **health,
                })
            except Exception as send_error:
                print('[cloud-agent] failed to report request error: {}'.format(send_error), flush=True)

    def run(self):
        while True:
            self.stop_heartbeat.clear()
            self.socket = websocket.WebSocketApp(
                self.config['cloud_ws_url'],
                header=['Authorization: Bearer ' + self.token],
                on_open=self.on_open,
                on_message=self.on_message,
                on_close=self.on_close,
                on_error=self.on_error,
            )
            self.socket.run_forever(
                sslopt={'cert_reqs': ssl.CERT_REQUIRED},
                ping_interval=20,
                ping_timeout=10,
            )
            time.sleep(self.config['reconnect_seconds'])


def main():
    config = read_config()
    token = TOKEN_PATH.read_text(encoding='ascii').strip()
    if len(token) < 32:
        raise SystemExit('.cloud-agent-token 必须至少 32 位')
    ready, model = model_status()
    print('[cloud-agent] starting device={} agent={} model={} modelReady={}'.format(
        config['device_id'], config['agent_id'], model, ready), flush=True)
    CloudAgent(config, token).run()


if __name__ == '__main__':
    main()
