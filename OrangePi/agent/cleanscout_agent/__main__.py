import argparse
import getpass
import json
import sys

from .config import AgentError, MODEL, ROOT, load_config, store_key
from .provider import DeepSeek
from .runtime import Agent
from .workspace import Workspace

HELP = "命令：/help 帮助，/new 新会话，/status 状态，/tools 能力，/workspace 文档，/exit 退出。"


def render(agent, prompt, json_mode=False):
    result = 1
    events = agent.events(prompt)
    try:
        for event in events:
            kind = event["type"]
            if json_mode:
                print(json.dumps(event, ensure_ascii=False), flush=True)
            elif kind == "text_delta":
                print(event["text"], end="", flush=True)
            elif kind == "tool_started":
                print("\n[读取项目资料：{}]".format(event["name"]), flush=True)
            elif kind in ("error", "cancelled"):
                print("\n" + event["message"], flush=True)
            if kind == "done":
                result = 0
            elif kind == "cancelled":
                result = 130
    finally:
        events.close()
    if not json_mode:
        print()
    return result


def main():
    parser = argparse.ArgumentParser(description="CleanScout 文字助手：DeepSeek Flash")
    parser.add_argument("--configure", action="store_true", help="交互式保存板端密钥，不显示输入")
    parser.add_argument("--status", action="store_true", help="显示本地能力，不请求 API")
    parser.add_argument("--prompt", help="单轮对话，适合终端脚本")
    parser.add_argument("--json", action="store_true", help="单轮输出 JSONL 流式事件")
    args = parser.parse_args()
    if args.json and args.prompt is None:
        parser.error("--json 需要 --prompt")
    try:
        if args.configure:
            if not sys.stdin.isatty():
                raise AgentError("请在交互终端配置密钥，以免输入回显。")
            store_key(getpass.getpass("DeepSeek API key (hidden): "))
            print("密钥已保存到当前模块 .runtime/api-key，不进入 Git。")
            return 0
        if args.status:
            print(json.dumps(Workspace(ROOT).execute("get_capabilities", "{}"), ensure_ascii=False, indent=2))
            return 0
        config = load_config()
        agent = Agent(config, DeepSeek(config))
        if args.prompt is not None:
            return render(agent, args.prompt, args.json)
        print("CleanScout 文字助手 | {} | 语音、相机、运动未接入".format(MODEL))
        print("对话发送至 DeepSeek；历史仅保存在本次进程内。")
        print(HELP)
        while True:
            try:
                prompt = input("\n你：").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n已退出。")
                return 0
            if not prompt:
                continue
            if prompt == "/exit":
                return 0
            if prompt == "/new":
                agent.reset()
                print("已清空会话。")
            elif prompt == "/help":
                print(HELP)
            elif prompt == "/status":
                print("模型：{}；已保留 {} 轮；没有硬件执行工具。".format(MODEL, len(agent.turns)))
            elif prompt in ("/tools", "/workspace"):
                tool = "get_capabilities" if prompt == "/tools" else "list_workspace"
                print(json.dumps(agent.workspace.execute(tool, "{}"), ensure_ascii=False, indent=2))
            elif prompt.startswith("/"):
                print(HELP)
            else:
                print("助手：", end="", flush=True)
                render(agent, prompt)
    except AgentError as exc:
        if args.json:
            print(json.dumps({"version": 1, "type": "error", "message": str(exc)}, ensure_ascii=False))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        return 130


if __name__ == "__main__":
    sys.exit(main())
