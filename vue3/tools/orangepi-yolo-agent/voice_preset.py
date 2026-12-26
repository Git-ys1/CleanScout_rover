"""Supervise the unmodified NoMachine bottle script for one onsite command."""
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time

from voice_scene import camera_owner

PROMPT = '现场安全并授权以上一次流程请输入 yes：'.encode()
POSE = re.compile(r'当前六轴：\((\d+(?:, \d+){5})\)。本次将先用 \d+(?:\.\d+)? 秒恢复到 '
                  r'\(1500, 1909, 1968, 620, 1500, 1112\) 并开爪')
PRESET_REQUEST = '@confirm-preset'
PRESET_ACK = 'confirm-preset\n'
CONFIRM_SECONDS = 30
EVENT = re.compile(r'(STATE|GRASP_TRIGGER|STEP_START|STEP_RESULT|STEP_CONFIRMED|STOP) (?=\{)')
MISSING_ALL = 'PRAD missing required servo IDs [0, 1, 2, 3, 4, 5]'
DEPTH = re.compile(r'DEPTH (\d+(?:\.\d+)?) cm -> (OUTSIDE|EST) ')
# STATE is emitted on category changes only, never once per depth sample.
# Allow reacquisition after an outlier. The original program alone decides
# whether a track has sufficient consecutive valid frames to start grasping.
OUTSIDE_WAIT = 15.0


class PresetStopped(RuntimeError):
    pass


