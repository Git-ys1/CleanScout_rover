#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p logs run data/yolo
if [ -f run/yolo-preview.pid ] && kill -0 "$(cat run/yolo-preview.pid)" 2>/dev/null; then
    echo 'YOLO preview already running'; exit 0
fi
if pgrep -f '[d]435_yolo_grasp.py|[b]ottle_grasp_demo.py|[y]olo_arm_track.py|[r]ealsense-viewer|[y]olo_preview.py' >/dev/null; then
    echo 'Camera already in use; reuse the running YOLO output instead.' >&2; exit 2
fi
source /home/orangepi/rk3588_ai/scripts/use_realsense_rsusb.sh
nohup /home/orangepi/rk3588_ai/rknn_lite_env/bin/python3 -u yolo_preview.py >>logs/yolo-preview.log 2>&1 &
pid=$!
echo "$pid" > run/yolo-preview.pid
if [ "${1:-}" = "--no-wait" ]; then exit 0; fi
sleep 8
if ! kill -0 "$pid" 2>/dev/null; then tail -n 40 logs/yolo-preview.log; exit 1; fi
echo "YOLO read-only preview started: $pid"
