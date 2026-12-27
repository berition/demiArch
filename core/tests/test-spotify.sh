#!/usr/bin/env bash
# Tests for demiarch-spotify (demiArch #96): the Spicetify matugen theme on the very first
# start. Offline and mocked: fake spotify-launcher, spicetify and notify-send on PATH record
# their calls, and a fake HOME holds the spotify-launcher install and the prefs file.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
wrapper=$repo/packages/spotify/demiarch-spotify
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then printf 'ok   %s\n' "$name"; passed=$(( passed + 1 ))
  else printf 'FAIL %s\n' "$name"; failed=$(( failed + 1 )); fi
}

bin=$work/bin
mkdir -p "$bin"

# spotify-launcher: logs its arguments. With --no-exec it "downloads" Spotify (unless
# FAKE_DOWNLOAD_FAILS is set) and never starts it; otherwise it logs a launch.
cat > "$bin/spotify-launcher" <<'MOCK'
#!/usr/bin/env bash
echo "spotify-launcher $*" >> "$LOG"
if [[ " $* " == *" --no-exec "* ]]; then
  [[ -n ${FAKE_DOWNLOAD_HANGS:-} ]] && sleep 60
  [[ -n ${FAKE_DOWNLOAD_FAILS:-} ]] && exit 1
  s=$HOME/.local/share/spotify-launcher/install/usr/share/spotify
  mkdir -p "$s/Apps"
  printf '#!/bin/sh\n' > "$s/spotify"
  chmod +x "$s/spotify"
  echo xpui > "$s/Apps/xpui.spa"
  exit 0
fi
echo "launch $*" >> "$LOG"
MOCK

# spicetify: logs its arguments and whether the Spotify files and prefs exist at that moment.
# FAKE_SPICETIFY_FAILS=1 makes backup/apply/restore fail (config still works).
cat > "$bin/spicetify" <<'MOCK'
#!/usr/bin/env bash
s=$HOME/.local/share/spotify-launcher/install/usr/share/spotify
p=${XDG_CONFIG_HOME:-$HOME/.config}/spotify/prefs
echo "spicetify $* [spotify=$([[ -x $s/spotify ]] && echo yes || echo no) prefs=$([[ -f $p ]] && echo yes || echo no)]" >> "$LOG"
[[ -n ${FAKE_SPICETIFY_FAILS:-} && " $* " != *" config "* ]] && exit 1
# Like the real spicetify: no prefs file, no patching.
[[ -f $p && -x $s/spotify ]] || exit 1
exit 0
MOCK

