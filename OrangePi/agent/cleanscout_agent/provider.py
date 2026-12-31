"""Bounded, non-retrying DeepSeek SSE transport, using Python's standard library."""
import json
import socket
import time
from urllib import error, request

from .config import AgentError, ENDPOINT


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def sse_objects(response, deadline):
    data, size = [], 0
    while True:
        if time.monotonic() > deadline:
            raise AgentError("模型响应超过 90 秒，已中止；没有自动重试。")
        line = response.readline(65537)
        size += len(line)
        if len(line) > 65536 or size > 2 * 1024 * 1024:
            raise AgentError("模型响应超出大小限制，已中止。")
        if not line:
            raise AgentError("流式连接提前结束，本轮未记入上下文。")
        line = line.decode("utf-8").rstrip("\r\n")
        if not line:
            if not data:
                continue
            value, data = "\n".join(data), []
            if value == "[DONE]":
                return
            obj = json.loads(value)
            if not isinstance(obj, dict) or "error" in obj:
                raise AgentError("模型返回了异常事件，本轮未记入上下文。")
            yield obj
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))


class DeepSeek:
    def __init__(self, config):
        self.config = config
        # Do not inherit proxy settings or redirect Authorization to another host.
        self.opener = request.build_opener(request.ProxyHandler({}), NoRedirect())

    def stream(self, messages, tools):
        body = {
            "model": self.config.model, "messages": messages,
            "stream": True, "thinking": {"type": "disabled"},
            "max_tokens": 1024, "tools": tools,
        }
        req = request.Request(ENDPOINT, data=json.dumps(body).encode("utf-8"),
                              headers={"Authorization": "Bearer " + self.config.api_key,
                                       "Content-Type": "application/json",
                                       "Accept": "text/event-stream"}, method="POST")
        try:
            deadline = time.monotonic() + 90
            with self.opener.open(req, timeout=25) as response:
                if response.headers.get_content_type() != "text/event-stream":
                    raise AgentError("模型响应不是流式事件，未解析响应正文。")
                for chunk in sse_objects(response, deadline):
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    # Never forward, store, or log reasoning fields.
                    yield {"content": delta.get("content") or "",
                           "tool_calls": delta.get("tool_calls") or [],
                           "finish_reason": choice.get("finish_reason")}
        except error.HTTPError as exc:
            hints = {400: "请求参数未被接受", 401: "密钥无效", 402: "账户余额不足",
                     403: "没有访问权限", 429: "请求限流", 500: "服务异常", 503: "服务繁忙"}
            raise AgentError("DeepSeek HTTP {}：{}；没有自动重试。".format(
                exc.code, hints.get(exc.code, "请求失败"))) from None
        except (error.URLError, socket.timeout, TimeoutError, OSError):
            raise AgentError("连接 DeepSeek 失败或超时；没有自动重试。") from None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise AgentError("模型流式数据格式异常，本轮未记入上下文。") from None
