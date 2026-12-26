#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname "$0")" && pwd)
libdir="$root/runtime/usr/lib/aarch64-linux-gnu"
binary="$root/runtime/usr/bin/espeak-ng"
if [ ! -x "$binary" ]; then
    echo 'Local eSpeak NG is missing. Run voice_tts/setup.sh.' >&2
    exit 1
fi
export LD_LIBRARY_PATH="$libdir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$binary" --path="$libdir" "$@"
