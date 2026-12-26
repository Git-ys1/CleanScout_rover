"""Restricted local speech intents for onsite handover. No motion or network access."""
import re
import sqlite3
import sys
import time
import unicodedata

from patrol import FRESH_MS, label, stamp

POINT = re.compile(r'(?<![0-9一二两三四五六七八九十])([1-9]\d?|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])号(?:测点|点位|检测点|监测点|位置|点|侧点|测试点|测温点)?')
TOPIC = re.compile(r'巡检|巡查|测点|点位|复测|测温|温升|超温|超标|预警线|异常温度|温度异常|检测记录|异常记录|检测结果|报警记录|温度变化|温度有什么变化|温度.{0,3}变[化高低]|温度.{0,4}升[高降]|有.*异常|发现.*问题|第一次.*异常|首次.*异常|最早.*发现|其他地方|别的地方|又检测了几次')
FOLLOW = re.compile(r'之后|后来|接着|然后|最早|当时|起初|刚才|哪[儿里]|什么时候|几点|几次|几回|趋势|变化|升高|降低|升温|降温|其他|其它|别的|其余|剩下|那里|那边|该点|最新|还热|怎么样了|现在呢|现在多少|现在几度|多少度|总结|再测|再量|再检查|恢复|情况如何|有问题|结果呢|还高|还有吗')
RECHECK = r'(?:再(?:测|量|检测|测量|检查|测温)(?:一下|一遍|一次|下|一回)|复测(?:一下|一次|一遍|下)?|重新(?:测温|测量|检测|测)(?:一下|一次|一遍|下)?)'
INTENTS = {'A': 'overview', 'B': 'first', 'C': 'retest', 'D': 'trend',
           'E': 'others', 'F': 'summary', 'G': 'latest'}


def simplify(text):
    s = ''.join(ch for ch in unicodedata.normalize('NFKC', text) if ch.isalnum())
    s = re.sub(r'^(?:(?:爱丽丝|艾丽丝)(?:01|零一|零幺)?|小车|麻烦你|请你|请|帮我|给我)+', '', s)
    # B is the field label for point 2. Accept ASR homophones only in read-only questions.
    s = re.sub(r'(?<![A-Za-z0-9])[Bb]点', '二号测点', s)
    s = re.sub(r'^(?:比|必|币|毕|逼)点(?=的?(?:第|首测|复测|最早|温度|测温))', '二号测点', s)
    s = re.sub(r'^中间一直在?生[温问文]', '中间一直在升温', s)
    s = s.replace('寻检', '巡检').replace('巡捡', '巡检').replace('复侧', '复测').replace('复册', '复测')
    return s.replace('号策点', '号测点').replace('号侧点', '号测点').replace('先在温度', '现在温度')


def number(token):
    if token.isdecimal():
        return int(token)
    def digit(ch, default):
        return '零一二三四五六七八九'.index(ch.replace('两', '二')) if ch else default
    if '十' in token:
        a, b = token.split('十')
        return digit(a, 1)*10 + digit(b, 0)
    return digit(token, 0)


def temperature(value):
    return f'{value:.1f}'.rstrip('0').rstrip('.') + '摄氏度'


def spoken_time(ms):
    return stamp(ms, '%H点%M分%S秒')


def timed_reading(row):
    return f"{spoken_time(row['captured'])}，{temperature(row['max_c'])}"


def recorded_times(name, rows, question):
    # Continuous background frames must not replace a requested measurement.
    visits = [r for r in rows if r['kind'] in ('first', 'retest')]
    retests = '复测' in question
    if retests:
        visits = [r for r in visits if r['kind']=='retest']
    what = '复测' if retests else '记录'
    if not visits:
        return f'{name}还没有{what}。', []
    ordinal = re.search(r'第([1-9]\d*|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])次', question)
    if ordinal or re.search('首次|最早|首测|初测|最初', question):
        index = number(ordinal[1]) if ordinal else 1
        if index > len(visits):
            return f'{name}只有{len(visits)}次{what}。', visits
        chosen = [visits[index-1]]
        lead = f'第{index}次{what}'
    elif re.search('最近一次|最新|最后|末次|上一次|上次|刚才', question) and not re.search('每次|各次|分别', question):
        chosen = visits[-1:]
        lead = f'最后一次{what}'
    else:
        chosen = visits[-4:]
        lead = f'共{what}了{len(visits)}次' + ('，最近四次' if len(visits)>4 else '')
    detail = '。'.join(('首测' if r['kind']=='first' else '复测') + timed_reading(r) for r in chosen)
    return f'{name}{lead}。{detail}。', chosen


