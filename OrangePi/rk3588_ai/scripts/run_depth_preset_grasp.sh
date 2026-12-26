#!/usr/bin/env bash
# Raised observation pose and user-selected camera-depth presets.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec bash "$ROOT/scripts/run_visual_manual_grasp.sh" --depth_preset --transform_ms 5000 "$@"
