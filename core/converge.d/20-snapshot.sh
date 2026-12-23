#!/usr/bin/env bash
# Keep /etc/pacman.d/demiarch-snapshot and the [core]/[extra]/[multilib] includes in
# /etc/pacman.conf in sync with core/SNAPSHOT (issue #3). Respects DEMIARCH_MIRRORS=live,
# and never moves pacman.conf onto a different snapshot without a system upgrade (pacman -Syuu).
set -euo pipefail
source "$DEMIARCH_ROOT/lib/common.sh"
source "$DEMIARCH_ROOT/lib/state.sh"
source "$DEMIARCH_ROOT/lib/snapshot.sh"

if [[ $(snapshot_mirror_mode) == live ]]; then
  if [[ -n ${DEMIARCH_DRY_RUN:-} ]]; then
    echo "snapshot pinning is off (live mirrors); leaving pacman.conf alone"
  fi
  exit 0
fi

target=$(snapshot_target_date) || exit 0
current=$(snapshot_current_date 2>/dev/null || true)

if [[ -n ${DEMIARCH_NO_PACMAN:-} || $current != "$target" ]]; then
  if [[ -n ${DEMIARCH_NO_PACMAN:-} && $current != "$target" ]]; then
    echo "system upgrade was skipped (--no-pacman); leaving pacman.conf as-is (machine snapshot: ${current:-unrecorded}, release: $target)"
  elif [[ $current != "$target" ]]; then
    echo "machine snapshot (${current:-unrecorded}) differs from release ($target); leaving pacman.conf alone until 'demiarch update' or 'demiarch snapshot pin'"
  fi
  exit 0
fi

snapshot_apply "$target"
