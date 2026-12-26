"""Offline Mandarin MeloTTS voice for the Orange Pi."""

import os
from pathlib import Path
import sys

from .fast_tts import FastTTS, _run_worker


MODEL = Path(__file__).resolve().parent / 'models' / 'vits-melo-tts-zh_en'


class MeloTTS(FastTTS):
    worker_module = 'voice_tts.melo_tts'


def _load_voice():
    import sherpa_onnx

    onnx = MODEL / 'model.int8.onnx'
    tokens = MODEL / 'tokens.txt'
    lexicon = MODEL / 'lexicon.txt'
    dictionary = MODEL / 'dict'
    rules = [MODEL / name for name in (
        'date.fst', 'number.fst', 'phone.fst', 'new_heteronym.fst',
    )]
    for path in (onnx, tokens, lexicon, dictionary, *rules):
        if not path.exists():
            raise FileNotFoundError(f'Missing MeloTTS speech asset {path.name}')

    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(onnx), lexicon=str(lexicon), tokens=str(tokens),
                dict_dir=str(dictionary),
            ),
            num_threads=min(3, len(os.sched_getaffinity(0))),
        ),
        rule_fsts=','.join(map(str, rules)),
        max_num_sentences=1,
        silence_scale=0.3,
    )
    if not config.validate():
        raise RuntimeError('Invalid MeloTTS speech synthesis configuration')
    voice = sherpa_onnx.OfflineTts(config)
    voice.generate('你好。')
    return voice


if __name__ == '__main__' and sys.argv[1:] == ['--worker']:
    _run_worker(_load_voice)
