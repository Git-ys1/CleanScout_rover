"""Route a small set of onsite ASR requests before conversational generation."""
import json
import os
import re
import select
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from voice_local.device_audio import set_speaker_volume, speaker_volume
from voice_preset import CONFIRM_SECONDS, PRESET_ACK, PRESET_REQUEST, progress
from voice_scene import ROOT, describe

WORKER_PYTHON = Path.home() / 'rk3588_ai/rknn_lite_env/bin/python3'
HAND_START = '跟踪我的手'
# Keep stop recognition permissive, including during speech playback.
HAND_STOP = {'停止追踪','停止跟踪','停止跟随','取消追踪','取消跟踪','停止追踪手掌','别跟了','不要追踪了'}
TURN = re.compile(r'(?:把|让)?(?:机械臂|手臂|底座)?(?:向|往|朝)?(左|右)(?:边)?(?:转动|旋转|转)(?:动)?(?:了)?(?:([0-9一二两三四五六七八九十]+)度|一点(?:点)?|一下)?')
TURN_TO = re.compile(r'(?:把|让)?(?:机械臂|手臂|底座)?转(?:向|到)(左|右)(?:边|侧)?(?:([0-9一二两三四五六七八九十]+)度|一点(?:点)?|一下)?')
TILT = re.compile(r'(?:机械臂|手臂|镜头|相机)?(抬头|低头|向上转|往上转|向下转|往下转)(?:一点(?:点)?|一下)?')
SEARCH = re.compile(
    r'(?:把|让)?(?:机械臂|手臂)?(?:回到|回|返回到?|恢复到?)(?:(?:日常|新(?:的)?)?检索(?:姿?态|状态|位(?:置)?)|原位)'
    r'|(?:把|让)?(?:机械臂|手臂)(?:归位|回位)')
LOOK = re.compile(r'(?:你|相机|摄像头)?(?:现在|当前|前方|眼前)?(?:能)?(?:看见|看到|看到了|看见了|拍到)(?:了)?(?:什么|啥)(?:东西|物品|物体)?|(?:看看|看一下|描述一下)(?:现在的|眼前的)?(?:相机画面|摄像头画面|前方|前面)|(?:前面|前方|画面里)(?:都)?有什么')
GRASP_TARGET = r'(?:(?:你(?:的)?)?(?:前方|前面|面前|眼前)的?)?(?:[这那一][个只瓶]?)?(?:瓶子|水瓶|矿泉水瓶|饮料瓶)'
GRASP = re.compile(rf'(?:用机械臂|机械臂)?(?:把)?(?:帮我)?(?:抓取|抓住|抓起|夹住|夹起)(?:一下)?{GRASP_TARGET}|(?:把)?{GRASP_TARGET}(?:抓起来|夹起来|抓住)')
# These requests launch the terminal script. None authorizes its yes prompt.
PRIORITY_BOTTLE = '抓住你面前的瓶子'
HANDOVER_SECONDS = 7.5
AUTO_BOTTLE = {PRIORITY_BOTTLE, '抓住你面前的这个瓶子', '抓住面前的瓶子',
               '开始追踪抓取瓶子', '执行追踪抓取脚本',
               '抓住你前面的瓶子', '抓住你前面的这个瓶子', '开始抓瓶子'}
CONFIRM_PRESET = '我确认安全抓取'
PRESET_HINT = f'请说“{CONFIRM_PRESET}”，或说“停止抓取”。'
PRESET_NOTICE = '脚本就绪。' + PRESET_HINT
PRESET_RETRY = '没听清。' + PRESET_HINT
# Leave enough time after the spoken cue for a complete new utterance.
RETRY_MIN_SECONDS = 8
GRASP_HELP = {'抓取口令', '抓取指令', '抓取口令是什么', '抓取指令是什么', '怎么抓瓶子', '怎么抓取瓶子'}
# Only cancellation can use these additional short ASR variants.
PRESET_CANCEL = {'取校', '取笑', '取校抓取', '取消抓去', '取笑抓去', '取校抓去',
                 '许校', '许校抓取', '去消', '去消抓取', '取肖', '取肖抓取',
                 '不安全', '不确认', '不确认安全抓取', '我不确认安全抓取',
                 '不', '别', '不要', '不行', '算了', '先停', '别抓', '等一下',
                 '先别动', '不要抓', '别动', '机械凂停止'}
