#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ -f run/yolo-preview.pid ]; then
  pid=$(cat run/yolo-preview.pid)
  if [[ "$pid" =~ ^[0-9]+$ ]] && [ -r "/proc/$pid/cmdline" ] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'python3 -u yolo_preview.py'; then
    kill -TERM "$pid"
    echo "Stopping YOLO preview: $pid"
  else
    echo 'Preview PID is stale; no process was stopped.'
  fi
fi
