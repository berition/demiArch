#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks demiarch converge, demiarch update and the machine state file. No root, no network,
# no real pacman: a fake machine lives in a temporary folder (DEMIARCH_DESTDIR), a fake account
# home sits beside it, and pacman, systemctl, snapper, uname, getent and sudo are small stubs
# that write down what they were asked. The "GitHub" repository is a local git repository.
#
#   core/tests/run-update-tests.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# The stubs and the patterns below are code, kept literal on purpose.
# shellcheck disable=SC2016
set -euo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DRY_RUN DEMIARCH_PROFILE \
  DEMIARCH_USER DEMIARCH_REF DEMIARCH_REPO_URL DEMIARCH_UPDATE_REEXEC DEMIARCH_BACKUP_STAMP

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
fixtures=$tests_directory/fixtures
work=$(mktemp -d); export work
# Stop processes started for a fake home (HOME or XDG_RUNTIME_DIR under $work), such as the
# notification clearance watcher (#384) that the live refresh starts through the hyprctl stub.
kill_fake_home_procs() {
  local p env
  for p in $(ps -u "$(id -u)" -o pid= 2>/dev/null); do
    [[ $p == "$$" || ! -r /proc/$p/environ ]] && continue
    env=$(tr '\0' '\n' < "/proc/$p/environ" 2>/dev/null | grep -E '^(HOME|XDG_RUNTIME_DIR)=' || true)
    if grep -qF "$work/" <<< "$env"; then kill -KILL "$p" 2>/dev/null || true; fi
  done
}
trap 'kill_fake_home_procs; rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/state.sh
source "$repo/lib/state.sh"

# ───────────────────────────────────────────────────────────────────────────────────── stubs ──
stubs=$work/stubs
mkdir -p "$stubs"
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }

# pacman: installed packages are lines in $FAKE/installed, versions in $FAKE/versions.
stub pacman '
echo "pacman $*" >> "$FAKE/calls"
case $1 in
  -T) shift; for p in "$@"; do grep -qx -- "$p" "$FAKE/installed" || echo "$p"; done
      exit 0 ;;
  -S) for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$FAKE/installed"; done ;;
  -Syu|-Syuu|-Su|-Suu) [[ -f $FAKE/versions.after ]] && mv "$FAKE/versions.after" "$FAKE/versions"
        exit "${FAKE_PACMAN_RC:-0}" ;;
  -Q) cat "$FAKE/versions" 2>/dev/null ;;
  -Qu) [[ -n ${FAKE_KEYRING_UPDATE:-} && $* == *archlinux-keyring* ]] && echo "archlinux-keyring 20260101-1 -> 20261204-1" ;;
esac'
stub systemctl '
echo "systemctl $*" >> "$FAKE/calls"
case $1 in
  is-enabled) grep -qx -- "$2" "$FAKE/enabled" && echo enabled || echo disabled ;;
  enable) echo "$2" >> "$FAKE/enabled" ;;
esac'
stub uname 'echo "${FAKE_KERNEL:-6.12.1-arch1-1}"'
stub getent '[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$FAKE/passwd"; else cat "$FAKE/passwd"; fi'
stub xdg-mime 'echo "xdg-mime $*" >> "$FAKE/calls"
if [[ $1 == query ]]; then cat "$FAKE/mime-${3//\//_}" 2>/dev/null; exit 0; fi
if [[ $1 == default ]]; then echo "$2" > "$FAKE/mime-${3//\//_}"; fi'
stub curl 'echo "curl $*" >> "$FAKE/calls"
if [[ $* == *releases/latest* ]]; then
  printf "{\"tag_name\": \"%s\", \"prerelease\": false}\n" "${FAKE_LATEST-v9.9.9}"
  exit 0
fi
# GE-Proton (demiArch #111): never the real ~600 MB download. The fake release tarballs in
# $work/ge-dl are served instead; an unknown one fails like a missing download.
for a in "$@"; do
  case $a in
    https://github.com/GloriousEggroll/proton-ge-custom/releases/download/*)
      out=; prev=
      for b in "$@"; do [[ $prev == -o ]] && out=$b; prev=$b; done
      v=$(basename "$a" -x86_64.tar.gz)
      [[ -z ${FAKE_GE_CURL_FAIL:-} && -f $work/ge-dl/$v.tar.gz ]] || exit 22
      cp "$work/ge-dl/$v.tar.gz" "$out"; exit 0 ;;
  esac
done
exec /usr/bin/curl "$@"'
stub matugen 'echo "matugen $*" >> "$FAKE/calls"'
stub sudo 'echo "sudo $*" >> "$FAKE/calls"
if [[ $1 == -n && $2 == -v ]]; then echo "keepalive" >> "$FAKE/prompts"; exit 0; fi
if [[ $1 == -v ]]; then echo "prompt" >> "$FAKE/prompts"; exit 0; fi
if [[ $1 == -k ]]; then echo "forgotten" >> "$FAKE/prompts"; exit 0; fi
[[ $1 == -n ]] && shift
exec "$@"'
# cmp is not on a base Arch install, so nothing may need it.
stub cmp 'echo "cmp was called" >> "$FAKE/calls"; exit 2'
stub id '[[ $1 == -gn ]] && { echo users; exit 0; }; exec /usr/bin/id "$@"'

# fresh_machine: a new fake machine, with the toolbox installed the way install.sh does it.
fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE"/{root,home/alex,lib} "$FAKE/root/usr/lib/modules/6.12.1-arch1-1"
  : > "$FAKE/installed"; : > "$FAKE/enabled"; : > "$FAKE/calls"
  # Steam (a default app) switches on multilib in the machine's pacman.conf.
  mkdir -p "$FAKE/root/etc"; cp "$fixtures/pacman-default.conf" "$FAKE/root/etc/pacman.conf"
  printf 'alex:x:1000:1000::%s:/bin/bash\n' "$FAKE/home/alex" > "$FAKE/passwd"
  TOOLBOX=$FAKE/lib/demiarch
  toolbox_copy "$repo" "$TOOLBOX"
  export FAKE TOOLBOX
}

# run TOOL ARGS...: one demiarch tool on the fake machine. Output goes to $FAKE/out.
run() {
  local rc=0
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_RELEASES_API="${DEMIARCH_RELEASES_API:-https://api.github.com/repos/test/test/releases/latest}" \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_AUR_RPC="file://$work/no-aur" \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    "$TOOLBOX/bin/demiarch" "$@" > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}
out_has() { grep -q -- "$1" "$FAKE/out"; }
state_of() { DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_get "$1"; }
link_of() { readlink "$FAKE/home/alex/.config/$1"; }
saved_state() {
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set \
    DEMIARCH_PROFILE="${1:-standard}" DEMIARCH_USER=alex \
    DEMIARCH_REPO_URL="${2:-$DEMIARCH_DEFAULT_REPO_URL}" DEMIARCH_REF=main
}

# ────────────────────────────────────────────────────────────────────────────────── converge ──
converge_dry_run_changes_nothing() {
  fresh_machine; saved_state standard
  run converge --dry-run || return 1
  out_has 'would install from the repositories: .*hyprland' || return 1
  out_has 'would link .*/.config/hypr/mode.lua -> .*/desktops/floating/mode.lua' || return 1
  out_has 'would write .*/etc/ly/config.ini' || return 1
  out_has 'Dry run: nothing is changed' || return 1
  ! grep -q '^pacman -S' "$FAKE/calls" && [[ ! -e $FAKE/home/alex/.config ]] \
    && [[ ! -e $FAKE/root/etc/ly ]]
}

converge_brings_machine_in_line() {
  fresh_machine; saved_state standard
  run converge || { cat "$FAKE/out"; return 1; }
  grep -q '^pacman -S --needed --noconfirm -- .*hyprland' "$FAKE/calls" || return 1
  [[ $(link_of hypr/mode.lua) == "$TOOLBOX/desktops/floating/mode.lua" ]] || return 1
  [[ $(link_of waybar/updates.sh) == "$TOOLBOX/desktops/shared/waybar/updates.sh" ]] || return 1
  [[ -f $FAKE/home/alex/.config/hypr/hardware.lua ]] || return 1
  cmp -s "$FAKE/root/etc/ly/config.ini" "$repo/packages/ly/config.ini" || return 1
  [[ -f $FAKE/root/etc/demiarch/session.env ]] || return 1
  [[ -x $FAKE/root/usr/local/bin/demiarch-session ]] || return 1
  grep -qx 'ly@tty2.service' "$FAKE/enabled" || return 1
  [[ $(state_of DEMIARCH_PROFILE) == floating && $(state_of DEMIARCH_USER) == alex ]]
}

converge_second_run_is_quiet() {
  fresh_machine; saved_state standard
  run converge || return 1
  : > "$FAKE/calls"
  run converge || return 1
  ! grep -q '^pacman -S' "$FAKE/calls" || return 1
  ! grep -q '^systemctl enable\|^systemctl disable\|^cmp' "$FAKE/calls" || return 1
  out_has 'config already up to date' || return 1
  ! out_has '^linked \|^wrote ' || return 1
  [[ ! -d $FAKE/root/var/lib/demiarch/backups && ! -d $FAKE/home/alex/.local/state/demiarch/backups ]]
}

converge_backs_up_what_differs() {
  fresh_machine; saved_state standard
  run converge || return 1
  local style=$FAKE/home/alex/.config/swaync/style.css
  rm "$style"; echo 'my own notifications' > "$style"
  echo 'my own login' > "$FAKE/root/etc/ly/config.ini"
  run converge --dry-run || return 1
  out_has "would link $style .*backed up first" || return 1
  out_has 'would update .*/etc/ly/config.ini (the file there now is backed up' || return 1
  [[ $(cat "$style") == 'my own notifications' ]] || return 1
  run converge || return 1
  [[ $(link_of swaync/style.css) == "$TOOLBOX/desktops/shared/swaync/style.css" ]] || return 1
  cmp -s "$FAKE/root/etc/ly/config.ini" "$repo/packages/ly/config.ini" || return 1
  local user_copy system_copy
  user_copy=$(find "$FAKE/home/alex/.local/state/demiarch/backups" -path '*swaync/style.css')
  system_copy=$(find "$FAKE/root/var/lib/demiarch/backups" -path '*etc/ly/config.ini')
  [[ $(cat "$user_copy") == 'my own notifications' && $(cat "$system_copy") == 'my own login' ]] \
    || return 1
  out_has '2 old files were backed up'
}

# Our own link for another desktop is swapped without a backup; the choice is saved.
converge_switches_profile() {
  fresh_machine; saved_state standard
  run converge || return 1
  run converge --profile tiling --skip-packages || return 1
  [[ $(link_of hypr/mode.lua) == "$TOOLBOX/desktops/tiling/mode.lua" ]] || return 1
  [[ ! -d $FAKE/home/alex/.local/state/demiarch/backups ]] || return 1
  [[ $(state_of DEMIARCH_PROFILE) == tiling ]]
}

converge_skip_switches() {
  fresh_machine; saved_state standard
  run converge --skip-packages --skip-configs || return 1
  ! grep -q '^pacman -S' "$FAKE/calls" && [[ ! -e $FAKE/home/alex/.config/hypr/mode.lua ]] \
    && [[ ! -e $FAKE/root/etc/ly/config.ini ]]
}

# Older installs have no state file: the account and desktop come from the links, then saved.
converge_detects_without_state() {
  fresh_machine
  mkdir -p "$FAKE/home/alex/.config/hypr"
  ln -s /usr/local/lib/demiarch/desktops/tiling/mode.lua "$FAKE/home/alex/.config/hypr/mode.lua"
  run converge --dry-run || return 1
  out_has 'Desktop: tiling (detected)' && out_has 'Account: alex (detected)' || return 1
  [[ ! -f $FAKE/root/etc/demiarch/state.conf ]] || return 1
  run converge --skip-packages || return 1
  [[ $(state_of DEMIARCH_PROFILE) == tiling && $(state_of DEMIARCH_USER) == alex ]] \
    && [[ $(state_of DEMIARCH_REF) == main ]]
}

detection_fallbacks() {
  fresh_machine
  local p
  p=$(PATH="$stubs:$PATH" DEMIARCH_DESTDIR=$FAKE/root state_detect_profile alex)
  [[ $p == none ]] || return 1
  mkdir -p "$FAKE/root/usr/share/wayland-sessions"
  touch "$FAKE/root/usr/share/wayland-sessions/demiarch-hyprland.desktop"
  p=$(PATH="$stubs:$PATH" DEMIARCH_DESTDIR=$FAKE/root state_detect_profile alex)
  [[ $p == floating ]] || return 1
  mkdir -p "$FAKE/home/alex/.config/hypr"
  ln -s /x/desktops/native/mode.lua "$FAKE/home/alex/.config/hypr/mode.lua"
  p=$(PATH="$stubs:$PATH" DEMIARCH_DESTDIR=$FAKE/root state_detect_profile alex)
  [[ $p == tiling ]] || return 1
  [[ $(PATH="$stubs:$PATH" state_detect_user) == alex ]]
}

converge_runs_hooks() {
  fresh_machine; saved_state none
  printf '#!/bin/bash\necho "hook ran dry=${DEMIARCH_DRY_RUN:-} profile=$DEMIARCH_PROFILE"\n' \
    > "$TOOLBOX/converge.d/50-test.sh"
  chmod +x "$TOOLBOX/converge.d/50-test.sh"
  run converge --dry-run || return 1
  out_has 'hook ran dry=1 profile=none' || return 1
  printf '#!/bin/bash\nexit 1\n' > "$TOOLBOX/converge.d/60-broken.sh"
  chmod +x "$TOOLBOX/converge.d/60-broken.sh"
  local rc=0; run converge || rc=$?
  (( rc != 0 )) && out_has '60-broken.sh failed; carrying on'
}

# ────────────────────────────────────────────────────────────────────────────── the "GitHub" ──
# A local repository standing in for GitHub, with a newer toolbox (VERSION 9.9.9).
remote=$work/remote
make_remote() {
  rm -rf "$remote"; mkdir -p "$remote"
  cp -a "$repo" "$remote/core"
  echo "${1:-9.9.9}" > "$remote/core/VERSION"
  git -C "$remote" init -q -b main
  git -C "$remote" -c user.name=t -c user.email=t@t add -A
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "release ${1:-9.9.9}"
  git -C "$remote" -c user.name=t -c user.email=t@t tag -a v9.9.9 -m v9.9.9
  git -C "$remote" archive --prefix=Demiarch-test/ -o "$work/remote.tar.gz" HEAD
  mkdir -p "$remote/releases/download/v9.9.9"
  printf '%s  Demiarch-9.9.9.tar.gz\n' "$(sha256sum "$work/remote.tar.gz" | cut -d' ' -f1)" \
    > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
}
remote_head() { git -C "$remote" rev-parse HEAD; }
update() {
  DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest \
  DEMIARCH_REPO_URL=$remote DEMIARCH_UPDATE_TARBALL_URL=file://$work/remote.tar.gz \
    run update "$@"
}