# Incomplete or misheard requests get a correction, never motion or an LLM acknowledgement.
GRASP_FRAGMENT = re.compile(
    r'(?:开始|太始|执行|启动).{0,4}抓[取去](?:脚本?|叫奔|瓶子?)?'
    r'|(?:请|麻烦|给我|帮我|你|把|让|机械臂|手臂|开始|执行|启动|追踪|太始)?'
    r'(?:(?:抓取|抓住|抓起|夹住|夹起)(?:一下)?|(?:抓|夹|捉住|扎住|装住).{0,12}(?:瓶|平子|面前|前面).{0,5})'
    r'|(?:你)?(?:面前|前面|前方)的?(?:这个|那个)?(?:瓶子|平子|瓶仔|瓶纸)(?:抓住|抓起来)?')
STOP = {'停止机械臂', '机械臂停止', '停止抓取', '取消抓取', '取消转动', '停下机械臂', '取消动作', '取消', '停下',
        '停止', '停', '别抓了', '停止追踪', '不要抓了', '取笑抓取', '停止机械凂', '停止机械必'}
STATUS = {'机械臂状态', '机械臂怎么样了', '抓取进度', '抓取京都', '抓取精度', '抓好了吗', '抓到了吗', '转好了吗'}
CONFIRM_TURN = {'确认转动', '确认转向', '确认执行转向'}
CONFIRM_GRASP = {'确认抓取', '确认执行抓取', '确认抓瓶子'}
CONFIRM_SEARCH = {'确认回检索位', '确认回检索姿态', '确认回到检索姿态', '确认返回检索位',
                  '确认回到原位', '确认归位'}
LOUDER = {'大点声', '大一点声', '大点儿声', '声音大点', '声音大一点', '大声点', '大声一点', '说大声点', '说话大点声', '说话大声一点',
          '音量大一点', '调大音量', '把音量调大', '提高音量', '音量加大', '说大点声', '声硬大一点', '他点声'}
QUIETER = {'小点声', '小一点声', '小点儿声', '声音小点', '声音小一点', '小声点', '小声一点', '说小声点',
           '说话小点声', '说话小电声', '说话小声一点',
           '音量小一点', '调小音量', '把音量调小', '降低音量', '音量减小', '说小点声', '声硬小一点', '焦点声'}
VOLUME_NAME = r'(?:[音应因营][量亮两]|声音)'
VOLUME = re.compile(
    rf'(?:(?:把|将)?(?:车载|扬声器的?)?{VOLUME_NAME}(?:(?:调|雕|掉|设|设置|设定|改)(?:成|到|为|至)|为|到|至)?'
    rf'|(?:调节?|设置|设定)(?:车载|扬声器的?)?{VOLUME_NAME}(?:成|到|为|至)?)'
    r'(?:百分之)?(负?[0-9零〇一二两三四五六七八九十百]{1,8})[%格]?')
RELATIVE_VOLUME = re.compile(
    rf'(?:把|将)?(?:车载|扬声器的?)?{VOLUME_NAME}(?:再)?[调吊雕]([大高小低])(?:一点点|一点儿?|点儿?|一些|些)?')
VOLUME_QUERY = re.compile(
    rf'(?:告诉我|查一下|查询|报一下)?(?:(?:现在|当前|目前)的?)?(?:你的?|车载|扬声器的?)?'
    rf'{VOLUME_NAME}(?:现在|当前|目前)?(?:是|有|为)?(?:多少格?|多大|几格|查询)(?:啊|呀|呢)?'
    rf'|(?:现在|当前|目前)的?{VOLUME_NAME}|查询{VOLUME_NAME}'
    # ASR can confuse 音量 with 饮料. Only accept a complete, read-only status question.
    r'|(?:现在|当前)的?(?:饮料|饮量|音料|音凉|阴凉)是?多少(?:啊|呀|呢)?')
VOLUME_REQUEST = re.compile(
    rf'^(?:(?:把|将)?(?:车载|扬声器的?)?{VOLUME_NAME}(?:调|雕|掉|设|改|到|为)'
    rf'|(?:调节?|设置|设定)(?:车载|扬声器的?)?{VOLUME_NAME})')
CHINESE_DIGITS = str.maketrans('零〇一二两三四五六七八九', '001223456789')


