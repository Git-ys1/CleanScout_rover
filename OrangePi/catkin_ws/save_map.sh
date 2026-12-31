#!/usr/bin/env bash
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

source "$ROOT/use_cleanscout_local.sh"
[[ $# -le 1 ]] || exit 2

OUT_DIR="$(rospack find clbrobot)/maps"
DEFAULT_MAP_NAME="rover-$(date +%Y%m%d-%H%M%S)"
MAP_NAME="${1:-$DEFAULT_MAP_NAME}"
[[ "$MAP_NAME" =~ ^[A-Za-z0-9_-][A-Za-z0-9_.-]*$ ]] || exit 2

mkdir -p "$OUT_DIR"

cd "$OUT_DIR"
exec 8>"${XDG_RUNTIME_DIR:-/tmp}/cleanscout-save-${UID}.lock"
flock -n 8 || exit 1
for ext in yaml pgm; do
  if [[ -e "$MAP_NAME.$ext" || -L "$MAP_NAME.$ext" ]]; then
    echo "Refusing to overwrite $MAP_NAME.$ext" >&2
    exit 1
  fi
done
timeout 5 rosnode list | grep -Fx /slam_gmapping_lsm >/dev/null || {
  echo "Start run_rover.sh mapping first; not saving an existing navigation map." >&2
  exit 1
}
timeout 15 rosrun map_server map_saver -f "./$MAP_NAME"
test -s "$MAP_NAME.pgm" && test -s "$MAP_NAME.yaml" || exit 1

printf 'saved map:\n%s.pgm\n%s.yaml\n' "$OUT_DIR/$MAP_NAME" "$OUT_DIR/$MAP_NAME"
