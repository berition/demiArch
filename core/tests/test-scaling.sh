#!/usr/bin/env bash
# Tests for Hyprland monitor scaling in demiarch-steam, xdpi.sh and demiarch-spotify
# (demiArch #99 and #110).
# Offline and mocked: fake hyprctl, steam, xrdb, spotify-launcher, the Spotify binary, spicetify
# and notify-send record what they were started with, and a fake HOME holds Steam, Spotify and
# xdpi.sh. The fake xrdb only logs what it was given, so the real X server is never touched.
# MODE picks the hyprctl situation: ok (default), none (hyprctl not on PATH), fail (hyprctl
# exits 1) or nojq (jq not on PATH).
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
steam_wrapper=$repo/packages/steam/demiarch-steam
spotify_wrapper=$repo/packages/spotify/demiarch-spotify
xdpi=$repo/desktops/shared/hypr/xdpi.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then printf 'ok   %s\n' "$name"; passed=$(( passed + 1 ))
  else printf 'FAIL %s\n' "$name"; failed=$(( failed + 1 )); fi
}

bin=$work/bin tools=$work/tools MONITORS=$work/monitors
mkdir -p "$bin" "$tools" "$work/nohypr" "$work/nojq" "$work/noxrdb"

cat > "$bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
[[ $* == "monitors -j" ]] || exit 2
[[ -n ${FAKE_HYPRCTL_FAILS:-} ]] && { echo "Couldn't connect to a running Hyprland instance" >&2; exit 1; }
cat "$MONITORS"
MOCK

# steam: logs its arguments and STEAM_FORCE_DESKTOPUI_SCALING ("unset" when not set; the
# wrapper must not set it any more, #110).
cat > "$bin/steam" <<'MOCK'
#!/usr/bin/env bash
echo "steam [$*] STEAM_FORCE_DESKTOPUI_SCALING=${STEAM_FORCE_DESKTOPUI_SCALING-unset}" >> "$LOG"
MOCK

# xrdb: logs its arguments and input.
cat > "$bin/xrdb" <<'MOCK'
#!/usr/bin/env bash
echo "xrdb [$*] < $(cat | tr '\n' ' ')" >> "$XRDB_LOG"
MOCK

# spotify-launcher: logs its arguments. --no-exec never starts Spotify.
cat > "$bin/spotify-launcher" <<'MOCK'
#!/usr/bin/env bash
echo "spotify-launcher [$*]" >> "$LOG"
MOCK

# The Spotify binary spotify-launcher starts (install/usr/bin/spotify).
cat > "$tools/spotify" <<'MOCK'
#!/usr/bin/env bash
echo "spotify [$*] SPOTIFY_TEST_ENV=${SPOTIFY_TEST_ENV-unset}" >> "$LOG"
MOCK

for c in spicetify notify-send; do printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/$c"; done
chmod +x "$bin"/* "$tools/spotify"

# Tools the wrappers use; hyprctl and jq are only in $bin / $tools and left out per MODE.
for c in bash env sh mkdir chmod timeout cat sha256sum awk sleep rm cp mv ln jq python3 mktemp grep dirname sed tr readlink; do
  p=$(command -v "$c") && ln -sf "$p" "$tools/$c"
done
for c in "$bin"/*; do [[ ${c##*/} == hyprctl ]] || ln -sf "$c" "$work/nohypr/"; done
for c in "$tools"/* "$bin"/*; do [[ ${c##*/} == jq ]] || ln -sf "$c" "$work/nojq/"; done
for c in "$tools"/* "$bin"/*; do [[ ${c##*/} == xrdb ]] || ln -sf "$c" "$work/noxrdb/"; done