def anomaly(row):
    return row['max_c'] >= row['warning']


def handover(name, rows, continuity):
    """Compare formal visits only. Alert frames and live samples are separate evidence."""
    visits = [r for r in rows if r['kind'] in ('first', 'retest')]
    if not visits or visits[0]['kind'] != 'first':
        return f'{name}缺少首测记录，无法比较。', []
    if len(visits) < 2:
        return f'{name}只有首测，还没有复测记录，无法判断温度变化。', visits
    if continuity:
        if len(visits) == 2:
            return f'{name}只有首测和复测两次记录，无法判断中间是否一直升温。', visits
        values = [round(r['max_c'], 1) for r in visits]
        direction = ('读数逐次升高' if all(b > a for a, b in zip(values, values[1:]))
                     else '读数没有逐次升高')
        return f'{name}共测了{len(visits)}次，{direction}。仅凭这些记录，无法确定两次测量之间的连续变化。', visits
    first, last = visits[0], visits[-1]
    # Compare the one-decimal temperatures the user actually heard.
    delta = round(round(last['max_c'], 1) - round(first['max_c'], 1), 1)
    change = ('升高了' if delta > 0 else '降低了') + temperature(abs(delta)) if delta else '没有变化'
    return (f'{name}最近一次复测是{timed_reading(last)}，比首测{change}。', [first, last])


def trend(rows):
    values = [round(r['max_c'], 1) for r in rows]
    if len(rows) < 2:
        return '只测到一次，暂时无法判断趋势。'
    differences = [b-a for a, b in zip(values, values[1:])]
    delta = round(values[-1]-values[0], 1)
    if all(d > 0 for d in differences):
        movement = '逐次上升' if len(rows) > 2 else '上升'
    elif all(d < 0 for d in differences):
        movement = '逐次下降' if len(rows) > 2 else '下降'
    elif not any(differences):
        return f'最近{len(rows)}次读数都在{temperature(values[-1])}左右。'
    else:
        movement = '有波动'
    net = ('升高' if delta > 0 else '降低') + temperature(abs(delta)) if delta else '首尾相同'
    return f'最近{len(rows)}次{movement}，从{temperature(values[0])}到{temperature(values[-1])}，{net}。'


def describe(rows):
    latest = rows[-1]
    if anomaly(latest):
        state = '达到高温线' if latest['max_c'] >= latest['danger'] else '达到预警线'
    elif any(map(anomaly, rows)):
        state = '曾达到预警线，末次已低于预警线'
    else:
        state = '未达到预警线'
    return f"{label(latest['point'])}末次测量是{timed_reading(latest)}，{state}。"


