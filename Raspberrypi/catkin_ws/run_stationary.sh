#!/usr/bin/env bash
# Read-only RF1, live RPLIDAR and static localization. No controller.
set -eo pipefail
case "${1:-full}" in
  full) lidar=true ;;
  odom-only) lidar=false ;;
  *) echo "Usage: bash run_stationary.sh [full|odom-only]" >&2; exit 2 ;;
esac
source "$(dirname "${BASH_SOURCE[0]}")/tools/prepare_ros.sh"
if [[ "$lidar" == true ]]; then
  python3 tests/check_stationary.py --ports
else
  python3 tests/check_stationary.py --ports --odom-only
fi
exec roslaunch clbrobot cleanscout_stationary.launch start_rviz:="$gui" lidar:="$lidar"