fresh() {
  rm -rf "${work:?}/home"
  mkdir -p "$work/home/.config/hypr" "$work/home/.local/share"
  export HOME=$work/home LOG=$work/log MONITORS=$work/monitors XRDB_LOG=$work/xrdb-log DISPLAY=:fake
  unset XDG_CONFIG_HOME XDG_STATE_HOME XDG_DATA_HOME STEAM_FORCE_DESKTOPUI_SCALING GDK_SCALE QT_SCALE_FACTOR
  : > "$LOG"; : > "$XRDB_LOG"
  ln -sf "$xdpi" "$HOME/.config/hypr/xdpi.sh"
  # Spotify downloaded, prefs written, theme already applied: the fast path.
  local s=$HOME/.local/share/spotify-launcher/install/usr/share/spotify
  mkdir -p "$s/Apps" "$HOME/.local/share/spotify-launcher/install/usr/bin" "$HOME/.config/spotify" "$HOME/.local/state/demiarch"
  printf '#!/bin/sh\n' > "$s/spotify"; chmod +x "$s/spotify"
  echo xpui > "$s/Apps/xpui.spa"
  ln -sf "$tools/spotify" "$HOME/.local/share/spotify-launcher/install/usr/bin/spotify"
  : > "$HOME/.config/spotify/prefs"
  sha256sum "$s/Apps/xpui.spa" | awk '{ print $1 }' > "$HOME/.local/state/demiarch/spicetify-applied"
  # Steam already set up.
  mkdir -p "$HOME/.local/share/Steam/ubuntu12_32" "$HOME/.local/share/Steam/steamui"
  touch "$HOME/.local/share/Steam/ubuntu12_32/steamclient.so"
}

# monitors SPEC...: each SPEC is SCALE or SCALE:focused.
monitors() {
  local out='[]' spec scale focused
  for spec in "$@"; do
    scale=${spec%%:*} focused=false
    [[ $spec == *:focused ]] && focused=true
    out=$(jq -c --argjson s "$scale" --argjson f "$focused" '. + [{name: "M", scale: $s, focused: $f}]' <<<"$out")
  done
  printf '%s\n' "$out" > "$MONITORS"
}
raw_monitors() { printf '%s\n' "$1" > "$MONITORS"; }

path_for() {
  case ${MODE:-ok} in
    none) printf '%s\n' "$work/nohypr:$tools" ;;
    nojq) printf '%s\n' "$work/nojq" ;;
    noxrdb) printf '%s\n' "$work/noxrdb" ;;
    *) printf '%s\n' "$bin:$tools" ;;
  esac
}
run_steam() {
  local p; p=$(path_for)
  if [[ ${MODE:-ok} == fail ]]; then FAKE_HYPRCTL_FAILS=1 PATH=$p DEMIARCH_STEAM_BIN=$bin/steam bash "$steam_wrapper" "$@"
  else PATH=$p DEMIARCH_STEAM_BIN=$bin/steam bash "$steam_wrapper" "$@"; fi
}
run_xdpi() {
  local p; p=$(path_for)
  if [[ ${MODE:-ok} == fail ]]; then FAKE_HYPRCTL_FAILS=1 PATH=$p bash "$xdpi"
  else PATH=$p bash "$xdpi"; fi
}
run_spotify() {
  local p; p=$(path_for)
  if [[ ${MODE:-ok} == fail ]]; then FAKE_HYPRCTL_FAILS=1 PATH=$p bash "$spotify_wrapper" "$@"
  else PATH=$p bash "$spotify_wrapper" "$@"; fi
}
logged() { grep -qxF -- "$1" "$LOG"; }
xrdb_logged() { [[ $(tr '\n' '|' < "$XRDB_LOG") == "$1" ]]; }
show() { printf '  log: %s\n  xrdb: %s\n' "$(tr '\n' '|' < "$LOG")" "$(tr '\n' '|' < "$XRDB_LOG")"; }

