#!/usr/bin/env bash
# The screensaver, the way Omarchy does it: the demiArch logo drawn by terminaltexteffects
# (tte) in a fullscreen Ghostty on every screen. hypridle starts it after five minutes; any key,
# moving the mouse, or moving focus away, ends it. Nothing locks on idle; locking is manual.
#
#   screensaver.sh start   one Ghostty per screen (does nothing if one is already up, or if
#                          the screensaver is turned off)
#   screensaver.sh run     what each Ghostty runs: random tte effects until there is input
#   screensaver.sh preview the screensaver now, as it is set up (also when it is off)
#   screensaver.sh stop    end a running screensaver
#   screensaver.sh idle    start hypridle with the saved settings (at login)
#   screensaver.sh settings
#                          the Screensaver settings window (dA Settings Hub)
#
# Settings (demiArch #157), saved in ~/.config/demiarch/screensaver.conf:
#   screensaver.sh status              print every setting
#   screensaver.sh enable|disable      turn the screensaver on or off
#   screensaver.sh timeout TIME        idle time before it starts: 5, 5m, 90s, 1h (default 5m)
#   screensaver.sh mode logo|slideshow
#                                      the animated logo (default), or a slideshow of the
#                                      pictures in the wallpaper rotation, every 10 seconds
#   screensaver.sh effects [LIST]      effects to play, e.g. "matrix rain"; random = random mix
#   screensaver.sh effects --list      the effect names
#   screensaver.sh art FILE|logo       custom ASCII art instead of the demiArch logo, or back
#   screensaver.sh screen-off TIME|off turn the screen off this long after it starts (default off)
#   screensaver.sh lock on|off         lock when it starts (default off)
#   screensaver.sh mouse-dismiss on|off
#                                      moving the mouse ends it (default on)
#   screensaver.sh reset               back to the defaults
#   screensaver.sh get KEY             one value (enabled, timeout, effects, art, screen-off, lock,
#                                      mouse-dismiss, mode)
#
# The logo is the dA mark, ~/.config/hypr/screensaver.txt (screensaver-small.txt on small
# screens). It fades from the wallpaper's primary color (matugen) into the demiArch cyan.
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
class=org.demiarch.screensaver
conf_dir=${XDG_CONFIG_HOME:-$HOME/.config}/hypr
logo=$conf_dir/screensaver.txt
small=$conf_dir/screensaver-small.txt
colors=$conf_dir/matugen/hyprland.lua
config=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch/screensaver.conf
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
art_copy=$state/screensaver-art.txt
idle_conf=$state/hypridle.conf
uid=$(id -u)

all_effects=(beams binarypath blackhole bouncyballs bubbles burn colorshift crumble
  decrypt errorcorrect expand fireworks matrix middleout orbittingvolley overflow pour
  print rain randomsequence rings scattered slice slide spotlights spray swarm sweep
  unstable vhstape waves wipe)

# Defaults: on, after 5 minutes, the demiArch logo, random effects, no screen off, no lock,
# mouse movement ends it.
default_for() {
  case $1 in
    enabled)    printf on ;;
    timeout)    printf 300 ;;
    effects)    printf random ;;
    art)        printf logo ;;
    screen-off) printf off ;;
    lock)       printf off ;;
    mouse-dismiss) printf on ;;
    mode)       printf logo ;;
  esac
}
keys=(enabled timeout effects art screen-off lock mouse-dismiss mode)
slideshow_pid=""

die() { echo "screensaver.sh: $*" >&2; exit 1; }

# ──────────────────────────────────────────────────────────────────────────── settings ──
known_effect() { local e; for e in "${all_effects[@]}"; do [[ $e == "$1" ]] && return 0; done; return 1; }