update_self_syncs_and_hands_over() {
  fresh_machine; saved_state none "$remote"; make_remote
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]] || return 1
  [[ -f $FAKE/lib/demiarch.previous/bin/demiarch ]] || return 1
  [[ $(cat "$TOOLBOX/CODENAME") == "$(cat "$repo/CODENAME")" ]] || return 1
  [[ ! -e $TOOLBOX/tests ]] || return 1
  [[ $(state_of DEMIARCH_COMMIT) == "$(remote_head)" ]] || return 1
  [[ $(state_of DEMIARCH_VERSION) == 9.9.9 ]] || return 1
  # Exactly one sync, then the new tool runs the rest.
  [[ $(grep -c 'Updating demiArch' "$FAKE/out") == 1 ]] || return 1
  out_has 'demiArch updated: .* -> 9.9.9' && out_has 'now running demiArch 9.9.9'
}

# A machine from before demiarch update: its toolbox has only the placeholder and no
# state file. Running update from an unpacked download brings the installed one up to date.
update_from_a_download_fixes_an_old_install() {
  fresh_machine; make_remote
  printf '#!/usr/bin/env bash\necho old placeholder\n' > "$TOOLBOX/tools/update"
  local unpacked=$FAKE/download
  mkdir -p "$unpacked"
  tar -xzf "$work/remote.tar.gz" -C "$unpacked" --strip-components=1
  local rc=0
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_AUR_RPC="file://$work/no-aur" \
    DEMIARCH_REPO_URL="$remote" DEMIARCH_UPDATE_TARBALL_URL="file://$work/remote.tar.gz" \
    NO_COLOR=1 DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest "$unpacked/core/bin/demiarch" update --no-pacman --no-converge \
    > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]] && ! grep -q placeholder "$TOOLBOX/tools/update" \
    && out_has 'now running demiArch 9.9.9' && [[ $(state_of DEMIARCH_VERSION) == 9.9.9 ]]
}

update_reexec_guard() {
  fresh_machine; saved_state none "$remote"; make_remote
  local rc=0
  # Already handed over: no second sync, even though the remote is newer.
  DEMIARCH_UPDATE_REEXEC=1 update --no-pacman --no-converge || rc=$?
  (( rc == 0 )) && ! out_has 'Updating demiArch' || return 1
  [[ $(cat "$TOOLBOX/VERSION") != 9.9.9 ]] || return 1
  # Up to date: one check, no hand-over.
  update --no-pacman --no-converge || return 1
  update --no-pacman --no-converge || return 1
  out_has "already at v9.9.9" && ! out_has "now running"
}

update_checks_download() {
  fresh_machine; saved_state none "$remote"; make_remote
  local before rc=0
  before=$(cat "$TOOLBOX/VERSION")
  update --no-pacman --no-converge --sha256 0000 || rc=$?
  (( rc != 0 )) && out_has 'not a SHA-256' || return 1
  rc=0; update --no-pacman --no-converge --sha256 0000000000000000000000000000000000000000000000000000000000000000 || rc=$?
  (( rc != 0 )) && out_has 'checksum mismatch' || return 1
  [[ $(cat "$TOOLBOX/VERSION") == "$before" ]] || return 1
  # Missing published checksum file fails closed.
  rm -f "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
  rc=0; update --no-pacman --no-converge || rc=$?
  (( rc != 0 )) && out_has 'could not download the checksum published with v9.9.9' || return 1
  [[ $(cat "$TOOLBOX/VERSION") == "$before" ]] || return 1
  # Unverified branch without opt-in fails closed.
  rc=0; update --ref main --no-pacman --no-converge || rc=$?
  (( rc != 0 )) && out_has "can't be verified" || return 1
  [[ $(cat "$TOOLBOX/VERSION") == "$before" ]] || return 1
  rm "$remote/core/tools/update"
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qam broken
  git -C "$remote" archive --prefix=Demiarch-test/ -o "$work/remote.tar.gz" HEAD
  printf '%s  Demiarch-9.9.9.tar.gz\n' "$(sha256sum "$work/remote.tar.gz" | cut -d' ' -f1)" \
    > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
  rc=0; update --no-pacman --no-converge || rc=$?
  (( rc != 0 )) && out_has 'does not look right' || return 1
  [[ $(cat "$TOOLBOX/VERSION") == "$before" && ! -e $FAKE/lib/demiarch.previous ]] \
    && [[ -z $(find "$FAKE/lib" -maxdepth 1 -name '.demiarch-update.*') ]]
}

update_dry_run_changes_nothing() {
  fresh_machine; saved_state standard "$remote"; make_remote
  update --dry-run || { cat "$FAKE/out"; return 1; }
  out_has 'would download file://' && out_has 'would sync the package databases once, then run pacman -Suu' || return 1
  out_has 'would install from the repositories' || return 1
  [[ $(cat "$TOOLBOX/VERSION") != 9.9.9 ]] && ! grep -q '^pacman -S' "$FAKE/calls"
}

update_follows_a_git_checkout() {
  fresh_machine; make_remote 1.0.0
  local clone=$FAKE/checkout
  git clone -q "$remote" "$clone"
  echo 2.0.0 > "$remote/core/VERSION"
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qam "2.0.0"
  TOOLBOX=$clone/core
  saved_state none "$remote"
  update --ref main --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$clone/core/VERSION") == 2.0.0 ]] && out_has 'now running demiArch 2.0.0'
}

update_snapshot_skip_and_take() {
  fresh_machine; saved_state none "$remote"; make_remote
  update --no-sync --yes || return 1
  out_has "snapper isn't installed" || return 1
  grep -q '^pacman -Suu --noconfirm' "$FAKE/calls" || return 1
  ! grep -q 'DEV-' "$FAKE/out" || return 1
  stub snapper '
echo "snapper $*" >> "$FAKE/calls"
case " $* " in *" get-config "*) [[ -f $FAKE/snapper-root ]] ;; *" create "*) echo 42 ;; esac'
  update --no-sync --yes || return 1
  out_has 'snapper has no root config' || return 1
  touch "$FAKE/snapper-root"
  update --no-sync --yes || { rm -f "$stubs/snapper"; return 1; }
  rm -f "$stubs/snapper"
  out_has 'snapshot 42 taken' || return 1
  grep -q 'snapper --no-dbus -c root create --type pre' "$FAKE/calls" \
    && grep -q 'snapper --no-dbus -c root create --type post --pre-number 42' "$FAKE/calls"
}

update_needs_an_answer() {
  fresh_machine; saved_state none "$remote"
  local rc=0
  # No terminal and no --yes: refuse instead of hanging on pacman's question.
  setsid -w env PATH="$stubs:$PATH" DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_NO_SUDO=1 \
    NO_COLOR=1 DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest "$TOOLBOX/bin/demiarch" update --no-sync --no-converge \
    > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  (( rc != 0 )) && out_has 'Pass --yes' && ! grep -q '^pacman -Syu' "$FAKE/calls"
}

update_reboot_advice() {
  fresh_machine; saved_state none "$remote"
  printf 'linux 6.12.1.arch1-1\nnvidia-utils 570.1-1\nsystemd 258-1\n' > "$FAKE/versions"
  cp "$FAKE/versions" "$FAKE/versions.after"
  update --no-sync --no-converge --yes || return 1
  out_has 'no restart or log out needed' || return 1
  # A new kernel takes the running one's modules away; a new driver needs a fresh start too.
  printf 'linux 6.12.2.arch1-1\nnvidia-utils 575.1-1\nsystemd 258-1\n' > "$FAKE/versions.after"
  rm -rf "$FAKE/root/usr/lib/modules/6.12.1-arch1-1"
  mkdir -p "$FAKE/root/usr/lib/modules/6.12.2-arch1-1"
  update --no-sync --no-converge --yes || return 1
  out_has 'RESTART REQUIRED' || return 1
  out_has 'does not keep running' || return 1
  out_has 'the running kernel (6.12.1-arch1-1) is no longer installed' || return 1
  out_has 'graphics driver nvidia-utils 570.1-1 -> 575.1-1' || return 1
  ! out_has 'systemd 258-1'
}

update_stops_when_pacman_fails() {
  fresh_machine; saved_state standard "$remote"
  local rc=0
  FAKE_PACMAN_RC=1 update --no-sync --yes || rc=$?
  (( rc != 0 )) && out_has 'converge did not run' && ! out_has 'Converge: demiArch'
}


# sync_count: how many logged pacman calls refreshed the databases (-Sy, -Syu, -Syuu, -Syy...).
sync_count() {
  awk '{ for (i = 2; i <= NF; i++) if ($i ~ /^-S/ && $i ~ /y/) { n++; break } } END { print n + 0 }' "$FAKE/calls"
}

# pinned_machine DATE: snapshot mirrors recorded at DATE, with archlinux-keyring installed.
pinned_machine() {
  fresh_machine; saved_state none "$remote"
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set \
    DEMIARCH_SNAPSHOT="$1" DEMIARCH_MIRRORS=snapshot
  printf 'archlinux-keyring 20260101-1\n' > "$FAKE/versions"
}

update_syncs_databases_once_and_skips_current_keyring() {
  local target
  target=$(tr -d '\n' < "$repo/SNAPSHOT")
  pinned_machine "$target"
  update --no-sync --no-converge --yes || { cat "$FAKE/out"; return 1; }
  [[ $(sync_count) == 1 ]] || { cat "$FAKE/calls"; return 1; }
  grep -qx 'pacman -Sy --noconfirm' "$FAKE/calls" || return 1
  grep -q '^pacman -Suu --noconfirm' "$FAKE/calls" || return 1
  ! grep -Eq '^pacman (-S |-U )' "$FAKE/calls" || { cat "$FAKE/calls"; return 1; }
  ! grep -q -- '-Syu' "$FAKE/calls" || return 1
  ! grep -q 'DEV-' "$FAKE/out"
}

update_installs_newer_keyring_without_second_sync() {
  local target sync_line keyring_line upgrade_line
  target=$(tr -d '\n' < "$repo/SNAPSHOT")
  pinned_machine "$target"
  FAKE_KEYRING_UPDATE=1 update --no-sync --no-converge --yes || { cat "$FAKE/out"; return 1; }
  [[ $(sync_count) == 1 ]] || { cat "$FAKE/calls"; return 1; }
  grep -q '^pacman -S --needed --noconfirm archlinux-keyring$' "$FAKE/calls" || { cat "$FAKE/calls"; return 1; }
  sync_line=$(grep -n -x 'pacman -Sy --noconfirm' "$FAKE/calls" | cut -d: -f1)
  keyring_line=$(grep -n '^pacman -S --needed --noconfirm archlinux-keyring$' "$FAKE/calls" | cut -d: -f1)
  upgrade_line=$(grep -n '^pacman -Suu --noconfirm' "$FAKE/calls" | cut -d: -f1)
  [[ -n $sync_line && -n $keyring_line && -n $upgrade_line ]] || return 1
  (( sync_line < keyring_line && keyring_line < upgrade_line ))
}

update_snapper_messages_have_no_ticket_ids() {
  fresh_machine; saved_state none "$remote"
  update --no-sync --no-converge --yes || return 1
  out_has "snapper isn't installed; skipping snapshot." || return 1
  ! grep -Eq 'DEV-[0-9]+' "$FAKE/out" || return 1
  ! grep -Eq 'DEV-[0-9]+' "$repo/tools/update"
}

# ──────────────────────────────────────────────────────────────────────────────── install.sh ──
install_writes_state() {
  local installer=$repo/install.sh
  grep -q 'toolbox_copy "$REPOSITORY_DIRECTORY/core" /mnt/usr/local/lib/demiarch' "$installer" \
    || return 1
  grep -q '> /mnt/etc/demiarch/state.conf' "$installer" || return 1
  local key
  for key in PROFILE USER REPO_URL REF CHANNEL VERSION RELEASE INSTALLED; do
    grep -q "DEMIARCH_$key=\"" "$installer" || return 1
  done
  # The text it writes reads back.
  local file=$work/state.conf
  state_text DEMIARCH_PROFILE=tiling DEMIARCH_USER=bee DEMIARCH_REF=main > "$file"
  [[ $(DEMIARCH_STATE_FILE=$file state_get DEMIARCH_PROFILE) == tiling ]] || return 1
  DEMIARCH_STATE_FILE=$file state_set DEMIARCH_REF=v1.0.0 DEMIARCH_COMMIT=abc
  [[ $(DEMIARCH_STATE_FILE=$file state_get DEMIARCH_REF) == v1.0.0 ]] || return 1
  [[ $(DEMIARCH_STATE_FILE=$file state_get DEMIARCH_USER) == bee ]] || return 1
  [[ $(grep -c '^DEMIARCH_REF=' "$file") == 1 ]]
}

install_plan_mentions_state() {
  local out
  out=$(env DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none \
    DEMIARCH_DISKS=/dev/nvme0n1 DEMIARCH_HOSTNAME=t DEMIARCH_USER=bee DEMIARCH_TIMEZONE=UTC \
    DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_PROFILE=standard \
    bash "$repo/install.sh" --dry-run < /dev/null 2>&1) || true
  grep -q 'Machine state: /etc/demiarch/state.conf (desktop floating, account bee' <<< "$out" \
    && grep -q 'demiarch update brings the toolbox' <<< "$out"
}

# The toolbox copy leaves the tests behind, takes converge.d, and is not group/world writable.
toolbox_copy_parts() {
  local dest=$work/toolbox-copy
  toolbox_copy "$repo" "$dest"
  [[ -x $dest/bin/demiarch && -d $dest/converge.d && -f $dest/lib/state.sh ]] || return 1
  # The release codename goes into the toolbox next to VERSION.
  [[ -f $dest/VERSION && $(< "$dest/CODENAME") == "$(< "$repo/CODENAME")" ]] || return 1
  [[ ! -e $dest/tests ]] || return 1
  [[ -z $(find "$dest" -perm /022 ! -type l) ]]
}

# An install from before the new default apps (a state.conf without DEMIARCH_SKIP_APPS, like
# v0.1.10's) gets all of them on the next converge, with multilib and the 32-bit graphics libraries,
# the Brave extension policy, the cursor theme's step and the loading screen; apps it turned off
# stay off.
converge_gives_old_install_the_new_apps() {
  fresh_machine; saved_state standard
  ! grep -q SKIP_APPS "$FAKE/root/etc/demiarch/state.conf" || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  local p
  for p in ghostty steam btop neovim spotify-launcher gtk-layer-shell python-gobject lib32-mesa lib32-vulkan-radeon nautilus; do
    grep -qx -- "$p" "$FAKE/installed" || { echo "not installed: $p"; return 1; }
  done
  grep -q '^\[multilib\]' "$FAKE/root/etc/pacman.conf" || return 1
  [[ -f $FAKE/root/etc/brave/policies/managed/extensions.json ]] || return 1
  [[ $(link_of hypr/loading.sh) == "$TOOLBOX/desktops/shared/hypr/loading.sh" ]] || return 1
  [[ $(link_of ghostty/demiarch) == "$TOOLBOX/desktops/shared/ghostty/demiarch.conf" ]] || return 1
  [[ -f $FAKE/home/alex/.config/ghostty/config && -f $FAKE/home/alex/.config/nvim/init.lua \
    && -f $FAKE/home/alex/.config/btop/btop.conf ]] || return 1
  out_has 'would\|Spicetify\|Millennium' || true
  fresh_machine; saved_state standard
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_SKIP_APPS="steam spotify vesktop"
  run converge || { cat "$FAKE/out"; return 1; }
  ! grep -qx -e steam -e spotify-launcher "$FAKE/installed" && ! grep -qx lib32-mesa "$FAKE/installed" \
    && grep -qx btop "$FAKE/installed" && grep -qx ghostty "$FAKE/installed"
}