# expect_dpi DPI|none: xrdb -merge was given "Xft.dpi: DPI", or xrdb was not run.
expect_dpi() {
  if [[ $1 == none ]]; then xrdb_logged '' || { show; return 1; }
  else xrdb_logged "xrdb [-merge] < Xft.dpi: $1 |" || { show; return 1; }; fi
}
# expect_xdpi DPI|none: xdpi.sh itself, run as at Hyprland start.
expect_xdpi() { fresh; run_xdpi || { show; return 1; }; expect_dpi "$1"; }
# expect_steam DPI|none [ARGS...]: Steam started with its arguments, without
# STEAM_FORCE_DESKTOPUI_SCALING, after Xft.dpi was set (or not).
expect_steam() {
  local want=$1; shift
  fresh; run_steam "$@" || { show; return 1; }
  logged "steam [$*] STEAM_FORCE_DESKTOPUI_SCALING=unset" || { show; return 1; }
  expect_dpi "$want"
}
# expect_spotify_scaled SCALE [ARGS...]: Spotify started directly with the scale flag (and
# the URI passed as --uri=, as spotify-launcher does).
expect_spotify_scaled() {
  local want=$1; shift
  fresh; run_spotify "$@" || { show; return 1; }
  logged "spotify [$want] SPOTIFY_TEST_ENV=unset" || { show; return 1; }
  logged "spotify-launcher [--no-exec${*:+ $*}]" || { show; return 1; }
}
# expect_spotify_plain [ARGS...]: spotify-launcher started Spotify itself, unchanged.
expect_spotify_plain() {
  fresh; run_spotify "$@" || { show; return 1; }
  logged "spotify-launcher [$*]" && ! grep -q '^spotify ' "$LOG" && ! grep -qF -- '--no-exec' "$LOG" || { show; return 1; }
}

