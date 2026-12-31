#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONIOENCODING=utf-8
exec python3 -B -m cleanscout_agent "$@"
