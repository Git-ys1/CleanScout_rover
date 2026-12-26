"""Local-only microphone and RGB-D fixture. Never start robot services or open hardware."""
from array import array
import base64
from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import wave

APP = Path(__file__).resolve().parents[2]
DATA = APP / '.runtime.local/photo'
sys.path.insert(0, str(APP / 'tools/orangepi-yolo-agent'))
sys.path.insert(0, str(DATA / 'deps'))

from photo_capture import photo_intent


def transcribe(raw):
    from voice_asr.server import SpeechRecognizer
    from voice_runtime import boost_quiet_speech
    with wave.open(BytesIO(raw), 'rb') as source:
        if source.getparams()[:3] != (1, 2, 16000) or not 800 <= source.getnframes() <= 160000:
            raise ValueError('Invalid WAV')
        pcm = source.readframes(source.getnframes())
        if len(pcm) != 2 * source.getnframes():
            raise ValueError('Incomplete WAV')
    padded = bytes(5600) + pcm + bytes(9000)
    samples = array('h', boost_quiet_speech(padded))
    return SpeechRecognizer(DATA, 2)([v / 32768 for v in samples]).strip()


def sample(measure):
    import cv2
    import numpy as np
    from part_size import estimate, annotate

    # Front-facing plate at 300 mm, fx = fy = 600 px. Nominal 120 x 60 mm.
    image = np.full((480, 640, 3), (238, 241, 243), dtype=np.uint8)
    center = (320, 240)
    polygon = np.rint(cv2.boxPoints((center, (240, 120), -20))).astype(np.int32)
    cv2.fillConvexPoly(image, polygon, (129, 83, 34))
    for u, v in [(244, 268), (396, 212)]:
        cv2.circle(image, (u, v), 19, (77, 46, 19), -1)
        cv2.circle(image, (u, v), 15, (238, 241, 243), -1)
    cv2.putText(image, 'DEMO   /   RGB-D', (22, 456), cv2.FONT_HERSHEY_SIMPLEX, .58, (94, 85, 71), 1, cv2.LINE_AA)
    message = '示例零件图，点击可放大。'
    if measure:
        samples = []
        for z in (.300, .299, .301):
            depth = np.where(image[:, :, 0] == 238, .325, z).astype(np.float32)
            frame = SimpleNamespace(color_bgr=image, depth_m=depth, depth_aligned_to_color=True,
                                    intrinsics_for_detection=SimpleNamespace(fx=600., fy=600.))
            samples.append(estimate(frame))
        image, message = annotate(image, samples)
    ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 93])
    if not ok:
        raise RuntimeError('Sample JPEG unavailable')
    return dict(message=message, imageBase64=base64.b64encode(data).decode('ascii'))


def main():
    source, action = sys.argv[1:]
    text = transcribe(sys.stdin.buffer.read(340000)) if action == 'voice' else ''
    mode = photo_intent(text, spoken=True) if action == 'voice' else action
    result = dict(text=text, mode=mode, source=source)
    if mode in ('photo', 'measure') and source == 'sample':
        result.update(sample(mode == 'measure'))
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
