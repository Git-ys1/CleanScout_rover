"""Independent thermal acquisition and deterministic local Agent risk assessment."""
import base64
import io
import json
import math
import subprocess
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent / 'thermal'
WIDTH, HEIGHT = 32, 24
ZONES = (('左上方', '上方', '右上方'), ('左侧', '中央', '右侧'), ('左下方', '下方', '右下方'))
TREND_SECONDS = 30


class HotspotTrend:
    def __init__(self):
        self.samples = deque()
        self.anchor = None

    def reset(self):
        self.samples.clear()
        self.anchor = None

    def update(self, status, now):
        hotspot = status.get('hotspot')
        if not hotspot:
            self.reset()
            return None
        x, y = hotspot['x'], hotspot['y']
        if self.samples and (now - self.samples[-1][0] > 12
                             or math.hypot(x - self.anchor[0], y - self.anchor[1]) > 4):
            self.reset()
        if self.anchor is None:
            self.anchor = (x, y)
        self.samples.append((now, status['maxC']))
        while now - self.samples[0][0] > TREND_SECONDS:
            self.samples.popleft()
        seconds = round(now - self.samples[0][0])
        if seconds < 15 or len(self.samples) < 6:
            return None
        temperatures = [temperature for _, temperature in self.samples]
        delta = round(median(temperatures[-3:]) - median(temperatures[:3]), 1)
        direction = 'rising' if delta >= 1 else 'falling' if delta <= -1 else 'stable'
        return {'direction': direction, 'deltaC': delta, 'windowSeconds': seconds}


def thermal_scene_text(status):
    hotspot = status.get('hotspot')
    location = f"热点在热像画面{hotspot['zone']}。" if hotspot else '热像上暂时无法分出明显的热点方位。'
    trend = status.get('trend')
    if not trend:
        return location + '暂时没有足够的连续数据判断趋势。'
    period = f"近 {trend['windowSeconds']} 秒"
    if trend['direction'] == 'stable':
        return location + period + '最高温度变化平稳。'
    movement = '升高' if trend['direction'] == 'rising' else '下降'
    return location + f"{period}最高温度{movement}约 {abs(trend['deltaC']):.1f} 摄氏度。"


