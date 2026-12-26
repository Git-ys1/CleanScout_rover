#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
model=sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01
model_dir="models/$model"
archive_name="$model.tar.bz2"
archive_url="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$archive_name"
archive_sha256=b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b

if [[ ! -x .venv/bin/python ]]; then
    "${VOICE_ASR_PYTHON:-python3}" -m venv .venv
fi
pip_options=(--only-binary=:all:)
if [[ -n ${VOICE_ASR_WHEEL_DIR:-} ]]; then
    pip_options+=(--no-index --find-links "$VOICE_ASR_WHEEL_DIR")
fi
.venv/bin/python -m pip install "${pip_options[@]}" -r requirements.txt

if [[ ! -s $model_dir/model.int8.onnx || ! -s $model_dir/tokens.txt ]]; then
    mkdir -p -- models
    work_dir=$(mktemp -d -- models/.setup.XXXXXX)
    trap 'rm -rf -- "$work_dir"' EXIT
    archive=${VOICE_ASR_MODEL_ARCHIVE:-downloads/$archive_name}
    if [[ -z ${VOICE_ASR_MODEL_ARCHIVE:-} && ! -f $archive ]]; then
        archive="$work_dir/$archive_name"
        curl --fail --location --retry 3 --connect-timeout 15 --output "$archive" "$archive_url"
    fi
    printf '%s  %s\n' "$archive_sha256" "$archive" | sha256sum --check
    tar -xjf "$archive" -C "$work_dir" -- "./$model/model.int8.onnx" "./$model/tokens.txt" "./$model/test_wavs/0.wav"
    mkdir -p -- "$model_dir/test_wavs"
    mv -f -- "$work_dir/$model/test_wavs/0.wav" "$model_dir/test_wavs/"
    mv -f -- "$work_dir/$model/tokens.txt" "$work_dir/$model/model.int8.onnx" "$model_dir/"
fi

.venv/bin/python -c 'import sherpa_onnx; print("Sherpa-ONNX is ready")'