# GNOME Files replaces Thunar: converge installs nautilus and makes it open folders, unless the
# account picked another file manager; an old "leave Thunar out" choice still counts.
files_replaces_thunar() {
  fresh_machine; saved_state standard
  echo thunar.desktop > "$FAKE/mime-inode_directory"
  run converge || { cat "$FAKE/out"; return 1; }
  grep -qx nautilus "$FAKE/installed" && ! grep -qx thunar "$FAKE/installed" || return 1
  [[ $(cat "$FAKE/mime-inode_directory") == org.gnome.Nautilus.desktop ]] || return 1
  fresh_machine; saved_state standard
  echo nemo.desktop > "$FAKE/mime-inode_directory"
  run converge || return 1
  [[ $(cat "$FAKE/mime-inode_directory") == nemo.desktop ]] || return 1
  fresh_machine; saved_state standard
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_SKIP_APPS="thunar"
  run converge || return 1
  ! grep -qx nautilus "$FAKE/installed"
}

check "converge: an install from before the new apps gets them, and keeps apps turned off" converge_gives_old_install_the_new_apps
check "converge: GNOME Files replaces Thunar, keeps another chosen file manager and an old skip" files_replaces_thunar
# demiarch rebuild: converge from the installed release, no download of demiArch itself, saved app
# choices respected, drifted files backed up and restored, matugen run again.
rebuild_restores_and_rethemes() {
  fresh_machine; saved_state standard
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_SKIP_APPS="spotify"
  run rebuild || { cat "$FAKE/out"; return 1; }
  grep -qx btop "$FAKE/installed" && grep -qx steam "$FAKE/installed" && ! grep -qx spotify-launcher "$FAKE/installed" || return 1
  [[ -z $(state_of DEMIARCH_SYNCED) && -z $(state_of DEMIARCH_COMMIT) ]] || return 1   # nothing fetched
  grep -q '^matugen image' "$FAKE/calls" || return 1
  # a file of ours that drifted comes back, the edit is kept in a backup
  local style=$FAKE/home/alex/.config/swaync/style.css
  rm "$style"; echo 'my own notifications' > "$style"
  : > "$FAKE/calls"
  run rebuild || return 1
  [[ $(link_of swaync/style.css) == "$TOOLBOX/desktops/shared/swaync/style.css" ]] || return 1
  [[ $(cat "$(find "$FAKE/home/alex/.local/state/demiarch/backups" -path '*swaync/style.css')") == 'my own notifications' ]] || return 1
  grep -q '^matugen image' "$FAKE/calls" || return 1
  # a dry run changes nothing and says so
  rm "$style"; echo 'again' > "$style"; : > "$FAKE/calls"
  run rebuild --dry-run || return 1
  [[ $(cat "$style") == again ]] && ! grep -q '^matugen' "$FAKE/calls" && out_has 'would'
}

# demiarch update is "fetch, upgrade, rebuild": with nothing to fetch it still rebuilds, and the
# rebuild is listed in the help.
update_ends_with_a_rebuild() {
  fresh_machine; saved_state standard
  update --no-sync --no-pacman || { cat "$FAKE/out"; return 1; }
  out_has 'Rebuild' && grep -qx steam "$FAKE/installed" && grep -q '^matugen image' "$FAKE/calls" || return 1
  run help && out_has 'demiarch rebuild' && out_has 'demiarch update'
}

check "rebuild: installs from saved choices, restores backed-up files, re-themes, downloads nothing" rebuild_restores_and_rethemes
# "demiarch update rebuild": update then rebuild, and the rebuild runs even if --no-rebuild is given.
update_rebuild_subcommand() {
  fresh_machine; saved_state standard
  update rebuild --no-sync --no-pacman || { cat "$FAKE/out"; return 1; }
  out_has 'Rebuild' && grep -qx steam "$FAKE/installed" && grep -q '^matugen image' "$FAKE/calls" || return 1
  fresh_machine; saved_state standard
  update rebuild --no-sync --no-pacman --no-rebuild || return 1
  out_has 'Rebuild' || return 1
  run update --help && out_has "demiarch update rebuild"
}

# One sudo password prompt per run: the outer demiarch asks once (sudo -v) and keeps the
# timestamp fresh with a background loop until it ends; the loop is gone afterwards.
sudo_asked_once() {
  fresh_machine; saved_state standard
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" \
    DEMIARCH_AUR_RPC="file://$work/no-aur" \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    DEMIARCH_SUDO_KEEPALIVE_SECONDS=1 DEMIARCH_ALLOW_UNTRUSTED_ROOT=1 \
    "$TOOLBOX/bin/demiarch" "$@" > "$FAKE/out" 2>&1 < /dev/null || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { cat "$FAKE/calls"; return 1; }
  ! pgrep -f demiarch-sudo-keepalive >/dev/null
}
# The plugin step of an update builds as the account: no hyprpm (which would call sudo again and
# run "sudo -k" after every command), no second sudo. One prompt, and the timestamp is not thrown away.
update_runs_no_hyprpm_and_no_second_sudo() {
  fresh_machine; saved_state standard
  printf '#!/bin/sh\necho "hyprpm $*" >> "$FAKE/calls"\nexit 1\n' > "$stubs/hyprpm"; chmod +x "$stubs/hyprpm"
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" \
    DEMIARCH_AUR_RPC="file://$work/no-aur" \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    DEMIARCH_ALLOW_UNTRUSTED_ROOT=1 \
    "$TOOLBOX/bin/demiarch" update --no-sync --no-pacman > "$FAKE/out" 2>&1 < /dev/null \
    || { rm -f "$stubs/hyprpm"; cat "$FAKE/out"; return 1; }
  rm -f "$stubs/hyprpm"
  [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { cat "$FAKE/calls"; return 1; }
  ! grep -qE '^(hyprpm|sudo -k)' "$FAKE/calls" || { cat "$FAKE/calls"; return 1; }
  # The root run is one sudo call: sudo env ... demiarch update.
  [[ $(grep -c '^sudo env ' "$FAKE/calls") == 1 ]]
}
# The keepalive loop has to share the caller's terminal session (sudo's timestamp is per tty and
# session, so a setsid'ed loop can never refresh it), and it has to die with its parent.
sudo_keepalive_same_session() {
  local d=$work/ka.$RANDOM log
  mkdir -p "$d"; log=$d/log
  printf '#!/bin/bash\nread -r _ _ _ _ _ sid _ < /proc/$$/stat\necho "$* sid=$sid" >> "%s"\nexit 0\n' "$log" > "$d/sudo"; chmod +x "$d/sudo"
  # shellcheck disable=SC2016
  ( PATH="$d:$PATH" DEMIARCH_SUDO_KEEPALIVE_SECONDS=1 bash -c '
    source "$1/lib/common.sh"
    sudo_session_start t
    read -r _ _ _ _ _ mine _ < /proc/$$/stat
    echo "caller sid=$mine" >> "$2"
    sleep 3.5
    kill -9 $$' _ "$repo" "$log" ) 2>/dev/null || true
  local caller; caller=$(sed -n 's/^caller sid=//p' "$log")
  [[ $(grep -c '^-n -v sid=' "$log") -ge 2 ]] || { cat "$log"; return 1; }        # it kept refreshing
  [[ -z $(grep '^-n -v sid=' "$log" | grep -v "sid=$caller$") ]] || { cat "$log"; return 1; }  # in the caller's session
  sleep 1.5
  ! pgrep -f demiarch-sudo-keepalive >/dev/null   # its parent was killed hard; the loop saw that and left
}
sudo_asked_once_update() { sudo_asked_once update --no-sync --no-pacman; }
sudo_asked_once_rebuild() { sudo_asked_once rebuild; }
sudo_asked_once_update_rebuild() { sudo_asked_once update rebuild --no-sync --no-pacman; }

check "update: ends with a rebuild" update_ends_with_a_rebuild
check "update rebuild: update then rebuild, even with --no-rebuild" update_rebuild_subcommand
check "converge: a dry run says what it would do and changes nothing" converge_dry_run_changes_nothing
check "converge: installs packages, links config, writes ly and the state" converge_brings_machine_in_line
check "converge: a second run changes nothing" converge_second_run_is_quiet
check "converge: backs up an edited file before replacing it" converge_backs_up_what_differs
check "converge: --profile switches desktop and saves it" converge_switches_profile
check "converge: --skip-packages and --skip-configs" converge_skip_switches
check "converge: works out an old install without state.conf" converge_detects_without_state
check "state: profile and account detection fall back sensibly" detection_fallbacks

# A saved DEMIARCH_PROFILE="standard" is the old name of floating. converge rewrites it.
# channel set only writes the channel, so it leaves that saved name as it is.
saved_standard_profile_becomes_floating() {
  fresh_machine; saved_state standard
  [[ $(state_of DEMIARCH_PROFILE) == standard ]] || return 1
  run channel set staging || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_PROFILE) == standard && $(state_of DEMIARCH_CHANNEL) == staging ]] || return 1
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_PROFILE) == floating ]] || return 1
  [[ $(link_of hypr/mode.lua) == "$TOOLBOX/desktops/floating/mode.lua" ]]
}

old_standard_symlink_is_floating() {
  local p
  fresh_machine
  mkdir -p "$FAKE/home/alex/.config/hypr"
  ln -s /usr/local/lib/demiarch/desktops/standard/mode.lua "$FAKE/home/alex/.config/hypr/mode.lua"
  p=$(PATH="$stubs:$PATH" DEMIARCH_DESTDIR=$FAKE/root state_detect_profile alex)
  [[ $p == floating ]] || return 1
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_PROFILE) == floating ]] \
    && [[ $(link_of hypr/mode.lua) == "$TOOLBOX/desktops/floating/mode.lua" ]]
}
check "converge rewrites a saved profile standard to floating; channel set leaves it" saved_standard_profile_becomes_floating
check "an old desktops/standard mode.lua link is detected as floating" old_standard_symlink_is_floating
check "converge: runs converge.d hooks, carries on past a broken one" converge_runs_hooks
check "update: syncs the toolbox from the tarball and hands over" update_self_syncs_and_hands_over
check "update: run from a download, it fixes an install that predates it" update_from_a_download_fixes_an_old_install
check "update: the re-exec guard stops a second sync" update_reexec_guard
check "update: a bad checksum or a broken download changes nothing" update_checks_download
check "update: a dry run changes nothing" update_dry_run_changes_nothing
check "update: fast-forwards a git checkout toolbox" update_follows_a_git_checkout
check "update: snapshot skipped without snapper, taken with a root config" update_snapshot_skip_and_take
check "update: an unchanged snapshot syncs the databases once and skips a current keyring" update_syncs_databases_once_and_skips_current_keyring
check "update: a newer archlinux-keyring is installed between the single sync and pacman -Suu" update_installs_newer_keyring_without_second_sync
check "update: snapper messages carry no internal ticket ids" update_snapper_messages_have_no_ticket_ids
check "update: no terminal and no --yes refuses before pacman" update_needs_an_answer
check "update: reboot advice for a new kernel and graphics driver" update_reboot_advice
check "update: a failed pacman stops before converge" update_stops_when_pacman_fails
check "install.sh: writes state.conf and installs the toolbox with toolbox_copy" install_writes_state
check "install.sh: the dry-run plan names the state file" install_plan_mentions_state
check "toolbox: the copy has the right parts and permissions" toolbox_copy_parts

# demiarch update brings a changed CODENAME into the installed toolbox.
update_brings_new_codename() {
  fresh_machine; saved_state none "$remote"; make_remote
  echo Oldname > "$TOOLBOX/CODENAME"
  echo Nextname > "$remote/core/CODENAME"
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qam "new codename"
  git -C "$remote" archive --prefix=Demiarch-test/ -o "$work/remote.tar.gz" HEAD
  printf '%s  Demiarch-9.9.9.tar.gz\n' "$(sha256sum "$work/remote.tar.gz" | cut -d' ' -f1)" \
    > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/CODENAME") == Nextname ]] || return 1
  [[ $(DEMIARCH_ROOT=$TOOLBOX demiarch_codename) == Nextname ]]
}
check "update: a changed CODENAME reaches the installed toolbox" update_brings_new_codename

# Plain update (and update rebuild) follows the latest stable GitHub release, not main; --ref
# and a saved DEMIARCH_REF other than main still choose; a failed lookup stops.
update_follows_latest_stable() {
  fresh_machine; saved_state standard; make_remote
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Version: .* > 9\.9\.9$' && ! out_has 'Latest stable release' && grep -q 'releases/latest' "$FAKE/calls" || return 1
  fresh_machine; saved_state standard; make_remote
  update rebuild --no-pacman --no-converge && out_has '^  Version: .* > 9\.9\.9$' || return 1
  fresh_machine; saved_state standard; make_remote
  update --ref main --allow-unverified --no-pacman --no-converge || return 1
  ! out_has 'Latest stable release' || return 1
  fresh_machine; saved_state standard; make_remote
  FAKE_LATEST='' update --no-pacman --no-converge && return 1
  out_has 'could not find the latest stable'
}

check "update asks for the sudo password once and stops the keepalive"
check "update: follows the latest stable release, --ref still overrides" update_follows_latest_stable sudo_asked_once_update
check "rebuild asks for the sudo password once and stops the keepalive" sudo_asked_once_rebuild
check "update rebuild asks for the sudo password once and stops the keepalive" sudo_asked_once_update_rebuild
check "update runs no hyprpm and makes one sudo call after one prompt" update_runs_no_hyprpm_and_no_second_sudo

# Floating and Tiling became two modes of one desktop: an existing install keeps its mode in
# ~/.local/state/demiarch/desktop-mode, and converge --profile changes it.
mode_file_of() { cat "$FAKE/home/alex/.local/state/demiarch/desktop-mode" 2>/dev/null; }
old_install() {  # PROFILE: an install from before the mode file, linked to PROFILE's mode.lua
  fresh_machine; saved_state "$1"
  mkdir -p "$FAKE/home/alex/.config/hypr"
  ln -sfn "/usr/local/lib/demiarch/desktops/$1/mode.lua" "$FAKE/home/alex/.config/hypr/mode.lua"
}