valid() {
  local key=$1 v=$2 e
  case $key in
    enabled|lock|mouse-dismiss) [[ $v == on || $v == off ]] ;;
    timeout)      [[ $v =~ ^[0-9]+$ ]] && (( v >= 10 && v <= 86400 )) ;;
    screen-off)   [[ $v == off ]] || { [[ $v =~ ^[0-9]+$ ]] && (( v >= 10 && v <= 86400 )); } ;;
    mode)         [[ $v == logo || $v == slideshow ]] ;;
    art)          [[ $v == logo || ( $v == /* && -s $v ) ]] ;;
    effects)
      [[ $v == random ]] && return 0
      [[ -n $v ]] || return 1
      for e in $v; do known_effect "$e" || return 1; done ;;
    *) return 1 ;;
  esac
}

# get KEY: the saved value, or the default when it is missing or not valid.
get() {
  local key=$1 value=""
  [[ -f $config ]] && value=$(sed -n "s/^$key=//p" "$config" | tail -n1)
  if ! valid "$key" "$value"; then value=$(default_for "$key"); fi
  printf '%s' "$value"
}

# save KEY VALUE: write one setting, keep the others.
save() {
  local key=$1 value=$2 k tmp
  mkdir -p "$(dirname "$config")" || die "cannot create $(dirname "$config")"
  tmp=$(mktemp "$config.XXXXXX") || die "cannot write $config"
  for k in "${keys[@]}"; do
    if [[ $k == "$key" ]]; then printf '%s=%s\n' "$k" "$value" >> "$tmp"
    else printf '%s=%s\n' "$k" "$(get "$k")" >> "$tmp"; fi
  done
  mv -f "$tmp" "$config"
}

# parse_time TIME: seconds from 5, 5m, 90s, 1h, 1.5m (a plain number is minutes).
parse_time() {
  local t=${1,,} n unit
  [[ $t =~ ^([0-9]+(\.[0-9]+)?)(s|m|min|h)?$ ]] || return 1
  n=${BASH_REMATCH[1]} unit=${BASH_REMATCH[3]}
  case $unit in
    s)     awk -v n="$n" 'BEGIN { printf "%d", n + 0.5 }' ;;
    h)     awk -v n="$n" 'BEGIN { printf "%d", n * 3600 + 0.5 }' ;;
    *)     awk -v n="$n" 'BEGIN { printf "%d", n * 60 + 0.5 }' ;;
  esac
}

# show_time SECONDS: 5m, 90s, 1h 30m.
show_time() {
  local s=$1
  if (( s % 3600 == 0 )); then printf '%dh' $(( s / 3600 ))
  elif (( s % 60 == 0 )); then printf '%dm' $(( s / 60 ))
  elif (( s > 3600 )); then printf '%dh %dm %ds' $(( s / 3600 )) $(( s % 3600 / 60 )) $(( s % 60 ))
  elif (( s > 60 )); then printf '%dm %ds' $(( s / 60 )) $(( s % 60 ))
  else printf '%ds' "$s"; fi
}

on_off() { case ${1,,} in on|yes|true|1) printf on ;; off|no|false|0) printf off ;; *) return 1 ;; esac; }

# ───────────────────────────────────────────────────────────────────────────── hypridle ──
# write_idle_conf: hypridle's config from the settings. With the defaults it does what the
# shipped hypridle.conf does: one listener, the screensaver after 300 seconds.
write_idle_conf() {
  local enabled timeout screen_off lock start
  enabled=$(get enabled) timeout=$(get timeout) screen_off=$(get screen-off) lock=$(get lock)
  mkdir -p "$state" || return 1
  {
    echo "# Written by screensaver.sh from $config (demiArch #157)."
    echo "# Change it with the Screensaver settings or screensaver.sh; edits here are overwritten."
    cat <<'GEN'
general {
    lock_cmd = pidof hyprlock || hyprlock
    before_sleep_cmd = loginctl lock-session
    after_sleep_cmd = hyprctl dispatch 'hl.dsp.dpms({ action = "enable" })'
    inhibit_sleep = 3
}
GEN
    if [[ $enabled == on ]]; then
      start="pidof hyprlock || ~/.config/hypr/screensaver.sh start"
      [[ $lock == on ]] && start="$start; loginctl lock-session"
      printf '\nlistener {\n    timeout = %s\n    on-timeout = %s\n}\n' "$timeout" "$start"
      if [[ $screen_off != off ]]; then
        printf '\nlistener {\n    timeout = %s\n' $(( timeout + screen_off ))
        printf "    on-timeout = hyprctl dispatch 'hl.dsp.dpms({ action = \"disable\" })'\n"
        printf "    on-resume = hyprctl dispatch 'hl.dsp.dpms({ action = \"enable\" })'\n}\n"
      fi
    fi
  } > "$idle_conf.tmp" && mv -f "$idle_conf.tmp" "$idle_conf"
}

# idle: start hypridle (at login) on the generated config.
idle() {
  write_idle_conf || exec hypridle
  exec hypridle -c "$idle_conf"
}

# apply_idle: rewrite the generated config and restart a running hypridle on it.
apply_idle() {
  write_idle_conf || return 0
  command -v hypridle >/dev/null || return 0
  pgrep -u "$uid" -x hypridle >/dev/null || return 0
  pkill -u "$uid" -x hypridle 2>/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do pgrep -u "$uid" -x hypridle >/dev/null || break; sleep 0.1; done
  if command -v setsid >/dev/null; then
    setsid -f hypridle -c "$idle_conf" >/dev/null 2>&1
  else
    (hypridle -c "$idle_conf" >/dev/null 2>&1 &)
  fi
  return 0
}

# ─────────────────────────────────────────────────────────────────────────── commands ──
status() {
  local t
  printf 'enabled: %s\n' "$(get enabled)"
  t=$(get timeout); printf 'timeout: %s (%s seconds)\n' "$(show_time "$t")" "$t"
  printf 'effects: %s\n' "$(get effects)"
  printf 'art: %s\n' "$(get art)"
  t=$(get screen-off)
  if [[ $t == off ]]; then printf 'screen-off: off\n'; else printf 'screen-off: %s (%s seconds)\n' "$(show_time "$t")" "$t"; fi
  printf 'lock: %s\n' "$(get lock)"
  printf 'mouse-dismiss: %s\n' "$(get mouse-dismiss)"
  printf 'mode: %s\n' "$(get mode)"
}

set_mode() {
  local v=${1:-}
  v=${v,,}
  [[ $v == logo || $v == slideshow ]] || die "mode needs logo or slideshow"
  save mode "$v"
}

set_enabled() {
  local v; v=$(on_off "${1:-}") || die "enabled needs on or off"
  save enabled "$v"; apply_idle
}

set_timeout() {
  local s
  s=$(parse_time "${1:-}") || die "timeout needs a time such as 5, 5m, 90s or 1h"
  (( s >= 10 && s <= 86400 )) || die "timeout must be between 10 seconds and 24 hours"
  save timeout "$s"; apply_idle
}

set_effects() {
  local list="" e f
  if [[ ${1:-} == --list ]]; then printf '%s\n' "${all_effects[@]}"; return 0; fi
  if (( $# == 0 )) || [[ ${1,,} == random ]]; then list=random
  else
    for e in "$@"; do
      e=${e,,}
      for f in ${e//,/ }; do
        known_effect "$f" || die "unknown effect $f (see: screensaver.sh effects --list)"
        [[ " $list " == *" $f "* ]] || list="${list:+$list }$f"
      done
    done
  fi
  save effects "$list"
}

set_art() {
  local f=${1:-}
  [[ -n $f ]] || die "art needs a text file, or logo"
  if [[ ${f,,} == logo || ${f,,} == default ]]; then
    save art logo; rm -f "$art_copy"; return 0
  fi
  # shellcheck disable=SC2088  # a leading ~ typed by the user, expanded here
  case $f in "~/"*) f=$HOME/${f#??} ;; esac
  [[ -f $f ]] || die "no such file: $f"
  [[ -s $f ]] || die "$f is empty"
  grep -q '[^[:space:]]' "$f" || die "$f has no visible characters"
  mkdir -p "$state" || die "cannot create $state"
  # Keep our own copy, so moving or deleting the original does not break the screensaver.
  if [[ $(readlink -f "$f") != "$(readlink -f "$art_copy" 2>/dev/null)" ]]; then
    cp -- "$f" "$art_copy.tmp" && mv -f "$art_copy.tmp" "$art_copy" || die "cannot copy $f"
  fi
  save art "$art_copy"
}

set_screen_off() {
  local s
  [[ -n ${1:-} ]] || die "screen-off needs a time, or off"
  if [[ $(on_off "$1" 2>/dev/null) == off ]]; then save screen-off off; apply_idle; return 0; fi
  s=$(parse_time "$1") || die "screen-off needs a time such as 10m, or off"
  (( s >= 10 && s <= 86400 )) || die "screen-off must be between 10 seconds and 24 hours"
  save screen-off "$s"; apply_idle
}

set_lock() {
  local v; v=$(on_off "${1:-}") || die "lock needs on or off"
  save lock "$v"; apply_idle
}

set_mouse_dismiss() {
  local v; v=$(on_off "${1:-}") || die "mouse-dismiss needs on or off"
  save mouse-dismiss "$v"
}

reset() {
  rm -f "$config" "$art_copy"
  apply_idle
}

get_cmd() {
  local k=${1:-}
  [[ " ${keys[*]} " == *" $k "* ]] || die "unknown setting ${k:-} (${keys[*]})"
  printf '%s\n' "$(get "$k")"
}

settings_window() {
  if command -v python3 >/dev/null && [[ -f $here/screensaver-settings.py ]]; then
    if [[ -f $here/settings-window.py ]]; then
      # Open this panel as a page of the combined Settings window (#661).
      unset DEMIARCH_ROFI_ANCHOR
      exec python3 "$here/settings-window.py" screensaver
    fi
    exec python3 "$here/screensaver-settings.py"
  fi
  die "python3 or screensaver-settings.py is missing, so the Screensaver settings window cannot open"
}

usage() { sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; }

# ─────────────────────────────────────────────────────────────────────────── screensaver ──
# rofi_pids: pids of this account's open menus, as far as they can be listed. The menus in
# demiArch (the app drawer, the power menu, Settings, Update channel, ...) are native GTK3
# windows now; a leftover process named "rofi" is still listed. The native menu layers
# (namespaces "demiarch-menu" and "demiarch-app-launcher") and any layer with namespace "rofi"
# are found through the pid hyprctl layers reports. The menu backdrops are not menus and are
# not listed, so they are left alone.
rofi_pids() {
  local pid layers
  {
    pgrep -u "$uid" -x rofi 2>/dev/null
    layers=$(hyprctl layers -j 2>/dev/null)
    local launcher_pidfile=${XDG_RUNTIME_DIR:-/tmp}/demiarch-app-launcher.$uid.pid launcher_pid=""
    if [[ -n $layers ]]; then
      for pid in $(jq -r '.. | objects | select(.namespace? == "rofi" or .namespace? == "demiarch-menu" or .namespace? == "demiarch-app-launcher") | .pid // empty' <<< "$layers" 2>/dev/null); do
        if [[ $pid =~ ^[0-9]+$ ]] && (( pid > 1 )) && [[ $(stat -c %u "/proc/$pid" 2>/dev/null) == "$uid" ]]; then
          # Never target an idle resident app-launcher daemon.
          if [[ ! -f $launcher_pidfile ]] \
            && tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | grep -qx -- '--daemon' \
            && tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | grep -qx '.*app-launcher\.py'; then
            continue
          fi
          echo "$pid"
        fi
      done
    fi
    # The native app drawer records its pid in its open-state pid file.
    if [[ -f $launcher_pidfile ]]; then
      read -r launcher_pid < "$launcher_pidfile" || true
      if [[ $launcher_pid =~ ^[0-9]+$ ]] && (( launcher_pid > 1 )) \
        && [[ $(stat -c %u "/proc/$launcher_pid" 2>/dev/null) == "$uid" ]] \
        && tr '\0' '\n' < "/proc/$launcher_pid/cmdline" 2>/dev/null | grep -qx '.*app-launcher\.py'; then
        echo "$launcher_pid"
      fi
    fi
  } | sort -un
  return 0
}

rofi_open() {
  pgrep -u "$uid" -x rofi >/dev/null 2>&1 && return 0
  [[ -n $(rofi_pids) ]]
}

# signal_rofi TERM|KILL: send the signal to every open rofi of this account.
signal_rofi() {
  local pid
  pkill "-$1" -u "$uid" -x rofi 2>/dev/null
  for pid in $(rofi_pids); do kill "-$1" "$pid" 2>/dev/null; done
  return 0
}

# wait_rofi_gone TRIES: wait up to TRIES * 0.05 s for every rofi to exit.
wait_rofi_gone() {
  local i
  for (( i = 0; i < $1; i++ )); do
    rofi_open || return 0
    sleep 0.05
  done
  ! rofi_open
}

# close_rofi: an open rofi menu is a layer-shell surface that keeps keyboard focus. While such a
# layer has focus, Hyprland gives a newly opened window no initial focus, and it skips the
# window's fullscreen rule in that case, so in Tiling mode the screensaver opened as a tiled
# window in the background (#280). Close this account's rofi before the screensaver windows
# open, and wait until it is gone. SIGTERM first; if rofi is still there after about 0.5 s,
# SIGKILL, and wait again (#239, #280).
# close_app_launcher: dismiss this account's open native app drawer (app-launcher.py) through
# its open-state pid file. When backed by the resident --daemon, dismiss via launcher.sh so
# the daemon stays warm in memory; fall back to TERM/KILL for one-shot instances or an
# unresponsive daemon. A stale pid file is removed.
close_app_launcher() {
  local pidfile=${XDG_RUNTIME_DIR:-/tmp}/demiarch-app-launcher.$uid.pid pid="" cmdline="" i
  [[ -f $pidfile ]] || return 0
  read -r pid < "$pidfile" || true
  if [[ $pid =~ ^[0-9]+$ ]] && (( pid > 1 )) \
    && [[ $(stat -c %u "/proc/$pid" 2>/dev/null) == "$uid" ]]; then
    cmdline=$(tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null || true)
    if grep -qx '.*app-launcher\.py' <<< "$cmdline"; then
      if grep -qx -- '--daemon' <<< "$cmdline" && [[ -f $here/launcher.sh ]]; then
        bash "$here/launcher.sh" dismiss >/dev/null 2>&1 || true
        for (( i = 0; i < 10; i++ )); do
          [[ -f $pidfile ]] || return 0
          sleep 0.05
        done
      fi
      kill -TERM "$pid" 2>/dev/null
      for (( i = 0; i < 10; i++ )); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.05
      done
      kill -0 "$pid" 2>/dev/null && kill -KILL "$pid" 2>/dev/null
    fi
  fi
  rm -f "$pidfile"
  return 0
}

close_rofi() {
  if [[ -f $here/demiarch_menu.py ]] && command -v python3 >/dev/null 2>&1; then
    python3 "$here/demiarch_menu.py" close >/dev/null 2>&1 || true
  fi
  close_app_launcher
  rofi_open || return 0
  signal_rofi TERM
  wait_rofi_gone 10 && return 0
  signal_rofi KILL
  wait_rofi_gone 10 || echo "screensaver.sh: rofi did not close" >&2
  return 0
}

# screensaver_windows: addresses of the screensaver windows (clients -j).
screensaver_windows() {
  hyprctl clients -j 2>/dev/null | jq -r --arg c "$class" \
    '.[] | select(.class == $c or .initialClass == $c) | .address' 2>/dev/null
}

# show_on_top [TRIES]: make every screensaver window float and fullscreen, and focus one of
# them. The "screensaver" window rule (rules.lua) already asks for floating and fullscreen,
# but Hyprland does not apply window rules when the window opens without initial focus, for
# example while a rofi layer still holds the keyboard. Setting them here covers that case too
# (#280). Floating comes first: in Tiling mode a screensaver that opened tiled would take a
# tile slot, and closing it would reflow the tiled windows underneath (#379). Without TRIES it
# returns at once when no screensaver window is listed yet.
show_on_top() {
  local tries=${1:-0} addr first="" i clients
  for (( i = 0; ; i++ )); do
    clients=$(hyprctl clients -j 2>/dev/null)
    # No window list (hyprctl missing or failing): nothing to do.
    jq -e 'type == "array"' <<< "$clients" >/dev/null 2>&1 || return 0
    first=$(screensaver_windows | head -n1)
    [[ -n $first ]] && break
    (( i < tries )) || return 0
    sleep 0.05
  done
  for addr in $(screensaver_windows); do
    hyprctl dispatch "hl.dsp.window.float({ window = \"address:$addr\", action = \"set\" })" >/dev/null 2>&1
    hyprctl dispatch "hl.dsp.window.fullscreen({ window = \"address:$addr\", mode = \"fullscreen\", action = \"set\" })" >/dev/null 2>&1
  done
  hyprctl dispatch "hl.dsp.focus({ window = \"address:$first\" })" >/dev/null 2>&1
  return 0
}

start() {
  if ! command -v tte >/dev/null; then
    if [[ $(get mode) != slideshow ]] || ! command -v python3 >/dev/null || ! command -v ffmpeg >/dev/null; then
      exit 0
    fi
  fi
  pgrep -u "$uid" -f -- "(--class=|--app-id=|-class )$class" >/dev/null && exit 0
  local focused m
  close_rofi
  local -a screensaver_args=(--class="$class" --background=#000000
    --background-opacity=1 --window-padding-x=16 --window-padding-y=16 --window-padding-balance=equal
    --window-padding-color=background
    --cursor-style-blink=false --confirm-close-surface=false --gtk-single-instance=false
    --window-decoration=none --scrollbar=never --scrollback-limit=0 -e "$0" run)
  local screensaver_cmd="ghostty ${screensaver_args[*]}"
  if [[ -f $here/app-open.sh ]]; then
    screensaver_cmd=$("$here/app-open.sh" --dry-run terminal "${screensaver_args[@]}") || screensaver_cmd="ghostty ${screensaver_args[*]}"
  fi
  focused=$(hyprctl monitors -j | jq -r '.[] | select(.focused) | .name')
  for m in $(hyprctl monitors -j | jq -r '.[].name'); do
    hyprctl dispatch "hl.dsp.focus({ monitor = \"$m\" })" >/dev/null
    # The terminal grid rarely matches the screen size. With no explicit padding, a grid that
    # fills the width leaves the leftover only above and below, which looks accidental. Give
    # every edge the same explicit padding (in points, so it scales with the display), and
    # still balance the leftover equally, so all four sides have a clear, even margin (#195).
    # That padding is 16 points, about one terminal row of Maple Mono NF at Ghostty's default
    # 12 point size, down from 32 so the outer margin is tighter (#295).
    # The flags are for this Ghostty process only, so the normal terminal keeps its own
    # settings. --scrollbar=never hides the scrollbar. --scrollback-limit=0 (Ghostty 1.4 calls
    # it --scrollback-limit-bytes, and still accepts the old name) keeps no scrollback at all,
    # so the wheel, keys and scrollbar cannot scroll the screensaver up or down (#194).
    hyprctl dispatch "hl.dsp.exec_cmd(\"$screensaver_cmd\")" >/dev/null
  done
  hyprctl dispatch "hl.dsp.focus({ monitor = \"$focused\" })" >/dev/null
  # Give the windows up to about 2 s to map, then float them and put them fullscreen and on top.
  show_on_top 40
}

# color NAME DEFAULT: a six-digit hex color from the matugen Hyprland colors, or DEFAULT.
color() {
  local hex
  hex=$(sed -n "s/.*$1 *= *\"rgba(\([0-9a-fA-F]\{6\}\).*/\1/p" "$colors" 2>/dev/null | head -n1)
  printf '%s' "${hex:-$2}"
}

# in_focus: the screensaver window is the active window. Anything else, an open rofi menu
# included, ends the screensaver: an open rofi used to keep it running in the background with
# the cursor hidden (#280).
in_focus() {
  hyprctl activewindow -j 2>/dev/null | jq -e ".class == \"$class\"" >/dev/null
}

# show_cursor: the pointer is visible again.
show_cursor() {
  hyprctl eval 'hl.config({ cursor = { invisible = false } })' >/dev/null 2>&1
}

# Mouse movement (#280). mouse_dismiss is on or off; the pointer position is read with
# hyprctl cursorpos. For mouse_grace seconds after the screensaver starts, movement only moves
# the reference point, so the click that opened Preview does not end it. After that, moving
# more than mouse_threshold pixels (Manhattan distance) from the reference point ends it;
# smaller jitter does not.
mouse_grace=1
mouse_threshold=10
mouse_dismiss=on
mouse_ref=""
mouse_started=0

cursor_pos() {
  local pos
  pos=$(hyprctl cursorpos 2>/dev/null) || return 1
  pos=${pos// /}
  [[ $pos =~ ^-?[0-9]+,-?[0-9]+$ ]] || return 1
  printf '%s' "$pos"
}

now_ms() {
  local t=${EPOCHREALTIME/[^0-9]/}
  printf '%s' "$(( 10#$t / 1000 ))"
}

mouse_moved() {
  local pos dx dy
  [[ $mouse_dismiss == on ]] || return 1
  pos=$(cursor_pos) || return 1
  if [[ -z $mouse_ref ]] || (( $(now_ms) - mouse_started < mouse_grace * 1000 )); then
    mouse_ref=$pos
    return 1
  fi
  dx=$(( ${pos%,*} - ${mouse_ref%,*} ))
  dy=$(( ${pos#*,} - ${mouse_ref#*,} ))
  (( dx < 0 )) && dx=$(( -dx ))
  (( dy < 0 )) && dy=$(( -dy ))
  (( dx + dy > mouse_threshold ))
}

# disable_close_animation: Hyprland 0.57 has no close-only window rule. The window rule
# "animation" only picks a style, and it applies to both opening and closing; "no_anim"
# turns off every animation of the window, opening included. So the screensaver rule in
# rules.lua leaves animations alone, and each screensaver window gets no_anim only here,
# right before it is closed, after its open animation has already played. With no_anim set,
# Hyprland takes no close snapshot, so the window disappears at once instead of playing
# windowsOut (popin) and fadeOut.
disable_close_animation() {
  local addr
  command -v hyprctl >/dev/null 2>&1 || return 0
  for addr in $(screensaver_windows); do
    hyprctl dispatch "hl.dsp.window.set_prop({ window = \"address:$addr\", prop = \"no_anim\", value = \"1\" })" >/dev/null 2>&1 || true
  done
}

# slideshow_running PID: the background renderer has not exited (a zombie has).
slideshow_running() {
  local line
  { IFS= read -r line < "/proc/$1/stat"; } 2>/dev/null || return 1
  line=${line##*) }
  [[ -n $line && ${line:0:1} != Z && ${line:0:1} != X ]]
}

cleanup_slideshow() {
  local pid=$slideshow_pid _
  [[ -n $pid ]] || return 0
  slideshow_pid=""
  kill -TERM "$pid" 2>/dev/null || true
  for _ in {1..20}; do
    slideshow_running "$pid" || break
    sleep 0.05
  done
  if slideshow_running "$pid"; then
    pkill -KILL -P "$pid" 2>/dev/null || true
    kill -KILL "$pid" 2>/dev/null || true
  fi
  wait "$pid" 2>/dev/null || true
  return 0
}

stop() {
  cleanup_slideshow
  show_cursor
  disable_close_animation
  pkill -u "$uid" -x tte 2>/dev/null
  pkill -u "$uid" -f -- "(--class=|--app-id=|-class )$class" 2>/dev/null
  exit 0
}

run() {
  local -a effects=()
  local a b effect file=$logo art choice
  a=$(color m_primary b9a8f7) b=4fd8ff   # lavender from the wallpaper colors into demiArch cyan
  trap stop INT TERM HUP QUIT
  # However run ends (stop, a signal, the terminal closing, an error), the cursor comes back.
  trap show_cursor EXIT
  choice=$(get effects)
  if [[ $choice == random ]]; then effects=("${all_effects[@]}"); else read -ra effects <<< "$choice"; fi
  art=$(get art)
  if [[ $art != logo ]]; then
    file=$art
  # The large logo is 43x24; a very small or very scaled screen gets the 22x12 one.
  elif (( $(tput cols) < 46 || $(tput lines) < 26 )) && [[ -f $small ]]; then file=$small; fi
  hyprctl eval 'hl.config({ cursor = { invisible = true } })' >/dev/null 2>&1
  printf '\e[?25l'
  mouse_dismiss=$(get mouse-dismiss)
  mouse_started=$(now_ms)
  mouse_ref=$(cursor_pos) || mouse_ref=""
  # The window rule may not have made this window fullscreen (see show_on_top).
  show_on_top
  local checked=0
  if [[ $(get mode) == slideshow ]]; then
    trap 'cleanup_slideshow; show_cursor' EXIT
    run_slideshow
    if ! command -v tte >/dev/null; then stop; fi
  fi
  while true; do
    # tte prep_canvas writes a full terminal of rows, then a trailing newline. At the
    # canvas height that reaches the bottom row, each finished effect scrolls into
    # scrollback. Clear the screen and the scrollback before the next effect.
    printf '\e[H\e[2J\e[3J'
    effect=${effects[RANDOM % ${#effects[@]}]}
    tte -i "$file" --frame-rate 120 --canvas-width 0 --canvas-height "$(tput lines)" \
      --anchor-canvas c --anchor-text c "$effect" --final-gradient-stops "$a" "$b" \
      --final-gradient-direction horizontal 2>/dev/null &
    while pgrep -u "$uid" -x tte >/dev/null; do
      # Short waits, so mouse movement is noticed quickly.
      if read -rsn 1 -t 0.2 || ! in_focus || mouse_moved; then stop; fi
      # For the first seconds, keep checking that the window is fullscreen and focused.
      if (( checked < 15 )); then checked=$(( checked + 1 )); show_on_top; fi
    done
  done
}

# run_slideshow: show the pictures in rotation in this same screensaver window, with the same
# input checks as the logo. Returns only when there is nothing to show; the logo then runs.
run_slideshow() {
  local helper=$here/screensaver-slideshow.py wallpaper=$here/wallpaper.sh rc=0
  command -v python3 >/dev/null && command -v ffmpeg >/dev/null || return 0
  [[ -f $helper ]] || helper=$conf_dir/screensaver-slideshow.py
  [[ -f $wallpaper ]] || wallpaper=$conf_dir/wallpaper.sh
  [[ -f $helper && -f $wallpaper ]] || return 0
  printf '\e[H\e[2J\e[3J'
  python3 "$helper" "$wallpaper" </dev/null &
  slideshow_pid=$!
  while slideshow_running "$slideshow_pid"; do
    if read -rsn 1 -t 0.2 || ! in_focus || mouse_moved; then stop; fi
    if (( checked < 15 )); then checked=$(( checked + 1 )); show_on_top; fi
  done
  wait "$slideshow_pid" || rc=$?
  slideshow_pid=""
  (( rc == 3 )) && return 0
  stop
}

case ${1:-start} in
  start)     [[ $(get enabled) == on ]] || exit 0; start ;;
  run)       run ;;
  preview)   start ;;
  stop)      stop ;;
  idle)      idle ;;
  settings|menu) settings_window ;;
  status)    status ;;
  enable)    set_enabled on ;;
  disable)   set_enabled off ;;
  timeout|idle-timeout) set_timeout "${2:-}" ;;
  mode)      if (( $# == 1 )); then printf '%s\n' "$(get mode)"; else set_mode "${2:-}"; fi ;;
  effects)   shift; set_effects "$@" ;;
  art)       set_art "${2:-}" ;;
  screen-off) set_screen_off "${2:-}" ;;
  lock)      set_lock "${2:-}" ;;
  mouse-dismiss) set_mouse_dismiss "${2:-}" ;;
  reset)     reset ;;
  get)       get_cmd "${2:-}" ;;
  write-idle-config) write_idle_conf ;;
  -h|--help) usage; exit 0 ;;
  *)         echo "screensaver.sh: unknown command $1" >&2; usage >&2; exit 1 ;;
esac
