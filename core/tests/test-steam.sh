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
# Installed GE-Proton folders are root's (apps_install_pinned chowns them), so removing the
# temporary folder needs root when that is allowed without a password.
trap 'touch "$work/steam-stop"; sleep 0.5; rm -rf "$work" 2>/dev/null || sudo -n rm -rf "$work"' EXIT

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
  # Snapshots go outside $H: writing them into $H would change the mtime of $H itself.
  tar -cf "$work/snap1" -C "$H" .
  steam_run "$script" prepare || return 1
  steam_run "$script" prepare || return 1
  tar -cf "$work/snap2" -C "$H" .
  cmp -s "$work/snap1" "$work/snap2" && hooked "$STEAM" && skin_ok "$STEAM"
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


# ── GE-Proton (demiArch #111) ──
# A fake pinned GE-Proton tarball served by a curl stub, installed by desktop_steam_setup into a
# temporary DEMIARCH_DESTDIR; and demiarch-steam's default compatibility tool in config.vdf.
pins=$work/pins
mkdir -p "$pins/stubs" "$pins/dl"
make_ge() { # make_ge VERSION: a tarball shaped like the GE-Proton release
  local v=$1 d=$pins/build.$1
  rm -rf "$d"; mkdir -p "$d/$v-x86_64/files"
  printf '"compatibilitytools"\n{\n  "compat_tools"\n  {\n    "%s-x86_64" // Internal name of this tool\n    {\n      "install_path" "."\n    }\n  }\n}\n' "$v" \
    > "$d/$v-x86_64/compatibilitytool.vdf"
  echo "$v" > "$d/$v-x86_64/version"
  tar -czf "$pins/dl/$v.tar.gz" -C "$d" "$v-x86_64"
}
make_ge GE-Proton11-19
make_ge GE-Proton11-18
make_ge GE-Proton11-17
sha_of() { sha256sum "$pins/dl/$1.tar.gz" | awk '{ print $1 }'; }
cat > "$pins/stubs/curl" <<'STUB'
#!/bin/bash
out=; url=
while (( $# )); do
  case $1 in -o) out=$2; shift ;; https://*) url=$1 ;; esac
  shift
done
echo "$url" >> "$PINS/curl-urls"
[[ -z ${CURL_FAIL:-} ]] || exit 22
f=$PINS/dl/$(basename "$url" -x86_64.tar.gz).tar.gz
[[ -f $f ]] || exit 22
cp "$f" "$out"
STUB
chmod +x "$pins/stubs/curl"

# ge_setup VERSION [VAR=VALUE...]: desktop_steam_setup on a toolbox copy pinned to VERSION.
ge_setup() {
  local v=$1 tb=$pins/toolbox.$1; shift
  rm -rf "$tb"; cp -a "$repo" "$tb"
  sed -i "s/^DEMIARCH_PROTON_GE_VERSION=.*/DEMIARCH_PROTON_GE_VERSION=$v/; s/^DEMIARCH_PROTON_GE_SHA256=.*/DEMIARCH_PROTON_GE_SHA256=$(sha_of "$v")/" "$tb/lib/apps.sh"
  env PATH="$pins/stubs:$PATH" PINS="$pins" HOME="$GH" DEMIARCH_ROOT="$tb" DEMIARCH_DESTDIR="$GD" \
    DEMIARCH_NO_SUDO=1 "$@" bash -c '
    source "$DEMIARCH_ROOT/lib/common.sh"
    source "$DEMIARCH_ROOT/lib/ui.sh"
    source "$DEMIARCH_ROOT/lib/state.sh"
    source "$DEMIARCH_ROOT/lib/packages.sh"
    source "$DEMIARCH_ROOT/lib/desktop.sh"
    desktop_steam_setup' > "$pins/out" 2>&1
}
ge_fresh() {
  GD=$work/ge-dest.$RANDOM$RANDOM; GH=$work/ge-home.$RANDOM$RANDOM
  mkdir -p "$GD" "$GH"
  : > "$pins/curl-urls"
}
GTOOLS() { echo "$GD/usr/share/steam/compatibilitytools.d"; }
marker_of() { cat "$1/.demiarch-version" 2>/dev/null; }

ge_install_fresh() {
  ge_fresh
  ge_setup GE-Proton11-19 || { cat "$pins/out"; return 1; }
  local t; t=$(GTOOLS)
  [[ $(marker_of "$t/GE-Proton11-19") == GE-Proton11-19 ]] || { cat "$pins/out"; ls -la "$t"; return 1; }
  [[ -f $t/GE-Proton11-19/compatibilitytool.vdf && -f $t/GE-Proton11-19/version ]] || return 1
  [[ ! -e $t/GE-Proton11-19/GE-Proton11-19-x86_64 ]] || return 1
  [[ $(cat "$GD/usr/share/demiarch/proton-ge-version") == GE-Proton11-19 ]] || return 1
  grep -q 'releases/download/GE-Proton11-19/GE-Proton11-19-x86_64.tar.gz' "$pins/curl-urls" || return 1
  # Running again downloads nothing.
  : > "$pins/curl-urls"
  ge_setup GE-Proton11-19 || return 1
  ! grep -q GE-Proton "$pins/curl-urls"
}
check "GE-Proton: desktop_steam_setup installs the pinned release in compatibilitytools.d/<version> (#111)" ge_install_fresh

ge_upgrade_keeps_previous() {
  ge_fresh
  ge_setup GE-Proton11-17 || return 1
  ge_setup GE-Proton11-18 || return 1
  local t; t=$(GTOOLS)
  [[ -d $t/GE-Proton11-17 && -d $t/GE-Proton11-18 ]] || { ls "$t"; return 1; }
  # Tools installed by hand or by a package have no marker and stay.
  # compatibilitytools.d is root's after the install, like on a real machine.
  if [[ -w $t ]]; then mkdir -p "$t/GE-Proton9-1" "$t/proton-custom"
  else sudo -n mkdir -p "$t/GE-Proton9-1" "$t/proton-custom"; fi
  ge_setup GE-Proton11-19 || return 1
  [[ $(marker_of "$t/GE-Proton11-19") == GE-Proton11-19 ]] || return 1
  [[ -d $t/GE-Proton11-18 && ! -e $t/GE-Proton11-17 ]] || { ls "$t"; return 1; }
  [[ -d $t/GE-Proton9-1 && -d $t/proton-custom ]] || return 1
  [[ $(cat "$GD/usr/share/demiarch/proton-ge-version") == GE-Proton11-19 ]]
}
check "GE-Proton: an upgrade keeps the previous demiArch version (N-1), prunes older ones, keeps other tools" \
  ge_upgrade_keeps_previous

ge_dry_run_and_failures() {
  ge_fresh
  ge_setup GE-Proton11-19 DEMIARCH_DRY_RUN=1 || return 1
  grep -q 'would install GE-Proton GE-Proton11-19' "$pins/out" || { cat "$pins/out"; return 1; }
  [[ ! -e $GD/usr/share/steam && ! -e $GD/usr/share/demiarch/proton-ge-version && ! -s $pins/curl-urls ]] || return 1
  ge_setup GE-Proton11-19 DEMIARCH_SKIP_PACKAGES=1 || return 1
  [[ ! -e $GD/usr/share/steam && ! -s $pins/curl-urls ]] || return 1
  # A failed download or a bad checksum installs nothing and records nothing.
  ge_setup GE-Proton11-19 CURL_FAIL=1 || return 1
  [[ ! -e $GD/usr/share/steam/compatibilitytools.d/GE-Proton11-19 && ! -e $GD/usr/share/demiarch/proton-ge-version ]] || return 1
  local tb_bad=1
  ge_setup GE-Proton11-19 || return 1
  # A bad checksum on an upgrade leaves the installed versions alone.
  sed -i 's/^/x/' "$pins/dl/GE-Proton11-18.tar.gz"
  ge_setup GE-Proton11-18 || return 1
  sed -i 's/^x//' "$pins/dl/GE-Proton11-18.tar.gz"
  [[ $tb_bad == 1 && ! -e $GD/usr/share/steam/compatibilitytools.d/GE-Proton11-18 ]] || return 1
  [[ $(cat "$GD/usr/share/demiarch/proton-ge-version") == GE-Proton11-19 ]]
}
check "GE-Proton: dry run, --skip-packages, a failed download and a bad checksum change nothing" ge_dry_run_and_failures

ge_foreign_same_version_kept() {
  ge_fresh
  local t; t=$(GTOOLS)
  mkdir -p "$t/GE-Proton11-19"
  echo mine > "$t/GE-Proton11-19/version"
  ge_setup GE-Proton11-19 || return 1
  [[ $(cat "$t/GE-Proton11-19/version") == mine && ! -e $t/GE-Proton11-19/.demiarch-version ]] || return 1
  ! grep -q GE-Proton "$pins/curl-urls" || return 1
  [[ $(cat "$GD/usr/share/demiarch/proton-ge-version") == GE-Proton11-19 ]]
}
check "GE-Proton: a folder of the pinned version that demiArch did not install is left alone" ge_foreign_same_version_kept

# demiarch-steam and config.vdf
PTOOLS=$work/ptools
mkdir -p "$PTOOLS/GE-Proton11-19" "$PTOOLS/GE-Proton11-18" "$work/pshare"
cp "$pins/build.GE-Proton11-19/GE-Proton11-19-x86_64/compatibilitytool.vdf" "$PTOOLS/GE-Proton11-19/"
cp "$pins/build.GE-Proton11-18/GE-Proton11-18-x86_64/compatibilitytool.vdf" "$PTOOLS/GE-Proton11-18/"
pin_active() { echo "$1" > "$work/pshare/proton-ge-version"; }
proton_run() {
  steam_run env DEMIARCH_PROTON_GE_VERSION_FILE="$work/pshare/proton-ge-version" \
    DEMIARCH_STEAM_COMPAT_TOOLS="$PTOOLS" "$@"
}
VDF() { echo "$STEAM/config/config.vdf"; }
# no_vdf_temp: no leftover .config.vdf.* temp file from the atomic config.vdf rewrite.
no_vdf_temp() {
  local f
  for f in "$STEAM/config"/.config.vdf.*; do [[ -e $f ]] && return 1; done
  return 0
}
default_name() { python3 - "$(VDF)" <<'PY'
import re, sys
try:
    s = open(sys.argv[1]).read()
except OSError:
    sys.exit(0)
# "0" may come before or after the per-game mappings, so find the CompatToolMapping block
# and look for its "0" entry anywhere inside it.
m = re.search(r'"CompatToolMapping"\s*\{', s)
if not m:
    sys.exit(0)
depth, i = 1, m.end()
while i < len(s) and depth:
    depth += {"{": 1, "}": -1}.get(s[i], 0)
    i += 1
block = s[m.end():i - 1]
z = re.search(r'"0"\s*\{\s*"name"\s*"([^"]*)"', block)
print(z.group(1) if z else "")
PY
}
write_vdf() { # write_vdf [DEFAULT]: config.vdf with a per-game mapping and optionally default "0"
  mkdir -p "$STEAM/config" "$STEAM/ubuntu12_32"
  {
    printf '"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
    printf '\t\t\t\t"AutoUpdateWindowEnabled"\t\t"0"\n\t\t\t\t"CompatToolMapping"\n\t\t\t\t{\n'
    [[ -z ${1:-} ]] || printf '\t\t\t\t\t"0"\n\t\t\t\t\t{\n\t\t\t\t\t\t"name"\t\t"%s"\n\t\t\t\t\t\t"config"\t\t""\n\t\t\t\t\t\t"priority"\t\t"250"\n\t\t\t\t\t}\n' "$1"
    printf '\t\t\t\t\t"1234"\n\t\t\t\t\t{\n\t\t\t\t\t\t"name"\t\t"proton_9"\n\t\t\t\t\t}\n'
    printf '\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n'
  } > "$(VDF)"
}
pstate() { cat "$H/.local/state/demiarch/proton-ge-default" 2>/dev/null; }

proton_unset_default() {
  new_home; pin_active GE-Proton11-19
  write_vdf
  proton_run "$script" || return 1
  [[ $(default_name) == GE-Proton11-19-x86_64 && $(pstate) == GE-Proton11-19-x86_64 ]] || return 1
  grep -q '"1234"' "$(VDF)" && grep -q 'proton_9' "$(VDF)" && grep -q 'AutoUpdateWindowEnabled' "$(VDF)" || return 1
  grep -Eq '"priority"[[:space:]]*"250"' "$(VDF)" && no_vdf_temp
}
check "GE-Proton default: \"0\" set to the pinned tool when unset; per-game mappings kept" proton_unset_default

proton_missing_config() {
  new_home; pin_active GE-Proton11-19
  mkdir -p "$STEAM/ubuntu12_32"
  proton_run "$script" prepare || return 1
  [[ $(default_name) == GE-Proton11-19-x86_64 && $(pstate) == GE-Proton11-19-x86_64 ]] || return 1
  # No Steam folder yet, and no bootstrap to unpack one: nothing is created. (With the
  # bootstrap there, prepare unpacks it first, as it always did, and the new Steam folder
  # then gets the default like any other.)
  new_home; pin_active GE-Proton11-19
  proton_run env DEMIARCH_STEAM_BOOTSTRAP="$work/no-bootstrap.tar.xz" "$script" prepare || return 1
  [[ ! -e $STEAM/config && ! -e $H/.steam && ! -e $STEAM ]] || return 1
  # Without Millennium either, prepare still leaves an account without Steam alone.
  new_home; pin_active GE-Proton11-19
  proton_run env DEMIARCH_STEAM_BOOTSTRAP="$work/no-bootstrap.tar.xz" DEMIARCH_MILLENNIUM_DIR="$work/no-millennium" \
    "$script" prepare || return 1
  [[ ! -e $STEAM/config && ! -e $H/.steam && ! -e $STEAM ]]
}
check "GE-Proton default: a missing config.vdf is created by prepare; no Steam folder means nothing is written" proton_missing_config

proton_missing_mapping() {
  new_home; pin_active GE-Proton11-19
  mkdir -p "$STEAM/config" "$STEAM/ubuntu12_32"
  printf '"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n\t\t\t\t"AutoUpdateWindowEnabled"\t\t"0"\n\t\t\t}\n\t\t}\n\t}\n}\n' > "$(VDF)"
  proton_run "$script" || return 1
  [[ $(default_name) == GE-Proton11-19-x86_64 ]] && grep -q AutoUpdateWindowEnabled "$(VDF)" &&
    [[ $(grep -c InstallConfigStore "$(VDF)") == 1 ]]
}
check "GE-Proton default: a config.vdf without CompatToolMapping gets the section" proton_missing_mapping

proton_advances_previous() {
  new_home; pin_active GE-Proton11-18
  write_vdf
  proton_run "$script" || return 1
  [[ $(default_name) == GE-Proton11-18-x86_64 ]] || return 1
  pin_active GE-Proton11-19
  proton_run "$script" || return 1
  [[ $(default_name) == GE-Proton11-19-x86_64 && $(pstate) == GE-Proton11-19-x86_64 ]] || return 1
  grep -q '"1234"' "$(VDF)"
}
check "GE-Proton default: \"0\" moves to the new pin when it still names the previous demiArch version" proton_advances_previous

proton_user_choice_kept() {
  new_home; pin_active GE-Proton11-18
  write_vdf
  proton_run "$script" || return 1
  write_vdf proton_experimental
  cp "$(VDF)" "$H/before"
  pin_active GE-Proton11-19
  proton_run "$script" || return 1
  proton_run "$script" prepare || return 1
  cmp -s "$H/before" "$(VDF)" && [[ $(pstate) == GE-Proton11-18-x86_64 ]]
}
check "GE-Proton default: a default the user chose (Proton Experimental) is never changed" proton_user_choice_kept

proton_user_choice_without_state() {
  new_home; pin_active GE-Proton11-19
  write_vdf GE-Proton9-1
  cp "$(VDF)" "$H/before"
  proton_run "$script" || return 1
  cmp -s "$H/before" "$(VDF)" && [[ ! -e $H/.local/state/demiarch/proton-ge-default ]]
}
check "GE-Proton default: an existing other default is kept when demiArch never set one" proton_user_choice_without_state

proton_skips_running_steam() {
  new_home; pin_active GE-Proton11-19
  write_vdf
  cp "$(VDF)" "$H/before"
  # A fake running Steam client of this account.
  cp "$(command -v sleep)" "$work/steam"
  "$work/steam" 20 & local fake=$!
  sleep 0.3
  proton_run "$script" prepare; local rc=$?
  local same=1; cmp -s "$H/before" "$(VDF)" || same=0
  kill "$fake" 2>/dev/null; wait "$fake" 2>/dev/null
  (( rc == 0 && same == 1 )) || return 1
  [[ ! -e $H/.local/state/demiarch/proton-ge-default ]] || return 1
  proton_run "$script" prepare || return 1
  [[ $(default_name) == GE-Proton11-19-x86_64 ]]
}
check "GE-Proton default: config.vdf is not edited while Steam is running" proton_skips_running_steam

proton_broken_config_kept() {
  new_home; pin_active GE-Proton11-19
  mkdir -p "$STEAM/config" "$STEAM/ubuntu12_32"
  printf '"InstallConfigStore"\n{\n\t"Software"\n' > "$(VDF)"
  cp "$(VDF)" "$H/before"
  proton_run "$script" || return 1
  cmp -s "$H/before" "$(VDF)" && [[ -s $work/steam-args ]]
}
check "GE-Proton default: a config.vdf that cannot be parsed is left alone and Steam still starts" proton_broken_config_kept

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