def normalize(text):
    text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'[\s，,。!！?？、]+|(?<![0-9])\.|\.(?![0-9])', '', text)
    return re.sub(r'^(?:(?:爱丽丝|艾丽丝)(?:01|零一|零幺)?|小车|麻烦你|请你|请问|请|帮我)+', '', text)


def start_hand(text):
    raw = unicodedata.normalize('NFKC', text)
    # The onboard recognizer also transcribes the same spoken 的 as 得.
    return '?' not in raw and '请问' not in raw and normalize(raw) in (HAND_START, '跟踪我得手')


def priority_grasp(text):
    """Only a direct request can supersede a live job, never a question or quoted example."""
    text = unicodedata.normalize('NFKC', text)
    return not any(token in text for token in ('请问', '?')) and normalize(text) == PRIORITY_BOTTLE


def short_command(text):
    command = normalize(text)
    return command in STOP or command in HAND_STOP or command in PRESET_CANCEL or TURN.fullmatch(command) or TILT.fullmatch(command)


def cancels_preset(text):
    command = normalize(text)
    return command in STOP or command in PRESET_CANCEL


def degrees(text):
    if text is None:
        return 10
    if text.isascii() and text.isdigit():
        return int(text) if len(text) <= 2 else 0
    digits = '零一二三四五六七八九'
    text = text.replace('两', '二')
    if re.fullmatch('[一二三四五六七八九]?十[一二三四五六七八九]?', text):
        tens, units = text.split('十')
        return (digits.index(tens) if tens else 1)*10 + (digits.index(units) if units else 0)
    return digits.index(text) if len(text) == 1 and text in digits else 0


def volume_number(text):
    if text in ('百', '一百'):
        return 100
    if '十' in text:
        match = re.fullmatch(r'([一二两三四五六七八九]?)十([一二两三四五六七八九]?)', text)
        if match:
            tens, units = match.groups()
            return int((tens or '一').translate(CHINESE_DIGITS)) * 10 + int((units or '零').translate(CHINESE_DIGITS))
    return int(text.replace('负', '-').translate(CHINESE_DIGITS))


def speaker_volume_reply(command):
    command = re.sub(r'^(?:爱丽四|爱丽思|你的?|能不能|可以|能|给我|帮我|再)+', '', command)
    command = re.sub(r'(?:可以吗|好吗|行吗|吧|吗)$', '', command)
    if VOLUME_QUERY.fullmatch(command):
        return f'现在的音量是 {speaker_volume()} 格。'
    relative = RELATIVE_VOLUME.fullmatch(command)
    if command in LOUDER or (relative and relative[1] in '大高'):
        volume = set_speaker_volume(20, relative=True)
        return '音量已到最大，100。' if volume == 100 else f'音量现在是 {volume}。'
    if command in QUIETER or relative:
        return f'音量现在是 {set_speaker_volume(-20, relative=True)}。'
    match = VOLUME.fullmatch(command)
    if not match:
        if VOLUME_REQUEST.search(command):
            return f'当前音量是 {speaker_volume()}。可以说“音量调到六十八”。'
        return None
    try:
        volume = volume_number(match[1])
    except ValueError:
        return '请把音量说成零到一百之间的整数。'
    if not 0 <= volume <= 100:
        return '音量可以设在零到一百之间。'
    return f'音量已调到 {set_speaker_volume(volume)}。'


