"""Read audio hardware status and store each output's playback settings."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'config.json'
SPEAKER_DISABLED = ROOT / '.speaker-disabled'
HEADSET_DISABLED = ROOT / '.headset-disabled'
SPEAKER_VOLUME = ROOT / '.speaker-volume'
HEADSET_VOLUME = ROOT / '.headset-volume'
HEADSET_SESSION_LOCK = ROOT.parent / 'run' / 'headset-session.lock'
MAC = r'[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}'
AUDIO_SINK = '0000110b-0000-1000-8000-00805f9b34fb'
DEVICES = re.compile(r'^Device (' + MAC + r')(?:[ \t].*)?$', re.MULTILINE)
CONTROLLER = re.compile(r'^Controller ' + MAC + r'(?:[ \t].*)?$', re.MULTILINE)
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


def _enabled(marker):
    try:
        marker.stat()
    except FileNotFoundError:
        return True
    return False


def _set_enabled(marker, enabled):
    # The marker's presence is the setting, so create and remove are atomic.
    if enabled:
        marker.unlink(missing_ok=True)
    else:
        marker.touch(mode=0o600, exist_ok=True)


def speaker_enabled():
    return _enabled(SPEAKER_DISABLED)


def set_speaker_enabled(enabled):
    _set_enabled(SPEAKER_DISABLED, enabled)


def headset_enabled():
    return _enabled(HEADSET_DISABLED)


def _volume(setting):
    try:
        value = int(setting.read_text(encoding='ascii'))
    except FileNotFoundError:
        return 100
    if not 0 <= value <= 100:
        raise ValueError('已保存的音量需在 0 到 100 之间')
    return value


def speaker_volume():
    return _volume(SPEAKER_VOLUME)


def headset_volume():
    return _volume(HEADSET_VOLUME)


def _set_volume(setting, volume):
    fd, name = tempfile.mkstemp(dir=setting.parent, prefix=f'{setting.name}.')
    path = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as pending:
            pending.write(f'{volume}\n')
            pending.flush()
            os.fsync(pending.fileno())
        path.replace(setting)
    finally:
        path.unlink(missing_ok=True)


def set_speaker_volume(value, *, relative=False):
    """Update the shared speaker preference, returning the persisted value."""
    if type(value) is not int or (not relative and not 0 <= value <= 100):
        raise ValueError('音量需要是 0 到 100 的整数')
    # Both the onboard voice service and cloud controls use the same lock.
    with SPEAKER_VOLUME.with_name('.speaker-volume.lock').open('a') as lock:
        if os.name == 'posix':
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        volume = min(100, max(0, speaker_volume() + value)) if relative else value
        _set_volume(SPEAKER_VOLUME, volume)
    return volume


def headset_ready():
    try:
        import fcntl

        with HEADSET_SESSION_LOCK.open('rb') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except (ImportError, OSError):
        return False
    return False


def speaker_ready():
    try:
        from .speaker_i2c import I2cSpeaker

        I2cSpeaker().check()
    except (ImportError, OSError, RuntimeError):
        return False
    return True


def bluetoothctl(*arguments, timeout=1.5):
    try:
        result = subprocess.run(['bluetoothctl', '--timeout', str(max(1, int(timeout))), *arguments],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=dict(os.environ, LC_ALL='C'),
                                encoding='utf-8', errors='replace', timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ''
    return ANSI.sub('', result.stdout)


def configured_address():
    try:
        content = json.loads(CONFIG.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ''
    address = content.get('bluetooth_address') if isinstance(content, dict) else None
    # An invalid explicit setting must never select a different paired device.
    if address is None:
        return ''
    return address.upper() if isinstance(address, str) and re.fullmatch(MAC, address) else None


def field(info, name):
    matched = re.search(r'^\s*' + re.escape(name) + r':[ \t]*([^\r\n]*)', info, re.MULTILINE)
    return matched[1].strip() if matched else ''


def bluetooth_state():
    state = {'available': False, 'paired': False, 'connected': False, 'name': ''}
    controller = bluetoothctl('show')
    if not CONTROLLER.search(controller) or field(controller, 'Powered') != 'yes':
        return state, None
    state['available'] = True
    configured = configured_address()
    if configured is None:
        return state, None
    if configured:
        addresses = [configured]
    else:
        devices = bluetoothctl('paired-devices')  # BlueZ on Ubuntu 20.04
        addresses = sorted(set(DEVICES.findall(devices)))
        if not addresses:
            addresses = sorted(set(DEVICES.findall(bluetoothctl('devices', 'Paired'))))
    target = None
    deadline = time.monotonic() + 2
    for address in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return state, None
        info = bluetoothctl('info', address, timeout=min(1.5, remaining))
        if not info:
            # If a query timed out, uniqueness cannot be established.
            return state, None
        if field(info, 'Paired') != 'yes' or AUDIO_SINK not in info.lower():
            continue
        if target is not None:
            return state, None
        target = (address.upper(), info)
    if target is None:
        return state, None
    address, info = target
    name = field(info, 'Alias') or field(info, 'Name')
    state.update(paired=True, connected=field(info, 'Connected') == 'yes', name=name[:120])
    return state, address


def controls(action, enabled=None, volume=None):
    if action in ('speaker.set', 'headset.set'):
        if type(enabled) is not bool:
            raise ValueError('音频开关需要布尔值')
        if action == 'speaker.set':
            set_speaker_enabled(enabled)
        else:
            _set_enabled(HEADSET_DISABLED, enabled)
    elif action == 'speaker.volume':
        set_speaker_volume(volume)
    elif action == 'headset.volume':
        if type(volume) is not int or not 0 <= volume <= 100:
            raise ValueError('音量需要是 0 到 100 的整数')
        _set_volume(HEADSET_VOLUME, volume)
    elif action not in ('status', 'bluetooth.connect', 'bluetooth.disconnect'):
        raise ValueError('不支持的音频操作')

    bluetooth, address = bluetooth_state()
    if action in ('bluetooth.connect', 'bluetooth.disconnect'):
        if not bluetooth['available']:
            raise RuntimeError('香橙派蓝牙适配器未开启或不可用')
        if address is None:
            raise RuntimeError('请先在香橙派配对蓝牙音频设备。多台设备已配对时，请指定蓝牙设备。')
        connected = action == 'bluetooth.connect'
        if bluetooth['connected'] != connected:
            bluetoothctl('connect' if connected else 'disconnect', address, timeout=7)
            info = bluetoothctl('info', address)
            if field(info, 'Connected') != ('yes' if connected else 'no'):
                raise RuntimeError('未能建立蓝牙连接，请确认音频设备已开机并在附近' if connected
                                   else '香橙派未确认蓝牙设备已断开')
            bluetooth['connected'] = connected

    return {
        'bluetooth': bluetooth,
        'speaker': {'enabled': speaker_enabled(), 'ready': speaker_ready(), 'volume': speaker_volume()},
        'headset': {'enabled': headset_enabled(), 'ready': headset_ready(), 'volume': headset_volume()},
    }
