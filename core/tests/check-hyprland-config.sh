#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Puts each desktop's Hyprland layers together, the way the links do in ~/.config/hypr, and
# asks Hyprland itself whether they load: Hyprland --verify-config. Needs Hyprland (0.57 or
# later reads only Lua), so it runs on an Arch machine or in an Arch chroot, not in the quick
# tests. Every window rule, layer rule and config key is checked by name and value.
#
#   core/tests/check-hyprland-config.sh            all desktops, nvidia and virtual hardware
#   HYPRLAND=/path/to/Hyprland core/tests/check-hyprland-config.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hyprland=${HYPRLAND:-Hyprland}
command -v "$hyprland" >/dev/null || { echo "Hyprland is not installed here" >&2; exit 2; }

DEMIARCH_ROOT=$repo
# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$repo/lib/packages.sh"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export XDG_RUNTIME_DIR=$work/runtime
mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"

failed=0
for profile in floating tiling; do
  for machine in nvidia-desktop:none kvm-virtual-machine:kvm amd-laptop:none; do
    fixture=${machine%%:*} virt=${machine#*:}
    home=$work/$profile-$fixture
    mkdir -p "$home/.config/hypr"
    for pair in $(desktop_profile_links "$profile"); do
      [[ ${pair#*:} == hypr/*.lua ]] || continue
      cp "$repo/desktops/${pair%%:*}" "$home/.config/${pair#*:}"
    done
    DEMIARCH_SYSROOT=$tests_directory/fixtures/$fixture/root DEMIARCH_VIRT=$virt \
      DEMIARCH_KEYMAP=us desktop_machine_text > "$home/.config/hypr/hardware.lua"
    result=$(HOME=$home "$hyprland" --verify-config --config "$home/.config/hypr/hyprland.lua" 2>&1 \
      | sed -n '/Config parsing result/,$p' | tail -n +2 | grep -v '^[[:space:]]*$' || true)
    if [[ $result == "config ok" ]]; then
      echo "ok   $profile on $fixture"
    else
      echo "FAIL $profile on $fixture"; printf '%s\n' "$result" | sed 's/^/     /'
      failed=$(( failed + 1 ))
    fi
  done
done
(( failed == 0 ))
