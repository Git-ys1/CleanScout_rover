"""CLI for the same authenticated local conversation used by the Vue workbench."""
import argparse
import getpass
import json
import threading
import uuid
from urllib import request, error, parse


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def main():
    parser = argparse.ArgumentParser(description="终端与网页共享 CleanScout 会话")
    parser.add_argument("--url", default="http://127.0.0.1:3013")
    parser.add_argument("--user", default="admin")
    args = parser.parse_args()
    url = parse.urlsplit(args.url)
    if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost") or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
        parser.error("V3.0.1 仅允许 http://127.0.0.1:端口 或 localhost 本机服务")
    base = args.url.rstrip("/")
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect())
    token = ""

    def call(path, body=None, method=None):
        req = request.Request(base + path, data=json.dumps(body).encode("utf-8") if body is not None else None,
                              headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})}, method=method)
        try:
            with opener.open(req, timeout=10) as response:
                return json.load(response).get("data")
        except error.HTTPError as exc:
            raise RuntimeError("请求被拒绝（HTTP {}），请确认账号、连接或当前是否正在生成。".format(exc.code)) from None

    password = getpass.getpass("工作台账号 {} 的密码：".format(args.user))
    login = call("/api/auth/login", {"username": args.user, "password": password})
    del password
    token = login["token"]
    active = {"id": None, "connected": False, "waiting": None, "conversation": None}
    stopped = threading.Event()
    finished = threading.Event()

    def listen():
        req = request.Request(base + "/api/agent-local/events", headers={"Authorization": "Bearer " + token})
        try:
            with opener.open(req, timeout=20) as response:
                active["connected"] = True
                for raw in response:
                    if stopped.is_set(): return
                    if not raw.startswith(b"data:"): continue
                    event = json.loads(raw[5:].decode("utf-8"))
                    kind, payload = event["type"], event["payload"]
                    if kind == "snapshot":
                        active["id"] = payload["busy"]
                        active["conversation"] = (payload.get("conversation") or {}).get("id")
                        print("\n会话：{}".format((payload.get("conversation") or {}).get("title", "当前会话")), flush=True)
                        for message in payload["messages"]:
                            print("\n{}：{}".format("助手" if message["role"] == "assistant" else "你 · " + message["source"], message["content"]), flush=True)
                    elif kind == "message":
                        active["id"] = event["request_id"]
                        print("\n你 · {}：{}\n助手：".format(event["source"], payload["messages"][0]["content"]), end="", flush=True)
                    elif kind == "text_delta": print(payload["text"], end="", flush=True)
                    elif kind in ("done", "error", "cancelled"):
                        active["id"] = None
                        print("\n" + payload.get("message", ""), flush=True)
                        if event["request_id"] == active["waiting"]: finished.set()
                    elif kind == "reset": print("\n会话已清空。", flush=True)
                    elif kind == "context_reset": print("\n" + payload["message"], flush=True)
                    elif kind == "memory_changed" and payload.get("message"): print("\n" + payload["message"], flush=True)
        except (OSError, ValueError):
            if not stopped.is_set(): print("\n事件连接已断开。没有自动重连；请退出并重新启动 CLI。", flush=True)
        finally:
            active["connected"] = False
            finished.set()

    thread = threading.Thread(target=listen, daemon=True)
    thread.start()
    print("已登录，会话按账号持久保存。/new 新会话（保留旧记录），/sessions 列表，/help 帮助。")
    try:
        while True:
            content = input("\n你 > ").strip()
            if content == "/exit": break
            if not content: continue
            try:
                if not active["connected"]: raise RuntimeError("事件连接未就绪，请稍后输入或重启 CLI。")
                if content == "/help": print("/status 状态；/new 新会话；/sessions 列表；/archived 归档列表；/use ID 切换；/archive ID 归档；/delete ID 删除会话；/memory 查看记忆；/cancel 停止；/exit 退出。生成中 Ctrl+C 停止。")
                elif content == "/status":
                    snapshot = call("/api/agent-local/snapshot")["payload"]
                    print("模型：{}；状态：{}；消息数：{}".format(snapshot["model"], "生成中" if snapshot["busy"] else "空闲", len(snapshot["messages"])))
                elif content == "/new": call("/api/agent-local/reset", {})
                elif content == "/cancel": call("/api/agent-local/cancel", {"request_id": active["id"]})
                elif content in ("/sessions", "/archived"):
                    result = call("/api/agent-local/conversations?archived=" + ("true" if content == "/archived" else "false"))
                    for row in result["items"]: print("{}  {}".format(row["id"], row["title"]))
                    if result["next_offset"] is not None: print("更多会话请在网页查看。")
                elif content == "/memory":
                    for row in call("/api/agent-local/memories"): print("[{}] {}".format(row["kind"], row["content"]))
                elif content.startswith(("/use ", "/archive ", "/delete ")):
                    operation, ident = content.split(maxsplit=1)
                    ident = str(uuid.UUID(ident))
                    endpoint = "/api/agent-local/conversations/" + ident
                    if operation == "/use": call(endpoint + "/select", {})
                    elif operation == "/archive": call(endpoint, {"archived": True}, "PATCH")
                    else: call(endpoint, method="DELETE")
                elif content.startswith("/"): print("未知指令，请输入 /help。")
                else:
                    active["waiting"] = uuid.uuid4().hex
                    finished.clear()
                    call("/api/agent-local/messages", {"version": 1, "source": "cli", "conversation_id": active["conversation"], "request_id": active["waiting"], "content": content})
                    try:
                        if not finished.wait(130): print("等待超时，请检查网页中的请求状态。")
                    except KeyboardInterrupt:
                        call("/api/agent-local/cancel", {"request_id": active["waiting"]})
                    finally: active["waiting"] = None
            except (RuntimeError, OSError, ValueError): print("请求未成功，请确认会话 ID、连接状态或等待本轮结束。")
    except (KeyboardInterrupt, EOFError): pass
    finally:
        stopped.set()
        thread.join(timeout=6)


if __name__ == "__main__":
    try: main()
    except (RuntimeError, OSError):
        print("连接或登录失败，请先启动 npm run dev:agent，并检查工作台账号。")
        raise SystemExit(1)
