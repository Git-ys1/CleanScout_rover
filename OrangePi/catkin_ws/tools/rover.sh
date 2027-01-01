#!/usr/bin/env bash
# Install as ~/.local/bin/rover (symlink). Only manage this user's navigation scope.
set -euo pipefail
unit=cleanscout-rover.scope
if [[ $# == 1 && $1 == stop ]]; then
  state="$(systemctl --user show "$unit" -p LoadState --value)"
  if [[ "$state" == not-found ]]; then
    echo '没有运行中的 rover 会话。'
    exit 0
  fi
  exec systemctl --user stop "$unit"
fi
ws="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.."
cd "$ws"
case "${1:-}" in
  roundtrip)
    [[ $# == 1 ]] || exit 2
    set +u
    source ./use_cleanscout_local.sh
    exec python3 -u src/csrpi_base_bridge/scripts/roundtrip.py ;;
  lan|--readonly|--no-edge) [[ $# == 1 ]] || exit 2 ;;
  pose|mark|points|locate|detour|go|cancel)
    set +u
    source ./use_cleanscout_local.sh
    exec timeout 30 python3 src/csrpi_base_bridge/scripts/rover_pose.py "$@" ;;
  "") ;;
  *) echo '用法：rover [--readonly (同 lan)|--no-edge|stop|cancel|pose|mark 名称 [--replace]|go 名称|points|locate|detour|roundtrip]' >&2; exit 2 ;;
esac
export CLEANSCOUT_AUTOLOC="${CLEANSCOUT_AUTOLOC:-true}"
export CLEANSCOUT_GUARDED_REVERSE=true
unset EDGE_DEVICE_TOKEN
export EDGE_MODE=lan_auto START_RVIZ=1 MAP_FILE=407-5.22-2120.yaml
case "${1:-}" in
  lan|--readonly) EDGE_MODE=lan_readonly ;;
  --no-edge) EDGE_MODE=off ;;
esac
export RVIZ_CONFIG="$HOME/Desktop/my.rviz"
[[ -n "${DISPLAY:-}" ]] || { echo '请在香橙派桌面终端启动。' >&2; exit 1; }
[[ -s "$RVIZ_CONFIG" && -r "$RVIZ_CONFIG" ]] || { echo "无法读取 $RVIZ_CONFIG" >&2; exit 1; }
# Keep the desktop environment and foreground terminal. All ROS children,
# including nodes that create new process groups, stay in this one scope.
exec systemd-run --user --scope --collect --unit="$unit" \
  -p KillSignal=SIGINT -p TimeoutStopSec=25s bash ./run_rover.sh nav --drive