cat > "$bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
echo "notify-send $*" >> "$LOG"
MOCK
cat > "$bin/xdotool" <<'MOCK'
#!/usr/bin/env bash
echo "xdotool $*" >> "$LOG"
exit 1
MOCK
chmod +x "$bin"/*

# fresh: a new fake home.

fresh() {
  rm -rf "${work:?}/home"
  mkdir -p "$work/home/.config" "$work/home/.local/share"
  export HOME=$work/home LOG=$work/log
  unset XDG_CONFIG_HOME XDG_STATE_HOME FAKE_DOWNLOAD_FAILS FAKE_DOWNLOAD_HANGS FAKE_SPICETIFY_FAILS
  : > "$LOG"
}
install_spotify() {
  local s=$HOME/.local/share/spotify-launcher/install/usr/share/spotify
  mkdir -p "$s/Apps"
  printf '#!/bin/sh\n' > "$s/spotify"; chmod +x "$s/spotify"
  echo xpui > "$s/Apps/xpui.spa"
}
prefs_file() { printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/spotify/prefs"; }
write_prefs() { mkdir -p "$(dirname "$(prefs_file)")"; printf 'app.last-launched-version=1.2.3\nuser=keep-me\n' > "$(prefs_file)"; }
run() { PATH=$bin:$PATH bash "$wrapper" "$@"; }
logged() { grep -qF -- "$1" "$LOG"; }
not_logged() { ! grep -qF -- "$1" "$LOG"; }
# launcher_called: spotify-launcher itself ran (its log lines start with its name; the
# spicetify lines only mention the spotify-launcher install path).
launcher_called() { grep -q '^spotify-launcher' "$LOG"; }
not_launched_by_launcher() { ! launcher_called; }
prefs_kept() { grep -qx 'user=keep-me' "$(prefs_file)"; }
# applied_before_launch: spicetify backup apply ran, saw Spotify and prefs, before the launch.
applied_before_launch() {
  local a l
  a=$(grep -nF 'spicetify -q backup apply [spotify=yes prefs=yes]' "$LOG" | head -1 | cut -d: -f1)
  l=$(grep -n '^launch' "$LOG" | head -1 | cut -d: -f1)
  [[ -n $a && -n $l && $a -lt $l ]]
}

# 1. Very first start: nothing downloaded, no prefs.
t_first_start_nothing() {
  fresh
  run || return 1
  logged 'spotify-launcher --no-exec' && applied_before_launch \
    && [[ -f $(prefs_file) ]] && logged 'current_theme demiarch color_scheme matugen' \
    && [[ -f $HOME/.local/state/demiarch/spicetify-applied ]]
}
check "first start, nothing downloaded and no prefs: Spotify is downloaded with --no-exec, prefs seeded, theme applied before launch" \
  t_first_start_nothing

t_first_start_args() {
  fresh
  run --uri=spotify:track:abc 'spotify:album:xyz' || return 1
  logged 'launch --uri=spotify:track:abc spotify:album:xyz' && not_logged 'launch --no-exec'
}
check "first start: launch arguments (URIs) reach spotify-launcher unchanged, --no-exec only for the download" \
  t_first_start_args

# 2. Downloaded already (e.g. spotify-launcher run by hand), but never started: no prefs.
t_downloaded_no_prefs() {
  fresh; install_spotify
  run || return 1
  not_logged --no-exec && applied_before_launch && [[ -f $(prefs_file) ]]
}
check "Spotify already downloaded, no prefs: no --no-exec, prefs seeded, theme applied before launch" \
  t_downloaded_no_prefs

# 3. Not downloaded, but a prefs file exists (e.g. copied from another install).
t_prefs_kept_first_download() {
  fresh; write_prefs
  run || return 1
  logged 'spotify-launcher --no-exec' && applied_before_launch && prefs_kept
}
check "prefs already exists, Spotify not downloaded: downloaded with --no-exec, existing prefs untouched" \
  t_prefs_kept_first_download

t_prefs_empty_file_kept() {
  fresh; install_spotify
  mkdir -p "$(dirname "$(prefs_file)")"; : > "$(prefs_file)"
  run || return 1
  applied_before_launch && [[ -f $(prefs_file) && ! -s $(prefs_file) ]]
}
check "an existing empty prefs file counts as present and is left alone" t_prefs_empty_file_kept

t_prefs_dir_untouched() {
  fresh; install_spotify
  mkdir -p "$(prefs_file)"
  run || return 1
  [[ -d $(prefs_file) ]] && logged 'launch '
}
check "prefs path is a directory: left alone, Spotify still launched" t_prefs_dir_untouched

# 4. Later starts: fast path.
t_second_start_fast_path() {
  fresh
  run || return 1
  : > "$LOG"
  run spotify:track:second || return 1
  not_logged --no-exec && not_logged 'backup apply' && logged 'launch spotify:track:second'
}
check "second start: no --no-exec, no re-apply, Spotify launched with its arguments" t_second_start_fast_path

t_update_reapplies() {
  fresh; install_spotify; write_prefs
  run || return 1
  echo new-xpui > "$HOME/.local/share/spotify-launcher/install/usr/share/spotify/Apps/xpui.spa"
  : > "$LOG"
  run || return 1
  not_logged --no-exec && logged 'backup apply' && prefs_kept
}
check "after Spotify updates itself: theme applied again, no --no-exec, prefs untouched" t_update_reapplies

# 5. Failures still launch Spotify.
t_download_fails() {
  fresh
  FAKE_DOWNLOAD_FAILS=1 run || return 1
  logged 'spotify-launcher --no-exec' && logged 'launch ' && not_logged spicetify \
    && [[ ! -e $(prefs_file) ]]
}
check "--no-exec fails (offline): no prefs seeded, no spicetify, Spotify still launched" t_download_fails

t_download_hangs() {
  fresh
  local start=$SECONDS
  FAKE_DOWNLOAD_HANGS=1 DEMIARCH_SPOTIFY_PREPARE_TIMEOUT=2 run || return 1
  (( SECONDS - start < 30 )) && logged 'launch '
}
check "--no-exec hangs: bounded by the timeout, Spotify still launched" t_download_hangs

t_spicetify_fails() {
  fresh
  FAKE_SPICETIFY_FAILS=1 run || return 1
  logged 'backup apply' && logged 'restore backup apply' && logged 'notify-send -u critical Spotify' && logged 'launch '
}
check "spicetify fails: restore is tried, a notification is sent, Spotify still launched" t_spicetify_fails

t_no_spicetify() {
  fresh
  local nb=$work/nospicetify c p
  rm -rf "$nb"; mkdir -p "$nb"
  for c in spotify-launcher notify-send; do ln -sf "$bin/$c" "$nb/$c"; done
  for c in bash env mkdir chmod timeout cat sha256sum awk sleep; do
    p=$(command -v $c) && ln -sf "$p" "$nb/$c"
  done
  PATH=$nb bash "$wrapper" || return 1
  logged 'spotify-launcher --no-exec' && logged 'launch '
}
check "spicetify not installed: Spotify still downloaded and launched" t_no_spicetify

# 6. XDG_CONFIG_HOME is honored for the seeded prefs.
t_xdg_config_home() {
  fresh
  export XDG_CONFIG_HOME=$HOME/xdg
  run || return 1
  [[ -f $HOME/xdg/spotify/prefs && ! -e $HOME/.config/spotify/prefs ]] && applied_before_launch
}
check "XDG_CONFIG_HOME: the prefs file is seeded there" t_xdg_config_home

# 7. colors (matugen hook) never downloads or launches Spotify.
t_colors_no_download() {
  fresh
  run colors; local rc=$?
  (( rc == 0 )) && not_launched_by_launcher && [[ ! -e $(prefs_file) ]]
}
check "colors before Spotify was ever started: nothing downloaded, nothing launched, no prefs seeded" \
  t_colors_no_download

t_colors_refresh() {
  fresh; install_spotify; write_prefs
  run colors || return 1
  logged 'spicetify -q refresh' && not_launched_by_launcher && prefs_kept
}
check "colors with Spotify set up: refreshes the theme without starting Spotify" t_colors_refresh

# 8. colors and the Spicetify backup version (demiArch #135). The prefs file seeded before the
# first start is empty, so the first backup records an empty [Backup] version, and once Spotify
# has written its version "spicetify refresh" fails with a version mismatch.
spice_config() { printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/spicetify/config-xpui.ini"; }
write_spice_config() {
  mkdir -p "$(dirname "$(spice_config)")"
  printf '[Setting]\ncurrent_theme = demiarch\n\n[Backup]\nversion = %s\nwith    = 2.46.7\n' "$1" > "$(spice_config)"
}
backup_version() {
  awk '/^\[/ { inb = ($0 ~ /^\[Backup\]$/); next } inb && /^version/ { sub(/^[^=]*=[[:space:]]*/, ""); print; exit }' "$(spice_config)"
}
colors_setup() {
  fresh; install_spotify
  mkdir -p "$(dirname "$(prefs_file)")"
  printf 'app.last-launched-version="1.2.3.4.gabc"\nuser=keep-me\n' > "$(prefs_file)"
}

