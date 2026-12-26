"""Mandarin speech recognition on the robot's loopback interface."""

import argparse
from array import array
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import socket
import struct
import sys
import wave


SAMPLE_RATE = 16000
MAX_SAMPLES = SAMPLE_RATE * 15
MAX_REQUEST_BYTES = MAX_SAMPLES * 2 + 16 * 1024
MODEL_NAME = 'sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01'
MODEL_DIR = Path(__file__).resolve().parent / 'models' / MODEL_NAME


def parse_audio(content_type, payload):
    if '\r' in content_type or '\n' in content_type:
        raise ValueError('Invalid Content-Type')
    message = BytesParser(policy=policy.default).parsebytes(
        b'Content-Type: ' + content_type.encode('ascii') + b'\r\n\r\n' + payload
    )
    if (message.get_content_type() != 'multipart/form-data'
            or not message.is_multipart() or message.defects):
        raise ValueError('Expected multipart/form-data')

    fields = {}
    for part in message.iter_parts():
        if part.get_content_disposition() != 'form-data' or part.is_multipart():
            raise ValueError('Expected form-data fields')
        name = part.get_param('name', header='Content-Disposition')
        if name not in ('file', 'lang') or name in fields:
            raise ValueError('Expected one file field and an optional lang field')
        fields[name] = part.get_payload(decode=True)
    if fields.get('lang', b'zh').lower() not in (b'zh', b'zh-cn', b'cmn'):
        raise ValueError('This model recognizes Mandarin (lang=zh)')
    if not fields.get('file'):
        raise ValueError('Missing WAV file')

    try:
        with wave.open(io.BytesIO(fields['file']), 'rb') as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (
                1, 2, SAMPLE_RATE, 'NONE'
            ):
                raise ValueError('Expected mono 16-bit PCM WAV at 16000 Hz')
            count = wav.getnframes()
            if not 0 < count <= MAX_SAMPLES:
                raise ValueError('Expected audio between 1 sample and 15 seconds')
            pcm = wav.readframes(count)
    except (wave.Error, EOFError, struct.error, RuntimeError) as error:
        raise ValueError('Invalid WAV file') from error
    if len(pcm) != count * 2:
        raise ValueError('Truncated WAV data')

    samples = array('h')
    samples.frombytes(pcm)
    if sys.byteorder == 'big':
        samples.byteswap()
    return [sample / 32768.0 for sample in samples]


class SpeechRecognizer:
    def __init__(self, model_dir, threads):
        import sherpa_onnx

        self.recognizer = sherpa_onnx.OnlineRecognizer.from_zipformer2_ctc(
            model=str(model_dir / 'model.int8.onnx'),
            tokens=str(model_dir / 'tokens.txt'),
            num_threads=threads,
            sample_rate=SAMPLE_RATE,
        )

    def __call__(self, samples):
        # The car already segments utterances. Pad their tail to flush the model's final chunk.
        stream = self.recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        stream.accept_waveform(SAMPLE_RATE, [0.0] * (SAMPLE_RATE // 2))
        stream.input_finished()
        while self.recognizer.is_ready(stream):
            self.recognizer.decode_stream(stream)
        return self.recognizer.get_result(stream)


class SpeechServer(HTTPServer):
    def __init__(self, port, recognize):
        self.recognize = recognize
        super().__init__(('127.0.0.1', port), SpeechHandler)


class SpeechHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_request(self, code='-', size='-'):
        # Keep recorded audio and transcripts out of server logs.
        pass

    def send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, code, message):
        self.send_json(code, {'success': False, 'message': message})

    def do_GET(self):
        if self.path == '/health':
            self.send_json(200, {'success': True, 'data': {'model': MODEL_NAME, 'language': 'zh'}})
        else:
            self.send_error_json(404, 'Unknown endpoint')

    def do_POST(self):
        if self.path != '/recognize':
            self.send_error_json(404, 'Unknown endpoint')
            return

        lengths = self.headers.get_all('Content-Length', [])
        if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                or self.headers.get('Transfer-Encoding')):
            self.send_error_json(400, 'Expected a valid Content-Length')
            return
        if len(lengths[0]) > 8 or int(lengths[0]) > MAX_REQUEST_BYTES:
            self.send_error_json(413, 'Audio upload exceeds the size limit')
            return
        length = int(lengths[0])
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError('Incomplete audio upload')
            samples = parse_audio(self.headers.get('Content-Type', ''), body)
        except socket.timeout:
            self.send_error_json(408, 'Audio upload timed out')
            return
        except ValueError as error:
            self.send_error_json(400, str(error))
            return

        try:
            transcript = self.server.recognize(samples)
        except Exception as error:
            self.log_error('Recognition failed (%s)', type(error).__name__)
            self.send_error_json(500, 'Speech recognition failed')
            return
        self.send_json(200, {'success': True, 'data': {'text': transcript}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=17001)
    parser.add_argument('--model-dir', type=Path, default=MODEL_DIR)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('--port must be between 1 and 65535')
    if args.threads < 1:
        parser.error('--threads must be positive')
    for filename in ('model.int8.onnx', 'tokens.txt'):
        model_file = args.model_dir / filename
        if not model_file.is_file() or model_file.stat().st_size == 0:
            parser.error(f'Missing {model_file}. Run voice_asr/setup.sh first.')

    recognize = SpeechRecognizer(args.model_dir, args.threads)
    with SpeechServer(args.port, recognize) as server:
        print(f'Mandarin ASR ready on http://127.0.0.1:{args.port}/recognize', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
