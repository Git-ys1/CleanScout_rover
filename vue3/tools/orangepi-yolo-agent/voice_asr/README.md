# 车端普通话语音识别

在香橙派上接收本机 Agent 录下的音频，经 Sherpa-ONNX 和 25 MB 的 Zipformer INT8 模型识别普通话。安装依赖和模型后，音频识别在板上运行。Linux AArch64 与 CPython 3.8 的预编译包见 [sherpa-onnx](https://pypi.org/project/sherpa-onnx/1.12.37/#files) 和 [sherpa-onnx-core](https://pypi.org/project/sherpa-onnx-core/1.12.37/#files)，模型见 [Sherpa-ONNX 官方文档](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-ctc/zipformer-ctc-models.html#sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01-chinese)。

将本目录放在 `~/Agent/voice_asr`。需要 Python 3 和 `venv`。在线安装后运行启动脚本。

```bash
cd ~/Agent
bash voice_asr/setup.sh
bash voice_asr/start.sh
```

将预下载的两个依赖 wheel 和模型压缩包放进 `~/Agent/voice_asr/downloads` 后，也可以离线安装。

```bash
VOICE_ASR_WHEEL_DIR="$HOME/Agent/voice_asr/downloads" bash ~/Agent/voice_asr/setup.sh
```

服务启动后，在另一个终端检查并发送随模型附带的普通话样本。

```bash
curl --fail http://127.0.0.1:17001/health
model_dir="$HOME/Agent/voice_asr/models/sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01"
curl --fail -F "file=@$model_dir/test_wavs/0.wav" -F 'lang=zh' http://127.0.0.1:17001/recognize
```

Agent 的 `.voice.json` 中，`asr_url` 使用 `http://127.0.0.1:17001/recognize`。上传格式为单声道、16 kHz、16 位 PCM WAV，最长 15 秒。识别结果在响应的 `data.text` 字段中。