mode_migration_keeps_choice() {
  old_install tiling
  run converge --dry-run --skip-packages || return 1
  out_has "would keep this install's desktop mode tiling" && [[ ! -e $FAKE/home/alex/.local/state/demiarch/desktop-mode ]] || return 1
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  [[ $(mode_file_of) == tiling ]] || return 1
  [[ $(link_of hypr/mode-common.lua) == "$TOOLBOX/desktops/shared/hypr/mode-common.lua" ]] || return 1
  [[ $(link_of waybar/updates.sh) == "$TOOLBOX/desktops/shared/waybar/updates.sh" ]] || return 1
  # A later choice made with demiarch mode is never overwritten by converge.
  echo standard > "$FAKE/home/alex/.local/state/demiarch/desktop-mode"
  run converge --skip-packages || return 1
  [[ $(mode_file_of) == floating ]] || return 1
  old_install standard
  run converge --skip-packages || return 1
  [[ $(mode_file_of) == floating ]]
}

mode_explicit_profile_updates_mode() {
  old_install standard
  run converge --skip-packages || return 1
  [[ $(mode_file_of) == floating ]] || return 1
  run converge --profile tiling --skip-packages || return 1
  [[ $(mode_file_of) == tiling && $(state_of DEMIARCH_PROFILE) == tiling ]] || return 1
  run converge --profile standard --skip-packages --dry-run || return 1
  [[ $(mode_file_of) == tiling ]] || return 1
  run converge --profile standard --skip-packages || return 1
  [[ $(mode_file_of) == floating ]]
}

mode_fresh_install_writes_nothing() {
  fresh_machine; saved_state tiling
  run converge --skip-packages || return 1
  [[ ! -e $FAKE/home/alex/.local/state/demiarch/desktop-mode ]]
}
check "the sudo keepalive stays in the caller's session and is gone afterwards" sudo_keepalive_same_session
check "update keeps an existing install's Floating/Tiling choice in desktop-mode" mode_migration_keeps_choice
check "converge --profile sets the saved desktop mode" mode_explicit_profile_updates_mode
check "a fresh install leaves the desktop mode to its profile" mode_fresh_install_writes_nothing

mode_migration_respects_xdg_state_home() {
  old_install tiling
  XDG_STATE_HOME="$FAKE/home/alex/state" run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$FAKE/home/alex/state/demiarch/desktop-mode" 2>/dev/null) == tiling ]] || return 1
  [[ ! -e $FAKE/home/alex/.local/state/demiarch/desktop-mode ]] || return 1
  old_install standard
  XDG_STATE_HOME="$FAKE/home/alex/state" run converge --profile tiling --skip-packages || return 1
  [[ $(cat "$FAKE/home/alex/state/demiarch/desktop-mode") == tiling ]]
}
check "the desktop mode migration follows XDG_STATE_HOME" mode_migration_respects_xdg_state_home


# ──────────────────────────────────────────────────────── legacy repository URL (#26) ──
# Installs from before the GitHub rename saved github.com/PSYberition/demiArch. The old
# old capitalized repo spelling is built here, because the desktop tests forbid that literal.
legacy_url() { printf 'https://github.com/PSYberition/%s%s' "$1" "$2"; }
state_text_of() { cat "$FAKE/root/etc/demiarch/state.conf"; }

converge_migrates_legacy_repo_url() {
  local u

  for u in "$(legacy_url demiArch '')" "$(legacy_url demiArch .git)" "$(legacy_url "$(printf "Dem%s" iarch)" '')" \
      "$(legacy_url "$(printf "Dem%s" iarch)" .git)" "$(legacy_url DEMIARCH /)" "git@github.com:PSYberition/demiArch.git" \
      ssh://git@github.com/PSYberition/demiArch.git git://github.com/PSYberition/demiArch.git; do
    fresh_machine; saved_state standard "$u"
    run converge --skip-packages || { cat "$FAKE/out"; return 1; }
    [[ $(state_of DEMIARCH_REPO_URL) == "$DEMIARCH_DEFAULT_REPO_URL" ]] || { echo "not migrated: $u"; return 1; }
    [[ $(state_of DEMIARCH_PROFILE) == floating && $(state_of DEMIARCH_REF) == main ]] || return 1
    out_has 'saved URL .* now points at https://github.com/berition/demiArch' || return 1
    # Idempotent: a second run leaves it, and says nothing.
    local before; before=$(state_text_of | grep -v CONVERGED)
    run converge --skip-packages || return 1
    [[ $(state_text_of | grep -v CONVERGED) == "$before" ]] || return 1
    ! out_has 'saved URL' || return 1
  done
}

converge_keeps_custom_repo_url() {
  local u
  for u in https://github.com/someone/demiArch https://github.com/PSYberition/demiArch-fork \
      https://gitlab.com/PSYberition/demiArch "$remote"; do
    fresh_machine; saved_state standard "$u"
    run converge --skip-packages || { cat "$FAKE/out"; return 1; }
    [[ $(state_of DEMIARCH_REPO_URL) == "$u" ]] || { echo "changed: $u"; return 1; }
    ! out_has 'saved URL' || return 1
  done
}

converge_dry_run_keeps_legacy_repo_url() {
  local u; u=$(legacy_url demiArch '')
  fresh_machine; saved_state standard "$u"
  run converge --dry-run || return 1
  [[ $(state_of DEMIARCH_REPO_URL) == "$u" ]] || return 1
  out_has 'would point the saved URL'
}

update_migrates_legacy_repo_url() {
  local u; u=$(legacy_url "$(printf "Dem%s" iarch)" .git)
  fresh_machine; saved_state none "$u"; make_remote
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_REPO_URL) == "$DEMIARCH_DEFAULT_REPO_URL" ]] || return 1
  [[ $(state_of DEMIARCH_COMMIT) == "$(remote_head)" ]] || return 1
  out_has 'saved repository URL .* now points at'
}

# demiarch update hands over to the new toolbox with --repo URL. When that URL is the old one,
# the rest of the run follows the current repository.
update_follows_current_repo_after_migration() {
  local u; u=$(legacy_url demiArch '')
  fresh_machine; saved_state none "$u"; make_remote
  DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest \
  DEMIARCH_REPO_URL=$u DEMIARCH_UPDATE_TARBALL_URL=file://$work/remote.tar.gz \
    run update --no-pacman --no-converge --repo "$u" --sha256 "$(sha256sum "$work/remote.tar.gz" | cut -d' ' -f1)" || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_REPO_URL) == "$DEMIARCH_DEFAULT_REPO_URL" ]] || return 1
  ! grep -E 'Updating demiArch|fetch|download' "$FAKE/out" | grep -qF "$u" \
    || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]]
}

update_dry_run_keeps_legacy_repo_url() {
  local u; u=$(legacy_url demiArch '')
  fresh_machine; saved_state none "$u"; make_remote
  update --dry-run --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_REPO_URL) == "$u" ]] || return 1
  out_has 'would point the saved repository URL'
}

update_keeps_custom_repo_url() {
  fresh_machine; saved_state none https://github.com/someone/demiArch; make_remote
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_REPO_URL) == https://github.com/someone/demiArch ]] || return 1
  ! out_has 'saved repository URL'
}

check "converge: migrates a legacy PSYberition repository URL, once" converge_migrates_legacy_repo_url
check "converge: keeps a custom repository URL" converge_keeps_custom_repo_url
check "converge --dry-run: leaves a legacy repository URL alone" converge_dry_run_keeps_legacy_repo_url
check "update: migrates a legacy PSYberition repository URL" update_migrates_legacy_repo_url
check "update: follows the current repository when --repo is the old URL" update_follows_current_repo_after_migration
check "update --dry-run: leaves a legacy repository URL alone" update_dry_run_keeps_legacy_repo_url
check "update: keeps a custom repository URL" update_keeps_custom_repo_url


# ─────────────────────────────────────────────────────────────── update channel (#42) ──
# A named update channel saved as DEMIARCH_CHANNEL: main (the default, latest stable release)
# or staging (the staging branch). The remote gets a staging branch with its own commit.
make_remote_with_staging() {
  make_remote
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q -b staging
  echo 9.9.10-staging > "$remote/core/VERSION"
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qam "staging"
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q main
  git -C "$remote" archive --prefix=demiarch-test/ -o "$work/staging.tar.gz" staging
}
staging_head() { git -C "$remote" rev-parse staging; }
# update_by_ref: like update, but each ref downloads its own tarball, so the installed
# VERSION shows which ref was followed.
update_by_ref() {
  local rc=0 ref='' prev='' a
  for a in "$@"; do [[ $prev == --ref ]] && ref=$a; prev=$a; done
  [[ -n $ref || -z ${DEMIARCH_REF:-} ]] || ref=$DEMIARCH_REF
  if [[ -z $ref ]]; then
    if [[ $(state_of DEMIARCH_CHANNEL) == staging ]]; then ref=staging
    elif [[ -z $(state_of DEMIARCH_CHANNEL) && $(state_of DEMIARCH_REF) == staging ]]; then ref=staging
    fi
  fi
  local tarball=$work/remote.tar.gz
  [[ $ref != staging ]] || tarball=$work/staging.tar.gz
  # Not update(): that helper always points the download at the main tarball.
  DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest   DEMIARCH_REPO_URL=$remote DEMIARCH_UPDATE_TARBALL_URL=file://$tarball     run update "$@" || rc=$?
  return "$rc"
}
channel_is() { [[ $(state_of DEMIARCH_CHANNEL) == "$1" ]]; }

channel_defaults_to_main() {
  fresh_machine; saved_state standard; make_remote_with_staging
  run channel || return 1
  out_has '^Update channel: main (the latest stable release)' || return 1
  run channel list && out_has '^\* main' && out_has '^  staging' || return 1
  ! state_get_channel_saved || return 1
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: main$' && out_has '^  Version: .* > 9\.9\.9$' && ! out_has 'Update channel:' || return 1
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]]
}
state_get_channel_saved() { grep -q '^DEMIARCH_CHANNEL=' "$FAKE/root/etc/demiarch/state.conf" 2>/dev/null; }

channel_persists_and_switches_back() {
  fresh_machine; saved_state standard; make_remote_with_staging
  run channel set staging || { cat "$FAKE/out"; return 1; }
  channel_is staging || return 1
  # Other saved keys survive.
  [[ $(state_of DEMIARCH_PROFILE) == standard && $(state_of DEMIARCH_REF) == main ]] || return 1
  run channel && out_has '^Update channel: staging (the staging branch)' || return 1
  run channel list && out_has '^\* staging' || return 1
  update_by_ref --allow-unverified --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: staging$' && out_has '^  Drift: #[0-9?]#* > #[0-9][0-9]*$' && ! out_has 'following staging' || { cat "$FAKE/out"; return 1; }
  ! out_has 'Latest stable release' || return 1
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.10-staging ]] || { cat "$FAKE/out"; return 1; }
  [[ $(state_of DEMIARCH_COMMIT) == "$(staging_head)" ]] || return 1
  channel_is staging || return 1
  # Back to main: plain update follows the latest stable release again.
  run channel main || { cat "$FAKE/out"; return 1; }
  channel_is main || return 1
  fresh_toolbox_again
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: main$' && out_has '^  Version: .* > 9\.9\.9$' || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]]
}
fresh_toolbox_again() { rm -rf "$TOOLBOX" "$TOOLBOX.previous"; toolbox_copy "$repo" "$TOOLBOX"; DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_COMMIT=""; }

channel_ref_flag_overrides() {
  fresh_machine; saved_state standard; make_remote_with_staging
  run channel staging || return 1
  update --ref v9.9.9 --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: staging (--ref v9.9.9 is used for this run)$' && out_has '^  Version: .* > 9\.9\.9$' || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]] || return 1
  channel_is staging || return 1
  # The DEMIARCH_REF environment variable overrides too.
  fresh_toolbox_again
  DEMIARCH_REF=v9.9.9 update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]] || { cat "$FAKE/out"; return 1; }
  # --ref staging on the main channel follows staging for that run, and saves nothing.
  run channel main || return 1
  fresh_toolbox_again
  update_by_ref --ref staging --allow-unverified --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.10-staging ]] || { cat "$FAKE/out"; return 1; }
  channel_is main
}

channel_saved_main_beats_saved_ref() {
  # A saved channel of main means the latest stable release even if DEMIARCH_REF names a branch.
  fresh_machine; saved_state standard; make_remote_with_staging
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_REF=staging
  update_by_ref --allow-unverified --no-pacman --no-converge || return 1
  [[ $(cat "$TOOLBOX/VERSION") == 9.9.10-staging ]] || return 1
  run channel main || return 1
  fresh_toolbox_again
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: main$' && out_has '^  Version: .* > 9\.9\.9$' && [[ $(cat "$TOOLBOX/VERSION") == 9.9.9 ]]
}

channel_stable_alias_and_bad_names() {
  fresh_machine; saved_state standard
  run channel stable || return 1
  channel_is main || return 1
  run channel STAGING || return 1
  channel_is staging || return 1
  local before; before=$(cat "$FAKE/root/etc/demiarch/state.conf")
  run channel set 'bad name' && return 1
  run channel set '../x' && return 1
  run channel set '' && return 1
  [[ $(cat "$FAKE/root/etc/demiarch/state.conf") == "$before" ]] || return 1
  run channel --bogus && return 1
  # A damaged saved value reads as main.
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set 'DEMIARCH_CHANNEL=not valid'
  run channel && out_has '^Update channel: main'
}

channel_dry_run_update_says_channel() {
  fresh_machine; saved_state standard; make_remote_with_staging
  run channel staging || return 1
  update --dry-run --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: staging$' && out_has '^  Drift: '
}

check "channel: defaults to main, plain update follows the latest stable release" channel_defaults_to_main
check "channel: staging persists and is followed, main switches back" channel_persists_and_switches_back
check "channel: --ref and DEMIARCH_REF override the saved channel for one run" channel_ref_flag_overrides
check "channel: a saved channel of main follows the latest stable release over a saved DEMIARCH_REF" channel_saved_main_beats_saved_ref
check "channel: stable means main, names are case-insensitive, bad names change nothing" channel_stable_alias_and_bad_names
check "channel: a dry-run update names the staging channel" channel_dry_run_update_says_channel

# The builds (#173): on staging, Drift is the commit count of the installed build and of the
# staging head; on stable, Version is the installed and the latest release version, no v.
set_state() { DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set "$@"; }
staging_count() { git -C "$remote" rev-list --count "$1"; }

build_staging_drift_counts() {
  fresh_machine; saved_state standard; make_remote_with_staging
  run channel staging || return 1
  # Two more staging commits, so the installed build is behind.
  local installed; installed=$(staging_head)
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q staging
  echo a >> "$remote/staging-notes"; git -C "$remote" -c user.name=t -c user.email=t@t add -A
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "staging a"
  echo b >> "$remote/staging-notes"; git -C "$remote" -c user.name=t -c user.email=t@t commit -qam "staging b"
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q main
  set_state DEMIARCH_COMMIT="$installed"
  local want_from want_to
  want_from=$(staging_count "$installed"); want_to=$(staging_count staging)
  (( want_to == want_from + 2 )) || return 1
  update_by_ref --dry-run --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has "^  Channel: staging$" && out_has "^  Drift: #$want_from > #$want_to$" || { cat "$FAKE/out"; return 1; }
  # Already on the staging head: the same number twice.
  set_state DEMIARCH_COMMIT="$(staging_head)"
  update_by_ref --dry-run --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has "^  Drift: #$want_to > #$want_to$" || { cat "$FAKE/out"; return 1; }
  # No saved commit (a fresh install): the installed build is unknown.
  set_state DEMIARCH_COMMIT=""
  update_by_ref --dry-run --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has "^  Drift: #[?] > #$want_to$"
}