def script_environment():
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    env.setdefault('DISPLAY', ':0')
    env.setdefault('XAUTHORITY', str(Path.home()/'.Xauthority'))
    try:
        subprocess.run(['xdpyinfo'], env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        raise PresetStopped('无法打开抓取窗口，请先检查香橙派桌面。') from None
    return env


def wait_confirmation(stopped):
    """Only accept the reply to this process's live terminal prompt."""
    deadline = time.monotonic() + CONFIRM_SECONDS
    # Both processes use the same Linux monotonic clock. The initial spoken
    # warning can still be playing when the terminal starts its 30 s timer.
    print(PRESET_REQUEST, deadline, flush=True)
    while time.monotonic() < deadline:
        # A ready pipe can mean either an acknowledgement or EOF. Recheck
        # after stopped() so an acknowledgement arriving mid-poll isn't lost.
        if not select.select([sys.stdin], [], [], .1)[0]:
            if not stopped():
                continue
            if not select.select([sys.stdin], [], [], 0)[0]:
                break
        if sys.stdin.readline() == PRESET_ACK and time.monotonic() < deadline:
            return
        break
    if time.monotonic() >= deadline:
        raise PresetStopped('安全确认已超时，本次抓取已取消。')
    raise PresetStopped('本次抓取已取消，未发送确认。')


def interrupt(proc):
    if proc.poll() is None:
        # The launcher execs the Python tool. SIGINT takes its normal Ctrl+C
        # path, setting the stop flag before waiting for an in-flight step.
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def failure(line):
    if 'RKNN inference returned None' in line:
        return '视觉识别中断，已停止，请检查相机和识别程序。'
    if MISSING_ALL in line:
        return '机械臂六个关节都没回信，已停止。请检查机械臂电源和串口连接。'
    if 'No device connected' in line or 'Frame didn' in line or 'D435' in line:
        return '深度相机没有就绪，已停止抓取。请检查相机连接和占用。'
    if 'Close the existing' in line or '串口正被占用' in line:
        return '相机或机械臂正被其他程序使用，本次没有启动。'
    if 'PRAD' in line or '回读' in line:
        return '机械臂位置回读异常，已停止后续动作。请检查夹爪和各关节。'
    return '追踪抓取脚本异常结束，请检查桌面和运行日志。'


def events(line):
    # The tool's camera and motion threads may print back-to-back without
    # a newline. Diagnostics must not interrupt an already latched cycle.
    for match in EVENT.finditer(line):
        try:
            event, _ = json.JSONDecoder().raw_decode(line, match.end())
        except ValueError:
            continue
        if isinstance(event, dict) and event.get('event') == match[1]:
            yield event


def outside_message(depth):
    # The script reports a rounded category change, not a live range reading.
    # The script's OUTSIDE flag is definitive, even at a rounded boundary.
    direction = '太近' if float(depth) <= 23 else '太远'
    return (f'瓶子{direction}，刚才测到约{depth}厘米，超出范围，已停止。'
            '等机械臂停稳后，把瓶子放在相机前约二十五厘米处。')


def tracking_message(lines):
    """Describe only the active program's output. Nothing here authorizes movement."""
    state = ''
    changes = []
    motion = ''
    for line in lines:
        for event in events(line):
            if event['event'] == 'GRASP_TRIGGER':
                motion = '已锁定瓶子，正在执行抓取，请勿靠近。'
            if event['event'] == 'STEP_CONFIRMED' and event.get('stage') == 'CLOSE':
                motion = '夹爪已闭合，正在收回，请勿靠近。'
            if event['event'] == 'STEP_CONFIRMED' and event.get('stage') == 'OBSERVE_RAISED_OPEN':
                motion = ''
            if event['event'] == 'STEP_START':
                stage = event.get('stage')
                if stage == 'OBSERVE_RAISED_OPEN':
                    motion = '正在回到测距姿态，请勿靠近。'
                elif stage in ('RETURN_VIA_CLOSED', 'RETURN_CLOSED'):
                    motion = '夹爪已闭合，正在核对收回位置，请勿靠近。'
                elif stage == 'BASE_RECENTER_CLOSED':
                    motion = '机械臂已折回，正在核对底座回中位置，请勿靠近。'
            if event['event'] == 'STOP':
                return '追踪抓取正在结束，请等机械臂停稳。'
            if event['event'] != 'STATE':
                continue
            state = event.get('status', '')
            depth = DEPTH.match(state)
            if depth:
                changes.append(depth[2])
    if motion:
        return motion
    if state.startswith('WAIT RAISED'):
        return '还没确认测距姿态，暂不能抓取。'
    if state.startswith('NO BOTTLE'):
        return '还没找到瓶子，仍在追踪，请勿靠近。'
    if state.startswith('PARTIAL'):
        return '瓶身没有完整入镜，仍在追踪，请勿靠近。'
    if len(set(changes[-4:])) > 1:
        return '测距在抓取范围内外跳动，尚未锁定。请勿靠近。'
    depth = DEPTH.match(state)
    if depth and depth[2] == 'OUTSIDE':
        return '最近测到约{}厘米，超出范围，仍在追踪，请勿靠近。'.format(depth[1])
    if depth:
        return '距离进入范围，正在等瓶子对准并稳定，请勿靠近。'
    return '追踪抓取脚本正在运行，请勿靠近。'


def progress(path, start):
    try:
        with path.open('rb') as log:
            end = log.seek(0, os.SEEK_END)
            log.seek(max(start, end - 65536))
            return tracking_message(log.read(65536).decode('utf-8', 'replace').splitlines())
    except OSError:
        return '追踪抓取脚本正在运行，请勿靠近。'


def return_interruption(stage, error):
    if stage == 'BASE_RECENTER_CLOSED':
        where = '机械臂已折回，底座回中未确认。'
    elif stage == 'RETURN_CLOSED':
        where = '已到中间位，折臂未确认。'
    else:
        where = '夹爪已闭合，收回未完成。'
    why = '六轴回读中断，' if MISSING_ALL in error else ''
    return where + why + '已停止后续动作。请勿靠近或重新抓取。'


def supervise(proc, stopped, emit, check_pose, *, inspect_via=None):
    """Read the actual script's flushed prompt (no newline) and structured events."""
    data = b''
    ready = approved = triggered = closed = returned = False
    error = ''
    stage = ''
    via_target = None
    via_written = False
    run_dir = None
    outside = None
    deadline = time.monotonic() + 25
    while True:
        if stopped():
            raise PresetStopped('已停止追踪抓取，已发出的一步可能继续完成。')
        now = time.monotonic()
        if not approved and now >= deadline:
            raise PresetStopped('没有等到脚本的确认提示，已取消抓取。')
        if approved and not triggered and now >= deadline:
            raise PresetStopped('长时间没有锁定瓶子，已停止追踪。')
        if not select.select([proc.stdout], [], [], .08)[0]:
            if outside and not triggered and now - outside[0] >= OUTSIDE_WAIT:
                emit(dict(event='VOICE_OUTSIDE_STOP', last_reported_cm=outside[1],
                          seconds_since_change=round(now-outside[0], 1)))
                raise PresetStopped(outside_message(outside[1]))
            continue
        chunk = os.read(proc.stdout.fileno(), 8192)
        if not chunk:
            break
        data += chunk
        if len(data) > 131072:
            raise PresetStopped('脚本输出异常，停止本次抓取。')
        while b'\n' in data:
            raw, data = data.split(b'\n', 1)
            line = raw.decode('utf-8', 'replace').strip()
            print(line, file=sys.stderr, flush=True)
            if not approved:
                if line.startswith('VISUAL_MANUAL_LOG_DIR='):
                    run_dir = Path(line.split('=', 1)[1])
                match = POSE.search(line)
                if match and '新观察姿态深度候选规则' in line and '现场急停' in line:
                    ready = tuple(map(int, match[1].split(', ')))
                if 'ERROR' in line or 'Close the existing' in line or 'PRAD' in line:
                    error = line
                for event in events(line):
                    if event['event'] == 'STOP':
                        error = str(event.get('reason') or error)
                continue
            for event in events(line):
                name = event['event']
                if name == 'STATE':
                    depth = DEPTH.match(event.get('status', ''))
                    outside = (now, depth[1]) if depth and depth[2] == 'OUTSIDE' else None
                elif name == 'GRASP_TRIGGER':
                    triggered = True
                    outside = None
                elif name == 'STEP_START':
                    stage = event.get('stage', '')
                    via_target = event.get('pwms') if stage == 'RETURN_VIA_CLOSED' else None
                    via_written = False
                    if outside:
                        outside = now, outside[1]
                elif name == 'STEP_RESULT' and via_target is not None:
                    sent = event.get('sent_frames')
                    via_written = (event.get('stage') == stage and event.get('ok') is False
                                   and event.get('command_written') is True
                                   and isinstance(sent, list) and len(sent) == 6
                                   and sent == event.get('attempted_frames')
                                   and event.get('readback') is None
                                   and str(event.get('reason', '')).startswith(MISSING_ALL))
                elif name == 'STEP_CONFIRMED':
                    closed |= event.get('stage') == 'CLOSE'
                    returned |= event.get('stage') in ('RETURN_CLOSED', 'BASE_RECENTER_CLOSED')
                elif name == 'STOP':
                    error = str(event.get('reason', ''))
                    outside = None
        if data == PROMPT:
            if approved or not ready:
                raise PresetStopped('原脚本的确认提示不匹配，本次取消。')
            # A valid starting pose never grants permission to write "yes".
            check_pose(ready)
            if stopped() or proc.poll() is not None:
                raise PresetStopped('本次抓取已取消。')
            emit(dict(event='VOICE_PRESET_WAIT_CONFIRM', pid=proc.pid, initial=list(ready)))
            wait_confirmation(stopped)
            if stopped() or proc.poll() is not None:
                raise PresetStopped('自动抓取未授权。')
            proc.stdin.write(b'yes\n')
            proc.stdin.close()
            approved = True
            deadline = time.monotonic() + 300
            data = b''
            emit(dict(event='VOICE_PRESET_AUTHORIZED', pid=proc.pid, initial=list(ready)))
    code = proc.wait(timeout=5)
    emit(dict(event='VOICE_PRESET_EXIT', code=code, triggered=triggered, closed=closed,
              returned=returned, stage=stage))
    if code == 130 or code == -signal.SIGINT:
        raise PresetStopped('追踪抓取已停止。')
    if code != 0 or not approved or run_dir is None:
        if approved and triggered and closed and code != 0:
            # The child has already exited. A fresh observation can describe the
            # incident, never convert a failed command into success or retry it.
            if (inspect_via and code == 2 and via_written and not returned
                    and error.startswith('RETURN_VIA_CLOSED: ' + MISSING_ALL)
                    and not stopped() and inspect_via(via_target, stopped)):
                raise PresetStopped('收回时六轴回读中断，后续动作已停止。复查时夹爪闭合，'
                                    '机械臂在中间位。请勿靠近或重新抓取。')
            raise PresetStopped(return_interruption(stage, error))
        raise PresetStopped(failure(error))
    try:
        summary = json.loads((run_dir/'summary.json').read_text(encoding='utf-8'))
        if (summary.get('ok') is not True or summary.get('readonly') is not False
                or summary.get('status') != 'cycle_command_confirmed_grasp_unverified'
                or summary.get('last_motion_stage') not in ('RETURN_CLOSED','BASE_RECENTER_CLOSED')):
            raise PresetStopped(failure(summary.get('reason') or error))
    except (OSError, ValueError):
        raise PresetStopped('没有读到本次抓取结果，请现场核对机械臂。') from None
    return '抓取和收回动作已完成，夹爪保持夹紧。请看一下瓶子是否夹稳。'


def run_preset(rover, stopped, emit, check_pose, *, inspect_via=None):
    script = rover/'scripts/run_depth_preset_grasp.sh'
    if not script.is_file():
        raise PresetStopped('没有找到原来的追踪抓取脚本。')
    if stopped():
        raise PresetStopped('已取消自动抓取。')
    if camera_owner():
        raise PresetStopped('相机正被其他程序使用，请先退出原来的追踪窗口。')
    env = script_environment()
    if stopped():
        raise PresetStopped('已取消自动抓取。')
    # The original launcher owns the serial port, restore, tracking and return.
    cmd = ['setpriv', '--pdeathsig', 'SIGINT', 'bash', str(script), '--execute']
    with subprocess.Popen(cmd, cwd=str(rover), env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          start_new_session=True, bufsize=0) as proc:
        try:
            emit(dict(event='VOICE_PRESET_START', pid=proc.pid, script=str(script)))
            return supervise(proc, stopped, emit, check_pose, inspect_via=inspect_via)
        finally:
            interrupt(proc)
