"""Short, closed-loop camera corrections only. No grasp, reach, home or torque release."""
import json
import math
import os
import select
import sys
import time
import uuid

import hand_scene as scene
import voice_scene

STEP_MS = 120
DURATION = 45.
REASONS = {'lost':'手已离开画面', 'multiple':'画面中不止一只手', 'uncertain':'手掌不够清晰',
           'too_close':'手离镜头太近，请保持至少三十厘米', 'too_far':'手离镜头超过一米',
           'edge':'手在画面边缘', 'depth':'手掌距离不合适或深度不可靠', 'fault':'手掌识别不可用'}


class End(RuntimeError):
    pass


class ListenGate:
    """Read-only microphone health from the parent. EOF/cancel ends this session permanently."""
    def __init__(self, source=None):
        self.source = source or sys.stdin
        self.buffer = b''
        self.stamp = -1.
        self.paused = True

    def ready(self):
        while select.select([self.source], [], [], 0)[0]:
            data = os.read(self.source.fileno(), 4096)
            if not data:
                raise End('收到停止指令')
            self.buffer += data
            while b'\n' in self.buffer:
                line, self.buffer = self.buffer.split(b'\n',1)
                stamp = float(line)
                if not math.isfinite(stamp) or abs(stamp) < self.stamp:
                    raise End('收音状态异常')
                self.paused = stamp < 0
                self.stamp = abs(stamp)
        return not self.paused and 0 <= time.monotonic()-self.stamp < .30


class Track:
    def __init__(self, start):
        self.start = start
        self.last = None
        self.count = 0
        self.seq = 0
        self.time = start
        self.number = None
        self.view_only = False

    def observe(self, row, now):
        if now-self.start >= DURATION:
            raise End('本轮追踪已到时')
        if row and row['seq'] != self.seq:
            stamp = row['stamp']
            if (row['seq'] != self.seq+1 or not self.time < stamp <= now or
                    not 0 <= now-stamp < scene.MAX_AGE or
                    (self.seq and (stamp-self.time > scene.MAX_AGE or row['number'] <= self.number))):
                raise End('相机帧不连续')
            self.time, self.seq, self.number = stamp, row['seq'], row['number']
            reason = row['reason']
            if reason:
                if reason in ('lost','uncertain') and self.last is None and now-self.start < 7:
                    return None
                raise End(REASONS.get(reason, '手掌不可见'))
            x,y,z = row['x'],row['y'],row['z']
            if ('low' not in row or 'high' not in row or scene.depth_issue(row['low'],z,row['high'])):
                raise End('手掌距离无法确认')
            # Check the nearest reliable depth independently of the preview flag.
            near = row['low'] < scene.MIN_FOLLOW_DEPTH
            self.view_only = self.view_only or near or row.get('view_only', True)
            max_size = scene.MAX_NEAR_SIZE if near else scene.MAX_PALM_SIZE
            if not (0 < x < 1 and 0 < y < 1 and .78 <= row['score'] <= 1
                    and .035 <= row['size'] <= max_size):
                raise End('手掌位置异常')
            if self.last:
                shift = math.hypot(x-self.last['x'],y-self.last['y'])
                if shift > .17 or abs(z-self.last['z']) > .18 or not .57 < row['size']/self.last['size'] < 1.75:
                    raise End('手掌位置突变')
                if self.count < 3 and shift > .065:
                    self.count = 0
            self.count += 1
            self.last = row
            return row if self.count >= 3 else None
        if now-self.time >= (scene.MAX_AGE if self.seq else 8):
            raise End('相机画面未更新')
        return None


class View:
    def __init__(self, first, config, pitch):
        self.initial = tuple(first)
        self.pitch = pitch
        self.limits = {0: (max(config['yaw_pwm_min'],first[0]-160,1000),
                           min(config['yaw_pwm_max'],first[0]+160,2000))}
        if pitch:
            self.limits[3] = (max(config['pitch_pwm_min'],first[3]-65,500),
                              min(config['pitch_pwm_max'],first[3]+65,1100))
        self.last = None
        self.stalls = 0
        if any(not lo <= first[k] <= hi for k,(lo,hi) in self.limits.items()):
            raise End('起点超出镜头跟随范围')

    def correction(self, row, actual):
        for i, value in enumerate(actual):
            if i not in self.limits and abs(value-self.initial[i]) > 12:
                raise End('非跟随关节发生位移')
            if i in self.limits and not self.limits[i][0] <= value <= self.limits[i][1]:
                raise End('已到跟随边界')
        if self.last:
            axis, origin, goal = self.last
            sign = 1 if goal>origin else -1
            moved = (actual[axis]-origin)*sign
            if moved < -2 or abs(actual[axis]-goal)>12:
                raise End('转动回读异常')
            self.stalls = self.stalls+1 if moved < 2 else 0
            if self.stalls >= 2:
                raise End('关节没有跟上')
            self.last = None
        errors = {0: .5-row['x']}
        if self.pitch:
            errors[3] = .5-row['y']
        axis = max(errors, key=lambda k: abs(errors[k]))
        error = errors[axis]
        if abs(error) <= .075:
            return None
        # Correct only the largest angular error, one short move per new observation.
        delta = min(10, max(6, round(abs(error)*42))) * (1 if error>0 else -1)
        target = actual[axis]+delta
        lo, hi = self.limits[axis]
        if not lo <= target <= hi:
            raise End('已到跟随边界')
        return axis, target