# 1. Focused monitor at 1.5 (another monitor at 1).
t_xdpi_15() { monitors 1 1.5:focused; expect_xdpi 144; }
check "scale 1.5 on the focused monitor: xdpi.sh merges Xft.dpi: 144" t_xdpi_15
t_steam_15() { monitors 1 1.5:focused; expect_steam 144; }
check "scale 1.5 on the focused monitor: Steam starts after Xft.dpi: 144 is set, without STEAM_FORCE_DESKTOPUI_SCALING" t_steam_15
t_spotify_15() { monitors 1 1.5:focused; expect_spotify_scaled '--force-device-scale-factor=1.5'; }
check "scale 1.5 on the focused monitor: Spotify gets --force-device-scale-factor=1.5" t_spotify_15
t_spotify_15_uri() { monitors 1.5:focused; expect_spotify_scaled '--force-device-scale-factor=1.5 --uri=spotify:track:abc' spotify:track:abc; }
check "scale 1.5: a Spotify URI still reaches Spotify, as --uri= like spotify-launcher passes it" t_spotify_15_uri
t_steam_15_args() { monitors 1.5:focused; expect_steam 144 steam://open/bigpicture; }
check "scale 1.5: Steam keeps its arguments" t_steam_15_args
t_spotify_125() { monitors 1.25:focused; expect_spotify_scaled '--force-device-scale-factor=1.25'; }
check "fractional scale 1.25 is passed on as it is" t_spotify_125
t_xdpi_125() { monitors 1.25:focused; expect_xdpi 120; }
check "scale 1.25: Xft.dpi: 120" t_xdpi_125
t_xdpi_2() { monitors 2:focused; expect_xdpi 192; }
check "scale 2: Xft.dpi: 192" t_xdpi_2
t_xdpi_175() { monitors 1.75:focused; expect_xdpi 168; }
check "scale 1.75: Xft.dpi: 168" t_xdpi_175
t_xdpi_round() { monitors 1.333333:focused; expect_xdpi 128; }
check "scale 1.333333: Xft.dpi is rounded to 128" t_xdpi_round
t_steam_noxdpi() {
  monitors 1.5:focused; fresh; rm -f "$HOME/.config/hypr/xdpi.sh"
  run_steam || { show; return 1; }
  logged 'steam [] STEAM_FORCE_DESKTOPUI_SCALING=unset' && expect_dpi none || { show; return 1; }
}
check "xdpi.sh not installed: Steam still starts" t_steam_noxdpi

# 2. Scale 1, in several spellings: Xft.dpi goes back to 96.
t_xdpi_1() { monitors 1:focused; expect_xdpi 96; }
check "scale 1: xdpi.sh merges Xft.dpi: 96" t_xdpi_1
t_steam_1() { monitors 1:focused; expect_steam 96; }
check "scale 1: Steam starts after Xft.dpi: 96 is set" t_steam_1
t_spotify_1() { monitors 1:focused; expect_spotify_plain; }
check "scale 1: Spotify is started by spotify-launcher without a scale flag" t_spotify_1
t_xdpi_100() { monitors 1.00:focused; expect_xdpi 96; }
check "scale 1.00: Xft.dpi: 96" t_xdpi_100
t_spotify_10() { monitors 1.0:focused; expect_spotify_plain; }
check "scale 1.0: Spotify is started by spotify-launcher without a scale flag" t_spotify_10

# 3. No focused monitor: the first monitor's scale.
t_xdpi_nofocus() { monitors 1.5 1; expect_xdpi 144; }
check "no focused monitor: xdpi.sh uses the first monitor's scale (1.5)" t_xdpi_nofocus
t_steam_nofocus() { monitors 1.5 1; expect_steam 144; }
check "no focused monitor: Steam uses the first monitor's scale (1.5)" t_steam_nofocus
t_spotify_nofocus() { monitors 2 1:focused; expect_spotify_plain; }
check "the focused monitor wins over the first one (first 2, focused 1: no scaling)" t_spotify_nofocus
t_xdpi_focus1() { monitors 2 1:focused; expect_xdpi 96; }
check "the focused monitor wins over the first one (first 2, focused 1: Xft.dpi: 96)" t_xdpi_focus1
t_spotify_nofocus2() { monitors 1.75 1; expect_spotify_scaled '--force-device-scale-factor=1.75'; }
check "no focused monitor: Spotify uses the first monitor's scale (1.75)" t_spotify_nofocus2

# 4. User overrides and Steam options.
t_steam_env() { monitors 1.5:focused; fresh; STEAM_FORCE_DESKTOPUI_SCALING=2 run_steam || { show; return 1; }
  logged 'steam [] STEAM_FORCE_DESKTOPUI_SCALING=2' || { show; return 1; }; }
check "STEAM_FORCE_DESKTOPUI_SCALING set by the user is left alone (Steam ignores it anyway)" t_steam_env
t_steam_flag() { monitors 1.5:focused; expect_steam 144 -forcedesktopscaling 1.25; }
check "Steam started with -forcedesktopscaling keeps it, and Xft.dpi still follows the monitor" t_steam_flag
t_spotify_flag() { monitors 1.5:focused; expect_spotify_plain --force-device-scale-factor=2; }
check "Spotify started with --force-device-scale-factor: left to spotify-launcher, unchanged" t_spotify_flag
t_spotify_ozone() { monitors 1.5:focused; expect_spotify_plain --ozone-platform=wayland; }
check "Spotify started with an ozone platform option: left to spotify-launcher, unchanged" t_spotify_ozone
t_spotify_conf() {
  monitors 1.5:focused; fresh
  printf '[spotify]\nextra_arguments = ["--force-device-scale-factor=1.2"]\n' > "$HOME/.config/spotify-launcher.conf"
  run_spotify || { show; return 1; }
  logged 'spotify-launcher []' && ! grep -q '^spotify ' "$LOG" || { show; return 1; }
}
check "spotify-launcher.conf extra_arguments set a scale: left to spotify-launcher" t_spotify_conf
t_spotify_conf_keep() {
  monitors 1.5:focused; fresh
  printf '[spotify]\nextra_arguments = ["--disable-gpu"]\nextra_env_vars = ["SPOTIFY_TEST_ENV=from-conf"]\n' > "$HOME/.config/spotify-launcher.conf"
  run_spotify spotify:album:xyz || { show; return 1; }
  logged 'spotify [--force-device-scale-factor=1.5 --disable-gpu --uri=spotify:album:xyz] SPOTIFY_TEST_ENV=from-conf' || { show; return 1; }
}
check "spotify-launcher.conf extra_arguments and extra_env_vars still reach Spotify when scaled" t_spotify_conf_keep
t_spotify_skip_update() { monitors 1.5:focused; expect_spotify_scaled '--force-device-scale-factor=1.5' --skip-update; }
check "spotify-launcher options (--skip-update) go to the --no-exec run, not to Spotify" t_spotify_skip_update

# 5. hyprctl missing or failing, jq missing, xrdb missing, bad data: nothing is set.
for mode in none fail nojq noxrdb; do
  case $mode in
    none) label="hyprctl missing" ;;
    fail) label="hyprctl failing" ;;
    nojq) label="jq missing" ;;
    noxrdb) label="xrdb missing" ;;
  esac
  t_xdpi_mode() { monitors 1.5:focused; MODE=$mode expect_xdpi none; }
  check "$label: xdpi.sh succeeds and sets nothing" t_xdpi_mode
  t_steam_mode() { monitors 1.5:focused; MODE=$mode expect_steam none; }
  check "$label: Steam still starts, Xft.dpi untouched" t_steam_mode
  if [[ $mode == noxrdb ]]; then
    t_spotify_mode() { monitors 1.5:focused; MODE=$mode expect_spotify_scaled '--force-device-scale-factor=1.5 --uri=spotify:track:abc' spotify:track:abc; }
    check "$label: Spotify scaling is unaffected" t_spotify_mode
  else
    t_spotify_mode() { monitors 1.5:focused; MODE=$mode expect_spotify_plain spotify:track:abc; }
    check "$label: Spotify still starts through spotify-launcher with its arguments" t_spotify_mode
  fi