def intent_for(s):
    if re.search(r'(?:一直|持续|连续|始终|不断).{0,3}(?:升温|升高|上升|变热)', s):
        return 'continuity'
    if re.search(r'后来又[测侧](?:量)?了(?:吗|嘛|马|妈|没)|(?:变化|升高|降低|相差|涨|降)了?多少|温差是多少', s):
        return 'compare'
    if re.search(r'(?:首测|初测|第一次)(?!.*(?:异常|预警|报警|超温|高温|危险|超标)).*(?:测温|测问|多少度|几度|温度|多少|时间|几点|什么时候)', s):
        return 'times'
    if (re.search('几点|什么时候|何时|时间|几分几秒|哪一刻', s)
            and re.search('测点|号点|记录|记下|记的|复测|首测|测量|测的|测温|号|点位', s)
            and not re.search('异常|发现|超温|超标|预警|报警|危险|高温|巡检开始|巡检结束', s)):
        return 'times'
    if re.search(r'其他|其它|别的|其余|剩下|还有哪', s):
        return 'others'
    if re.search(r'总结|概括|汇总|交接|报告|汇报|总共|一共.*(?:点|地方)', s):
        return 'summary'
    if re.search(r'最早|首次|起初|第一次|一开始|最初|几点|什么时候|当时|何时', s):
        return 'first'
    if re.search(r'变化|升[高温]|降[低温]|趋势|走向|曲线|涨|变[高低冷热]|波动|温差', s):
        return 'trend'
    if re.search(r'复测|几[次回遍]|又测|后来|之后呢|然后呢', s):
        return 'retest'
    if re.search(r'最新|现在|多少度|多少了|几度|温度.{0,4}多少|末次|最后|恢复|还热|还高|仍然', s):
        return 'latest'
    if re.search(r'问题|异常|发现|超标|哪里|哪儿|哪块|哪个地方|巡检情况|巡检结果|报警|有事', s):
        return 'overview'
    return 'semantic'


