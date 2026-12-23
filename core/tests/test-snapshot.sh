#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks tested ALA snapshot pinning, package pin list (including explicit grok-bot live,
# unlisted packages staying live, and automatic downgrades), pacman.conf rewriting, multilib,
# converge.d/20-snapshot.sh, demiarch snapshot CLI, waybar updates.sh pinned mode, and docs.
# No root, no network, no real pacman.
#
#   core/tests/test-snapshot.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_DESTDIR DEMIARCH_DRY_RUN DEMIARCH_STATE_FILE DEMIARCH_PINS_FILE DEMIARCH_ASSUME_YES

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_dir/..
DEMIARCH_ROOT=$repo
export DEMIARCH_ROOT
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

source "$repo/lib/common.sh"
source "$repo/lib/state.sh"
source "$repo/lib/snapshot.sh"
source "$repo/lib/packages.sh"

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

make_pacman_conf() {
  cat > "$1" <<'CONF'
[options]
Architecture = auto

[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

#[multilib]
#Include = /etc/pacman.d/mirrorlist

[custom]
SigLevel = Optional TrustAll
Include = /etc/pacman.d/mirrorlist
CONF
}

# 1. core/SNAPSHOT validation and toolbox shipping
snapshot_file_and_dates_ok() {
  local d
  d=$(snapshot_target_date "$repo") || return 1
  snapshot_date_valid "$d" || return 1
  ! snapshot_date_valid "2026-02-30" || return 1
  ! snapshot_date_valid "not-a-date" || return 1
  [[ $(snapshot_date_newer 2026-12-01 2026-12-22) == 2026-12-22 ]] || return 1
  [[ $(snapshot_date_newer 2026-12-22 2026-11-15) == 2026-12-22 ]] || return 1
  local tb=$work/toolbox
  toolbox_copy "$repo" "$tb"
  [[ -f $tb/SNAPSHOT && -f $tb/packages/pins.list ]]
}

# 2. Mirrorlist generation
mirrorlist_text_ok() {
  local out
  out=$(snapshot_mirrorlist_text 2026-12-22)
  grep -qx "Server = https://umea.archive.pkgbuild.com/repos/2026/12/22/\$repo/os/\$arch" <<<"$out" || return 1
  grep -qx "Server = https://archive.archlinux.org/repos/2026/12/22/\$repo/os/\$arch" <<<"$out" || return 1
  # umea mirror must come before archive.archlinux.org
  local l1 l2
  l1=$(grep -n "umea.archive.pkgbuild.com" <<<"$out" | cut -d: -f1)
  l2=$(grep -n "archive.archlinux.org" <<<"$out" | cut -d: -f1)
  (( l1 < l2 ))
}

# 3. snapshot_apply: writes mirrorlist, rewrites official repos in pacman.conf, leaves custom repo alone
snapshot_apply_and_restore_ok() {
  local dest=$work/dest1
  mkdir -p "$dest/etc"
  make_pacman_conf "$dest/etc/pacman.conf"

  # Dry run writes nothing
  ( DEMIARCH_DESTDIR=$dest DEMIARCH_DRY_RUN=1 snapshot_apply 2026-12-22 >/dev/null ) || return 1
  [[ ! -e $dest/etc/pacman.d/demiarch-snapshot && ! -e $dest/etc/pacman.conf.demiarch-orig ]] || return 1

  # Real apply
  ( DEMIARCH_DESTDIR=$dest snapshot_apply 2026-12-22 ) || return 1
  [[ -f $dest/etc/pacman.d/demiarch-snapshot && -f $dest/etc/pacman.conf.demiarch-orig ]] || return 1
  grep -q "2026/12/22" "$dest/etc/pacman.d/demiarch-snapshot" || return 1
  # [core] and [extra] switched; [custom] untouched
  [[ $(awk '/^\[core\]/{s=1;next}/^\[/{s=0}s&&/^Include/{print}' "$dest/etc/pacman.conf") == "Include = /etc/pacman.d/demiarch-snapshot" ]] || return 1
  [[ $(awk '/^\[extra\]/{s=1;next}/^\[/{s=0}s&&/^Include/{print}' "$dest/etc/pacman.conf") == "Include = /etc/pacman.d/demiarch-snapshot" ]] || return 1
  [[ $(awk '/^\[custom\]/{s=1;next}/^\[/{s=0}s&&/^Include/{print}' "$dest/etc/pacman.conf") == "Include = /etc/pacman.d/mirrorlist" ]] || return 1

  # Restore live
  ( DEMIARCH_DESTDIR=$dest snapshot_restore_live ) || return 1
  [[ $(awk '/^\[core\]/{s=1;next}/^\[/{s=0}s&&/^Include/{print}' "$dest/etc/pacman.conf") == "Include = /etc/pacman.d/mirrorlist" ]]
}

# 4. pacman_conf_enable_multilib uses snapshot include when pacman.conf is pinned
multilib_uses_snapshot_include_ok() {
  local dest=$work/dest2
  mkdir -p "$dest/etc"
  make_pacman_conf "$dest/etc/pacman.conf"
  ( DEMIARCH_DESTDIR=$dest snapshot_apply 2026-12-22 ) || return 1
  pacman_conf_enable_multilib "$dest/etc/pacman.conf"
  [[ $(awk '/^\[multilib\]/{s=1;next}/^\[/{s=0}s&&/^Include/{print}' "$dest/etc/pacman.conf") == "Include = /etc/pacman.d/demiarch-snapshot" ]] || return 1

  # Also when [multilib] was absent and appended
  local conf2=$work/no-multilib.conf
  printf "[core]\nInclude = /etc/pacman.d/demiarch-snapshot\n" > "$conf2"
  pacman_conf_enable_multilib "$conf2"
  [[ $(awk '/^\[multilib\]/{s=1;next}/^\[/{s=0}s&&/^Include/{print}' "$conf2") == "Include = /etc/pacman.d/demiarch-snapshot" ]]
}

# 5. converge.d/20-snapshot.sh respects DEMIARCH_MIRRORS=live
converge_hook_ok() {
  local dest=$work/dest3
  mkdir -p "$dest/etc/demiarch"
  make_pacman_conf "$dest/etc/pacman.conf"
  printf 'DEMIARCH_MIRRORS="live"\n' > "$dest/etc/demiarch/state.conf"
  ( DEMIARCH_DESTDIR=$dest bash "$repo/converge.d/20-snapshot.sh" ) || return 1
  [[ ! -e $dest/etc/pacman.d/demiarch-snapshot ]] || return 1
  printf 'DEMIARCH_MIRRORS="snapshot"\n' > "$dest/etc/demiarch/state.conf"
  ( DEMIARCH_DESTDIR=$dest bash "$repo/converge.d/20-snapshot.sh" ) || return 1
  [[ -f $dest/etc/pacman.d/demiarch-snapshot ]] && snapshot_pacman_conf_uses_snapshot "$dest/etc/pacman.conf"
}

# 6. Package pins list: AUR pinned, grok-bot explicitly live, unlisted stays live
pins_list_rules_ok() {
  [[ $(pin_entry_version grok-bot) == live ]] || return 1
  ! pin_is_pinned grok-bot || return 1
  [[ $(pin_entry_version brand-new-unlisted-pkg) == live ]] || return 1
  ! pin_is_pinned brand-new-unlisted-pkg || return 1
  local pkg ver commit
  for pkg in brave-origin-bin python-terminaltexteffects vesktop-bin mpvpaper; do
    pin_is_pinned "$pkg" || return 1
    ver=$(pin_entry_version "$pkg")
    commit=$(pin_entry_commit "$pkg") || return 1
    [[ -n $ver && $commit =~ ^[0-9a-f]{40}$ ]] || return 1
  done
}

# 7. aur_vetted_upgrade: pinned upgrade, pinned automatic downgrade, and live/unlisted
aur_pin_upgrade_and_downgrade_ok() {
  local pins=$work/test-pins.list out
  cat > "$pins" <<'PINS'
brave-origin-bin  1:1.100.62-1  aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
vesktop-bin       live          -
PINS
  # Older installed -> upgrade
  out=$(DEMIARCH_PINS_FILE=$pins DEMIARCH_DRY_RUN=1 \
    bash -c 'source "$1/lib/common.sh"; source "$1/lib/packages.sh";
      pacman() { echo "brave-origin-bin 1:1.100.59-1"; };
      vercmp() { if [[ $1 == "$2" ]]; then echo 0; elif [[ $1 > $2 ]]; then echo 1; else echo -1; fi; };
      aur_vetted_upgrade brave-origin-bin' _ "$repo")
  [[ $out == *"would rebuild from the AUR (newer version): brave-origin-bin"* ]] || return 1

  # Newer installed than pin -> automatic downgrade
  out=$(DEMIARCH_PINS_FILE=$pins DEMIARCH_DRY_RUN=1 \
    bash -c 'source "$1/lib/common.sh"; source "$1/lib/packages.sh";
      pacman() { echo "brave-origin-bin 1:1.100.99-1"; };
      vercmp() { if [[ $1 == "$2" ]]; then echo 0; elif [[ $1 > $2 ]]; then echo 1; else echo -1; fi; };
      aur_vetted_upgrade brave-origin-bin' _ "$repo")
  [[ $out == *"would downgrade from the AUR (pinned version): brave-origin-bin"* ]] || return 1

  # Exact match -> no rebuild
  out=$(DEMIARCH_PINS_FILE=$pins DEMIARCH_DRY_RUN=1 \
    bash -c 'source "$1/lib/common.sh"; source "$1/lib/packages.sh";
      pacman() { echo "brave-origin-bin 1:1.100.62-1"; };
      vercmp() { echo 0; };
      aur_vetted_upgrade brave-origin-bin' _ "$repo")
  [[ -z $out ]] || return 1

  # Explicit live entry -> uses AUR RPC latest
  out=$(DEMIARCH_PINS_FILE=$pins DEMIARCH_DRY_RUN=1 \
    bash -c 'source "$1/lib/common.sh"; source "$1/lib/packages.sh";
      pacman() { echo "vesktop-bin 1.7.0-1"; };
      aur_rpc_get() { echo "{\"results\":[{\"Name\":\"vesktop-bin\",\"Version\":\"1.7.3-1\",\"Maintainer\":\"Vendicated\"}]}"; };
      vercmp() { [[ $1 == "$2" ]] && echo 0 || echo 1; };
      aur_vetted_upgrade vesktop-bin' _ "$repo")
  [[ $out == *"would rebuild from the AUR (newer version): vesktop-bin"* ]]
}

# 8. demiarch snapshot CLI (status, live, pin with downgrade keyring refresh) and demiarch version
snapshot_cli_and_version_ok() {
  local dest=$work/dest4 mockbin=$work/mockbin out
  mkdir -p "$dest/etc/demiarch" "$mockbin"
  make_pacman_conf "$dest/etc/pacman.conf"
  printf 'DEMIARCH_SNAPSHOT="2026-12-25"\nDEMIARCH_MIRRORS="snapshot"\n' > "$dest/etc/demiarch/state.conf"
  printf '#!/usr/bin/env bash\necho "pacman $*" >> %q\nif [[ ${1:-} == -Q ]]; then exit 1; fi\nexit 0\n' "$work/pacman.log" > "$mockbin/pacman"
  chmod +x "$mockbin/pacman"

  # demiarch version shows snapshot line
  out=$("$repo/bin/demiarch" version)
  [[ $out == *"snapshot $(snapshot_target_date "$repo")"* ]] || return 1

  # status shows grok-bot live
  out=$(PATH=$mockbin:$PATH DEMIARCH_DESTDIR=$dest "$repo/bin/demiarch" snapshot status)
  [[ $out == *"Mirrors:  snapshot"* && $out == *"grok-bot"* && $out == *"live"* ]] || return 1

  # live switches to live mirrors
  ( PATH=$mockbin:$PATH DEMIARCH_DESTDIR=$dest "$repo/bin/demiarch" snapshot live >/dev/null ) || return 1
  [[ $(DEMIARCH_DESTDIR=$dest state_get DEMIARCH_MIRRORS) == live ]] || return 1
  ! snapshot_pacman_conf_uses_snapshot "$dest/etc/pacman.conf" || return 1

  # pin refreshes keyring from newer date (2026-12-25 via --config) then runs pacman -Syuu
  : > "$work/pacman.log"
  ( PATH=$mockbin:$PATH DEMIARCH_DESTDIR=$dest "$repo/bin/demiarch" snapshot pin --yes >/dev/null ) || return 1
  grep -q -- "--config .* -Sy --needed --noconfirm archlinux-keyring" "$work/pacman.log" || return 1
  grep -qx "pacman -Syuu --noconfirm" "$work/pacman.log" || return 1
  [[ $(DEMIARCH_DESTDIR=$dest state_get DEMIARCH_MIRRORS) == snapshot ]] || return 1
  [[ $(DEMIARCH_DESTDIR=$dest state_get DEMIARCH_SNAPSHOT) == "$(snapshot_target_date "$repo")" ]]
}

# 9. Waybar updates.sh in pinned mode does not run checkupdates and shows snapshot in tooltip
waybar_pinned_mode_ok() {
  local w=$work/wb mock=$work/wb-mock
  mkdir -p "$w/bin" "$w/toolbox/packages" "$w/cache" "$mock"
  echo "2026-12-22" > "$w/toolbox/SNAPSHOT"
  echo "0.1.23" > "$w/toolbox/VERSION"
  printf 'DEMIARCH_VERSION="0.1.23"\nDEMIARCH_SNAPSHOT="2026-12-22"\nDEMIARCH_MIRRORS="snapshot"\n' > "$w/state.conf"
  printf '#!/bin/sh\ntouch %q/checkupdates-ran\necho "linux 1 -> 2"\n' "$mock" > "$w/bin/checkupdates"
  printf '#!/bin/sh\necho "[{\"tag_name\":\"v0.1.23\",\"draft\":false,\"prerelease\":false}]"\n' > "$w/bin/curl"
  printf '#!/bin/sh\nexit 1\n' > "$w/bin/pacman"
  chmod +x "$w/bin/checkupdates" "$w/bin/curl" "$w/bin/pacman"
  PATH=$w/bin:$PATH XDG_CACHE_HOME=$w/cache DEMIARCH_TOOLBOX_DIR=$w/toolbox DEMIARCH_STATE_FILE=$w/state.conf \
    bash "$repo/desktops/shared/waybar/updates.sh" refresh
  [[ ! -e $mock/checkupdates-ran ]] || return 1
  local tip
  tip=$(PATH=$w/bin:$PATH XDG_CACHE_HOME=$w/cache DEMIARCH_TOOLBOX_DIR=$w/toolbox DEMIARCH_STATE_FILE=$w/state.conf \
    bash "$repo/desktops/shared/waybar/updates.sh" show | jq -r .tooltip)
  [[ $tip == *"Snapshot: 2026-12-22 (pinned)"* ]]
}

# 10. RELEASING.md documents 2-week cadence and security fixes
releasing_docs_ok() {
  grep -qi "2 weeks" "$repo/../RELEASING.md" \
    && grep -qi "security" "$repo/../RELEASING.md" \
    && grep -q "core/SNAPSHOT" "$repo/../RELEASING.md" \
    && grep -q "core/packages/pins.list" "$repo/../RELEASING.md"
}

check "core/SNAPSHOT is valid and ships with toolbox_copy" snapshot_file_and_dates_ok
check "snapshot mirrorlist lists umea mirror before archive.archlinux.org" mirrorlist_text_ok
check "snapshot_apply rewrites official repos in pacman.conf and keeps custom repos" snapshot_apply_and_restore_ok
check "pacman_conf_enable_multilib uses snapshot include when pinned" multilib_uses_snapshot_include_ok
check "converge.d/20-snapshot.sh applies snapshot and respects DEMIARCH_MIRRORS=live" converge_hook_ok
check "pins.list pins vetted AUR packages, marks grok-bot live, leaves unlisted live" pins_list_rules_ok
check "aur_vetted_upgrade handles pinned upgrade, automatic downgrade, and live" aur_pin_upgrade_and_downgrade_ok
check "demiarch snapshot status/live/pin and demiarch version work with keyring + Syuu" snapshot_cli_and_version_ok
check "waybar updates.sh skips live checkupdates and shows snapshot in tooltip when pinned" waybar_pinned_mode_ok
check "RELEASING.md documents 2-week cadence and out-of-cycle security bumps" releasing_docs_ok

printf "\n%d passed, %d failed\n" "$passed" "$failed"
(( failed == 0 ))