def assess(values, config, previous='normal'):
    if len(values) != WIDTH * HEIGHT or any(isinstance(t, bool) or not isinstance(t, (float, int)) or not math.isfinite(t) or not -40 <= t <= 300 for t in values):
        raise ValueError('Invalid MLX90640 frame')
    maximum = max(values)
    hotspot = None
    if maximum - median(values) >= 1:
        y, x = divmod(values.index(maximum), WIDTH)
        hotspot = {'x': x, 'y': y, 'zone': ZONES[y * 3 // HEIGHT][x * 3 // WIDTH]}
    warning, danger = float(config['warning_c']), float(config['danger_c'])
    hysteresis = float(config.get('hysteresis_c', 2))
    if not -40 < warning < danger <= 300 or not 0 <= hysteresis <= 10:
        raise ValueError('Invalid temperature thresholds')
    if maximum >= danger:
        level = 'danger'
    elif previous == 'danger' and maximum >= danger - hysteresis:
        level = 'danger'
    elif maximum >= warning or previous in ('warning', 'danger') and maximum >= warning - hysteresis:
        level = 'warning'
    else:
        level = 'normal'
    return dict(level=level, minC=min(values), maxC=maximum, meanC=round(sum(values)/len(values), 2), hotspot=hotspot,
                warningC=warning, dangerC=danger, testMode=True,
                assessment={'normal': '当前视野未超过室内测试阈值；不代表整个实验室安全。',
                            'warning': '超过设定的室内测试预警阈值，需人工检查；手掌、温水也会触发，不等同火灾。',
                            'danger': '达到高温风险阈值，请立即人工检查；仅凭热像不能确认起火。'}[level])


def heatmap(values, status):
    from PIL import Image, ImageDraw
    low, high = min(15, status['minC']), max(45, status['maxC'])
    colors = []
    stops = [(10, 20, 75), (65, 25, 145), (205, 45, 60), (255, 165, 20), (255, 250, 190)]
    for t in values:
        position = min(3.99999, max(0, (t-low)/(high-low)*4))
        index, fraction = int(position), position % 1
        colors.append(tuple(round(stops[index][j]*(1-fraction)+stops[index+1][j]*fraction) for j in range(3)))
    small = Image.new('RGB', (WIDTH, HEIGHT)); small.putdata(colors)
    image = Image.new('RGB', (640, 540), '#101828')
    image.paste(small.resize((640, 480), Image.Resampling.NEAREST), (0, 0))
    draw = ImageDraw.Draw(image)
    if status['hotspot']:
        x, y = (status['hotspot'][axis] * 20 + 10 for axis in ('x', 'y'))
        draw.ellipse((x-8, y-8, x+8, y+8), outline='white', width=2)
    draw.text((12, 488), 'MLX90640 32x24 | MAX %.1f C | MIN %.1f C | %s' % (status['maxC'], status['minC'], status['level']), fill='white')
    draw.text((12, 510), 'Scale %.1f..%.1f C | TEST threshold %.1f C | emissivity 0.95' % (low, high, status['warningC']), fill='white')
    output = io.BytesIO(); image.save(output, 'JPEG', quality=85)
    return base64.b64encode(output.getvalue()).decode('ascii')


class ThermalMonitor:
    def __init__(self, observe=None):
        self.observe = observe
        self.lock = threading.Lock()
        self.latest = {'level': 'fault', 'error': '温度采集尚未启动', 'testMode': True}
        self.previous = 'normal'
        self.alert_id = ''
        self.trend = HotspotTrend()
        threading.Thread(target=self.loop, daemon=True).start()

    def snapshot(self):
        with self.lock:
            value = dict(self.latest)
        if value.get('capturedAtMs') and time.time()*1000 - value['capturedAtMs'] > 15000:
            value.update(level='fault', error='温度数据已过期', imageBase64='', hotspot=None, trend=None)
        return value

    def _accept(self, status):
        if self.observe:
            try:
                status = dict(status, patrol=self.observe(status))
            except Exception as exc:
                # A journal failure must not silence the existing temperature alarm.
                print(f'[thermal] record failed ({type(exc).__name__})', flush=True)
        with self.lock:
            self.latest = status

    def _publish(self, status):
        self._accept(status)
        ROOT.mkdir(exist_ok=True)
        temp = ROOT / 'latest.json.tmp'
        temp.write_text(json.dumps(status, ensure_ascii=False), encoding='utf-8')
        temp.replace(ROOT / 'latest.json')

    def loop(self):
        # The offline voice service and cloud Agent share one physical MLX90640.
        # Only the elected reader accesses I2C or replaces latest.json.
        import fcntl
        ROOT.mkdir(exist_ok=True)
        with (ROOT/'reader.lock').open('a') as lease:
            last = None
            while True:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    try:
                        path = ROOT/'latest.json'
                        version = path.stat().st_mtime_ns
                        if version != last:
                            self._accept(json.loads(path.read_text(encoding='utf-8')))
                            last = version
                    except (OSError, ValueError):
                        self._accept({'level': 'fault', 'error': '等待读取温度数据'})
                    time.sleep(.3)
                else:
                    self._acquire()
                    return

    def _acquire(self):
        while True:
            started = time.monotonic()
            config = {}
            try:
                config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
                if not config.get('enabled'):
                    raise RuntimeError('温度采集尚未启用，请检查I2C2总线和传感器连接，并在thermal/config.json中开启采集')
                started_ms = round(time.time()*1000)
                result = subprocess.run([str(ROOT / 'reader'), config.get('bus', '/dev/i2c-2')],
                                        capture_output=True, text=True, timeout=8, check=True)
                values = json.loads(result.stdout)
                status = assess(values, config, self.previous)
                if status['level'] in ('warning', 'danger') and status['level'] != self.previous:
                    self.alert_id = str(uuid.uuid4())
                if status['level'] == 'normal':
                    self.alert_id = ''
                status.update(capturedAt=datetime.now(timezone.utc).isoformat(), capturedAtMs=round(time.time()*1000),
                              startedAtMs=started_ms, alertId=self.alert_id, sensor='MLX90640', width=WIDTH, height=HEIGHT,
                              trend=self.trend.update(status, time.monotonic()),
                              imageName='thermal.jpg', imageBase64=heatmap(values, status))
                self.previous = status['level']
                self._publish(status)
            except Exception as exc:
                self.trend.reset()
                try:
                    self._publish({'level': 'fault', 'error': str(exc)[:500], 'testMode': True,
                                   'warningC': config.get('warning_c', 30), 'dangerC': config.get('danger_c', 45)})
                except OSError:
                    pass
            time.sleep(max(0.2, float(config.get('interval_seconds', 3)) - (time.monotonic()-started)))
