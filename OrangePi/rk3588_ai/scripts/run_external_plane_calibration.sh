#!/usr/bin/env bash
# Fixed external camera calibration only; no arm transport.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if pgrep -f '[d]435_yolo_grasp.py|[b]ottle_grasp_demo.py|[y]olo_arm_track.py|[b]ottle_depth_grasp.py|[b]ottle_cartesian_grasp.py|[v]isual_manual_grasp.py|[e]xternal_bottle_preview.py|[c]alibrate_external_plane.py|[v]alidate_external_bottle_plane.py|[r]ealsense-viewer|[a]rm_servo_tune.py|[m]anual_distance_grasp.py' >/dev/null; then
    echo 'Close the existing camera/arm program first.' >&2
    exit 2
fi
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
cd "$ROOT/arm_grasp_pipeline"
exec "$ROOT/rknn_lite_env/bin/python3" -u tools/calibrate_external_plane.py "$@"
