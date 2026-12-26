#!/usr/bin/env bash
# Separate non-ROS Cartesian grasp entry; accepted tracking stays unchanged.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if pgrep -f '[d]435_yolo_grasp.py|[b]ottle_grasp_demo.py|[b]ottle_depth_grasp.py|[b]ottle_cartesian_grasp.py|[y]olo_arm_track.py|[r]ealsense-viewer' >/dev/null; then
    echo "Exit the existing tracking/camera program or RealSense Viewer first." >&2
    exit 2
fi
source "$ROOT/scripts/use_realsense_rsusb.sh"
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
RUN="$ROOT/debug_logs/bottle-cartesian-grasp-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$RUN"
cd "$ROOT/arm_grasp_pipeline"
echo "Default: simulated serial, approach only. Q/Esc/Ctrl+C: stop further moves."
"$ROOT/rknn_lite_env/bin/python3" -u tools/bottle_cartesian_grasp.py \
    --max_stage approach --dry_run true --save_dir "$RUN" "$@" 2>&1 | tee "$RUN/console.log"