t_colors_repairs_empty_backup_version() {
  colors_setup; write_spice_config ''
  run colors || return 1
  [[ $(backup_version) == 1.2.3.4.gabc ]] && logged 'spicetify -q refresh' && prefs_kept
}
check "colors: an empty Spicetify backup version is set to the version Spotify wrote, then the theme is refreshed" \
  t_colors_repairs_empty_backup_version

t_colors_keeps_other_backup_version() {
  colors_setup; write_spice_config '1.0.0.0.gold'
  run colors || return 1
  [[ $(backup_version) == 1.0.0.0.gold ]] && logged 'spicetify -q refresh'
}
check "colors: a backup version that is set but different (Spotify updated) is left alone" \
  t_colors_keeps_other_backup_version

t_colors_no_prefs_version() {
  fresh; install_spotify
  mkdir -p "$(dirname "$(prefs_file)")"; : > "$(prefs_file)"
  write_spice_config ''
  run colors || return 1
  [[ -z $(backup_version) ]] && [[ ! -s $(prefs_file) ]]
}
check "colors: prefs without a Spotify version yet: the empty backup version stays empty" \
  t_colors_no_prefs_version

t_colors_no_reload_without_spotify() {
  colors_setup; write_spice_config ''
  DISPLAY=:0 run colors || return 1
  not_logged 'xdotool key' && not_launched_by_launcher
}
check "colors: no Spotify running, no reload key is sent and Spotify is not started" \
  t_colors_no_reload_without_spotify

