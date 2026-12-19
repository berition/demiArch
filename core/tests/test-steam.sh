#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for Steam with Millennium and Material-Theme (demiArch #97), all mocked in a temporary
# HOME: a fake Millennium in a temporary folder, a fake pinned skin, a fake Steam bootstrap
# archive and a fake Steam that writes down its arguments.
#   - a fresh install: the bootstrap is unpacked and the Millennium links are made before Steam
#     starts, and Steam gets its own arguments;
#   - the skin goes to <Steam>/millennium/themes/Material-Theme (where Millennium 3.x reads
#     themes) with the matugen colors, and an old steamui/skins copy from demiArch is removed;
#   - Material-Theme with the matugen colors is turned on once; a theme picked by hand is kept;
#   - the watcher puts the links back when a Steam update replaces them, and ends with Steam,
#     also when the wrapper is stopped by a signal;
#   - "prepare" is idempotent and does nothing in a dry run or with DEMIARCH_DESTDIR;
#   - matugen and the Millennium settings name no stale steamui/skins path.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
script=$repo/packages/steam/demiarch-steam
work=$(mktemp -d)
trap 'touch "$work/steam-stop"; sleep 0.5; rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}

mil=$work/millennium
src=$work/skin-source
boot=$work/bootstraplinux_ubuntu12_32.tar.xz
mkdir -p "$mil" "$src/css/main/colors" "$work/bs/ubuntu12_32" "$work/bs/ubuntu12_64" "$work/bs/steamrt64"
touch "$mil/libmillennium_x86.so" "$mil/libmillennium_bootstrap_x86.so"
echo v1 > "$src/.demiarch-version"
echo '{"name": "Material"}' > "$src/skin.json"
echo ':root { --skin: 1; }' > "$src/css/main/colors/matugen.css"
printf '#!/bin/sh\n' > "$work/bs/steam.sh"
tar -cJf "$boot" -C "$work/bs" .

# fake Steam: records its arguments; with STEAM_HOLD set it keeps running until told to stop.
cat > "$work/fake-steam" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$STEAM_LOG"
[ -n "${STEAM_HOLD:-}" ] || exit 0
trap 'exit 0' TERM
while [ ! -e "$STEAM_STOP" ]; do sleep 0.1; done
exit 0
EOF
chmod +x "$work/fake-steam"

# fresh HOME with the first Millennium settings and colors, as desktop_steam_setup writes them
new_home() {
  H=$work/home.$RANDOM$RANDOM
  mkdir -p "$H/.config/millennium" "$H/.local/state/demiarch"
  cp "$repo/packages/steam/millennium-config.json" "$H/.config/millennium/config.json"
  echo ':root { --x: 1; }' > "$H/.local/state/demiarch/steam-matugen.css"
  : > "$work/steam-args"
  rm -f "$work/steam-stop"
  STEAM=$H/.local/share/Steam
}
# steam_run CMD...: run a command with the mocked Steam environment.
steam_run() {
  env -u DEMIARCH_DRY_RUN -u DEMIARCH_DESTDIR HOME="$H" XDG_CONFIG_HOME= XDG_STATE_HOME= XDG_DATA_HOME= \
    DEMIARCH_MILLENNIUM_DIR="$mil" DEMIARCH_STEAM_SKIN_SOURCE="$src" DEMIARCH_STEAM_BOOTSTRAP="$boot" \
    DEMIARCH_STEAM_BIN="$work/fake-steam" STEAM_LOG="$work/steam-args" STEAM_STOP="$work/steam-stop" \
    PATH=/usr/bin:/bin "$@"
}
steam_bg() {
  env -u DEMIARCH_DRY_RUN -u DEMIARCH_DESTDIR HOME="$H" XDG_CONFIG_HOME= XDG_STATE_HOME= XDG_DATA_HOME= \
    DEMIARCH_MILLENNIUM_DIR="$mil" DEMIARCH_STEAM_SKIN_SOURCE="$src" DEMIARCH_STEAM_BOOTSTRAP="$boot" \
    DEMIARCH_STEAM_BIN="$work/fake-steam" STEAM_LOG="$work/steam-args" STEAM_STOP="$work/steam-stop" \
    PATH=/usr/bin:/bin "$@"
}
cfg() { jq -r "$1" "$H/.config/millennium/config.json"; }
hooked() { [[ $(readlink "$1/ubuntu12_32/libXtst.so.6") == "$mil/libmillennium_bootstrap_x86.so" ]]; }
skin_ok() {
  [[ $(cat "$1/millennium/themes/Material-Theme/.demiarch-version" 2>/dev/null) == v1 ]] &&
    grep -q -- '--x: 1' "$1/millennium/themes/Material-Theme/css/main/colors/matugen.css"
}
wait_for() { # wait_for SECONDS CMD...
  local n=$1 i; shift
  for (( i = 0; i < n * 10; i++ )); do "$@" && return 0; sleep 0.1; done
  return 1
}
set_cfg() { jq "$1" "$H/.config/millennium/config.json" > "$H/c" && mv "$H/c" "$H/.config/millennium/config.json"; }