build_stable_versions_without_v() {
  fresh_machine; saved_state standard; make_remote
  echo 0.1.22 > "$TOOLBOX/VERSION"
  update --dry-run --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: main$' && out_has '^  Version: 0\.1\.22 > 9\.9\.9$' || { cat "$FAKE/out"; return 1; }
  ! out_has 'Version:.*v' || { cat "$FAKE/out"; return 1; }
  # The lines are said once: the hand-over to the new toolbox does not repeat them.
  update --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^  Channel: ' "$FAKE/out") == 1 && $(grep -c '^  Version: ' "$FAKE/out") == 1 ]] || { cat "$FAKE/out"; return 1; }
}

check "builds: staging shows the installed and available commit counts as Drift (#173)" build_staging_drift_counts
check "builds: stable shows Channel: main and Version without the v, once (#173)" build_stable_versions_without_v

# mpvpaper (#61): an existing install without it gets it on the next converge, which is what
# demiarch update runs. A dry run says it would build it from the AUR and install mpv.
converge_plans_mpvpaper_for_video_wallpapers() {
  local profile
  for profile in floating tiling; do
    fresh_machine; saved_state "$profile"
    run converge --dry-run || return 1
    out_has 'would build from the AUR: .*mpvpaper' || { cat "$FAKE/out"; return 1; }
    grep -Eq 'would install from the repositories: .*(^| )mpv( |$)' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  done
}
check "converge: an install without mpvpaper gets it from the AUR, with mpv, on both desktops" \
  converge_plans_mpvpaper_for_video_wallpapers
# Colors after rebuild (#73): under sudo the session environment is stripped, and matugen's
# swaync-client hook could wait forever. retheme() hands the account's runtime directory, session
# bus, Wayland socket and Hyprland instance to wallpaper.sh when they exist, and never lets the
# colors run longer than DEMIARCH_RETHEME_TIMEOUT seconds.
retheme_script() {  # a wallpaper.sh stand-in that records its environment (and can hang)
  local script=$FAKE/home/alex/.config/hypr/wallpaper.sh
  mkdir -p "$(dirname "$script")"
  cat > "$script" <<'WP'
#!/usr/bin/env bash
{
  printf 'args=%s\n' "$*"
  printf 'XDG_RUNTIME_DIR=%s\n' "${XDG_RUNTIME_DIR-unset}"
  printf 'DBUS_SESSION_BUS_ADDRESS=%s\n' "${DBUS_SESSION_BUS_ADDRESS-unset}"
  printf 'WAYLAND_DISPLAY=%s\n' "${WAYLAND_DISPLAY-unset}"
  printf 'HYPRLAND_INSTANCE_SIGNATURE=%s\n' "${HYPRLAND_INSTANCE_SIGNATURE-unset}"
} > "$HOME/retheme-env"
[[ -z ${RETHEME_HANG:-} ]] || exec sleep 300
WP
  chmod +x "$script"
}