# 9. colors reloads a running Spotify (demiArch #135 review). Under Hyprland the shortcut goes
# to Spotify's window through hyprctl, without xdotool. On X11 outside Hyprland, xdotool sends
# the key only when Spotify's window is confirmed active.
cat > "$bin/pgrep" <<'MOCK'
#!/usr/bin/env bash
[[ -n ${FAKE_SPOTIFY_RUNNING:-} ]] && exit 0
exit 1
MOCK
cat > "$bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
echo "hyprctl $*" >> "$LOG"
[[ ${1:-} == clients ]] && cat "$FAKE_CLIENTS"
exit 0
MOCK
# xdotool: FAKE_XDOTOOL=focused (Spotify already active), activates (Spotify becomes active
# after windowactivate), or stuck (Spotify never becomes active).
cat > "$bin/xdotool" <<'MOCK'
#!/usr/bin/env bash
echo "xdotool $*" >> "$LOG"
activated=0
grep -q 'windowactivate\|windowfocus' "$LOG" && activated=1
case ${1:-} in
  search) echo 111 ;;
  getwindowgeometry) printf '  Position: 0,0 (screen: 0)\n  Geometry: 1000x700\n' ;;
  getactivewindow)
    case ${FAKE_XDOTOOL:-stuck} in
      focused) echo 111 ;;
      activates) (( activated )) && echo 111 || echo 222 ;;
      *) echo 222 ;;
    esac ;;
esac
exit 0
MOCK
chmod +x "$bin"/*
noxdo=$work/noxdotool
rm -rf "$noxdo"; mkdir -p "$noxdo"
for c in "$bin"/*; do [[ ${c##*/} == xdotool ]] || ln -sf "$c" "$noxdo/"; done
for c in bash env mkdir chmod timeout cat sha256sum awk sleep grep sed head jq id rm; do
  p=$(command -v $c) && [[ -e $noxdo/$c ]] || ln -sf "$p" "$noxdo/$c"
done
clients_json() {
  export FAKE_CLIENTS=$work/clients.json
  printf '%s\n' "$1" > "$FAKE_CLIENTS"
}
reload_setup() { colors_setup; write_spice_config ''; export FAKE_SPOTIFY_RUNNING=1; }

t_hypr_without_xdotool() {
  reload_setup
  clients_json '[{"address":"0xabc1","class":"spotify","initialClass":"spotify","mapped":true,"size":[1000,700]},{"address":"0xdef","class":"kitty","mapped":true,"size":[1200,800]}]'
  HYPRLAND_INSTANCE_SIGNATURE=fake DISPLAY=:0 PATH=$noxdo bash "$wrapper" colors || return 1
  logged 'hyprctl dispatch hl.dsp.send_shortcut({ mods = "CTRL SHIFT", key = "R", window = "address:0xabc1" })' \
    && not_logged 'hl.dsp.focus' && not_logged 'xdotool'
}
check "colors under Hyprland without xdotool: the reload shortcut is sent to Spotify's window, focus is not moved" \
  t_hypr_without_xdotool

t_hypr_no_spotify_window() {
  reload_setup
  clients_json '[{"address":"0xdef","class":"kitty","mapped":true,"size":[1200,800]}]'
  HYPRLAND_INSTANCE_SIGNATURE=fake DISPLAY=:0 run colors || return 1
  not_logged 'send_shortcut' && not_logged 'xdotool key'
}
check "colors under Hyprland with no Spotify window listed: no shortcut and no key is sent" \
  t_hypr_no_spotify_window

t_hypr_spotify_not_running() {
  colors_setup; write_spice_config ''
  unset FAKE_SPOTIFY_RUNNING
  clients_json '[{"address":"0xabc1","class":"spotify","mapped":true,"size":[1000,700]}]'
  HYPRLAND_INSTANCE_SIGNATURE=fake DISPLAY=:0 run colors || return 1
  not_logged 'send_shortcut' && not_logged 'hyprctl'
}
check "colors under Hyprland, Spotify not running: nothing is sent" t_hypr_spotify_not_running

t_x11_not_focused() {
  reload_setup
  FAKE_XDOTOOL=stuck HYPRLAND_INSTANCE_SIGNATURE='' DISPLAY=:0 run colors || return 1
  logged 'xdotool windowactivate' && not_logged 'xdotool key'
}
check "colors on X11 outside Hyprland: Spotify does not become active, so the reload key is not sent" \
  t_x11_not_focused

t_x11_activated() {
  reload_setup
  FAKE_XDOTOOL=activates HYPRLAND_INSTANCE_SIGNATURE='' DISPLAY=:0 run colors || return 1
  logged 'xdotool key --clearmodifiers ctrl+shift+r' && logged 'xdotool windowactivate --sync 222'
}
check "colors on X11 outside Hyprland: Spotify becomes active, the reload key is sent, focus goes back" \
  t_x11_activated

t_x11_already_focused() {
  reload_setup
  FAKE_XDOTOOL=focused HYPRLAND_INSTANCE_SIGNATURE='' DISPLAY=:0 run colors || return 1
  logged 'xdotool key --clearmodifiers ctrl+shift+r' && not_logged 'windowactivate'
}
check "colors on X11 outside Hyprland: Spotify already active, the reload key is sent and focus stays" \
  t_x11_already_focused

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