class VoiceActions:
    def __init__(self, *, speaker_volume_control=False, announce_grasp=None):
        self.pending = None
        self.child = None
        self.checking = None
        self.result = None
        self.speaker_volume_control = speaker_volume_control
        self.announce_grasp = announce_grasp
        self.preset = False
        self.preset_reply = None
        self.reminded = False
        self.replace_until = None
        self.log_start = 0
        self.hand = False
        self.last_listen = 0.

    def hand_audio(self, quiet):
        """Only valid XVF frames renew permission. Speech pauses corrections before ASR."""
        if not self.hand or not self.child or self.child.stdin.closed:
            return
        now = time.monotonic()
        if (self.last_listen > 0) == quiet and now-abs(self.last_listen) < .08:
            return
        self.last_listen = now if quiet else -now
        try:
            fd = self.child.stdin.fileno()
            os.set_blocking(fd, False)
            os.write(fd, ('%.6f\n' % self.last_listen).encode())
        except (OSError,ValueError):
            self.cancel()

    def cancel(self):
        self.replace_until = None
        self.pending = None
        if self.child and self.child.stdin and not self.child.stdin.closed:
            self.child.stdin.close()

    def finished(self):
        if not self.child:
            return False
        if self.child.poll() is not None:
            return True
        if self.replace_until is not None:
            return time.monotonic() >= self.replace_until
        if self.preset and self.preset_reply is None:
            try:
                return bool(select.select([self.child.stdout], [], [], 0)[0])
            except (OSError, ValueError, TypeError):
                return False
        return False

    def collect(self):
        if self.replace_until is not None:
            # A cancelled worker may still have a prompt or success result in
            # its pipe. Neither may become the next worker's confirmation.
            if time.monotonic() >= self.replace_until:
                self.replace_until = None
                print('[arm] handover expired, no new launch', file=sys.stderr, flush=True)
                return '上一个动作还没确认停止，未启动新的抓取。'
            code = self.child.poll()
            if code is None:
                return None
            print(f'[arm] previous worker exited rc={code}', file=sys.stderr, flush=True)
            self.child.stdout.close()
            self.child = self.checking = self.preset_reply = self.replace_until = None
            self.hand = False
            self.preset = False
            if code != 0:
                self.result = '上一个动作异常退出，请检查机械臂，本次未启动。'
                return self.result
            return self._launch_preset()
        if self.finished():
            if self.child.poll() is None:
                # The original script has reached its own input() prompt.
                notice = self.child.stdout.readline().strip()
                request, _, stamp = notice.partition(' ')
                if request == PRESET_REQUEST and not self.child.stdin.closed:
                    try:
                        deadline = float(stamp)
                    except ValueError:
                        deadline = 0
                    remaining = deadline - time.monotonic()
                    if not 0 < remaining <= CONFIRM_SECONDS:
                        self.cancel()
                        return '确认窗口无效，本次抓取已取消。'
                    self.pending = ('preset', request, deadline)
                    self.reminded = False
                    print(f'[arm] waiting for onsite confirmation, {remaining:.1f}s left', file=sys.stderr, flush=True)
                    return PRESET_NOTICE
                self.preset_reply = notice
                return None
            cancelled = self.child.stdin.closed
            self.cancel()
            output = self.child.stdout.read().strip().splitlines()
            if self.preset_reply:
                output.insert(0, self.preset_reply)
            self.preset = False
            self.preset_reply = None
            self.result = (output[-1] if self.child.returncode == 0 and output
                           else '机械臂任务异常结束，请检查设备。')
            self.child.stdout.close()
            self.child = None
            if self.hand and cancelled:
                self.result = None
            self.hand = False
            if self.checking:
                action, self.checking = self.checking, None
                if cancelled:
                    self.result = None
                elif self.result.startswith('{'):
                    try:
                        approval = json.loads(self.result)
                        if (not isinstance(approval, dict) or not isinstance(approval.get('pose'), list)
                                or len(approval['pose']) != 6 or any(type(p) is not int for p in approval['pose'])):
                            raise ValueError('missing pose')
                        if action == 'grasp' and not {'box', 'z'} <= approval.keys():
                            raise ValueError('missing grasp check data')
                        if action == 'search' and approval.get('mode') not in ('startup', 'folded', 'observation'):
                            raise ValueError('missing search check data')
                    except ValueError:
                        self.result = '机械臂检查失败，请重新下达指令。'
                    else:
                        self.pending = (action, approval, time.monotonic() + 30)
                        if action == 'grasp':
                            self.result = '瓶子在抓取范围内。请确认夹爪空着、手和线缆已离开运动路径，再说“确认抓瓶子”。'
                        else:
                            detail = ('这次会开爪，请确认夹爪空着，' if approval['mode'] == 'startup'
                                      else '夹爪保持不动。请确认')
                            self.result = (f'机械臂准备回到检索姿态。{detail}手和线缆已离开路径，'
                                           '现场能急停，再说“确认回到原位”。')
            return self.result

    def start_worker(self, action, *args):
        try:
            (ROOT/'logs').mkdir(exist_ok=True)
            with (ROOT/'logs/voice-arm.log').open('ab') as log:
                self.log_start = log.tell()
                self.child = subprocess.Popen([str(WORKER_PYTHON), '-B', str(ROOT/'voice_arm_worker.py'),
                        action, *args], cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=log, encoding='utf-8')
        except OSError as error:
            print(f'[arm] {action} launch failed errno={error.errno}', file=sys.stderr, flush=True)
            self.result = '机械臂控制程序暂时无法启动。'
            return self.result
        print(f'[arm] {action} launched pid={self.child.pid}', file=sys.stderr, flush=True)
        self.preset = action == 'auto-grasp'
        self.hand = action == 'hand'
        self.last_listen = 0.
        self.checking = {'check-grasp': 'grasp', 'check-search': 'search'}.get(action)
        self.result = None
        if self.hand:
            return ''  # Keep the microphone open for stop commands.
        if action == 'auto-grasp':
            return ''  # This worker stops at the terminal prompt until separately confirmed.
        if self.checking == 'search':
            return '我先检查机械臂的位置。'
        return '我先看一下瓶子是否在抓取范围内。' if self.checking else '收到，开始检查机械臂。'

    def _replace_with_preset(self):
        if self.replace_until is not None:
            return ''  # Coalesce requests while the same worker is winding down.
        self.cancel()
        if self.child is None:
            return self._launch_preset()
        # EOF asks only our worker to stop. Its launcher takes the Ctrl+C
        # path, drains the in-flight step and releases its devices/lock on exit.
        print(f'[arm] cancelling previous worker pid={self.child.pid} for new grasp',
              file=sys.stderr, flush=True)
        self.replace_until = time.monotonic() + HANDOVER_SECONDS
        return self.collect() or ''

    def _launch_preset(self):
        print('[arm] auto-grasp requested', file=sys.stderr, flush=True)
        launched = False
        reply = ''
        def preflight():
            nonlocal launched, reply
            if not launched:
                launched = True
                reply = self.start_worker('auto-grasp')
        if not self.announce_grasp(preflight):
            self.cancel()
            print('[arm] auto-grasp notice blocked, cancelled', file=sys.stderr, flush=True)
            self.result = '抓取提醒未完成，本次已取消。'
            return self.result
        preflight()  # Some playback backends only report completion.
        return reply

    def handle(self, text):
        command = normalize(text)
        if command in HAND_STOP or (self.hand and re.search('停止|取消|别追|别跟|停下|停住|不追|不要追|不要跟', command)):
            if self.hand:
                self.cancel()
                return '已请求停止追踪。'
            if command not in STOP:
                return '当前没有追踪手掌。'
        if start_hand(text):
            if self.child or self.pending or self.replace_until is not None:
                return '机械臂任务尚未结束，请先停止或取消。'
            return self.start_worker('hand')
        if command in ('检查手掌', '追踪你眼前的这只手', '追踪我的手', '至宪你眼前得知手',
                       '追踪你眼前得知手', '追踪你眼前的知手'):
            return f'开始请说“{HAND_START}”，结束请说“停止追踪”。'
        if self.announce_grasp and priority_grasp(text):
            return self._replace_with_preset()
        if self.replace_until is not None:
            # Process a concurrent stop before looking at the old exit status.
            if cancels_preset(text):
                self.cancel()
                return '已取消新抓取，旧动作仍在停止。'
            if command in STATUS:
                return '正在等待上一个动作停止。'
            return ''  # Never carry an early yes over to the new script.
        checking = self.checking
        was_preset = self.preset
        if was_preset and command in PRESET_CANCEL:
            command = '取消'
        finished = self.collect()
        if (checking or was_preset) and finished and command not in STOP:
            return finished
        pending, self.pending = self.pending, None
        awaiting_preset = pending and pending[0] == 'preset'
        if awaiting_preset and command not in STOP and time.monotonic() >= pending[2]:
            self.cancel()
            return '安全确认已超时，本次抓取已取消。'
        # Preserve questions and request prefixes for the exact authorization check.
        if (command == CONFIRM_PRESET and
                re.sub(r'[\s，,。.!！、]+', '', unicodedata.normalize('NFKC', text)) == CONFIRM_PRESET):
            if not self.preset or not awaiting_preset or not self.child or self.child.stdin.closed:
                print('[arm] confirmation ignored: no pending prompt', file=sys.stderr, flush=True)
                return '没有匹配的抓取确认请求，请等脚本就绪后再确认。'
            if pending[1] != PRESET_REQUEST:
                self.cancel()
                return '确认状态异常，已取消抓取。'
            try:
                self.child.stdin.write(PRESET_ACK)
                self.child.stdin.flush()
                print(f'[arm] confirmation forwarded for {pending[1]}', file=sys.stderr, flush=True)
            except (OSError, ValueError):
                self.cancel()
                return '抓取确认已失效。'
            return ''
        if awaiting_preset and command not in STOP:
            self.pending = pending
            if command not in STATUS:
                # An empty transcript is neither a stop nor a yes. Keep the same
                # child and deadline. Repeated ambient noise must not drown out the user.
                if (not command and self.reminded) or pending[2] - time.monotonic() < RETRY_MIN_SECONDS:
                    return ''
                self.reminded = True
                return PRESET_RETRY
        if not awaiting_preset and command in ('我确认安全抓去', '确认安全抓取', '确认空爪抓取', '确认夹爪空着开始抓取'):
            return '没有匹配的抓取确认请求。'
        if self.speaker_volume_control:
            volume_reply = speaker_volume_reply(command)
            if volume_reply:
                return volume_reply
        if command in STOP:
            self.cancel()
            if awaiting_preset:
                print('[arm] cancelled before confirmation', file=sys.stderr, flush=True)
                return '已取消抓取，未发送确认。'
            if checking:
                return '已取消抓取范围检查。' if checking == 'grasp' else '已取消归位检查。'
            return ('已请求停止后续动作，已发出的一步可能仍会走完。' if self.child
                    else '当前没有正在执行的语音动作，待确认指令也已清除。')
        if command in STATUS:
            if self.preset and self.child:
                if self.pending:
                    return '正在等待安全确认。' + PRESET_HINT
                return progress(ROOT/'logs/voice-arm.log', self.log_start)
            return finished or ('机械臂任务正在执行。' if self.child else self.result or '目前没有语音动作在执行。')
        if self.announce_grasp and command in GRASP_HELP:
            return f'先说“抓住你面前的瓶子”。听到脚本就绪后，确认安全再说“{CONFIRM_PRESET}”。'
        if LOOK.fullmatch(command):
            return describe()
        confirmation = (('grasp',) if command in CONFIRM_GRASP else
                        ('turn', 'tilt') if command in CONFIRM_TURN else
                        ('search',) if command in CONFIRM_SEARCH else ())
        if confirmation:
            if (not pending or time.monotonic() > pending[2] or
                    pending[0] not in confirmation):
                return '没有匹配的待确认动作，请重新说完整指令。'
            if self.child:
                return '机械臂正在执行上一个动作。'
            action, value, _ = pending
            if action in ('grasp', 'search'):
                return self.start_worker(action, '--approval', json.dumps(value, allow_nan=False))
            return self.start_worker(action, str(value))
        match = TURN.fullmatch(command) or TURN_TO.fullmatch(command)
        tilt = TILT.fullmatch(command)
        grasp = GRASP.fullmatch(command)
        search = SEARCH.fullmatch(command)
        automatic = command in AUTO_BOTTLE and self.announce_grasp is not None
        if automatic and ('请问' in text or '?' in text or '？' in text):
            return '这是抓取口令。刚才是问句，机械臂没有启动。'
        if not match and not grasp and not automatic and not tilt and not search:
            if self.announce_grasp is not None and GRASP_FRAGMENT.fullmatch(command):
                if self.child:
                    return '机械臂正在执行上一个动作。'
                print('[arm] incomplete grasp request, no launch', file=sys.stderr, flush=True)
                self.result = '抓取指令没听清，机械臂没启动。请说“抓住你面前的瓶子”，然后等我提示。'
                return self.result
            if re.fullmatch(r'(?:用机械臂|机械臂)?(?:帮我)?(?:抓取|抓住|抓起|夹住).{1,24}', command):
                return '目前能自动抓取单个瓶子。可以说“抓取前方的瓶子”。'
            return None
        if self.child:
            return '机械臂正在执行上一个动作。'
        if automatic:
            return self._launch_preset()
        if search:
            return self.start_worker('check-search')
        if tilt:
            up = tilt[1] in ('抬头', '向上转', '往上转')
            self.pending = ('tilt', 1 if up else -1, time.monotonic()+30)
            return '镜头准备向{}转一小步，路径已清空请说“确认转动”。'.format('上' if up else '下')
        if match:
            angle = degrees(match[2])
            if not 1 <= angle <= 90:
                return '请说一到九十度之间的整数角度。'
            self.pending = ('turn', angle if match[1] == '左' else -angle, time.monotonic()+30)
            return '机械臂向{}转{}度。如果转动路径已清空，请说“确认转动”。'.format(match[1], angle)
        return self.start_worker('check-grasp')