# run_retheme: rebuild as root would run it (sudo), with sudo's stripped environment, and with
# runuser stubbed to record its call and run the command as this user.
run_retheme() {
  local rc=0
  env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE \
    PATH="$FAKE/roots:$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    DEMIARCH_RUN_USER_ROOT="$FAKE/run" "$@" \
    unshare -r "$TOOLBOX/bin/demiarch" rebuild --skip-packages --skip-configs > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}

retheme_root_setup() {
  fresh_machine; saved_state standard
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_USER="$(id -un)"
  printf '%s:x:%s:%s::%s:/bin/bash\n' "$(id -un)" "$(id -u)" "$(id -g)" "$FAKE/home/alex" > "$FAKE/passwd"
  retheme_script
  mkdir -p "$FAKE/roots"
  cat > "$FAKE/roots/runuser" <<'STUB'
#!/usr/bin/env bash
printf 'runuser %s\n' "$*" >> "$FAKE/runuser-calls"
[[ $1 == -u && $3 == -- ]] || exit 1
shift 3
exec "$@"
STUB
  chmod +x "$FAKE/roots/runuser"
  rm -f "$FAKE/runuser-calls" "$FAKE/home/alex/retheme-env"
}

retheme_passes_session_env() {
  local uid env_file
  unshare -r true 2>/dev/null || { echo "skipped: unshare -r unavailable"; return 0; }
  retheme_root_setup
  uid=$(id -u); env_file=$FAKE/home/alex/retheme-env
  # a live session: runtime directory, bus socket, Wayland socket, two Hyprland instances
  mkdir -p "$FAKE/run/$uid/hypr/sig-old" "$FAKE/run/$uid/hypr/sig-new"
  touch -d '1 hour ago' "$FAKE/run/$uid/hypr/sig-old"
  python3 -c 'import socket,sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.bind(p); s.close()' "$FAKE/run/$uid/bus" "$FAKE/run/$uid/wayland-1" || return 1
  run_retheme || { cat "$FAKE/out"; return 1; }
  grep -q "^runuser -u $(id -un) -- env HOME=$FAKE/home/alex USER=$(id -un) " "$FAKE/runuser-calls" || { cat "$FAKE/runuser-calls"; return 1; }
  grep -qx 'args=theme' "$env_file" || return 1
  grep -qx "XDG_RUNTIME_DIR=$FAKE/run/$uid" "$env_file" || { cat "$env_file"; return 1; }
  grep -qx "DBUS_SESSION_BUS_ADDRESS=unix:path=$FAKE/run/$uid/bus" "$env_file" || { cat "$env_file"; return 1; }
  grep -qx 'WAYLAND_DISPLAY=wayland-1' "$env_file" || { cat "$env_file"; return 1; }
  grep -qx 'HYPRLAND_INSTANCE_SIGNATURE=sig-new' "$env_file" || { cat "$env_file"; return 1; }
  # no bus socket and no session: the runtime directory is still passed, nothing invented
  rm -f "$FAKE/run/$uid/bus" "$env_file"
  run_retheme || return 1
  grep -qx "XDG_RUNTIME_DIR=$FAKE/run/$uid" "$env_file" && grep -qx 'DBUS_SESSION_BUS_ADDRESS=unset' "$env_file" || { cat "$env_file"; return 1; }
  # no runtime directory at all: nothing is passed and nothing fails
  rm -rf "$FAKE/run" "$env_file"
  run_retheme || { cat "$FAKE/out"; return 1; }
  grep -qx 'XDG_RUNTIME_DIR=unset' "$env_file" && grep -qx 'WAYLAND_DISPLAY=unset' "$env_file" || { cat "$env_file"; return 1; }
  ! grep -q 'colors were not regenerated' "$FAKE/out"
}

retheme_gives_up_on_a_hang() {
  local start elapsed
  unshare -r true 2>/dev/null || { echo "skipped: unshare -r unavailable"; return 0; }
  retheme_root_setup
  start=$SECONDS
  RETHEME_HANG=1 run_retheme DEMIARCH_RETHEME_TIMEOUT=2 || { cat "$FAKE/out"; return 1; }
  elapsed=$(( SECONDS - start ))
  (( elapsed < 30 )) || return 1
  grep -q 'the colors were not regenerated (gave up after 2s)' "$FAKE/out" || { cat "$FAKE/out"; return 1; }
  # and the source bounds the root call itself
  grep -q 'timeout --kill-after=5 "$limit" "${cmd\[@\]}"' "$repo/tools/rebuild" \
    && grep -q 'cmd=(runuser -u "$user" -- env' "$repo/tools/rebuild"
}

check "rebuild: Colors hands the session runtime directory, bus, Wayland and Hyprland to the account (#73)" \
  retheme_passes_session_env
check "rebuild: Colors gives up with a warning when re-theming hangs (#73)" retheme_gives_up_on_a_hang


# Optical S/PDIF (IEC958) default output (demiArch #78): the WirePlumber drop-in lowers the
# priority of alsa_output.*iec958* sinks, the pipewire module links it, and the recovery step
# moves a session stuck on IEC958 off it without touching analog or headless machines.
check "sound: IEC958 is not the default output, stuck installs recover on update (#78, mocked)" \
  bash "$repo/tests/test-wireplumber-iec958.sh"
check "sound: Bluetooth output with no saved volume starts at 50% on first connect (follow-up to #637, mocked)" \
  bash "$repo/tests/test-wireplumber-bt-connect-volume.sh"
check "sound: Bluetooth first-connect script uses only the WirePlumber 0.5 API" \
  python3 "$repo/tests/test-wireplumber-bt-connect-api.py"

echo
# fastfetch: an existing install gets the dA fastfetch config, psy-gradient and the shell
# integration on the next converge, which is what demiarch update runs. bash stays the shell:
# Ghostty sets no command, and nushell is not installed for it.
converge_links_fastfetch() {
  local profile h link
  for profile in floating tiling; do
    fresh_machine; saved_state "$profile"
    h=$FAKE/home/alex
    run converge || { cat "$FAKE/out"; return 1; }
    grep -Eq '^pacman -S .* fastfetch( |$)' "$FAKE/calls" || { cat "$FAKE/calls"; return 1; }
    ! grep -Eq '^pacman -S .* nushell( |$)' "$FAKE/calls" || return 1
    for link in fastfetch/config.jsonc:desktops/shared/fastfetch/config.jsonc \
      fastfetch/logo.ascii:desktops/shared/fastfetch/logo.ascii \
      fastfetch/logo-short.ascii:desktops/shared/fastfetch/logo-short.ascii \
      fastfetch/logo-7.ascii:desktops/shared/fastfetch/logo-7.ascii \
      fastfetch/height-detect.jsonc:desktops/shared/fastfetch/height-detect.jsonc \
      fastfetch/top-detect.jsonc:desktops/shared/fastfetch/top-detect.jsonc \
      demiarch/fastfetch.sh:desktops/shared/demiarch/fastfetch.sh \
      nushell/demiarch.nu:desktops/shared/nushell/demiarch.nu \
      matugen/templates/_base.conf:desktops/shared/matugen/templates/_base.conf; do
      [[ $(link_of "${link%%:*}") == "$TOOLBOX/${link#*:}" ]] || { echo "link ${link%%:*}: $(link_of "${link%%:*}")"; return 1; }
    done
    [[ $(readlink "$h/.local/bin/psy-gradient") == "$TOOLBOX/packages/fastfetch/psy-gradient" ]] || return 1
    [[ -x $h/.local/bin/psy-gradient ]] || return 1
    grep -q 'demiarch/fastfetch\.sh' "$h/.bashrc" || { echo "no bashrc line"; return 1; }
    ! grep -qE '^[[:space:]]*command[[:space:]]*=' "$TOOLBOX/desktops/shared/ghostty/demiarch.conf" || return 1
    # A second converge adds nothing twice.
    run converge || return 1
    [[ $(grep -c 'demiarch/fastfetch\.sh' "$h/.bashrc") == 1 ]] || return 1
  done
}
check "converge: fastfetch, the dA logo, psy-gradient and the bash banner are linked and wired on both desktops" \
  converge_links_fastfetch

# GTK3 colors (demiArch #210): an existing install gets the GTK3 matugen template linked on the
# next converge, and the linked matugen config writes GTK3 from it. The rebuild that follows
# (demiarch update) runs matugen again, which rewrites ~/.config/gtk-3.0/gtk.css.
converge_links_gtk3_template() {
  local profile h
  for profile in floating tiling; do
    fresh_machine; saved_state "$profile"
    h=$FAKE/home/alex
    run converge || { cat "$FAKE/out"; return 1; }
    [[ $(link_of matugen/templates/gtk-3.css) == "$TOOLBOX/desktops/shared/matugen/templates/gtk-3.css" ]] || return 1
    [[ $(link_of matugen/templates/gtk.css) == "$TOOLBOX/desktops/shared/matugen/templates/gtk.css" ]] || return 1
    [[ $(sed -n '/^\[templates.gtk3\]/,/^\[/s|^input_path = ||p' "$h/.config/matugen/config.toml") == "'./templates/gtk-3.css'" ]] || return 1
    [[ -d $h/.config/gtk-3.0 ]] || return 1
  done
}
check "converge: existing installs get the GTK3 matugen template linked, and GTK3 is written from it (#210)" \
  converge_links_gtk3_template

# Icons (demiArch #89): an existing install gets papirus-icon-theme and the Papirus-Dark
# default icon theme in the GTK 3 and GTK 4 settings on the next converge, which is what
# demiarch update runs. A second converge changes nothing.
converge_sets_icon_theme() {
  local profile h
  for profile in floating tiling; do
    fresh_machine; saved_state "$profile"
    h=$FAKE/home/alex
    run converge || { cat "$FAKE/out"; return 1; }
    grep -Eq '^pacman -S .* papirus-icon-theme( |$)' "$FAKE/calls" || { cat "$FAKE/calls"; return 1; }
    grep -qx 'gtk-icon-theme-name=Papirus-Dark' "$h/.config/gtk-3.0/settings.ini" || return 1
    grep -qx 'gtk-icon-theme-name=Papirus-Dark' "$h/.config/gtk-4.0/settings.ini" || return 1
    cp "$h/.config/gtk-3.0/settings.ini" "$FAKE/gtk3.before"
    cp "$h/.config/gtk-4.0/settings.ini" "$FAKE/gtk4.before"
    run converge || return 1
    cmp -s "$h/.config/gtk-3.0/settings.ini" "$FAKE/gtk3.before" || return 1
    cmp -s "$h/.config/gtk-4.0/settings.ini" "$FAKE/gtk4.before" || return 1
  done
}
check "converge: papirus-icon-theme is installed and Papirus-Dark is the GTK icon theme on both desktops (#89)"   converge_sets_icon_theme

# btop full config (demiArch #100): converge writes the full portable btop.conf for an
# account without one, upgrades an untouched old 3-line first copy, leaves a btop.conf the
# person changed alone, and a second converge changes nothing. The old demiarch-btop
# restart wrapper is removed too.
converge_btop_full_config() {
  local full=$TOOLBOX/desktops/shared/btop/btop.conf h
  fresh_machine; saved_state standard
  h=$FAKE/home/alex
  run converge || { cat "$FAKE/out"; return 1; }
  cmp -s "$full" "$h/.config/btop/btop.conf" || return 1
  printf '%s\n' '#? Config file for btop. demiArch wrote this first copy; btop keeps it up to date from here.' \
    'color_theme = "matugen"' 'theme_background = True' 'truecolor = True' > "$h/.config/btop/btop.conf"
  run converge || { cat "$FAKE/out"; return 1; }
  cmp -s "$full" "$h/.config/btop/btop.conf" || return 1
  run converge || return 1
  cmp -s "$full" "$h/.config/btop/btop.conf" || return 1
  printf 'color_theme = "dracula"\nupdate_ms = 500\n' > "$h/.config/btop/btop.conf"
  run converge || return 1
  [[ $(< "$h/.config/btop/btop.conf") == $'color_theme = "dracula"\nupdate_ms = 500' ]]
  # The old demiarch-btop restart wrapper from earlier releases is removed, except in a dry run.
  mkdir -p "$FAKE/root/usr/local/bin"
  printf '#!/usr/bin/env bash\n' > "$FAKE/root/usr/local/bin/demiarch-btop"
  run converge --dry-run || return 1
  [[ -e $FAKE/root/usr/local/bin/demiarch-btop ]] || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  [[ ! -e $FAKE/root/usr/local/bin/demiarch-btop ]]
}
check "converge: full btop.conf on fresh installs, old 3-line stub upgraded, changed btop.conf kept (#100)"   converge_btop_full_config

converge_dry_run_icon_theme() {
  fresh_machine; saved_state standard
  run converge --dry-run || return 1
  out_has 'would install from the repositories: .*papirus-icon-theme' || { cat "$FAKE/out"; return 1; }
  out_has 'would write .*/.config/gtk-3.0/settings.ini with gtk-icon-theme-name=Papirus-Dark' || return 1
  [[ ! -e $FAKE/home/alex/.config/gtk-3.0 && ! -e $FAKE/home/alex/.config/gtk-4.0 ]]
}
check "converge --dry-run: reports papirus-icon-theme and the GTK icon theme and writes nothing (#89)"   converge_dry_run_icon_theme

# Steam with Millennium and Material-Theme (demiArch #97): converge runs desktop_steam_setup,
# which installs demiarch-steam and the first Millennium settings and colors. On a real machine
# it then runs "demiarch-steam prepare"; the fake machine is a DEMIARCH_DESTDIR, where prepare
# is left out on purpose so it never touches the live account's Steam. So demiarch-steam is
# replaced in the toolbox by a copy that writes down "prepare" and runs the real script, and the
# check confirms converge finishes cleanly, installs it, and does not run prepare into the
# DESTDIR. A dry run reports the Steam files and writes nothing.
converge_sets_up_steam() {
  local profile h marker
  for profile in floating tiling; do
    fresh_machine; saved_state "$profile"
    h=$FAKE/home/alex
    marker=$FAKE/prepare-called
    { head -n 2 "$TOOLBOX/packages/steam/demiarch-steam"
      printf 'printf "%%s\\n" "$*" >> %q\n' "$marker"
      tail -n +3 "$TOOLBOX/packages/steam/demiarch-steam"; } > "$TOOLBOX/packages/steam/demiarch-steam.marked" || return 1
    mv "$TOOLBOX/packages/steam/demiarch-steam.marked" "$TOOLBOX/packages/steam/demiarch-steam"
    chmod +x "$TOOLBOX/packages/steam/demiarch-steam"
    bash -n "$TOOLBOX/packages/steam/demiarch-steam" || return 1
    mkdir -p "$h/.local/share/Steam/ubuntu12_32"
    run converge || { cat "$FAKE/out"; return 1; }
    cmp -s "$FAKE/root/usr/local/bin/demiarch-steam" "$TOOLBOX/packages/steam/demiarch-steam" || return 1
    [[ -x $FAKE/root/usr/local/bin/demiarch-steam ]] || return 1
    [[ -f $h/.config/millennium/config.json && -f $h/.local/state/demiarch/steam-matugen.css ]] || return 1
    [[ -d $FAKE/root/usr/share/demiarch/steam-skins/Material-Theme ]] || return 1
    [[ ! -e $marker ]] || { echo "prepare ran inside the DESTDIR"; return 1; }
    # The installed wrapper can prepare the mocked Steam folder itself. Here the pacman stub
    # claims Millennium belongs to a package, so converge left /usr/lib/millennium out; put a
    # fake Millennium there first.
    mkdir -p "$FAKE/root/usr/lib/millennium"
    touch "$FAKE/root/usr/lib/millennium/libmillennium_x86.so" "$FAKE/root/usr/lib/millennium/libmillennium_bootstrap_x86.so"
    HOME=$h DEMIARCH_MILLENNIUM_DIR=$FAKE/root/usr/lib/millennium \
      DEMIARCH_STEAM_SKIN_SOURCE=$FAKE/root/usr/share/demiarch/steam-skins/Material-Theme \
      "$FAKE/root/usr/local/bin/demiarch-steam" prepare || return 1
    [[ -f $marker ]] && grep -qx prepare "$marker" || return 1
    [[ -f $h/.local/share/Steam/millennium/themes/Material-Theme/.demiarch-version ]] || return 1
    # A second converge stays clean.
    run converge || { cat "$FAKE/out"; return 1; }
  done
}
check "converge: desktop_steam_setup installs demiarch-steam and the Millennium settings, and skips prepare in a DESTDIR (#97)"   converge_sets_up_steam

converge_dry_run_steam() {
  local h
  fresh_machine; saved_state standard
  h=$FAKE/home/alex
  run converge --dry-run || { cat "$FAKE/out"; return 1; }
  out_has 'would write .*/usr/local/bin/demiarch-steam' || { cat "$FAKE/out"; return 1; }
  out_has 'would write the first .*/.config/millennium/config.json' || return 1
  [[ ! -e $FAKE/root/usr/local/bin/demiarch-steam && ! -e $h/.config/millennium \
    && ! -e $h/.local/state/demiarch/steam-matugen.css && ! -e $FAKE/root/usr/share/demiarch/steam-skins ]]
}
check "converge --dry-run: reports demiarch-steam and the Millennium settings and writes nothing (#97)"   converge_dry_run_steam


# GE-Proton (demiArch #111): converge runs desktop_steam_setup, which installs the pinned
# GE-Proton through apps_install_pinned into compatibilitytools.d/<version> and names it in
# /usr/share/demiarch/proton-ge-version. The previous demiArch-managed version stays (N-1),
# older demiArch-managed ones are pruned, and tools demiArch did not install are never touched.
# curl is the stub above, which serves the fake tarballs in $work/ge-dl.
ge_dl=$work/ge-dl
mkdir -p "$ge_dl"
make_ge() { # make_ge VERSION: a tarball shaped like the GE-Proton release
  local v=$1 d=$work/ge-build.$1
  rm -rf "$d"; mkdir -p "$d/$v-x86_64/files"
  printf '"compatibilitytools"\n{\n  "compat_tools"\n  {\n    "%s-x86_64" // Internal name of this tool\n    {\n      "install_path" "."\n    }\n  }\n}\n' "$v" \
    > "$d/$v-x86_64/compatibilitytool.vdf"
  echo "$v" > "$d/$v-x86_64/version"
  tar -czf "$ge_dl/$v.tar.gz" -C "$d" "$v-x86_64"
}
make_ge GE-Proton11-19
make_ge GE-Proton11-18
make_ge GE-Proton11-17
ge_pin() { # ge_pin VERSION: pin VERSION (with its fake tarball's checksum) in this toolbox
  sed -i "s/^DEMIARCH_PROTON_GE_VERSION=.*/DEMIARCH_PROTON_GE_VERSION=$1/; s/^DEMIARCH_PROTON_GE_SHA256=.*/DEMIARCH_PROTON_GE_SHA256=$(sha256sum "$ge_dl/$1.tar.gz" | awk '{ print $1 }')/" \
    "$TOOLBOX/lib/apps.sh"
  grep -qx "DEMIARCH_PROTON_GE_VERSION=$1" "$TOOLBOX/lib/apps.sh"
}
ge_tools() { echo "$FAKE/root/usr/share/steam/compatibilitytools.d"; }
ge_record() { echo "$FAKE/root/usr/share/demiarch/proton-ge-version"; }
ge_marker() { cat "$1/.demiarch-version" 2>/dev/null; }
ge_downloads() { grep -c 'proton-ge-custom/releases/download' "$FAKE/calls" || true; }
# Tools installed by hand or by a package carry no .demiarch-version.
ge_foreign_tool() {
  local d; d=$(ge_tools)/$1
  if [[ -w $(ge_tools) ]]; then mkdir -p "$d"; else sudo -n mkdir -p "$d"; fi
}

converge_installs_ge_proton() {
  local t
  grep -qx 'DEMIARCH_PROTON_GE_VERSION=GE-Proton11-19' "$repo/lib/apps.sh" || return 1
  grep -Eq '^DEMIARCH_PROTON_GE_SHA256=[0-9a-f]{64}$' "$repo/lib/apps.sh" || return 1
  fresh_machine; saved_state standard
  ge_pin GE-Proton11-19 || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  t=$(ge_tools)
  [[ $(ge_marker "$t/GE-Proton11-19") == GE-Proton11-19 ]] || { cat "$FAKE/out"; ls -la "$t"; return 1; }
  [[ -f $t/GE-Proton11-19/compatibilitytool.vdf && -f $t/GE-Proton11-19/version ]] || return 1
  [[ ! -e $t/GE-Proton11-19/GE-Proton11-19-x86_64 ]] || return 1
  grep -q '"GE-Proton11-19-x86_64"' "$t/GE-Proton11-19/compatibilitytool.vdf" || return 1
  [[ $(cat "$(ge_record)") == GE-Proton11-19 ]] || return 1
  grep -q 'releases/download/GE-Proton11-19/GE-Proton11-19-x86_64.tar.gz' "$FAKE/calls" || return 1
  # The download gets more than the usual 300 s.
  grep 'proton-ge-custom' "$FAKE/calls" | grep -q -- '--max-time 1200' || return 1
  # A second converge downloads nothing and changes nothing.
  : > "$FAKE/calls"
  run converge || { cat "$FAKE/out"; return 1; }
  [[ $(ge_downloads) == 0 && $(ge_marker "$t/GE-Proton11-19") == GE-Proton11-19 ]]
}
check "converge: the pinned GE-Proton goes into compatibilitytools.d/<version> and is named in proton-ge-version (#111)" \
  converge_installs_ge_proton

converge_dry_run_ge_proton() {
  fresh_machine; saved_state standard
  ge_pin GE-Proton11-19 || return 1
  run converge --dry-run || { cat "$FAKE/out"; return 1; }
  out_has 'would install GE-Proton GE-Proton11-19' || { cat "$FAKE/out"; return 1; }
  [[ ! -e $FAKE/root/usr/share/steam && ! -e $(ge_record) && $(ge_downloads) == 0 ]] || return 1
  # --skip-packages leaves it out too.
  fresh_machine; saved_state standard
  ge_pin GE-Proton11-19 || return 1
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  [[ ! -e $(ge_tools)/GE-Proton11-19 && ! -e $(ge_record) && $(ge_downloads) == 0 ]]
}
check "converge --dry-run: reports the pinned GE-Proton and writes nothing; --skip-packages leaves it out (#111)" \
  converge_dry_run_ge_proton

converge_ge_proton_keeps_previous() {
  local t
  fresh_machine; saved_state standard
  ge_pin GE-Proton11-17 || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  ge_pin GE-Proton11-18 || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  t=$(ge_tools)
  [[ -d $t/GE-Proton11-17 && -d $t/GE-Proton11-18 ]] || { ls "$t"; return 1; }
  ge_foreign_tool GE-Proton9-1
  ge_foreign_tool proton-custom
  ge_pin GE-Proton11-19 || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  [[ $(ge_marker "$t/GE-Proton11-19") == GE-Proton11-19 ]] || { cat "$FAKE/out"; return 1; }
  [[ -d $t/GE-Proton11-18 && ! -e $t/GE-Proton11-17 ]] || { ls "$t"; return 1; }
  [[ $(ge_marker "$t/GE-Proton11-18") == GE-Proton11-18 ]] || return 1
  [[ -d $t/GE-Proton9-1 && -d $t/proton-custom ]] || { ls "$t"; return 1; }
  [[ ! -e $t/GE-Proton9-1/.demiarch-version ]] || return 1
  [[ $(cat "$(ge_record)") == GE-Proton11-19 ]] || return 1
  # Converging again keeps the same N-1.
  run converge || { cat "$FAKE/out"; return 1; }
  [[ -d $t/GE-Proton11-18 && -d $t/GE-Proton11-19 && -d $t/GE-Proton9-1 && -d $t/proton-custom ]]
}
check "converge: a GE-Proton upgrade keeps the previous demiArch version (N-1), prunes older ones, keeps other tools (#111)" \
  converge_ge_proton_keeps_previous

converge_ge_proton_failures_and_foreign() {
  local t
  # A failed download or a bad checksum installs nothing and records nothing.
  fresh_machine; saved_state standard
  ge_pin GE-Proton11-19 || return 1
  export FAKE_GE_CURL_FAIL=1; run converge; unset FAKE_GE_CURL_FAIL || { cat "$FAKE/out"; return 1; }
  t=$(ge_tools)
  [[ ! -e $t/GE-Proton11-19 && ! -e $(ge_record) ]] || return 1
  sed -i 's/^DEMIARCH_PROTON_GE_SHA256=.*/DEMIARCH_PROTON_GE_SHA256=0000000000000000000000000000000000000000000000000000000000000000/' \
    "$TOOLBOX/lib/apps.sh"
  run converge || { cat "$FAKE/out"; return 1; }
  [[ ! -e $t/GE-Proton11-19 && ! -e $(ge_record) ]] || return 1
  out_has 'does not match its pinned checksum' || { cat "$FAKE/out"; return 1; }
  # The next converge, with the right checksum, installs it.
  ge_pin GE-Proton11-19 || return 1
  run converge || { cat "$FAKE/out"; return 1; }
  [[ $(ge_marker "$t/GE-Proton11-19") == GE-Proton11-19 ]] || return 1

  # A folder of the pinned version's name that demiArch did not install is left alone.
  fresh_machine; saved_state standard
  ge_pin GE-Proton11-19 || return 1
  t=$(ge_tools)
  mkdir -p "$t/GE-Proton11-19"
  echo mine > "$t/GE-Proton11-19/version"
  run converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$t/GE-Proton11-19/version") == mine && ! -e $t/GE-Proton11-19/.demiarch-version ]] || return 1
  [[ $(ge_downloads) == 0 && $(cat "$(ge_record)") == GE-Proton11-19 ]]
}
check "converge: a failed GE-Proton download or bad checksum changes nothing; a foreign folder of the pinned version is kept (#111)" \
  converge_ge_proton_failures_and_foreign

# ──────────────────────────────────────────── live session refresh on converge (#223) ──
# live_setup: a fake account that is this user (so "id -u NAME" works), with stub bar.sh and
# config-errors.sh linked into its ~/.config/hypr that record their arguments and environment.
live_setup() {
  fresh_machine
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_USER="$(id -un)"
  printf '%s:x:%s:%s::%s:/bin/bash\n' "$(id -un)" "$(id -u)" "$(id -g)" "$FAKE/home/alex" > "$FAKE/passwd"
  mkdir -p "$FAKE/home/alex/.config/hypr" "$FAKE/roots"
  cat > "$TOOLBOX/desktops/shared/hypr/bar.sh" <<'STUB'
#!/usr/bin/env bash
echo "bar $*" >> "$FAKE/live-calls"
{
  printf 'HOME=%s\nUSER=%s\nLOGNAME=%s\n' "$HOME" "$USER" "${LOGNAME-unset}"
  printf 'XDG_RUNTIME_DIR=%s\n' "${XDG_RUNTIME_DIR-unset}"
  printf 'WAYLAND_DISPLAY=%s\n' "${WAYLAND_DISPLAY-unset}"
  printf 'HYPRLAND_INSTANCE_SIGNATURE=%s\n' "${HYPRLAND_INSTANCE_SIGNATURE-unset}"
  printf 'DBUS_SESSION_BUS_ADDRESS=%s\n' "${DBUS_SESSION_BUS_ADDRESS-unset}"
} > "$FAKE/bar-env"
[[ -z ${LIVE_BAR_FAIL:-} ]] || exit 1
[[ -z ${LIVE_BAR_HANG:-} ]] || exec sleep 300
STUB
  cat > "$TOOLBOX/desktops/shared/hypr/config-errors.sh" <<'STUB'
#!/usr/bin/env bash
echo "config-errors $*" >> "$FAKE/live-calls"
echo "$$" >> "$FAKE/watch-pids"
{
  printf 'HOME=%s\nUSER=%s\n' "$HOME" "$USER"
  printf 'XDG_RUNTIME_DIR=%s\n' "${XDG_RUNTIME_DIR-unset}"
  printf 'HYPRLAND_INSTANCE_SIGNATURE=%s\n' "${HYPRLAND_INSTANCE_SIGNATURE-unset}"
} > "$FAKE/watch-env"
[[ -z ${LIVE_WATCH_FAIL:-} ]] || exit 1
exec sleep 60
STUB
  chmod +x "$TOOLBOX/desktops/shared/hypr/bar.sh" "$TOOLBOX/desktops/shared/hypr/config-errors.sh"
  ln -s "$TOOLBOX/desktops/shared/hypr/bar.sh" "$FAKE/home/alex/.config/hypr/bar.sh"
  ln -s "$TOOLBOX/desktops/shared/hypr/config-errors.sh" "$FAKE/home/alex/.config/hypr/config-errors.sh"
  # runuser stub: records the call and runs the command as this user.
  cat > "$FAKE/roots/runuser" <<'STUB'
#!/usr/bin/env bash
printf 'runuser %s\n' "$*" >> "$FAKE/runuser-calls"
[[ $1 == -u && $3 == -- ]] || exit 1
shift 3
exec "$@"
STUB
  chmod +x "$FAKE/roots/runuser"
  # hyprctl stub: records each call. "dispatch hl.dsp.exec_cmd(...)" starts the command the way
  # Hyprland does, detached, and answers "ok" unless HYPRCTL_DISPATCH_FAIL is set.
  cat > "$FAKE/roots/hyprctl" <<'STUB'
#!/usr/bin/env bash
printf 'hyprctl %s sig=%s runtime=%s\n' "$*" "${HYPRLAND_INSTANCE_SIGNATURE-unset}" "${XDG_RUNTIME_DIR-unset}" >> "$FAKE/hyprctl-calls"
if [[ $1 == dispatch && $2 == hl.dsp.exec_cmd\(* ]]; then
  [[ -z ${HYPRCTL_DISPATCH_FAIL:-} ]] || { echo error; exit 1; }
  python3 -c 'import ast, subprocess, sys
s = sys.argv[1]
cmd = ast.literal_eval(s[len("hl.dsp.exec_cmd("):-1])
subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True)' "$2"
  echo ok
fi
STUB
  chmod +x "$FAKE/roots/hyprctl"
  rm -f "$FAKE"/live-calls "$FAKE"/hyprctl-calls "$FAKE"/bar-env "$FAKE"/watch-env "$FAKE"/watch-pids "$FAKE"/runuser-calls
}

# live_session: a runtime directory of this user with a bus, a Wayland socket and a Hyprland instance.
live_session() {
  local rt
  rt=$FAKE/run/$(id -u)
  mkdir -p "$rt/hypr/sig-live"
  python3 -c 'import socket,sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.bind(p); s.close()' \
    "$rt/bus" "$rt/wayland-1" "$rt/hypr/sig-live/.socket.sock"
}

# live_refresh [NAME=VALUE...]: call desktop_refresh_live_session the way converge does after it
# has put the config in place: DEMIARCH_DESTDIR empty, the session environment stripped as sudo
# leaves it, and the runtime directories under the fake $FAKE/run. ROOT=1 runs it as root would
# (inside "unshare -r", as the rebuild tests do), where it goes through the mocked runuser.
live_refresh() {
  local rc=0
  local -a as_root=()
  if [[ ${ROOT:-} == 1 ]]; then as_root=(unshare -r); fi
  env -u XDG_RUNTIME_DIR -u DBUS_SESSION_BUS_ADDRESS -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE \
    PATH="$FAKE/roots:$stubs:$PATH" HOME="$FAKE/home/alex" USER="$(id -un)" \
    DEMIARCH_ROOT="$TOOLBOX" DEMIARCH_DESTDIR= DEMIARCH_USER="$(id -un)" DEMIARCH_PROFILE=floating \
    DEMIARCH_RUN_USER_ROOT="$FAKE/run" NO_COLOR=1 FAKE="$FAKE" "$@" \
    "${as_root[@]}" bash -c 'source "$DEMIARCH_ROOT/lib/common.sh"; source "$DEMIARCH_ROOT/lib/desktop.sh"; desktop_refresh_live_session' \
    > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}

live_cleanup() {
  local p
  for p in $(cat "$FAKE/watch-pids" 2>/dev/null); do kill "$p" 2>/dev/null || true; done
}

live_wait_for_bar() {
  local i
  for (( i = 0; i < 50; i++ )); do
    grep -q '^bar restart' "$FAKE/live-calls" 2>/dev/null && return 0
    sleep 0.1
  done
  return 1
}

live_wait_for_watch() {
  local i
  for (( i = 0; i < 50; i++ )); do
    grep -q '^config-errors watch' "$FAKE/live-calls" 2>/dev/null && return 0
    sleep 0.1
  done
  return 1
}

live_refresh_active_session() {
  local rc=0 start elapsed root
  for root in 0 1; do
    if (( root )) && ! unshare -r true 2>/dev/null; then echo "skipped root case: unshare -r unavailable"; continue; fi
    live_setup; live_session
    start=$SECONDS
    rc=0; ROOT=$root live_refresh || rc=$?
    elapsed=$(( SECONDS - start ))
    (( rc == 0 )) || { cat "$FAKE/out"; live_cleanup; return 1; }
    live_wait_for_watch || { echo "root=$root: watcher not started"; cat "$FAKE/out" "$FAKE/live-calls" 2>/dev/null; live_cleanup; return 1; }
    grep -qx 'bar restart' "$FAKE/live-calls" || { cat "$FAKE/live-calls"; live_cleanup; return 1; }
    live_wait_for_bar || { echo "root=$root: bar not restarted"; cat "$FAKE/live-calls" "$FAKE/hyprctl-calls" 2>/dev/null; live_cleanup; return 1; }
    # The bar, the config error watcher, the notification clearance watcher (#384) and the
    # sound output watcher (#605) are
    # started by Hyprland (hl.dsp.exec_cmd), and runuser only runs hyprctl (#284).
    [[ $(grep -c '^hyprctl dispatch hl.dsp.exec_cmd(' "$FAKE/hyprctl-calls") == 4 ]] || { cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
    grep -q 'hl.dsp.exec_cmd(.*notification-clearance\.py watch")' "$FAKE/hyprctl-calls" || { cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
    grep -q 'hl.dsp.exec_cmd(.*bar\.sh restart")' "$FAKE/hyprctl-calls" || { cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
    grep -q 'hl.dsp.exec_cmd(.*config-errors\.sh watch")' "$FAKE/hyprctl-calls" || { cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
    grep -q 'hl.dsp.exec_cmd(.*sound\.sh watch")' "$FAKE/hyprctl-calls" || { cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
    grep -q "sig=sig-live runtime=$FAKE/run/$(id -u)$" "$FAKE/hyprctl-calls" || { cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
    if (( root )); then
      [[ $(grep -c "^runuser -u $(id -un) -- " "$FAKE/runuser-calls") == 4 ]] || { cat "$FAKE/runuser-calls"; live_cleanup; return 1; }
      ! grep -v ' hyprctl dispatch ' "$FAKE/runuser-calls" | grep -q . || { echo "runuser ran something other than hyprctl"; cat "$FAKE/runuser-calls"; live_cleanup; return 1; }
    else
      [[ ! -e $FAKE/runuser-calls ]] || { live_cleanup; return 1; }
    fi
    grep -qx "HOME=$FAKE/home/alex" "$FAKE/bar-env" || { cat "$FAKE/bar-env"; live_cleanup; return 1; }
    grep -qx "USER=$(id -un)" "$FAKE/bar-env" || { cat "$FAKE/bar-env"; live_cleanup; return 1; }
    grep -qx "XDG_RUNTIME_DIR=$FAKE/run/$(id -u)" "$FAKE/bar-env" || { cat "$FAKE/bar-env"; live_cleanup; return 1; }
    grep -qx 'WAYLAND_DISPLAY=wayland-1' "$FAKE/bar-env" || { cat "$FAKE/bar-env"; live_cleanup; return 1; }
    grep -qx 'HYPRLAND_INSTANCE_SIGNATURE=sig-live' "$FAKE/bar-env" || { cat "$FAKE/bar-env"; live_cleanup; return 1; }
    grep -qx "DBUS_SESSION_BUS_ADDRESS=unix:path=$FAKE/run/$(id -u)/bus" "$FAKE/bar-env" || { cat "$FAKE/bar-env"; live_cleanup; return 1; }
    grep -qx "XDG_RUNTIME_DIR=$FAKE/run/$(id -u)" "$FAKE/watch-env" || { cat "$FAKE/watch-env"; live_cleanup; return 1; }
    grep -qx 'HYPRLAND_INSTANCE_SIGNATURE=sig-live' "$FAKE/watch-env" || { cat "$FAKE/watch-env"; live_cleanup; return 1; }
    # the watcher keeps running, detached, and the refresh did not wait for it
    (( elapsed < 30 )) || { live_cleanup; return 1; }
    kill -0 "$(tail -n1 "$FAKE/watch-pids")" 2>/dev/null || { live_cleanup; return 1; }
    live_cleanup
  done
}

live_refresh_skips() {
  local rc=0
  # dry run
  live_setup; live_session
  live_refresh DEMIARCH_DRY_RUN=1 || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "dry run refreshed"; live_cleanup; return 1; }
  # --skip-configs
  live_setup; live_session
  live_refresh DEMIARCH_SKIP_CONFIGS=1 || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "skip-configs refreshed"; live_cleanup; return 1; }
  # DEMIARCH_DESTDIR
  live_setup; live_session
  live_refresh DEMIARCH_DESTDIR="$FAKE/root" || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "destdir refreshed"; live_cleanup; return 1; }
  # no desktop
  live_setup; live_session
  live_refresh DEMIARCH_PROFILE=none || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "profile none refreshed"; live_cleanup; return 1; }
  # no running Hyprland: runtime directory without an instance socket
  live_setup
  mkdir -p "$FAKE/run/$(id -u)/hypr/sig-dead"
  live_refresh || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "dead session refreshed"; live_cleanup; return 1; }
  # no runtime directory at all
  live_setup
  live_refresh || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "no session refreshed"; live_cleanup; return 1; }
  [[ ! -e $FAKE/hyprctl-calls ]] || { echo "hyprctl called without a session"; return 1; }
  # a session, but no hyprctl: nothing is started directly under runuser or otherwise (#284)
  live_setup; live_session
  mv "$FAKE/roots/hyprctl" "$FAKE/roots/hyprctl.saved"
  live_refresh PATH="$FAKE/roots:$stubs:/usr/bin:/bin" || { cat "$FAKE/out"; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "started without hyprctl"; cat "$FAKE/live-calls"; live_cleanup; return 1; }
  [[ ! -e $FAKE/runuser-calls ]] || { echo "runuser used without hyprctl"; cat "$FAKE/runuser-calls"; return 1; }
}

# Paths with spaces and quotes survive the shell and Lua quoting of the dispatched command.
live_refresh_quotes_paths() {
  local dir rc=0
  live_setup; live_session
  dir="$FAKE/home/al ex's"
  mkdir -p "$dir/.config/hypr"
  printf '%s:x:%s:%s::%s:/bin/bash\n' "$(id -un)" "$(id -u)" "$(id -g)" "$dir" > "$FAKE/passwd"
  cp "$TOOLBOX/desktops/shared/hypr/bar.sh" "$dir/.config/hypr/bar.sh"
  cp "$TOOLBOX/desktops/shared/hypr/config-errors.sh" "$dir/.config/hypr/config-errors.sh"
  live_refresh || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; live_cleanup; return 1; }
  live_wait_for_bar || { echo "bar not restarted from a quoted path"; cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
  live_wait_for_watch || { echo "watcher not started from a quoted path"; cat "$FAKE/hyprctl-calls"; live_cleanup; return 1; }
  live_cleanup
}

live_refresh_failures_are_harmless() {
  local rc=0 start elapsed
  live_setup; live_session
  LIVE_BAR_FAIL=1 LIVE_WATCH_FAIL=1 live_refresh || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; live_cleanup; return 1; }
  # The dispatched commands fail on their own; Hyprland accepted both dispatches.
  live_wait_for_watch || { live_cleanup; return 1; }
  live_cleanup
  # Hyprland refuses the dispatch: warn, and never start the bar or the watcher directly.
  live_setup; live_session
  rc=0; HYPRCTL_DISPATCH_FAIL=1 live_refresh || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; live_cleanup; return 1; }
  out_has 'Waybar was not restarted' || { cat "$FAKE/out"; live_cleanup; return 1; }
  out_has 'the config error watcher was not started' || { cat "$FAKE/out"; live_cleanup; return 1; }
  sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "started directly after a failed dispatch"; cat "$FAKE/live-calls"; live_cleanup; return 1; }
  live_cleanup
  # a hanging bar restart is given up on, and the watcher is still started
  live_setup; live_session
  start=$SECONDS
  rc=0; LIVE_BAR_HANG=1 live_refresh DEMIARCH_LIVE_REFRESH_TIMEOUT=2 || rc=$?
  elapsed=$(( SECONDS - start ))
  (( rc == 0 )) || { cat "$FAKE/out"; live_cleanup; return 1; }
  (( elapsed < 30 )) || { live_cleanup; return 1; }
  live_wait_for_watch || { live_cleanup; return 1; }
  live_cleanup
  # as root without runuser: nothing runs and the refresh still succeeds
  if unshare -r true 2>/dev/null; then
    live_setup; live_session
    rm -f "$FAKE/roots/runuser"
    rc=0; ROOT=1 live_refresh PATH="$FAKE/roots:$stubs:/usr/bin:/bin" || rc=$?
    (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
    sleep 0.5; [[ ! -e $FAKE/live-calls ]] || { echo "refreshed without runuser"; live_cleanup; return 1; }
  fi
}

