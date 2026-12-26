#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -x .venv/bin/python ]]; then
    printf '%s\n' 'Run voice_asr/setup.sh first.' >&2
    exit 1
fi
if [[ ${1:-} == --background ]]; then
    shift
    mkdir -p ../logs ../run
    nohup flock --nonblock --no-fork ../run/voice-asr.lock .venv/bin/python server.py "$@" \
        </dev/null >>../logs/voice-asr.log 2>&1 &
    exit 0
fi
exec .venv/bin/python server.py "$@"