done
t_xdpi_nodisplay() { monitors 1.5:focused; fresh; unset DISPLAY; run_xdpi || { show; return 1; }; expect_dpi none; }
check "no DISPLAY: xdpi.sh sets nothing" t_xdpi_nodisplay
t_steam_bad_json() { raw_monitors 'not json'; expect_steam none; }
check "hyprctl prints no JSON: Steam still starts, Xft.dpi untouched" t_steam_bad_json
t_xdpi_bad_json() { raw_monitors 'not json'; expect_xdpi none; }
check "hyprctl prints no JSON: xdpi.sh sets nothing" t_xdpi_bad_json
t_xdpi_bad_scale() { raw_monitors '[{"scale": "auto", "focused": true}]'; expect_xdpi none; }
check "a scale that is not a number: xdpi.sh sets nothing" t_xdpi_bad_scale
t_xdpi_zero() { raw_monitors '[{"scale": 0, "focused": true}]'; expect_xdpi none; }
check "a scale of 0: xdpi.sh sets nothing" t_xdpi_zero
t_spotify_bad_scale() { raw_monitors '[{"scale": "auto", "focused": true}]'; expect_spotify_plain; }
check "a scale that is not a number: Spotify still starts, without scaling" t_spotify_bad_scale
t_steam_empty() { raw_monitors '[]'; expect_steam none; }
check "no monitors reported: Steam still starts, Xft.dpi untouched" t_steam_empty
t_xdpi_empty() { raw_monitors '[]'; expect_xdpi none; }
check "no monitors reported (headless): xdpi.sh sets nothing" t_xdpi_empty

# 6. colors (matugen hook) never starts Steam or Spotify, and leaves Xft.dpi alone.
t_colors() {
  monitors 1.5:focused; fresh
  run_spotify colors && run_steam colors || { show; return 1; }
  [[ ! -s $LOG ]] && expect_dpi none || { show; return 1; }
}
check "colors: neither wrapper starts Steam or Spotify" t_colors

# 7. Wired in: autostart, both desktop profiles, display.sh and the xrdb package.
t_autostart() { grep -q 'hypr/xdpi.sh' "$repo/desktops/shared/hypr/autostart.lua"; }
check "autostart.lua runs xdpi.sh at Hyprland start" t_autostart
t_profiles() {
  local d
  for d in floating tiling; do
    [[ " $(grep '^links=' "$repo/desktops/$d/profile.conf") " == *" shared/hypr/xdpi.sh:hypr/xdpi.sh "* ]] || return 1
  done
  [[ -x $xdpi ]]
}
check "both desktops link xdpi.sh into ~/.config/hypr, and it is executable" t_profiles
t_display() { grep -q 'sync_xdpi' "$repo/desktops/shared/hypr/displays.py"; }
check "display.sh syncs Xft.dpi after display changes" t_display
t_package() { [[ $(grep '^repo=' "$repo/packages/hyprland.conf") == *xorg-xrdb* ]]; }
check "the Hyprland package list installs xorg-xrdb" t_package
t_stale() { ! grep -q 'STEAM_FORCE_DESKTOPUI_SCALING=' "$steam_wrapper"; }
check "demiarch-steam no longer exports STEAM_FORCE_DESKTOPUI_SCALING" t_stale

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
