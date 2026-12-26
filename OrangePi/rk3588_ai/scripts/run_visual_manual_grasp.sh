#!/usr/bin/env bash
# Independent entry; the existing manual grasp and continuous tracker stay intact.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if pgrep -f '[d]435_yolo_grasp.py|[b]ottle_grasp_demo.py|[y]olo_arm_track.py|[b]ottle_depth_grasp.py|[b]ottle_cartesian_grasp.py|[v]isual_manual_grasp.py|[r]ealsense-viewer|[a]rm_servo_tune.py|[m]anual_distance_grasp.py' >/dev/null; then
    echo 'Close the existing camera/arm program first.' >&2
    exit 2
fi
source "$ROOT/scripts/use_realsense_rsusb.sh"
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
cd "$ROOT/arm_grasp_pipeline"
exec "$ROOT/rknn_lite_env/bin/python3" -u tools/visual_manual_grasp.py "$@"
