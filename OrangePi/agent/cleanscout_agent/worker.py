"""Private JSONL pipe adapter. One process belongs to one authenticated user."""
import json
import sys
import uuid

from .config import AgentError, load_config
from .provider import DeepSeek
from .runtime import Agent
from .memory import restore


def main():
    agent = None
    for line in sys.stdin:
        command = json.loads(line)
        if command.get("type") == "reset":
            if agent:
                agent.reset()
            continue
        request_id = command["request_id"]
        try:
            if agent is None:
                config = load_config()
                agent = Agent(config, DeepSeek(config))
            restore(agent, command)
            def read_memory(name, arguments):
                call_id = uuid.uuid4().hex
                print(json.dumps({"type":"memory_request", "request_id":request_id,
                                  "call_id":call_id, "name":name, "arguments":arguments}, ensure_ascii=False), flush=True)
                response = json.loads(sys.stdin.readline())
                if response.get("type") != "memory_result" or response.get("call_id") != call_id:
                    raise AgentError("记忆检索通道异常。")
                return response["result"]
            agent.memory_reader = read_memory
            for event in agent.events(command["content"]):
                event["request_id"] = request_id
                print(json.dumps(event, ensure_ascii=False), flush=True)
        except (AgentError, ValueError, KeyError, TypeError) as exc:
            print(json.dumps({"type": "error", "request_id": request_id,
                              "message": str(exc) if isinstance(exc, AgentError) else "上下文或记忆数据格式异常。"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
