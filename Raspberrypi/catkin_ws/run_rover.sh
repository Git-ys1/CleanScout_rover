#!/usr/bin/env bash
# Live sensors; no wheel serial TX by default.
set -eo pipefail
if [[ $# != 1 || ( "$1" != nav && "$1" != mapping ) ]]; then
  echo "Usage: bash run_rover.sh nav|mapping" >&2
  exit 2
fi
source "$(dirname "${BASH_SOURCE[0]}")/tools/prepare_ros.sh"
python3 tests/check_stationary.py --ports
args=(mode:="$1" start_rviz:="$gui" drive:=false)
case "${EDGE_MODE:-off}" in
  off) ;;
  telemetry|manual)
    [[ "$EDGE_MODE" != manual || "$1" == mapping ]] || { echo "No manual control during nav" >&2; exit 2; }
    [[ -n "${EDGE_DEVICE_TOKEN:-}" ]] || { echo "EDGE_DEVICE_TOKEN required for Edge only" >&2; exit 2; }
    args+=(edge:="$EDGE_MODE")
    ;;
  *) exit 2 ;;
esac
if [[ -n "${MAP_FILE:-}" ]]; then
  [[ "$1" == nav && "$MAP_FILE" =~ ^[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.yaml$ ]] || exit 2
  map="$(rospack find clbrobot)/maps/$MAP_FILE"
  [[ -r "$map" ]] || { echo "Missing map: $map" >&2; exit 1; }
  args+=(map_file:="$map")
fi
echo "Live $1: read-only RF1, wheel commands isolated under /preview."
exec roslaunch clbrobot cleanscout_rover.launch "${args[@]}"
