#!/usr/bin/env bash
# Live sensors; no wheel serial TX by default.
set -eo pipefail
if [[ ( $# != 1 && ( $# != 2 || "$2" != --drive ) ) || ( "$1" != nav && "$1" != mapping ) ]]; then
  echo "Usage: bash run_rover.sh nav|mapping [--drive]" >&2
  exit 2
fi
source "$(dirname "${BASH_SOURCE[0]}")/tools/prepare_ros.sh"
python3 tests/check_stationary.py --ports
drive=false
if [[ "${2:-}" == --drive ]]; then
  [[ "${EDGE_MODE:-off}" == off || ( "${EDGE_MODE:-off}" == lan_readonly && "$1" == nav ) ]] || { echo "Disable control Edge for local drive" >&2; exit 2; }
  if [[ "$1" == nav && -z "${MAP_FILE:-}" ]]; then
    echo "Explicit MAP_FILE required for live navigation" >&2; exit 2
  fi
  drive=true
fi
args=(mode:="$1" start_rviz:="$gui" drive:="$drive")
if [[ -n "${RVIZ_CONFIG:-}" ]]; then
  [[ -f "$RVIZ_CONFIG" && -r "$RVIZ_CONFIG" ]] || { echo "Missing RViz config: $RVIZ_CONFIG" >&2; exit 1; }
  args+=(rviz_config:="$RVIZ_CONFIG")
fi
case "${EDGE_MODE:-off}" in
  off) ;;
  lan_readonly)
    unset EDGE_DEVICE_TOKEN
    [[ "$1" == nav && -n "${EDGE_LAN_URL:-}" && -n "${EDGE_DEVICE_ID:-}" && -z "${EDGE_FALLBACK_URL:-}" ]] || { echo "Missing LAN settings or forbidden fallback" >&2; exit 2; }
    python3 src/csrpi_edge_relay/scripts/lan_readonly.py --check
    args+=(edge:=lan_readonly)
    ;;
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
if [[ "$drive" == true ]]; then
  echo "LIVE DRIVE: wheels enabled. Keep power cutoff accessible. Ctrl+C exits."
else
  echo "Live $1: read-only RF1, wheel commands isolated under /preview."
fi
exec roslaunch clbrobot cleanscout_rover.launch "${args[@]}"
