"""Render the conversational Mandarin voice to PCM WAV for the selected player."""

import argparse
import asyncio
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave


VOICE = 'zh-CN-XiaoyiNeural'
RATE = '+3%'
PITCH = '+6Hz'


def synthesize(text, output):
    import edge_tts

    with TemporaryDirectory(prefix='cleanscout-neural-') as directory:
        encoded = Path(directory) / 'speech.mp3'
        rendered = Path(directory) / 'speech.wav'
        voice = edge_tts.Communicate(text, VOICE, rate=RATE, pitch=PITCH,
                                     connect_timeout=5, receive_timeout=8)
        asyncio.run(asyncio.wait_for(voice.save(str(encoded)), timeout=12))
        subprocess.run(
            ['ffmpeg', '-nostdin', '-loglevel', 'error', '-i', str(encoded),
             '-ac', '1', '-ar', '24000', '-c:a', 'pcm_s16le', str(rendered)],
            check=True, timeout=5, stdout=subprocess.DEVNULL)
        with wave.open(str(rendered), 'rb') as audio:
            if not audio.getnframes():
                raise RuntimeError('Neural voice returned no audio')
        output.write_bytes(rendered.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-w', '--output', type=Path, required=True)
    args = parser.parse_args()
    text = sys.stdin.buffer.read(4097).decode('utf-8').strip()
    if not text or len(text) > 420:
        parser.error('Speech must contain 1 to 420 characters')
    try:
        synthesize(text, args.output)
    except Exception as error:
        parser.exit(1, f'Neural speech unavailable ({type(error).__name__})\n')


if __name__ == '__main__':
    main()
