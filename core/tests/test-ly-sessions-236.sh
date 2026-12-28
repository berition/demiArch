#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the ly session list (demiArch #236): ly reads its Wayland sessions from
# /etc/ly/wayland-sessions, which holds only demiarch-hyprland.desktop, and hides the xinitrc
# and X11 sessions, so the login screen lists Hyprland and shell. Covers a fresh install
# (demiarch install), existing installs brought up to date by converge, stale entries, dry
# runs and running it again. No root, no real ly: everything runs on a fake machine
# (DEMIARCH_DESTDIR) with stub pacman, systemctl and sudo.
#
#   core/tests/test-ly-sessions-236.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DRY_RUN DEMIARCH_PROFILE \
  DEMIARCH_USER DEMIARCH_REF DEMIARCH_REPO_URL XDG_STATE_HOME

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
fixtures=$tests_directory/fixtures
work=$(mktemp -d)
trap 'chmod -R u+w "$work" 2>/dev/null; rm -rf "$work"' EXIT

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

# ───────────────────────────────────────────────────────────────────────── a fake machine ──
stubs=$work/stubs
mkdir -p "$stubs"
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }
stub pacman 'case $1 in
  -T) shift; for p in "$@"; do grep -qx -- "$p" "$FAKE/installed" || echo "$p"; done; exit 0 ;;
  -S) for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$FAKE/installed"; done ;;
esac'
stub systemctl 'case $1 in
  is-enabled) grep -qx -- "$2" "$FAKE/enabled" && echo enabled || echo disabled ;;
  enable) echo "$2" >> "$FAKE/enabled" ;;
esac'
stub uname 'echo 6.12.1-arch1-1'
stub getent '[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$FAKE/passwd"; else cat "$FAKE/passwd"; fi'
stub curl 'exit 22'
stub sudo '[[ $1 == -n ]] && shift
exec "$@"'
stub id '[[ $1 == -gn ]] && { echo users; exit 0; }; exec /usr/bin/id "$@"'

fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE"/{root,home/alex,lib} "$FAKE/root/usr/lib/modules/6.12.1-arch1-1" "$FAKE/root/etc"
  : > "$FAKE/installed"; : > "$FAKE/enabled"
  cp "$fixtures/pacman-default.conf" "$FAKE/root/etc/pacman.conf"
  printf 'alex:x:1000:1000::%s:/bin/bash\n' "$FAKE/home/alex" > "$FAKE/passwd"
  TOOLBOX=$FAKE/lib/demiarch
  toolbox_copy "$repo" "$TOOLBOX"
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set \
    DEMIARCH_PROFILE=floating DEMIARCH_USER=alex DEMIARCH_REF=main
  export FAKE TOOLBOX
}

# run_tool TOOL ARGS: demiarch TOOL on the fake machine, output in $FAKE/out.
run_tool() {
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_AUR_RPC="file://$work/no-aur" DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    "$TOOLBOX/bin/demiarch" "$@" > "$FAKE/out" 2>&1 < /dev/null
}

ly_config() { printf '%s' "$FAKE/root/etc/ly/config.ini"; }
sessions() { printf '%s' "$FAKE/root/etc/ly/wayland-sessions"; }

# ly_lists_only_hyprland_and_shell: the installed config points ly at the managed folder,
# hides xinitrc and X11 sessions, leaves the shell session on, and names each key once.
ly_lists_only_hyprland_and_shell() {
  local config key
  config=$(ly_config)
  cmp -s "$config" "$repo/packages/ly/config.ini" || return 1
  grep -qx 'waylandsessions = /etc/ly/wayland-sessions' "$config" || return 1
  grep -qx 'xinitrc = null' "$config" || return 1
  grep -qx 'xsessions = null' "$config" || return 1
  ! grep -Eq '^[[:space:]]*shell[[:space:]]*=[[:space:]]*false' "$config" || return 1
  for key in waylandsessions xinitrc xsessions; do
    [[ $(grep -Ec "^[[:space:]]*#?[[:space:]]*${key}[[:space:]]*=" "$config") == 1 ]] || return 1
  done
}

# managed_folder_holds_only_hyprland: the folder is a real folder with one entry, the
# demiArch Hyprland session, the same as the one in /usr/share/wayland-sessions.
managed_folder_holds_only_hyprland() {
  local dir entry=$FAKE/root/usr/share/wayland-sessions/demiarch-hyprland.desktop
  dir=$(sessions)
  [[ -d $dir && ! -L $dir ]] || return 1
  [[ $(find "$dir" -mindepth 1 -maxdepth 1 | wc -l) == 1 ]] || return 1
  [[ -f $dir/demiarch-hyprland.desktop ]] || return 1
  grep -qx 'Name=Hyprland' "$dir/demiarch-hyprland.desktop" || return 1
  grep -qx 'Exec=/usr/local/bin/demiarch-session' "$dir/demiarch-hyprland.desktop" || return 1
  cmp -s "$dir/demiarch-hyprland.desktop" "$entry"
}

