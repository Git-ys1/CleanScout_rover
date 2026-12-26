#!/usr/bin/env bash
# Source from the existing catkin_ws (also usable via ~/cleanscout_rover).
# No shell options are changed in the caller.
_cleanscout_local_env() {
  local workspace name entry prefix kept old_prefixes
  local -a entries prefixes
  workspace="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)" || return 1
  if [[ ! -f /opt/ros/noetic/setup.bash || ! -f "$workspace/devel/setup.bash" ]]; then
    echo "Requires /opt/ros/noetic/setup.bash and $workspace/devel/setup.bash; build this workspace first." >&2
    return 1
  fi

  old_prefixes="${CMAKE_PREFIX_PATH:-}:${AMENT_PREFIX_PATH:-}:${COLCON_PREFIX_PATH:-}:${ROS_ROOT:-}:${ROS_PACKAGE_PATH:-}"
  IFS=: read -r -a prefixes <<< "$old_prefixes"
  for name in PATH LD_LIBRARY_PATH PYTHONPATH PKG_CONFIG_PATH CPATH CPLUS_INCLUDE_PATH LIBRARY_PATH; do
    kept=""
    IFS=: read -r -a entries <<< "${!name-}"
    for entry in "${entries[@]}"; do
      [[ -n "$entry" ]] || continue
      case "$entry" in
        /opt/ros/*|*/devel|*/devel/*|*/install|*/install/*) continue ;;
      esac
      local stale=0
      for prefix in "${prefixes[@]}"; do
        if [[ -n "$prefix" && ( "$entry" == "$prefix" || "$entry" == "$prefix/"* ) ]]; then
          stale=1; break
        fi
      done
      [[ "$stale" == 1 ]] || kept="${kept:+$kept:}$entry"
    done
    export "$name=$kept"
  done
  for name in ${!ROS_@} ${!AMENT_@} ${!COLCON_@}; do unset "$name"; done
  unset CMAKE_PREFIX_PATH CATKIN_PREFIX_PATH ROSLISP_PACKAGE_DIRECTORIES
  source /opt/ros/noetic/setup.bash || return 1
  source "$workspace/devel/setup.bash" || return 1
  export ROS_MASTER_URI=http://127.0.0.1:11311
  export ROS_IP=127.0.0.1
  unset ROS_HOSTNAME ROS_IPV6
  export CLBBASE=mecanum CLBLIDAR=rplidar
}
if _cleanscout_local_env; then
  unset -f _cleanscout_local_env
else
  unset -f _cleanscout_local_env
  return 1 2>/dev/null || exit 1
fi