fresh_install_bootstrap_and_links() {
  new_home
  steam_run "$script" steam://open/games || return 1
  [[ -L $H/.steam/steam && $(readlink -f "$H/.steam/steam") == "$STEAM" ]] || return 1
  [[ -f $STEAM/steam.sh && -d $STEAM/ubuntu12_32 ]] || return 1
  hooked "$H/.steam/steam" || return 1
  [[ $(readlink "$STEAM/ubuntu12_64/libXtst.so.6") == "$mil/libmillennium_bootstrap_hhx64.so" ]] || return 1
  skin_ok "$H/.steam/steam" || return 1
  [[ $(cat "$work/steam-args") == 'steam://open/games' ]]
}
check "fresh install: bootstrap unpacked and Millennium linked before Steam starts, arguments kept" \
  fresh_install_bootstrap_and_links

dangling_link_target() {
  new_home
  mkdir -p "$H/.steam" "$H/elsewhere"
  ln -s "$H/elsewhere" "$H/.steam/steam"
  steam_run "$script" || return 1
  [[ -f $H/elsewhere/steam.sh ]] && hooked "$H/elsewhere" && skin_ok "$H/elsewhere" &&
    [[ ! -e $STEAM/steam.sh ]]
}
check "a ~/.steam/steam link to another folder gets the bootstrap there, as Steam would" dangling_link_target

own_folder_left_alone() {
  new_home
  mkdir -p "$H/.steam/steam"
  steam_run "$script" || return 1
  [[ ! -e $H/.steam/steam/steam.sh && ! -e $STEAM ]] && [[ $(wc -l < "$work/steam-args") == 1 ]]
}
check "a ~/.steam/steam folder of its own is left to Steam's launcher" own_folder_left_alone

skin_in_millennium_themes_and_legacy_removed() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32" "$STEAM/steamui/skins/Material-Theme" "$STEAM/steamui/skins/Other"
  echo v0 > "$STEAM/steamui/skins/Material-Theme/.demiarch-version"
  steam_run "$script" || return 1
  skin_ok "$STEAM" && [[ ! -e $STEAM/steamui/skins/Material-Theme && -d $STEAM/steamui/skins/Other ]] &&
    hooked "$STEAM"
}
check "skin installed in millennium/themes with colors; old demiArch copy in steamui/skins removed" \
  skin_in_millennium_themes_and_legacy_removed

foreign_legacy_kept() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32" "$STEAM/steamui/skins/Material-Theme"
  steam_run "$script" || return 1
  [[ -d $STEAM/steamui/skins/Material-Theme ]]
}
check "a steamui/skins/Material-Theme not put there by demiArch is kept" foreign_legacy_kept

theme_turned_on_once() {
  new_home
  set_cfg '.themes.activeTheme = "default" | .themes.conditions["Material-Theme"].Color = "Blue"' || return 1
  mkdir -p "$STEAM/ubuntu12_32"
  steam_run "$script" prepare || return 1
  [[ $(cfg .themes.activeTheme) == Material-Theme &&
     $(cfg '.themes.conditions["Material-Theme"].Color') == Matugen &&
     $(cfg '.themes.conditions["Material-Theme"].Appearance') == OLED &&
     $(cfg .general.checkForMillenniumUpdates) == false ]] || return 1
  [[ -e $H/.local/state/demiarch/steam-material-theme ]] || return 1
  # Later the user picks another theme: it stays.
  set_cfg '.themes.activeTheme = "Other-Theme"' || return 1
  steam_run "$script" || return 1
  steam_run "$script" prepare || return 1
  [[ $(cfg .themes.activeTheme) == Other-Theme ]]
}
check "Material-Theme + matugen colors turned on once; a theme picked later is kept" theme_turned_on_once

hand_picked_theme_kept_first_time() {
  new_home
  set_cfg '.themes.activeTheme = "Other-Theme"' || return 1
  mkdir -p "$STEAM/ubuntu12_32"
  steam_run "$script" || return 1
  [[ $(cfg .themes.activeTheme) == Other-Theme ]]
}
check "a theme already picked by hand before the first activation is kept" hand_picked_theme_kept_first_time