class PatrolDialog:
    def __init__(self, journal, classify=None, clock=time.time):
        self.journal = journal
        self.classify = classify
        self.clock = clock
        self.focus = None
        self.failed = False
        self.waiting_since = None

    def now(self):
        return int(self.clock()*1000)

    def observe(self, frame):
        try:
            with self.journal.lock:
                extra = self.journal.record(frame, self.now())
                if extra.get('explicit'):
                    self.waiting_since = None
            self.failed = False
            return extra
        except (sqlite3.Error, OSError, ValueError, TypeError) as error:
            if not self.failed:
                print(f'[patrol] cannot record ({type(error).__name__})', file=sys.stderr, flush=True)
            self.failed = True
            return {}

    def poll_timeout(self):
        if self.waiting_since is None:
            return False
        with self.journal.lock:
            if self.waiting_since is None or self.now()-self.waiting_since <= FRESH_MS:
                return False
            self.waiting_since = None
            return True

    def parse(self, text):
        s = simplify(text)
        points = list(POINT.finditer(s))
        context = self.focus and 0 <= self.now()-self.focus[2] < 180000
        point = number(points[0][1]) if points else None
        previous = bool(re.search('上(?:一)?(?:轮|次)巡检|上轮|上一轮', s))
        rest = POINT.sub('', s)
        if not any(c in text for c in '?？') and not previous:
            if re.fullmatch(r'(?:开始|开启|新建|重新开始)(?:新一轮|一轮|本次)?(?:温度)?巡检', rest):
                return 'start', point, False
            if not points and s in ('结束巡检', '完成巡检', '结束本次巡检'):
                return 'end', None, False
            if len(points) == 1 and re.fullmatch(r'(?:这里是|现在是|当前是|这是|切?换到|进入|记录|检测|测量|测一下|开始检测|设为|切到|标记为|测温|到达|到)?(?:测温|开始测温|记录温度)?', rest):
                return 'point', point, False
            if s in ('离开测点', '取消测点标记'):
                return 'point', 0, False
            if len(points) <= 1 and (re.fullmatch('(?:我想|我要)?' + RECHECK, rest) or context and rest == '复一次'):
                return 'retest_now', point, False
        if s in ('巡检口令', '巡检帮助', '怎么巡检'):
            return 'help', None, False
        if s in ('温度检测', '现在温度多少', '当前温度', '现在的温度是多少', '现在温度是多少', '现在多少度', '热点在哪', '热源在哪'):
            return None
        if not (TOPIC.search(s) or points or '最早是什么时候发现的' in s
                or previous and '巡检' in s or context and (FOLLOW.search(s) or '时间' in s)):
            return None
        if len(points) > 1 or '昨天' in s or '前天' in s or re.search(r'\d+号', rest):
            return 'unsupported', None, False
        if context and self.focus[3] and not re.search('本轮|这次|本次|刚才巡检', s):
            previous = True
        intent = intent_for(s)
        if intent == 'semantic' and points and rest in ('', '呢', '怎么样', '情况'):
            intent = 'latest'
        return intent, point, previous

    def answer(self, query, text=''):
        intent, point, previous = query
        prefix = ''
        if intent == 'semantic':
            # Model output can select a read-only answer template, never facts or actions.
            selection = ''
            if self.classify:
                try:
                    selection = self.classify(text, bool(self.focus))
                except (RuntimeError, ValueError, OSError):
                    pass
            if selection not in INTENTS:
                return '你想了解哪个测点的首次异常、复测结果，还是巡检总结？'
            intent = INTENTS[selection]
            prefix = '按巡检记录，'
        if intent == 'unsupported':
            return '可以按本轮或上一轮巡检、一次一个测点来问我。'
        if intent == 'help':
            return '对准目标后说记录一号测点。换位置前说离开测点。可以说再测一次，或者问一号测点每次记录的时间。'
        try:
            with self.journal.lock:
                if intent in ('start', 'point', 'retest_now', 'end'):
                    return self._control(intent, point)
                return self._read(intent, point, previous, prefix, simplify(text))
        except (sqlite3.Error, OSError):
            return '巡检记录暂时无法读写，请检查本地存储。'

    def _control(self, action, point):
        now = self.now()
        current = self.journal.command('retest' if action == 'retest_now' else action, now, point)
        if not current:
            return ('没有可以结束的巡检。' if action == 'end'
                    else '请先对准目标，说记录几号测点，等首测完成再复测。')
        self.waiting_since = current['requested']
        self.focus = (current['id'], current['point'], now, False)
        if action == 'end':
            return self._read('summary', None, False, '本轮已结束。')
        if action == 'start' and not point:
            return '新一轮巡检已开始。对准目标后，请说记录几号测点。'
        name = label(current['point'])
        if action == 'retest_now':
            return f'正在复测{name}，请保持朝向。'
        return f'已切换到{name}，等待新读数。'

    def _read(self, intent, point, previous, prefix, question=''):
        now = self.now()
        current = self.journal.latest_round(previous)
        if not current:
            return '还没有上一轮巡检记录。' if previous else '还没有巡检记录，请检查测温模块。'
        rid = current['id']
        points = self.journal.points(rid)
        if not points:
            return '这轮巡检还没有有效读数，请检查测温模块或等下一帧。'
        if point is not None and point not in points:
            return f'这轮还没有{label(point)}的有效记录。'
        # Unlabelled background samples are never an extra numbered site.
        if len(points) > 1 and point != 0 and not any(map(anomaly, points.get(0, []))):
            points.pop(0, None)
        alarms = {p: [r for r in rows if anomaly(r)] for p, rows in points.items()}
        hot = [p for p in points if alarms[p]]
        recent = self.focus
        if point is None and intent not in ('summary', 'overview') and recent and (
                recent[0] == rid and recent[1] in points and 0 <= now-recent[2] < 180000):
            point = recent[1]
        if point is None and intent == 'times':
            visits = [r for p, group in points.items() if p for r in group if r['kind'] in ('first','retest')]
            if visits:
                point = max(visits, key=lambda r: r['captured'])['point']
        if point is None:
            point = (min(hot, key=lambda p: alarms[p][0]['captured']) if intent == 'first' and hot
                     else max(hot or points, key=lambda p: points[p][-1]['captured']))
        rows = points[point]
        first = alarms[point][0] if alarms[point] else None
        latest = rows[-1]
        rechecks = [r for r in rows if r['kind']=='retest' and
                    (not first or r['captured'] > first['captured'])]
        name = label(point) if point else '未编号视野'
        evidence = []
        if previous:
            prefix += '上一轮巡检中，'
        if intent in ('compare', 'continuity'):
            answer, evidence = handover(name, rows, intent == 'continuity')
            # Use the existing categories accepted by the APP sync protocol.
            intent = 'trend' if intent == 'continuity' else 'retest'
        elif intent == 'times':
            if stamp(rows[0]['captured'], '%Y%m%d') != stamp(now, '%Y%m%d'):
                prefix += stamp(rows[0]['captured'], '%m月%d日，')
            answer, evidence = recorded_times(name, rows, question)
        elif intent == 'first':
            if first:
                place = '，热点在画面' + first['zone'] if first['zone'] else ''
                answer = (f"{name}首次达到预警线是在{spoken_time(first['captured'])}，"
                          f"当时{temperature(first['max_c'])}{place}。")
                evidence = [first]
            else:
                answer = f'{name}本轮没有达到预警线。'
                evidence = [latest]
        elif intent == 'retest':
            count = len(rechecks)
            if count:
                detail = '。'.join(timed_reading(r) for r in rechecks[-4:])
                answer = f"{name}随后复测了{count}次。" + ('最近四次分别是' if count>4 else '') + detail + '。'
            else:
                answer = f'{name}还没有后续复测记录。'
            evidence = [first or rows[0], *rechecks]
        elif intent == 'trend':
            evidence = ([first or rows[0]] + rechecks)[-3:]
            if latest['id'] != evidence[-1]['id']:
                if len(evidence) < 3 or abs(latest['max_c']-evidence[-1]['max_c']) >= .5:
                    evidence = (evidence+[latest])[-3:]
            answer = name + trend(evidence)
        elif intent == 'others':
            others = [p for p in points if p != point]
            others.sort(key=lambda p: not alarms[p])
            # Stay within the offline voice's 200-character limit after adding times.
            answer = ''.join(describe(points[p]) for p in others[:3]) or '本轮还没记录其他测点。'
            if len(others) > 3:
                answer += f'其他位置共{len(others)}处，{sum(bool(alarms[p]) for p in others)}处曾达到预警线。'
            evidence = [r for p in others for r in (alarms[p][:1]+[points[p][-1]])]
        elif intent == 'summary':
            count = sum(1 for p in points if p)
            sites = f'{count}个编号测点' if count else '未编号视野'
            if count and 0 in points:
                sites += '和未编号视野'
            answer = f'本轮检测了{sites}。'
            if hot:
                affected = '、'.join(label(p) for p in hot[:5])
                if len(hot) > 5:
                    affected += f'等{len(hot)}处'
                answer += affected + '曾达到预警线。'
                if first:
                    condition = ('仍达到高温线' if latest['max_c'] >= latest['danger'] else
                                 '仍达到预警线' if anomaly(latest) else '已低于预警线')
                    if len(hot) > 1:
                        answer += name
                    answer += (f"首次异常是{timed_reading(first)}，"
                               + (f"随后复测了{len(rechecks)}次，" if rechecks else '尚未复测，')
                               + f"末次测量是{timed_reading(latest)}，{condition}。")
            else:
                answer += '均未达到预警线。'
                recent_reading = max((group[-1] for group in points.values()), key=lambda r: r['captured'])
                answer += f"{label(recent_reading['point'])}末次测量是{timed_reading(recent_reading)}。"
            evidence = [r for p in points for r in (alarms[p][:1]+[points[p][-1]])]+rechecks
        else:
            answer = describe(rows)
            if intent == 'overview' and len(hot) > 1:
                answer += '达到过预警线的还有' + '、'.join(label(p) for p in hot if p != point) + '。'
            if intent == 'overview' and not hot and len(points) > 1:
                answer = f'本轮{len(points)}处都没有达到预警线。' + answer
            evidence = [latest] + [alarms[p][0] for p in hot]
        if any(r['suspect'] for r in evidence):
            answer += '有整帧偏高的读数，请现场核验。'
        if intent != 'others' and not current['ended'] and not previous and current['point'] == point and (
                self.failed or not 0 <= now-latest['captured'] <= FRESH_MS):
            answer += '当前没有新读数，以上是历史记录。'
        self.focus = (rid, point, now, previous)
        return self.journal.log_answer(rid, now, intent, point,
                                       {r['id']: r for r in evidence}.values(), prefix+answer)
