#!/usr/bin/env bash
# Continuous bottle following in the Orange Pi / NoMachine OpenCV desktop.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if pgrep -f '[d]435_yolo_grasp.py|[b]ottle_grasp_demo.py|[y]olo_arm_track.py|[r]ealsense-viewer' >/dev/null; then
    echo "Close the existing camera/arm program or RealSense Viewer first." >&2
    exit 2
fi
source "$ROOT/scripts/use_realsense_rsusb.sh"
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
RUN="$ROOT/debug_logs/track-window-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$RUN"
cd "$ROOT/arm_grasp_pipeline"
echo "TRACK_LOG_DIR=$RUN"
echo "Continuous bottle tracking: up to 14 updates/s, yaw/pitch max 60 PWM, 100 ms interpolation. R: relock. Q/Esc/Ctrl+C: exit."
"$ROOT/rknn_lite_env/bin/python3" -u tools/d435_yolo_grasp.py \
    --mode track --target_class bottle --dry_run false --enable_arm \
    --serial_port /dev/ttyUSB0 --track_duration_s 0 --track_reacquire true \
    --prepare_center_pose false --track_streaming true --track_rate_hz 14 --track_max_pwm_step 60 \
    --window_width 960 --window_height 520 \
    --save_dir "$RUN" --metrics_path "$RUN/events.jsonl" \
    "$@" 2>&1 | tee "$RUN/console.log"