no_activation_before_skin() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32"
  DEMIARCH_STEAM_SKIN_SOURCE=$work/no-skin steam_run env DEMIARCH_STEAM_SKIN_SOURCE="$work/no-skin" "$script" prepare || return 1
  [[ ! -e $H/.local/state/demiarch/steam-material-theme ]] || return 1
  steam_run "$script" prepare || return 1
  [[ -e $H/.local/state/demiarch/steam-material-theme && $(cfg .themes.activeTheme) == Material-Theme ]]
}
check "no activation while the skin is missing; the next prepare turns it on" no_activation_before_skin

# ── watcher ──
watcher_relinks_and_ends() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32"
  STEAM_HOLD=1 steam_bg "$script" &
  local w=$!
  wait_for 5 test -s "$work/steam-args" || return 1
  wait_for 5 hooked "$STEAM" || return 1
  # A Steam self-update puts the real library back and restarts the client.
  rm -f "$STEAM/ubuntu12_32/libXtst.so.6"; touch "$STEAM/ubuntu12_32/libXtst.so.6"
  wait_for 5 hooked "$STEAM" || { touch "$work/steam-stop"; return 1; }
  touch "$work/steam-stop"
  wait "$w" || return 1
  sleep 0.3
  ! pgrep -f "$work/fake-steam" >/dev/null && ! ps -eo args | grep -F "$script" | grep -v grep | grep -q .
}
check "watcher re-links after a Steam update and ends when Steam exits" watcher_relinks_and_ends

watcher_ends_on_signal() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32"
  STEAM_HOLD=1 steam_bg "$script" &
  local w=$!
  wait_for 5 test -s "$work/steam-args" || return 1
  # steam_bg runs "env ... demiarch-steam" in a background subshell, so $w is that subshell
  # (or env) and not the wrapper. Find the demiarch-steam process under it: the wrapper, whose
  # parent is $w; the watcher is its child in turn.
  local wrapper=$w child
  for child in $(pgrep -P "$w"); do
    tr '\0' ' ' < "/proc/$child/cmdline" | grep -qF "$script" && wrapper=$child
  done
  kill -TERM "$wrapper"
  if ! wait_for 5 bash -c "! kill -0 $wrapper 2>/dev/null"; then touch "$work/steam-stop"; return 1; fi
  wait "$w"; local rc=$?
  sleep 0.3
  (( rc == 143 || rc == 0 )) || echo "  (wrapper exit $rc)"
  ! pgrep -f "$work/fake-steam" >/dev/null && ! ps -eo args | grep -F "$script" | grep -v grep | grep -q .
}
check "wrapper stopped by SIGTERM stops Steam and leaves no watcher" watcher_ends_on_signal

# ── prepare ──
prepare_idempotent() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32"
  steam_run "$script" prepare || return 1
  [[ ! -s $work/steam-args ]] || return 1   # prepare never starts Steam
  tar -cf "$H/snap1" -C "$H" --exclude=snap1 .
  steam_run "$script" prepare || return 1
  steam_run "$script" prepare || return 1
  tar -cf "$H/snap2" -C "$H" --exclude=snap1 --exclude=snap2 .
  cmp -s "$H/snap1" "$H/snap2" && hooked "$STEAM" && skin_ok "$STEAM"
}
check "prepare is idempotent and does not start Steam" prepare_idempotent

prepare_dry_run_and_destdir() {
  new_home
  mkdir -p "$STEAM/ubuntu12_32"
  steam_run env DEMIARCH_DRY_RUN=1 "$script" prepare || return 1
  [[ ! -e $STEAM/ubuntu12_32/libXtst.so.6 && ! -e $STEAM/millennium ]] || return 1
  steam_run env DEMIARCH_DESTDIR="$work/dest" "$script" prepare || return 1
  [[ ! -e $STEAM/ubuntu12_32/libXtst.so.6 && ! -e $STEAM/millennium ]]
}
check "prepare does nothing in a dry run or with DEMIARCH_DESTDIR" prepare_dry_run_and_destdir

paths_are_millennium_themes() {
  ! grep -rn 'steamui/skins' "$repo/desktops/shared/matugen" "$repo/packages/steam/millennium-config.json" \
    "$repo/packages/steam/matugen.css" "$repo/packages/steam.conf" &&
    grep -q "steam-matugen.css" "$repo/desktops/shared/matugen/config.toml"
}
check "matugen and Millennium settings name no stale steamui/skins path" paths_are_millennium_themes

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
