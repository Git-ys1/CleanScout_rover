#!/usr/bin/env bash
# Ubuntu/Noetic: bash run_local_ros.sh nav|mapping
# Optional NoMachine GUI: START_RVIZ=1 bash run_local_ros.sh nav
set -e
if [[ $# != 1 || ( "$1" != nav && "$1" != mapping ) ]]; then
  echo "Usage: bash run_local_ros.sh nav|mapping" >&2
  exit 2
fi
case "${START_RVIZ:-0}" in
  0) rviz=false ;;
  1) rviz=true ;;
  *) echo "START_RVIZ must be 0 or 1" >&2; exit 2 ;;
esac
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
source "$SCRIPT_DIR/use_cleanscout_local.sh"
# One local session across both modes; the lock follows roslaunch until exit.
command -v flock >/dev/null || { echo "Requires util-linux flock" >&2; exit 1; }
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/cleanscout-local-${UID}.lock"
flock -n 9 || { echo "CleanScout nav or mapping is already running" >&2; exit 1; }
# roslaunch owns roscore and every child; Ctrl-C shuts down the whole session.
exec roslaunch clbrobot cleanscout_local.launch mode:="$1" start_rviz:="$rviz"