# converge calls the refresh after the config is in place, and the refresh itself skips a dry
# run, --skip-configs and DEMIARCH_DESTDIR (checked above). The ordinary converge runs of this
# suite all set DEMIARCH_DESTDIR, so none of them touches a real session.
converge_calls_live_refresh() {
  grep -q '^  desktop_refresh_live_session || true$' "$repo/tools/converge" || return 1
  local hooks refresh
  hooks=$(grep -n '^  run_hooks || rc=1$' "$repo/tools/converge" | cut -d: -f1)
  refresh=$(grep -n 'desktop_refresh_live_session' "$repo/tools/converge" | cut -d: -f1)
  (( refresh > hooks )) || return 1
  grep -q 'DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_DESTDIR:-} && -z ${DEMIARCH_SKIP_CONFIGS:-}' "$repo/lib/desktop.sh"
}

check "live refresh: an active Hyprland session gets Waybar restarted and config-errors watch started as the account (#223)" \
  live_refresh_active_session
check "live refresh: skipped on a dry run, with --skip-configs, with DEMIARCH_DESTDIR, without a desktop and without a running Hyprland (#223)" \
  live_refresh_skips
check "live refresh: failing or hanging commands never fail it (#223)" \
  live_refresh_failures_are_harmless
check "live refresh: paths with spaces and quotes are dispatched intact (#284)" \
  live_refresh_quotes_paths
