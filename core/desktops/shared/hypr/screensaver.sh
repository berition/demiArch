#!/usr/bin/env bash
# The screensaver, the way Omarchy does it: the demiArch logo drawn by terminaltexteffects
# (tte) in a fullscreen Ghostty on every screen. hypridle starts it after five minutes; any key,
# or moving focus away, ends it. Nothing locks on idle; locking is manual.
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
#   screensaver.sh effects [LIST]      effects to play, e.g. "matrix rain"; random = random mix
#   screensaver.sh effects --list      the effect names
#   screensaver.sh art FILE|logo       custom ASCII art instead of the demiArch logo, or back
#   screensaver.sh screen-off TIME|off turn the screen off this long after it starts (default off)
#   screensaver.sh lock on|off         lock when it starts (default off)
#   screensaver.sh reset               back to the defaults
#   screensaver.sh get KEY             one value (enabled, timeout, effects, art, screen-off, lock)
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

# Defaults: on, after 5 minutes, the demiArch logo, random effects, no screen off, no lock.
default_for() {
  case $1 in
    enabled)    printf on ;;
    timeout)    printf 300 ;;
    effects)    printf random ;;
    art)        printf logo ;;
    screen-off) printf off ;;
    lock)       printf off ;;
  esac
}
keys=(enabled timeout effects art screen-off lock)

die() { echo "screensaver.sh: $*" >&2; exit 1; }

# ──────────────────────────────────────────────────────────────────────────── settings ──
known_effect() { local e; for e in "${all_effects[@]}"; do [[ $e == "$1" ]] && return 0; done; return 1; }

valid() {
  local key=$1 v=$2 e
  case $key in
    enabled|lock) [[ $v == on || $v == off ]] ;;
    timeout)      [[ $v =~ ^[0-9]+$ ]] && (( v >= 10 && v <= 86400 )) ;;
    screen-off)   [[ $v == off ]] || { [[ $v =~ ^[0-9]+$ ]] && (( v >= 10 && v <= 86400 )); } ;;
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
    exec python3 "$here/screensaver-settings.py"
  fi
  die "python3 or screensaver-settings.py is missing, so the Screensaver settings window cannot open"
}

usage() { sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; }

# ─────────────────────────────────────────────────────────────────────────── screensaver ──
# close_rofi: an open rofi menu is a layer-shell surface that keeps keyboard focus, so the
# screensaver window never becomes the active window and the focus check in run ends it after
# a moment. Close this account's rofi first, and give it a moment to go away (#239).
close_rofi() {
  pgrep -u "$uid" -x rofi >/dev/null || return 0
  pkill -u "$uid" -x rofi 2>/dev/null
  local _
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    pgrep -u "$uid" -x rofi >/dev/null || return 0
    sleep 0.05
  done
  return 0
}

start() {
  command -v tte >/dev/null || exit 0
  pgrep -u "$uid" -f -- "--class=$class" >/dev/null && exit 0
  local focused m
  close_rofi
  focused=$(hyprctl monitors -j | jq -r '.[] | select(.focused) | .name')
  for m in $(hyprctl monitors -j | jq -r '.[].name'); do
    hyprctl dispatch "hl.dsp.focus({ monitor = \"$m\" })" >/dev/null
    # The terminal grid rarely matches the screen size. With no explicit padding, a grid that
    # fills the width leaves the leftover only above and below, which looks accidental. Give
    # every edge the same explicit padding (in points, so it scales with the display), and
    # still balance the leftover equally, so all four sides have a clear, even margin (#195).
    # The flags are for this Ghostty process only, so the normal terminal keeps its own
    # settings. --scrollbar=never hides the scrollbar. --scrollback-limit=0 (Ghostty 1.4 calls
    # it --scrollback-limit-bytes, and still accepts the old name) keeps no scrollback at all,
    # so the wheel, keys and scrollbar cannot scroll the screensaver up or down (#194).
    hyprctl dispatch "hl.dsp.exec_cmd(\"ghostty --class=$class --background=#000000 \
--background-opacity=1 --window-padding-x=32 --window-padding-y=32 --window-padding-balance=equal \
--window-padding-color=background \
--cursor-style-blink=false --confirm-close-surface=false --gtk-single-instance=false \
--scrollbar=never --scrollback-limit=0 -e $0 run\")" >/dev/null
  done
  hyprctl dispatch "hl.dsp.focus({ monitor = \"$focused\" })" >/dev/null
}

# color NAME DEFAULT: a six-digit hex color from the matugen Hyprland colors, or DEFAULT.
color() {
  local hex
  hex=$(sed -n "s/.*$1 *= *\"rgba(\([0-9a-fA-F]\{6\}\).*/\1/p" "$colors" 2>/dev/null | head -n1)
  printf '%s' "${hex:-$2}"
}

# in_focus: the screensaver window is the active window. When it is not, but a rofi menu of
# this account is open (opened while the screensaver runs, or not closed yet), the layer-shell
# menu holds keyboard focus and the active window is whatever was focused before. That is not
# the user moving to another window, so the screensaver stays (#239).
in_focus() {
  hyprctl activewindow -j 2>/dev/null | jq -e ".class == \"$class\"" >/dev/null && return 0
  pgrep -u "$uid" -x rofi >/dev/null
}

stop() {
  hyprctl eval 'hl.config({ cursor = { invisible = false } })' >/dev/null 2>&1
  pkill -u "$uid" -x tte 2>/dev/null
  pkill -u "$uid" -f -- "--class=$class" 2>/dev/null
  exit 0
}

run() {
  local -a effects=()
  local a b effect file=$logo art choice
  a=$(color m_primary b9a8f7) b=4fd8ff   # lavender from the wallpaper colors into demiArch cyan
  trap stop INT TERM HUP QUIT
  choice=$(get effects)
  if [[ $choice == random ]]; then effects=("${all_effects[@]}"); else read -ra effects <<< "$choice"; fi
  art=$(get art)
  if [[ $art != logo ]]; then
    file=$art
  # The large logo is 43x24; a very small or very scaled screen gets the 22x12 one.
  elif (( $(tput cols) < 46 || $(tput lines) < 26 )) && [[ -f $small ]]; then file=$small; fi
  hyprctl eval 'hl.config({ cursor = { invisible = true } })' >/dev/null 2>&1
  printf '\e[?25l'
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
      if read -rsn 1 -t 2 || ! in_focus; then stop; fi
    done
  done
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
  effects)   shift; set_effects "$@" ;;
  art)       set_art "${2:-}" ;;
  screen-off) set_screen_off "${2:-}" ;;
  lock)      set_lock "${2:-}" ;;
  reset)     reset ;;
  get)       get_cmd "${2:-}" ;;
  write-idle-config) write_idle_conf ;;
  -h|--help) usage; exit 0 ;;
  *)         echo "screensaver.sh: unknown command $1" >&2; usage >&2; exit 1 ;;
esac
