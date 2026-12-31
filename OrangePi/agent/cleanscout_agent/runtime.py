"""Transport-independent turn runner; all public events are JSON serializable."""
import json
import uuid

from .config import AgentError
from .workspace import SCHEMAS, Workspace
from .memory import READ_TOOLS, READ_NAMES


class Agent:
    def __init__(self, config, provider):
        self.config, self.provider = config, provider
        self.workspace = Workspace(config.root)
        self.system = self.workspace.read("prompts/system.md")
        self.turns = []
        self.memory_context = ''
        self.memory_reader = None

    def reset(self):
        self.turns.clear()

    def events(self, text):
        turn_id = uuid.uuid4().hex

        def event(kind, **values):
            return dict(version=1, turn_id=turn_id, type=kind, **values)

        yield event("started", model=self.config.model)
        stream = None
        try:
            if not text.strip() or len(text) > 8000:
                raise AgentError("每次请输入 1–8000 个字符。")
            pending = [{"role": "user", "content": text}]
            for round_index in range(4):
                history = [message for turn in self.turns for message in turn]
                messages = [{"role": "system", "content": self.system + self.memory_context}] + history + pending
                stream = self.provider.stream(messages, SCHEMAS + (READ_TOOLS if self.memory_reader else []))
                content, calls, finish = "", {}, None
                try:
                    for delta in stream:
                        fragment = delta.get("content", "")
                        if not isinstance(fragment, str):
                            raise AgentError("回复文本格式异常。")
                        if fragment:
                            content += fragment
                            if len(content) > 16000:
                                raise AgentError("回复超过长度限制。")
                            yield event("text_delta", text=fragment)
                        for part in delta.get("tool_calls", []):
                            index = part.get("index")
                            if type(index) is not int or not 0 <= index < 4:
                                raise AgentError("工具调用数量或编号异常。")
                            call = calls.setdefault(index, {"id": "", "type": "function",
                                                           "function": {"name": "", "arguments": ""}})
                            call["id"] += part.get("id") or ""
                            function = part.get("function") or {}
                            for key in ("name", "arguments"):
                                call["function"][key] += function.get(key) or ""
                            if len(json.dumps(call)) > 8192:
                                raise AgentError("工具参数超过限制。")
                        finish = delta.get("finish_reason") or finish
                finally:
                    stream.close()
                    stream = None
                if finish == "length":
                    raise AgentError("回复达到长度上限；已显示部分内容，本轮未记入上下文。")
                if calls:
                    if finish != "tool_calls" or round_index == 3:
                        raise AgentError("工具调用未完整结束或达到三轮上限。")
                    ordered = [calls[i] for i in sorted(calls)]
                    ids = [call["id"] for call in ordered]
                    if any(not ident for ident in ids) or len(set(ids)) != len(ids):
                        raise AgentError("工具调用标识无效。")
                    pending.append({"role": "assistant", "content": content or None, "tool_calls": ordered})
                    for call in ordered:
                        name = call["function"]["name"]
                        yield event("tool_started", name=name, call_id=call["id"])
                        if self.memory_reader and name in READ_NAMES:
                            result = self.memory_reader(name, json.loads(call["function"]["arguments"]))
                        else:
                            result = self.workspace.execute(name, call["function"]["arguments"])
                        yield event("tool_finished", name=name, call_id=call["id"], ok=result["ok"])
                        pending.append({"role": "tool", "tool_call_id": call["id"],
                                        "content": json.dumps(result, ensure_ascii=False)})
                else:
                    if finish != "stop" or not content.strip():
                        raise AgentError("模型未返回完整文本，本轮未记入上下文。")
                    pending.append({"role": "assistant", "content": content})
                    self.turns.append(pending)
                    # Evict whole turns so assistant/tool pairs cannot be orphaned.
                    while len(self.turns) > 10 or sum(len(json.dumps(t, ensure_ascii=False)) for t in self.turns) > 24000:
                        self.turns.pop(0)
                    yield event("done", model=self.config.model)
                    return
        except KeyboardInterrupt:
            yield event("cancelled", message="本轮已取消，没有写入会话上下文。")
        except AgentError as exc:
            yield event("error", message=str(exc))
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            yield event("error", message="本轮处理失败，没有写入会话上下文。")
        finally:
            if stream is not None:
                stream.close()