# package_sessions: what the hyprland package puts in /usr/share/wayland-sessions.
package_sessions() {
  local share=$FAKE/root/usr/share/wayland-sessions
  mkdir -p "$share"
  printf '[Desktop Entry]\nName=Hyprland\nExec=Hyprland\n' > "$share/hyprland.desktop"
  printf '[Desktop Entry]\nName=Hyprland (uwsm-managed)\n' > "$share/hyprland-uwsm.desktop"
}

# ─────────────────────────────────────────────────────────────────────────────── fresh install ──
fresh_install_sets_up_ly() {
  fresh_machine
  run_tool install --profile floating --yes || { cat "$FAKE/out"; return 1; }
  ly_lists_only_hyprland_and_shell && managed_folder_holds_only_hyprland
}

fresh_converge_sets_up_ly() {
  fresh_machine
  run_tool converge || { cat "$FAKE/out"; return 1; }
  ly_lists_only_hyprland_and_shell && managed_folder_holds_only_hyprland
}

# ──────────────────────────────────────────────────────────────────────────── existing installs ──
# An older install: ly reads /usr/share/wayland-sessions, where the hyprland package's entries
# sit next to demiArch's, and xinitrc is shown.
old_install() {
  fresh_machine
  package_sessions
  mkdir -p "$FAKE/root/etc/ly" "$FAKE/root/usr/share/wayland-sessions"
  printf '[Desktop Entry]\nName=Hyprland\nExec=/usr/local/bin/demiarch-session\n' \
    > "$FAKE/root/usr/share/wayland-sessions/demiarch-hyprland.desktop"
}

converge_updates_commented_keys() {
  old_install
  cat > "$(ly_config)" <<'EOF'
# Written by demiArch for Arch's extra/ly 1.4.1.
animation = colormix
# waylandsessions = /usr/share/wayland-sessions
# xinitrc = ~/.xinitrc
# xsessions = /usr/share/xsessions
EOF
  run_tool converge || { cat "$FAKE/out"; return 1; }
  ly_lists_only_hyprland_and_shell || return 1
  managed_folder_holds_only_hyprland || return 1
  # The old config is kept as a backup.
  grep -rqs '^# xinitrc = ~/.xinitrc$' "$FAKE/root/var/lib/demiarch/backups"
}

converge_updates_uncommented_keys() {
  old_install
  cat > "$(ly_config)" <<'EOF'
animation = colormix
waylandsessions = /usr/share/wayland-sessions
xinitrc = ~/.xinitrc
xsessions = /usr/share/xsessions
EOF
  run_tool converge || { cat "$FAKE/out"; return 1; }
  ly_lists_only_hyprland_and_shell && managed_folder_holds_only_hyprland
}

# Stale entries in the managed folder go away, and so does a copy of the package's entries
# that a later hyprland upgrade might drop there. The package's own folder is left alone.
converge_removes_stale_entries() {
  old_install
  run_tool converge || return 1
  package_sessions
  cp "$FAKE/root/usr/share/wayland-sessions/hyprland.desktop" "$(sessions)/"
  cp "$FAKE/root/usr/share/wayland-sessions/hyprland-uwsm.desktop" "$(sessions)/"
  printf '[Desktop Entry]\nName=Other\n' > "$(sessions)/.hidden.desktop"
  mkdir -p "$(sessions)/old"
  run_tool converge || { cat "$FAKE/out"; return 1; }
  managed_folder_holds_only_hyprland || return 1
  [[ -f $FAKE/root/usr/share/wayland-sessions/hyprland.desktop ]] || return 1
  [[ -f $FAKE/root/usr/share/wayland-sessions/hyprland-uwsm.desktop ]]
}

# A link in place of the folder could point at the package's sessions; it is replaced.
converge_replaces_linked_folder() {
  old_install
  mkdir -p "$FAKE/root/etc/ly"
  ln -s "$FAKE/root/usr/share/wayland-sessions" "$(sessions)"
  run_tool converge || { cat "$FAKE/out"; return 1; }
  managed_folder_holds_only_hyprland || return 1
  [[ -f $FAKE/root/usr/share/wayland-sessions/hyprland.desktop ]] || return 1
  [[ -f $FAKE/root/usr/share/wayland-sessions/hyprland-uwsm.desktop ]]
}