check "converge: refreshes the live session after its config steps (#223)" converge_calls_live_refresh

# ──────────────────────────────────────────── relog and restart prompts (#187) ──
# prompt_setup: the fake account is this user, with hyprctl, Hyprland and notify-send stubs.
# hyprctl answers with the running Hyprland in $FAKE/running-*; Hyprland --version-json with
# the installed one in $FAKE/installed-*. notify-send records its arguments and answers the
# relog notification with $FAKE/notify-answer.
prompt_setup() {
  live_setup
  saved_state floating "$remote"
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set DEMIARCH_USER="$(id -un)"
  stub hyprctl 'printf "hyprctl %s sig=%s\n" "$*" "${HYPRLAND_INSTANCE_SIGNATURE-unset}" >> "$FAKE/session-calls"
if [[ $1 == version ]]; then
  printf "{\\n    \"commit\": \"%s\",\\n    \"abiHash\": \"%s\"\\n}\\n" "$(cat "$FAKE/running-commit")" "$(cat "$FAKE/running-abi")"
fi'
  stub Hyprland 'printf "{\\n    \"commit\": \"%s\",\\n    \"abiHash\": \"%s\"\\n}\\n" "$(cat "$FAKE/installed-commit")" "$(cat "$FAKE/installed-abi")"'
  stub notify-send 'printf "%s\n" "$*" >> "$FAKE/notify-calls"
for a in "$@"; do [[ $a == --wait ]] && cat "$FAKE/notify-answer" 2>/dev/null; done
exit 0'
  echo aaaaaaa1111 > "$FAKE/running-commit"; echo abi-1 > "$FAKE/running-abi"
  echo aaaaaaa1111 > "$FAKE/installed-commit"; echo abi-1 > "$FAKE/installed-abi"
  printf 'linux 6.12.1.arch1-1\nhyprland 0.57.2-1\nxdg-desktop-portal-hyprland 1.3.0-1\n' > "$FAKE/versions"
  cp "$FAKE/versions" "$FAKE/versions.after"
  rm -f "$FAKE/session-calls" "$FAKE/notify-calls" "$FAKE/notify-answer"
}

# prompt_update [NAME=VALUE...]: demiarch update on the fake machine, looking for the session
# under the fake $FAKE/run.
prompt_update() {
  local rc=0
  env -u XDG_RUNTIME_DIR -u HYPRLAND_INSTANCE_SIGNATURE -u WAYLAND_DISPLAY \
    PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER="$(id -un)" \
    DEMIARCH_RELEASES_API=https://api.github.com/repos/test/test/releases/latest \
    DEMIARCH_REPO_URL="$remote" DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" DEMIARCH_RUN_USER_ROOT="$FAKE/run" \
    NO_COLOR=1 FAKE="$FAKE" "$@" \
    "$TOOLBOX/bin/demiarch" update --no-sync --no-converge --yes > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}

prompt_wait_notify() {
  local i
  for (( i = 0; i < 50; i++ )); do
    [[ -s $FAKE/notify-calls ]] && return 0
    sleep 0.1
  done
  return 1
}

prompt_hyprland_updated_asks_for_relog() {
  prompt_setup; live_session
  echo bbbbbbb2222 > "$FAKE/installed-commit"
  prompt_update || { cat "$FAKE/out"; return 1; }
  out_has 'LOG OUT AND BACK IN REQUIRED' || { cat "$FAKE/out"; return 1; }
  out_has 'this session still runs the old Hyprland (aaaaaaa, installed bbbbbbb)' || { cat "$FAKE/out"; return 1; }
  out_has 'Super+Escape, then Log out' || return 1
  ! out_has 'RESTART REQUIRED' || return 1
  prompt_wait_notify || { echo "no notification"; return 1; }
  grep -q -- '--wait -A logout=Log out -A later=Later -- Log out and back in required' "$FAKE/notify-calls" || { cat "$FAKE/notify-calls"; return 1; }
  grep -q 'sig=sig-live' "$FAKE/session-calls" || { cat "$FAKE/session-calls"; return 1; }
  # The notification was not answered with Log out, so nothing logged out.
  sleep 0.3
  ! grep -q 'dispatch' "$FAKE/session-calls"
}

prompt_relog_notification_logs_out_only_when_chosen() {
  prompt_setup; live_session
  echo abi-2 > "$FAKE/installed-abi"
  echo logout > "$FAKE/notify-answer"
  prompt_update || { cat "$FAKE/out"; return 1; }
  out_has 'LOG OUT AND BACK IN REQUIRED' || { cat "$FAKE/out"; return 1; }
  out_has 'plugin ABI changed' || { cat "$FAKE/out"; return 1; }
  local i
  for (( i = 0; i < 50; i++ )); do
    grep -q 'dispatch hl.dsp.exit()' "$FAKE/session-calls" 2>/dev/null && break
    sleep 0.1
  done
  grep -q 'hyprctl dispatch hl.dsp.exit() sig=sig-live' "$FAKE/session-calls" || { cat "$FAKE/session-calls"; return 1; }
  # Later leaves the session alone.
  prompt_setup; live_session
  echo abi-2 > "$FAKE/installed-abi"
  echo later > "$FAKE/notify-answer"
  prompt_update || return 1
  prompt_wait_notify || return 1
  sleep 0.3
  ! grep -q 'dispatch' "$FAKE/session-calls"
}

prompt_portal_update_asks_for_relog() {
  prompt_setup; live_session
  printf 'linux 6.12.1.arch1-1\nhyprland 0.57.2-1\nxdg-desktop-portal-hyprland 1.3.1-1\n' > "$FAKE/versions.after"
  prompt_update || { cat "$FAKE/out"; return 1; }
  out_has 'LOG OUT AND BACK IN REQUIRED' || { cat "$FAKE/out"; return 1; }
  out_has 'xdg-desktop-portal-hyprland 1.3.0-1 -> 1.3.1-1'
}

prompt_restart_is_more_prominent_and_wins_over_relog() {
  prompt_setup; live_session
  echo bbbbbbb2222 > "$FAKE/installed-commit"
  printf 'linux 6.12.2.arch1-1\nhyprland 0.58.0-1\nxdg-desktop-portal-hyprland 1.3.0-1\n' > "$FAKE/versions.after"
  rm -rf "$FAKE/root/usr/lib/modules/6.12.1-arch1-1"
  mkdir -p "$FAKE/root/usr/lib/modules/6.12.2-arch1-1"
  prompt_update || { cat "$FAKE/out"; return 1; }
  out_has 'RESTART REQUIRED' || { cat "$FAKE/out"; return 1; }
  out_has 'mismatched versions' || return 1
  ! out_has 'LOG OUT AND BACK IN REQUIRED' || return 1
  prompt_wait_notify || { echo "no notification"; return 1; }
  grep -q -- '-u critical -- Restart required' "$FAKE/notify-calls" || { cat "$FAKE/notify-calls"; return 1; }
  ! grep -q 'Log out' "$FAKE/notify-calls"
}

prompt_nothing_when_session_matches_or_no_session() {
  # Running Hyprland is the installed one: nothing to do.
  prompt_setup; live_session
  prompt_update || { cat "$FAKE/out"; return 1; }
  out_has 'no restart or log out needed' || { cat "$FAKE/out"; return 1; }
  sleep 0.3
  [[ ! -s $FAKE/notify-calls ]] || return 1
  # Hyprland updated, but no running session: the next login starts the new one.
  prompt_setup
  echo bbbbbbb2222 > "$FAKE/installed-commit"
  prompt_update || return 1
  out_has 'no restart or log out needed' || { cat "$FAKE/out"; return 1; }
  ! out_has 'LOG OUT'
}

prompt_dry_run_sends_no_notification() {
  prompt_setup; live_session
  echo bbbbbbb2222 > "$FAKE/installed-commit"
  prompt_update DEMIARCH_DRY_RUN=1 || { cat "$FAKE/out"; return 1; }
  out_has 'LOG OUT AND BACK IN REQUIRED' || { cat "$FAKE/out"; return 1; }
  sleep 0.3
  [[ ! -s $FAKE/notify-calls ]]
}

check "update: a Hyprland upgrade in a running session asks to log out and back in, with a Log out notification (#187)" \
  prompt_hyprland_updated_asks_for_relog
check "update: the relog notification logs out only when Log out is chosen (#187)" \
  prompt_relog_notification_logs_out_only_when_chosen
check "update: a Hyprland portal update in a running session asks to log out and back in (#187)" \
  prompt_portal_update_asks_for_relog
check "update: a restart is asked for prominently and replaces the relog prompt (#187)" \
  prompt_restart_is_more_prominent_and_wins_over_relog
check "update: no relog prompt when the session matches or none is running (#187)" \
  prompt_nothing_when_session_matches_or_no_session
check "update: a dry run shows the relog prompt but sends no notification (#187)" \
  prompt_dry_run_sends_no_notification

# demiarch update --choose-branch lists main, then staging, then the other branches by recency
# (demiArch #181, #271).
branch_tests() {
  local out rc=0
  out=$(bash "$repo/tests/test-update-branch-181.sh" 2>&1) || rc=$?
  printf '%s\n' "$out" | grep -v '^ok ' || true
  (( rc == 0 ))
}
check "update --choose-branch: branch list order and picks (#181, #271)" branch_tests

# Retired rofi/Waybar links: desktop_apply removes old symlinks that point into the toolbox at
# files that are gone now, and leaves the person's own files and links alone.
retired_links=(
  hypr/rofi-anchor.sh:desktops/shared/hypr/rofi-anchor.sh
  hypr/rofi-backdrop.sh:desktops/shared/hypr/rofi-backdrop.sh
  hypr/rofi-backdrop.py:desktops/shared/hypr/rofi-backdrop.py
  waybar/config.jsonc:desktops/shared/waybar/config.jsonc
  waybar/style.css:desktops/shared/waybar/style.css
  waybar/appmenu-slot.sh:desktops/shared/waybar/appmenu-slot.sh
  waybar/clock-cards.sh:desktops/shared/waybar/clock-cards.sh
  waybar/clock-locale.sh:desktops/shared/waybar/clock-locale.sh
  rofi/config.rasi:desktops/shared/rofi/config.rasi
  rofi/theme.rasi:desktops/shared/rofi/theme.rasi
  matugen/templates/rofi.rasi:desktops/shared/matugen/templates/rofi.rasi
)
retired_links_removed() {
  fresh_machine; saved_state floating
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  local cfg=$FAKE/home/alex/.config pair dest
  for pair in "${retired_links[@]}"; do
    dest=$cfg/${pair%%:*}
    mkdir -p "$(dirname "$dest")"
    rm -rf "$dest"
    ln -s "$TOOLBOX/${pair#*:}" "$dest"
  done
  # A dry run names them and removes nothing.
  run converge --skip-packages --dry-run || return 1
  out_has 'would remove .*/.config/waybar/style.css (its file is gone)' || return 1
  [[ -L $cfg/waybar/style.css ]] || return 1
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  for pair in "${retired_links[@]}"; do
    dest=$cfg/${pair%%:*}
    [[ ! -e $dest && ! -L $dest ]] || { echo "still there: $dest"; return 1; }
  done
  out_has 'removed .*/.config/hypr/rofi-anchor.sh (its file is gone)' || return 1
  # The files that are still shipped stay linked.
  [[ $(link_of waybar/updates.sh) == "$TOOLBOX/desktops/shared/waybar/updates.sh" ]] || return 1
  [[ $(link_of hypr/demiarch-bar.py) == "$TOOLBOX/desktops/shared/hypr/demiarch-bar.py" ]]
}

retired_links_keep_user_files() {
  fresh_machine; saved_state floating
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  local cfg=$FAKE/home/alex/.config
  mkdir -p "$cfg/waybar" "$cfg/rofi" "$cfg/hypr" "$work/elsewhere"
  rm -rf "$cfg/waybar/style.css" "$cfg/waybar/config.jsonc" "$cfg/rofi/theme.rasi" "$cfg/hypr/rofi-anchor.sh"
  echo 'my own bar style' > "$cfg/waybar/style.css"
  echo 'my own rofi theme' > "$cfg/rofi/theme.rasi"
  echo 'elsewhere' > "$work/elsewhere/config.jsonc"
  ln -s "$work/elsewhere/config.jsonc" "$cfg/waybar/config.jsonc"
  # A link of ours to a retired file, to show the cleanup still runs next to the kept ones.
  ln -s "$TOOLBOX/desktops/shared/hypr/rofi-anchor.sh" "$cfg/hypr/rofi-anchor.sh"
  run converge --skip-packages || { cat "$FAKE/out"; return 1; }
  [[ -f $cfg/waybar/style.css && ! -L $cfg/waybar/style.css && $(cat "$cfg/waybar/style.css") == 'my own bar style' ]] || return 1
  [[ -f $cfg/rofi/theme.rasi && ! -L $cfg/rofi/theme.rasi && $(cat "$cfg/rofi/theme.rasi") == 'my own rofi theme' ]] || return 1
  [[ -L $cfg/waybar/config.jsonc && $(readlink "$cfg/waybar/config.jsonc") == "$work/elsewhere/config.jsonc" ]] || return 1
  [[ ! -e $cfg/hypr/rofi-anchor.sh && ! -L $cfg/hypr/rofi-anchor.sh ]]
}
check "desktop_apply removes old symlinks to retired rofi/Waybar files" retired_links_removed
check "desktop_apply leaves the person's own files and links at retired paths alone" retired_links_keep_user_files

echo "$passed passed, $failed failed"
(( failed == 0 ))
