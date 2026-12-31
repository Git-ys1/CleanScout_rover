# Source only from the two workspace entry points; lock inherited by roslaunch.
cd "$(dirname "${BASH_SOURCE[0]}")/.."
source ./use_cleanscout_local.sh
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/cleanscout-local-${UID}.lock"
flock -n 9 || { echo "Another CleanScout session is active" >&2; exit 1; }
case "${START_RVIZ:-0}" in
  0) gui=false ;;
  1) gui=true; xdpyinfo >/dev/null || exit 1 ;;
  *) exit 2 ;;
esac
if [[ -n "$(ss -H -ltn 'sport = :11311')" ]]; then
  echo "ROS master port already in use; refusing to join" >&2; exit 1
fi
export CLB_RVIZ_PRELOAD=""
if [[ "$gui" == true ]] && ! xrandr --q1 | grep -qE '^ *[0-9]+ +[0-9]+'; then
  # Only the RViz node needs the OGRE 1.9 workaround on a monitorless desktop.
  dims="$(xdpyinfo | awk '/dimensions:/{print $2}')"
  [[ "$dims" =~ ^[0-9]+x[0-9]+$ ]] || exit 1
  export CLB_SCREEN_W="${dims%x*}" CLB_SCREEN_H="${dims#*x}"
  export CLB_RVIZ_PRELOAD="$PWD/devel/lib/libclb_rviz_xrandr.so"
  if [[ ! -f "$CLB_RVIZ_PRELOAD" || tools/rviz_headless_xrandr.c -nt "$CLB_RVIZ_PRELOAD" ]]; then
    cc -Wall -fPIC -shared tools/rviz_headless_xrandr.c -ldl -o "$CLB_RVIZ_PRELOAD"
  fi
fi
