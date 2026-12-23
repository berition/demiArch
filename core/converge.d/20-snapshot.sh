#!/usr/bin/env bash
# Keep /etc/pacman.d/demiarch-snapshot and the [core]/[extra]/[multilib] includes in
# /etc/pacman.conf in sync with core/SNAPSHOT (issue #3). Respects DEMIARCH_MIRRORS=live.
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
snapshot_apply "$target"
