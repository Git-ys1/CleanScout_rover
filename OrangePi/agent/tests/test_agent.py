import io
import json
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from cleanscout_agent.config import Config, AgentError, ROOT
from cleanscout_agent.provider import DeepSeek, sse_objects, NoRedirect
from cleanscout_agent.runtime import Agent
from cleanscout_agent.workspace import Workspace
from cleanscout_agent.memory import restore


class Provider:
    def __init__(self, rounds):
        self.rounds = iter(rounds)
        self.messages = []
        self.closed = 0

    def stream(self, messages, tools):
        self.messages.append(messages)
        try:
            for item in next(self.rounds):
                if isinstance(item, BaseException): raise item
                yield item
        finally: self.closed += 1


def reply(text="你好"):
    return [{"content": text[:1]}, {"content": text[1:], "finish_reason": "stop"}]


class AgentTests(unittest.TestCase):
    def test_restored_memory_and_complete_turns_used_by_provider(self):
        provider = Provider([reply()])
        agent = Agent(Config('test-key'), provider)
        restore(agent, {'history':[{'role':'user','content':'上轮问题'},{'role':'assistant','content':'上轮回答'}],
                        'memory':{'core':[{'content':'偏好简短'}],'summary':'早期摘录'}})
        list(agent.events('这轮问题'))
        self.assertIn('偏好简短', provider.messages[0][0]['content'])
        self.assertEqual(provider.messages[0][1]['content'], '上轮问题')
        with self.assertRaises(ValueError): restore(agent, {'history':[{'role':'system','content':'bad'}]})

    def test_memory_tools_are_owner_scoped_bridge_not_files(self):
        provider=Provider([[{'tool_calls':[{'index':0,'id':'m1','function':{'name':'conversation_search','arguments':'{"query":"实验柜"}'}}], 'finish_reason':'tool_calls'}], reply()])
        agent=Agent(Config('test-key'),provider)
        calls=[]
        def reader(name,args):
            calls.append((name,args)); return {'ok':True,'results':[{'content':'实验柜在东侧'}]}
        agent.memory_reader=reader
        self.assertEqual(list(agent.events('柜子在哪'))[-1]['type'],'done')
        self.assertEqual(calls,[('conversation_search',{'query':'实验柜'})])
        self.assertIn('实验柜在东侧',provider.messages[-1][-1]['content'])
    def test_sse_chinese_comments_and_done(self):
        data = ': heartbeat\r\n\r\ndata: {"text":"你好"}\r\n\r\ndata: [DONE]\n\n'
        self.assertEqual(list(sse_objects(io.BytesIO(data.encode()), float('inf'))), [{"text": "你好"}])

    def test_sse_truncation_and_error_are_not_success(self):
        for data in [b'data: {}\n\n', b'data: {"error": "redacted"}\n\n', b'x' * 65537]:
            with self.assertRaises(AgentError): list(sse_objects(io.BytesIO(data), float('inf')))

    def test_provider_discards_nonpublic_fields_and_disables_thinking(self):
        response = io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok","reasoning_content":"test-private-field"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        response.headers = Message(); response.headers['Content-Type'] = 'text/event-stream'
        provider = DeepSeek(Config('test-key'))
        with patch.object(provider.opener, 'open', return_value=response) as opened:
            events = list(provider.stream([], []))
            body = json.loads(opened.call_args[0][0].data)
        self.assertNotIn('test-private-field', json.dumps(events))
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertEqual(body['model'], 'deepseek-flash')
        self.assertEqual(opened.call_count, 1)
        self.assertIsNone(NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_partial_failure_never_enters_history(self):
        provider = Provider([[{'content': 'partial'}, AgentError('断开')], reply()])
        agent = Agent(Config('test-key'), provider)
        events = list(agent.events('first'))
        self.assertEqual(events[-1]['type'], 'error'); self.assertEqual(agent.turns, [])
        self.assertEqual(list(agent.events('second'))[-1]['type'], 'done')
        self.assertNotIn('partial', json.dumps(provider.messages[-1]))
        self.assertEqual(provider.closed, 2)

    def test_tools_assembled_and_followed_by_answer(self):
        provider = Provider([[{'tool_calls': [{'index': 0, 'id': 'c1', 'function': {'name': 'read_workspace', 'arguments': '{"doc'}}]},
                              {'tool_calls': [{'index': 0, 'function': {'arguments': 'ument":"project"}'}}], 'finish_reason': 'tool_calls'}], reply()])
        agent = Agent(Config('test-key'), provider)
        events = list(agent.events('读项目'))
        self.assertEqual(events[-1]['type'], 'done')
        self.assertTrue(next(e for e in events if e['type'] == 'tool_finished')['ok'])
        self.assertEqual(provider.messages[-1][-1]['role'], 'tool')

    def test_workspace_rejects_shell_paths_and_extra_args(self):
        workspace = Workspace(ROOT)
        for name, args in [('shell', '{"cmd":"rover go A"}'), ('read_workspace', '{"document":"../.runtime/api-key"}'),
                           ('get_capabilities', '{"extra":1}'), ('read_workspace', '[]')]:
            self.assertFalse(workspace.execute(name, args)['ok'])
        self.assertTrue(workspace.execute('read_workspace', '{"document":"commands"}')['ok'])

    def test_workspace_rejects_symlink(self):
        workspace = Workspace(ROOT)
        with patch.object(Path, 'is_symlink', return_value=True):
            self.assertFalse(workspace.execute('read_workspace', '{"document":"project"}')['ok'])

    def test_cancel_and_length_are_terminal_and_not_saved(self):
        for round_ in [[{'content': 'part'}, KeyboardInterrupt()], [{'content': 'part', 'finish_reason': 'length'}]]:
            agent = Agent(Config('test-key'), Provider([round_]))
            self.assertIn(list(agent.events('test'))[-1]['type'], ['cancelled', 'error'])
            self.assertEqual(agent.turns, [])

    def test_history_bounded_and_reset(self):
        agent = Agent(Config('test-key'), Provider([reply()] * 12))
        for n in range(12): self.assertEqual(list(agent.events(str(n)))[-1]['type'], 'done')
        self.assertEqual(len(agent.turns), 10)
        agent.reset(); self.assertEqual(agent.turns, [])

    def test_key_not_in_config_repr_and_long_input_no_request(self):
        self.assertNotIn('sensitive-test-value', repr(Config('sensitive-test-value')))
        provider = Provider([]); agent = Agent(Config('test-key'), provider)
        self.assertEqual(list(agent.events('x' * 8001))[-1]['type'], 'error')
        self.assertEqual(provider.messages, [])


if __name__ == '__main__': unittest.main()
