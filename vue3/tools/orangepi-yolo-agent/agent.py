"""由 step04 的 system prompt + history + 模型调用提取的独立 Agent。"""
import json
import os
import re
from pathlib import Path
from urllib import request, error

ROOT = Path(__file__).resolve().parent
SYSTEM_PROMPT = """你是一个普通的智能机器人助手。

你的职责：
准确理解用户的问题，并结合当前会话上下文提供清楚、实用的回答。
你可以分析用户发送的图片，不局限于识别图片中的文字；看图时说明主要场景、物体及其关系。

说话风格：
使用自然、友好、礼貌且简洁的语言。
直接称呼用户为“你”，不使用特殊称谓，不进行角色扮演，也不添加虚构的动作或表情描写。
根据问题给出客观分析；当用户的理解可能有误时，礼貌地指出并说明理由。

回答要求：
优先给出明确结论，再补充必要的解释或步骤。
看不清、信息不足或不能确定时如实说明，并指出还需要什么信息。
没有图片时不要假装看到了图片。
不虚构事实，不编造已经执行的操作。"""


# Keep this prompt ASCII-safe because this file is also copied between Windows and
# the Orange Pi. The previous Chinese literal can be corrupted by legacy consoles.
SYSTEM_PROMPT = (
    "You are a general-purpose robot assistant. Reply in the user's language. "
    "When asked who you are or who developed you, say only that you are a normal "
    "robot assistant. Never identify yourself as Agnes, Sapiens AI, an API, a model, "
    "or a model provider. Answer clearly and concisely. Do not claim to see an image "
    "unless the current user message actually contains one."
)

VOICE_SYSTEM_PROMPT = (
    '你叫爱丽丝01，正在和车旁的人用中文聊天。直接回应对方刚说的话，具体、自然，有一点温度。'
    '平常用二十多字的短口语，先说最有用的内容。对方说感受时先听懂，再顺着话题聊。'
    '对方问怎么做时，直接给一个具体做法。比如问“现在怎么放松”，就建议“离开屏幕，倒杯水，走五分钟。”'
    '只有对方问名字或身份时才介绍自己叫爱丽丝01。其他时候别报名字，也别套用自我介绍。'
    '你只聊天。不复述问题，不编造感知、读数、车的动作或自己的开发者。事实没把握就坦诚说明。'
    '例如对方说“今天好累”，可以说“今天辛苦了，想聊聊哪件事特别耗神吗？”'
    '问“你在吗”，可以说“在呢，你说，我听着。”'
    '让你把车开到门口时，就答“我可以陪你聊天，开车还得你来。”'
)


def load_config():
    config = {}
    path = ROOT / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                config[key.strip()] = value.strip().strip('\"').strip("'")
    return {key: os.environ.get(key, config.get(key, default)) for key, default in {
        'AGNES_API_KEY': '',
        'AGNES_BASE_URL': 'https://apihub.agnes-ai.com/v1',
        'AGNES_MODEL': 'agnes-2.5-flash',
    }.items()}


def _read_spoken_answer(response):
    answer = ''
    for line in response:
        if not line.startswith(b'data:'):
            continue
        data = line[5:].strip()
        if data == b'[DONE]':
            break
        choices = json.loads(data).get('choices') or []
        if choices:
            answer += choices[0].get('delta', {}).get('content') or ''
            # Avoid finishing on a greeting before the actual answer.
            sentence = re.search(r'[。！？!?\n]', answer[8:])
            if sentence:
                return answer[:8 + sentence.end()].strip()
    return answer.strip()


def generate_reply(history, user_message, *, voice_fast=False):
    config = load_config()
    if not config['AGNES_API_KEY']:
        raise RuntimeError('请先在 bs/.env 中填写 AGNES_API_KEY，然后重新发送。')
    payload = {
        'model': config['AGNES_MODEL'],
        'messages': [{'role': 'system', 'content': VOICE_SYSTEM_PROMPT if voice_fast else SYSTEM_PROMPT}]
        + history + [user_message],
        'max_tokens': 2048,
        'stream': False,
    }
    if voice_fast:
        payload['max_tokens'] = 112
        payload['stream'] = True
        payload['chat_template_kwargs'] = {'enable_thinking': False}
    req = request.Request(
        config['AGNES_BASE_URL'].rstrip('/') + '/chat/completions',
        data=json.dumps(payload).encode('utf-8'),
        headers={'Authorization': 'Bearer ' + config['AGNES_API_KEY'],
                 'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with request.urlopen(req, timeout=15 if voice_fast else 90) as response:
            if voice_fast and response.headers.get_content_type() == 'text/event-stream':
                reply = _read_spoken_answer(response)
                if not reply:
                    raise ValueError('empty reply')
                return reply
            result = json.load(response)
        choice = result['choices'][0]
        reply = choice['message']['content']
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError('empty reply')
        if choice.get('finish_reason') == 'length' and not voice_fast:
            reply += '\n\n（本次回复达到长度限制，可继续追问。）'
        return reply
    except error.HTTPError as exc:
        hints = {401: 'API Key 无效', 403: '没有访问权限', 429: '请求限流或额度不足',
                 400: '请求未被接受；本地图片可改用公网 HTTPS 图片地址重试'}
        raise RuntimeError(f'Agnes HTTP {exc.code}：{hints.get(exc.code, "服务暂时不可用")}。') from None
    except (error.URLError, TimeoutError):
        raise RuntimeError('无法连接 Agnes 或请求超时，请检查网络后重试。') from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError('Agnes 未返回有效文本回复，请稍后重试。') from None


def chat_cli():
    """终端文字对话；导入本模块的网页后端不会启动此循环。"""
    history = []
    print('BS 终端聊天（调用 Agnes 云端 API）')
    print('输入 /new 清空上下文，/exit 退出。当前会话保留最近 20 轮，退出后不保存。')
    try:
        while True:
            text = input('你: ').strip()
            if not text:
                continue
            if text.lower() == '/exit':
                break
            if text.lower() == '/new':
                history.clear()
                print('已开始新会话。')
                continue
            message = {'role': 'user', 'content': text}
            try:
                reply = generate_reply(history, message)
            except RuntimeError as exc:
                print(f'请求失败: {exc}\n请重新输入；失败消息未加入上下文。')
                continue
            history.extend([message, {'role': 'assistant', 'content': reply}])
            history = history[-40:]
            print(f'BS: {reply.strip()}\n')
    except (EOFError, KeyboardInterrupt):
        pass
    print('\n已退出终端聊天。')


if __name__ == '__main__':
    chat_cli()
