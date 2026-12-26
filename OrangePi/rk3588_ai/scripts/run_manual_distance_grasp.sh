#!/usr/bin/env bash
# No camera/NPU/ROS is needed. Default is plan-only, never physical movement.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$ROOT/rknn_lite_env/bin/python3" -u \
    "$ROOT/arm_grasp_pipeline/tools/manual_distance_grasp.py" "$@"
