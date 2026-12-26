"""Offline Xiao Ya Mandarin voice for the Orange Pi."""

import os
from pathlib import Path
import sys

from .fast_tts import FastTTS, _run_worker


MODEL = Path(__file__).resolve().parent / 'models' / 'vits-piper-zh_CN-xiao_ya-medium'


class XiaoYaTTS(FastTTS):
    worker_module = 'voice_tts.xiaoya_tts'


def _load_voice():
    import sherpa_onnx

    onnx = MODEL / 'zh_CN-xiao_ya-medium.onnx'
    tokens = MODEL / 'tokens.txt'
    lexicon = MODEL / 'lexicon.txt'
    rules = [MODEL / name for name in ('phone.fst', 'date.fst', 'number.fst')]
    for path in (onnx, tokens, lexicon, *rules):
        if not path.is_file():
            raise FileNotFoundError(f'Missing Xiao Ya speech asset {path.name}')

    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(onnx), lexicon=str(lexicon), tokens=str(tokens),
            ),
            num_threads=min(3, len(os.sched_getaffinity(0))),
        ),
        rule_fsts=','.join(map(str, rules)),
        max_num_sentences=1,
        silence_scale=0.3,
    )
    if not config.validate():
        raise RuntimeError('Invalid Xiao Ya speech synthesis configuration')
    voice = sherpa_onnx.OfflineTts(config)
    voice.generate('你好。')
    return voice


if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    _run_worker(_load_voice)
