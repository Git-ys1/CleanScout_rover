#!/usr/bin/env bash
# Use the system Viewer's matching SDK, after other camera tools have exited.
set -euo pipefail

if pgrep -f '(^|/)realsense-viewer([[:space:]]|$)' >/dev/null; then
    echo "An existing RealSense Viewer is open. Close it before using this launcher." >&2
    exit 2
fi
if pgrep -f '/(d435_yolo_grasp|bottle_grasp_demo|d435_smoke|yolo11_camera|yolo_arm_track)\.py([[:space:]]|$)' >/dev/null; then
    echo "A camera/arm program is running. Wait for it to exit before opening Viewer." >&2
    exit 2
fi
if [[ ! -x /usr/bin/realsense-viewer ]]; then
    echo "RealSense Viewer is missing: /usr/bin/realsense-viewer" >&2
    exit 2
fi
# The isolated RSUSB build omits symbols required by the installed GUI binary.
# Resolve this application's libraries from its original system SDK, including
# when its parent terminal has already sourced use_realsense_rsusb.sh.
export LD_LIBRARY_PATH="/usr/lib/aarch64-linux-gnu${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
echo "REALSENSE_VIEWER_RUNTIME backend=system_v4l2 library=/usr/lib/aarch64-linux-gnu"
exec /usr/bin/realsense-viewer "$@"
