"""Generate Alice's spoken replies on the Orange Pi using a local GGUF model."""

from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess
from threading import RLock, Thread
import time

from agent import VOICE_SYSTEM_PROMPT


HERE = Path(__file__).resolve().parent
SERVER = HERE / 'runtime' / 'llama-server'
DEFAULT_MODEL = HERE / 'models' / 'qwen2.5-1.5b-instruct-q4_k_m.gguf'
STARTUP_SECONDS = 40
ANSWER_SECONDS = 7
HISTORY_PREFILL_SECONDS = 2
SENTENCE = re.compile(r'[。！？!?\n]')


class LocalReply:
    """Own a warm LLM process that only accepts authenticated loopback calls."""

    def __init__(self, model=DEFAULT_MODEL, *, threads=4, cores='4-7'):
        self.model = Path(model)
        self.threads = threads
        self.cores = cores
        self.process = None
        self._request_lock = RLock()
        self._history_worker = None
        self._start()

    def _start(self):
        if not SERVER.is_file() or not self.model.is_file():
            raise RuntimeError('Local Alice model or runtime has not been installed')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            self.port = listener.getsockname()[1]
        self.token = secrets.token_urlsafe(24)
        command = [str(SERVER), '-m', str(self.model), '--host', '127.0.0.1',
                   '--port', str(self.port), '--api-key', self.token, '--no-webui',
                   '--ctx-size', '1024', '--parallel', '1', '--threads', str(self.threads),
                   '--threads-batch', str(self.threads), '--cache-reuse', '16', '--log-disable']
        if self.cores:
            command[:0] = ['taskset', '-c', self.cores]
        self.process = subprocess.Popen(command, cwd=HERE, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self._wait_until_ready()
            # The server loads the weights before /health turns green. Evaluate the
            # shared persona once as well so the first real turn can reuse its KV cache.
            self._complete([], '简短打招呼。', timeout=STARTUP_SECONDS, max_tokens=1)
        except BaseException:
            self.close()
            raise

    def _wait_until_ready(self):
        deadline = time.monotonic() + STARTUP_SECONDS
        while self.process.poll() is None and time.monotonic() < deadline:
            connection = HTTPConnection('127.0.0.1', self.port, timeout=0.5)
            try:
                connection.request('GET', '/health', headers={'Authorization': 'Bearer ' + self.token})
                with connection.getresponse() as response:
                    if response.status == 200 and self.process.poll() is None:
                        return
            except (OSError, HTTPException):
                pass
            finally:
                connection.close()
            time.sleep(0.1)
        raise RuntimeError('Onboard language model did not become ready')

    def answer(self, history, text):
        with self._request_lock:
            if self.process is None or self.process.poll() is not None:
                self._start()
            return self._complete(history, text, timeout=ANSWER_SECONDS, max_tokens=64)

    def warm_history(self, history):
        """Schedule the next prompt prefix once the current reply is playing."""
        if self._history_worker is not None and self._history_worker.is_alive():
            return

        def prefill():
            if not self._request_lock.acquire(blocking=False):
                return
            try:
                if self.process is not None and self.process.poll() is None:
                    self._complete(history, '你好。', timeout=HISTORY_PREFILL_SECONDS, max_tokens=1)
            except (OSError, RuntimeError, ValueError):
                # A failed warmup leaves the normal answer path available.
                pass
            finally:
                self._request_lock.release()

        self._history_worker = Thread(target=prefill, name='voice-history-prefill', daemon=True)
        self._history_worker.start()

    def classify_inspection(self, text, follow_up):
        """Select one answer template. No model text reaches a device."""
        prompt = '测温问句分类，只输出编号。A异常地点，B首次时间，C复测，D趋势，E其他地点，F总结，G最新温度，X无关。'
        if not self._request_lock.acquire(timeout=.25):
            return ''
        try:
            return self._complete([], ('追问：' if follow_up else '')+text[:80],
                                  timeout=5, max_tokens=4, prompt=prompt)
        finally:
            self._request_lock.release()

    def _complete(self, history, text, *, timeout, max_tokens, prompt=VOICE_SYSTEM_PROMPT):
        messages = [{'role': 'system', 'content': prompt}]
        messages.extend({'role': message['role'], 'content': message['content'][-240:]}
                        for message in list(history)[-4:])
        messages.append({'role': 'user', 'content': text[-450:]})
        payload = json.dumps({'messages': messages, 'stream': True, 'max_tokens': max_tokens,
                              'temperature': 0.3}).encode('utf-8')
        connection = HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        deadline = time.monotonic() + timeout
        try:
            connection.request('POST', '/v1/chat/completions', payload,
                               {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError('Onboard model could not answer')
                text = ''
                while time.monotonic() < deadline:
                    line = response.readline(8192)
                    if not line or line.strip() == b'data: [DONE]':
                        break
                    if line.startswith(b'data:'):
                        choices = json.loads(line[5:]).get('choices') or []
                        if choices:
                            text += choices[0].get('delta', {}).get('content') or ''
                    sentence = SENTENCE.search(text, 8)
                    if sentence:
                        return text[:sentence.end()].strip()
                if text.strip() or max_tokens == 1:
                    return text.strip()
            raise RuntimeError('Onboard model returned no reply')
        except (OSError, HTTPException) as error:
            raise RuntimeError('Onboard language model timed out or disconnected') from error
        finally:
            connection.close()

    def close(self):
        with self._request_lock:
            process, self.process = self.process, None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