def check_environment():
    if voice_scene.camera_owner():
        raise End('相机已被其他任务使用')
    status = json.loads((scene.ROOT/'thermal/latest.json').read_text())
    if status.get('level') not in ('normal','warning') or not 0 <= time.time()*1000-status['capturedAtMs'] <= 15000:
        raise End('温度监测异常')


def inspect_palm(stopped):
    """Camera-only diagnostic; the caller owns the same lock as a tracking session."""
    if voice_scene.camera_owner():
        return '相机正在执行其他任务，请稍后检查手掌。'
    voice_scene.ensure_preview(wait_ready=False)
    start = time.monotonic()
    token = uuid.uuid4().hex
    track = Track(start)
    issue = '没有看清手掌'
    scene.write(scene.REQUEST, dict(id=token,start=start))
    try:
        while time.monotonic()-start < 10:
            if stopped():
                return '已取消手掌检查。'
            if scene.FRAME.exists():
                row = json.loads(scene.FRAME.read_text())
                if row['id']==token and row['seq'] != track.seq:
                    try:
                        ready = track.observe(row,time.monotonic())
                    except End as failure:
                        issue = str(failure)
                        if row['reason']=='fault':
                            break
                        # Diagnostics may reacquire; the motion worker never does.
                        track.last,track.count = None,0
                        track.seq,track.time,track.number = row['seq'],row['stamp'],row.get('number')
                    else:
                        if ready:
                            side = '左侧' if row['x']<.425 else '右侧' if row['x']>.575 else '中间'
                            return f"看见一只手，在画面{side}，距离约{round(row['z']*100)}厘米。"
            time.sleep(.04)
        if not track.seq:
            return '没有收到手掌检测画面，请检查相机服务。'
        return issue+'，请在镜头前约八十厘米处展示单手。'
    finally:
        scene.REQUEST.unlink(missing_ok=True)


def follow(arm, read_pose, view, emit, gate):
    check_environment()
    voice_scene.ensure_preview(wait_ready=False)
    token = uuid.uuid4().hex
    start = time.monotonic()
    track = Track(start)
    last_send = 0.
    heard = start
    write_count = 0
    scene.write(scene.REQUEST,dict(id=token,start=start))
    try:
        while True:
            listening = gate.ready()
            now = time.monotonic()
            if listening:
                heard = now
            elif now-heard > 2.5:
                raise End('语音监听已中断')
            row = json.loads(scene.FRAME.read_text()) if scene.FRAME.exists() else None
            if row and row['id'] != token:
                row = None
            ready = track.observe(row, now)
            if track.view_only or ready is None or not listening or now-last_send < STEP_MS/1000+.025:
                time.sleep(.01)
                continue
            actual = read_pose()
            cmd = view.correction(ready,actual)
            if cmd is None:
                continue
            check_environment()
            # Serial reads can block. A newer frame must go through all checks again.
            latest = json.loads(scene.FRAME.read_text())
            if latest['id'] != token:
                raise End('相机任务已变化')
            if latest['seq'] != ready['seq'] or not gate.ready():
                continue
            now = time.monotonic()
            if not 0 <= now-ready['stamp'] < scene.MAX_AGE or now-start >= DURATION:
                raise End('相机画面已过期')
            axis,target = cmd
            arm.send_partial_pwm_command({axis:target},duration_ms=STEP_MS)
            last_send = time.monotonic()
            view.last = (axis,actual[axis],target)
            write_count += 1
            emit(dict(event='HAND_STEP',axis=axis,target=target,seq=track.seq))
    finally:
        scene.REQUEST.unlink(missing_ok=True)
        emit(dict(event='HAND_END',frames=track.seq,steps=write_count))