# ───────────────────────────────────────────────────────────────────────────── again, dry run ──
second_run_changes_nothing() {
  fresh_machine
  run_tool converge || return 1
  local before
  before=$(find "$FAKE/root/etc/ly" "$FAKE/root/usr/share/wayland-sessions" -type f \
    -exec sha256sum {} + | sort)
  run_tool converge || return 1
  ! grep -q '^wrote \|^removed \|^linked ' "$FAKE/out" || return 1
  ly_lists_only_hyprland_and_shell || return 1
  managed_folder_holds_only_hyprland || return 1
  [[ $before == "$(find "$FAKE/root/etc/ly" "$FAKE/root/usr/share/wayland-sessions" -type f \
    -exec sha256sum {} + | sort)" ]] || return 1
  run_tool install --profile floating --yes || return 1
  ly_lists_only_hyprland_and_shell && managed_folder_holds_only_hyprland
}

dry_run_changes_nothing() {
  old_install
  printf 'waylandsessions = /usr/share/wayland-sessions\n' > "$(ly_config)"
  run_tool converge --dry-run || { cat "$FAKE/out"; return 1; }
  grep -q 'would write .*/etc/ly/wayland-sessions/demiarch-hyprland.desktop' "$FAKE/out" || return 1
  [[ ! -e $(sessions) ]] || return 1
  grep -qx 'waylandsessions = /usr/share/wayland-sessions' "$(ly_config)" || return 1
  run_tool converge || return 1
  cp "$FAKE/root/usr/share/wayland-sessions/hyprland.desktop" "$(sessions)/"
  run_tool converge --dry-run || return 1
  grep -q 'would remove .*/etc/ly/wayland-sessions/hyprland.desktop' "$FAKE/out" || return 1
  [[ -f $(sessions)/hyprland.desktop ]]
}

# ─────────────────────────────────────────────────────────────────────── password focus (#445) ──
# ly focuses the field named by default_input. Before anyone has logged in, ly lists root first,
# so the desktop account is pre-selected through /etc/ly/save.txt, with Hyprland (session 1,
# after shell) as its session.
password_focus_on_fresh_install() {
  fresh_machine
  # passwd order: root, daemon, alex, so the account is not the first one ly lists.
  printf 'root:x:0:0::/root:/bin/bash\ndaemon:x:1:1::/:/usr/bin/nologin\nalex:x:1000:1000::%s:/bin/bash\n' \
    "$FAKE/home/alex" > "$FAKE/passwd"
  run_tool install --profile floating --yes || { cat "$FAKE/out"; return 1; }
  grep -qx 'default_input = password' "$(ly_config)" || return 1
  ! grep -qx 'default_input = login' "$(ly_config)" || return 1
  # Saved account index 0, and that account is alex with session 1 (Hyprland, not shell).
  [[ $(cat "$FAKE/root/etc/ly/save.txt") == $'0\nalex:1' ]] || return 1
  [[ $(wc -l < "$FAKE/root/etc/ly/save.txt") == 2 ]]
}

converge_keeps_existing_save() {
  fresh_machine
  mkdir -p "$FAKE/root/etc/ly"
  printf '0\nroot:0\nalex:1\n' > "$FAKE/root/etc/ly/save.txt"
  run_tool converge || { cat "$FAKE/out"; return 1; }
  [[ $(cat "$FAKE/root/etc/ly/save.txt") == $'0\nroot:0\nalex:1' ]] || return 1
  grep -qx 'default_input = password' "$(ly_config)" || return 1
  rm "$FAKE/root/etc/ly/save.txt"
  printf '[save]\nuser = alex\n' > "$FAKE/root/etc/ly/save.ini"
  run_tool converge || return 1
  [[ ! -e $FAKE/root/etc/ly/save.txt ]]
}

dry_run_writes_no_save() {
  fresh_machine
  run_tool converge --dry-run || { cat "$FAKE/out"; return 1; }
  [[ ! -e $FAKE/root/etc/ly/save.txt ]]
}

check "fresh install: ly config and a sessions folder with only demiArch's Hyprland" \
  fresh_install_sets_up_ly
check "fresh converge: ly config and a sessions folder with only demiArch's Hyprland" \
  fresh_converge_sets_up_ly
check "existing install: converge replaces commented session keys, backs up the old config" \
  converge_updates_commented_keys
check "existing install: converge replaces uncommented session keys" \
  converge_updates_uncommented_keys
check "converge removes stale entries from the managed folder, leaves the package's alone" \
  converge_removes_stale_entries
check "converge replaces a link in place of the managed folder" converge_replaces_linked_folder
check "running converge or install again changes nothing and duplicates no keys" \
  second_run_changes_nothing
check "dry run reports the sessions folder and changes nothing" dry_run_changes_nothing

check "fresh install: ly focuses the password field and pre-selects the desktop account with Hyprland" \
  password_focus_on_fresh_install
check "converge leaves an existing ly save.txt or save.ini alone" converge_keeps_existing_save
check "dry run writes no ly save.txt" dry_run_writes_no_save

echo "$passed passed, $failed failed"
(( failed == 0 ))
