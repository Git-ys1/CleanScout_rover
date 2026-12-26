#!/usr/bin/env bash
# Real RGB/YOLO only; this program never opens the robot serial port.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if pgrep -f '[d]435_yolo_grasp.py|[v]isual_manual_grasp.py|[d]435_near_bottle_preview.py|[d]435_upright_to_yaw|[e]xternal_bottle_preview.py|[e]xternal_visual_grasp.py|[c]alibrate_external_plane.py|[v]alidate_external_bottle_plane.py|[r]ealsense-viewer' >/dev/null; then
    echo 'Close the existing camera/arm program first.' >&2
    exit 2
fi
source "$ROOT/scripts/use_realsense_rsusb.sh"
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
cd "$ROOT/arm_grasp_pipeline"
exec "$ROOT/rknn_lite_env/bin/python3" -u tools/d435_near_bottle_preview.py --benchmark_frames 0 \
    --save_dir "$ROOT/debug_logs/near-bottle-$(date +%Y%m%d-%H%M%S)" "$@"
