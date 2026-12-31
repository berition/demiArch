#!/usr/bin/env bash
# /etc/pacman.conf and the pacman files it includes must stay mode 0644 (#213). When multilib
# was switched on in a snapshot-pinned pacman.conf, the rewrite went through mktemp + mv, and
# mktemp creates its file as 0600, so makepkg running as the build user failed with
# "config file /etc/pacman.conf could not be read: Permission denied".
# Works in a temporary DEMIARCH_DESTDIR, no root, no network.
set -uo pipefail
tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_dir/..
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export DEMIARCH_ROOT=$repo
source "$repo/lib/common.sh"
source "$repo/lib/state.sh"
source "$repo/lib/snapshot.sh"
source "$repo/lib/packages.sh"

passed=0 failed=0
ok()  { echo "ok   $1"; passed=$((passed+1)); }
bad() { echo "FAIL $1"; failed=$((failed+1)); }
mode() { stat -c '%a' "$1"; }
expect_mode() { # NAME FILE
  if [[ -f $2 && $(mode "$2") == 644 ]]; then ok "$1 is mode 0644"
  else bad "$1 is mode $( [[ -f $2 ]] && mode "$2" || echo missing), expected 0644"; fi
}

stock_conf() { # FILE MULTILIB_ENABLED(yes/no)
  {
    printf '[options]\nArchitecture = auto\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n\n'
    printf '[extra]\nInclude = /etc/pacman.d/mirrorlist\n\n'
    if [[ $2 == yes ]]; then printf '[multilib]\nInclude = /etc/pacman.d/mirrorlist\n'
    else printf '#[multilib]\n#Include = /etc/pacman.d/mirrorlist\n'; fi
  } > "$1"
  chmod 0644 "$1"
}

# 1. Fresh install order: snapshot pin, then multilib switched on (the mktemp + mv rewrite).
dest=$work/install
mkdir -p "$dest/etc/pacman.d"
stock_conf "$dest/etc/pacman.conf" no
( umask 077; DEMIARCH_DESTDIR=$dest snapshot_apply 2026-12-22 ) || bad "snapshot_apply failed"
expect_mode "snapshot_apply: /etc/pacman.conf" "$dest/etc/pacman.conf"
expect_mode "snapshot_apply: /etc/pacman.d/demiarch-snapshot" "$dest/etc/pacman.d/demiarch-snapshot"
( umask 077; pacman_conf_enable_multilib "$dest/etc/pacman.conf" ) || bad "multilib enable failed"
grep -qx 'Include = /etc/pacman.d/demiarch-snapshot' "$dest/etc/pacman.conf" \
  || bad "multilib does not use the snapshot mirror list"
expect_mode "multilib switched on in a pinned pacman.conf" "$dest/etc/pacman.conf"

# Running it again (multilib already on) repairs a file that is already 0600.
chmod 0600 "$dest/etc/pacman.conf"
pacman_conf_enable_multilib "$dest/etc/pacman.conf"
expect_mode "multilib already on: previously 0600 pacman.conf" "$dest/etc/pacman.conf"

# snapshot_apply and snapshot_restore_live with unchanged content repair 0600 files.
chmod 0600 "$dest/etc/pacman.conf" "$dest/etc/pacman.d/demiarch-snapshot"
DEMIARCH_DESTDIR=$dest snapshot_apply 2026-12-22
expect_mode "snapshot_apply with unchanged content: pacman.conf" "$dest/etc/pacman.conf"
expect_mode "snapshot_apply with unchanged content: demiarch-snapshot" "$dest/etc/pacman.d/demiarch-snapshot"
DEMIARCH_DESTDIR=$dest snapshot_restore_live
expect_mode "snapshot_restore_live: pacman.conf" "$dest/etc/pacman.conf"
chmod 0600 "$dest/etc/pacman.conf"
DEMIARCH_DESTDIR=$dest snapshot_restore_live
expect_mode "snapshot_restore_live with unchanged content: previously 0600 pacman.conf" "$dest/etc/pacman.conf"

# A dry run does not change modes.
chmod 0600 "$dest/etc/pacman.conf"
DEMIARCH_DESTDIR=$dest DEMIARCH_DRY_RUN=1 snapshot_restore_live >/dev/null
if [[ $(mode "$dest/etc/pacman.conf") == 600 ]]; then ok "dry run leaves the mode alone"
else bad "dry run changed the mode to $(mode "$dest/etc/pacman.conf")"; fi

# 2. Multilib on a live (unpinned) pacman.conf: sed -i path, and a file without a multilib section.
dest2=$work/live
mkdir -p "$dest2/etc"
stock_conf "$dest2/etc/pacman.conf" no
chmod 0600 "$dest2/etc/pacman.conf"
pacman_conf_enable_multilib "$dest2/etc/pacman.conf"
grep -q '^\[multilib\]' "$dest2/etc/pacman.conf" || bad "multilib not switched on in live pacman.conf"
expect_mode "multilib switched on in a live pacman.conf that was 0600" "$dest2/etc/pacman.conf"
printf '[core]\nInclude = /etc/pacman.d/mirrorlist\n' > "$dest2/etc/noml.conf"
chmod 0600 "$dest2/etc/noml.conf"
pacman_conf_enable_multilib "$dest2/etc/noml.conf"
grep -q '^\[multilib\]' "$dest2/etc/noml.conf" || bad "multilib section not added"
expect_mode "multilib section added to a pacman.conf that was 0600" "$dest2/etc/noml.conf"

# 3. Temporary pacman.conf copies used by pacstrap and the keyring refresh are readable too.
tmp=$work/tmpconf
mkdir -p "$tmp"
stock_conf "$work/base.conf" no
( umask 077; snapshot_make_temp_pacman_conf 2026-12-22 "$tmp" "$work/base.conf" ) || bad "temp conf failed"
expect_mode "temporary snapshot pacman.conf" "$tmp/pacman.conf"
expect_mode "temporary snapshot mirror list" "$tmp/demiarch-snapshot"

# 4. The installer sets the Limine pacman hooks to 0644.
if grep -q 'chmod 0644 "/mnt/etc/pacman.d/hooks/99-limine-' "$repo/lib/install-system.sh"; then
  ok "installer: Limine hooks in /etc/pacman.d/hooks are set to 0644"
else
  bad "installer: Limine hooks in /etc/pacman.d/hooks are not set to 0644"
fi

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
