#!/usr/bin/env bash
# Wallpaper and wallpaper colors, the way berition does it: pick a wallpaper, let matugen take
# the colors from it, and every program that follows matugen recolors (Hyprland borders, Ghostty,
# the bar, notifications, the launcher, the Brave Origin toolbar).
#
#   wallpaper.sh start        at login: the next wallpaper from the folder, or, with an empty
#                             folder, the demiArch default wallpaper and its colors
#   wallpaper.sh next [DIR]   show the next wallpaper and take its colors (Super+Alt+B)
#   wallpaper.sh set FILE     show one specific picture or video and take its colors
#   wallpaper.sh screen       take the colors from a picture of the screen (Super+Alt+C)
#   wallpaper.sh colors FILE  take the colors from one picture or video
#   wallpaper.sh theme        run matugen again on the wallpaper shown last (demiarch rebuild)
#   wallpaper.sh browser      tell a running Brave Origin about a new toolbar color (matugen runs it)
#
# Wallpapers live in ~/Pictures/wallpapers (pictures, or .mp4/.mov/.webm/.mkv videos when mpvpaper
# is installed; without it a video shows its first frame). When an enabled/ subfolder exists,
# rotation picks only from enabled/ so toggled-off wallpapers stay in the library folder without
# being deleted (managed by wallpaper-manager.sh). Each wallpaper in rotation is shown once before
# any repeats. A different folder: wallpaper.sh next /some/folder. The default wallpaper is
# ~/.config/hypr/wallpapers/demiarch-default.jpg; your own folder is never written to.
set -uo pipefail

pictures=${XDG_PICTURES_DIR:-$HOME/Pictures}
folder=${WALLPAPER_DIR:-$pictures/wallpapers}
default=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/wallpapers/demiarch-default.jpg
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
cache=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch
mkdir -p "$state" "$cache"

say() { notify-send -a demiArch "Wallpaper" "$1" 2>/dev/null || echo "$1" >&2; }

is_video() {
  case ${1,,} in
    *.mp4|*.mov|*.webm|*.mkv) return 0 ;;
    *) return 1 ;;
  esac
}

extract_frame() {
  local file=$1 out=$2
  command -v ffmpeg >/dev/null || return 1
  ffmpeg -y -loglevel error -i "$file" -vframes 1 -q:v 2 "$out"
}

# colors FILE: one frame of FILE (a picture, or a video's first frame) through matugen.
colors() {
  local file=$1 frame=$cache/wallpaper-frame.jpg
  printf '%s\n' "$file" > "$state/wallpaper-current"
  if is_video "$file"; then
    extract_frame "$file" "$frame" || return 1
  else
    case ${file,,} in
      *.png|*.jpg|*.jpeg|*.webp) frame=$file ;;
      *) extract_frame "$file" "$frame" || return 1 ;;
    esac
  fi
  command -v matugen >/dev/null || { say "matugen is not installed: demiarch converge adds it"; return 1; }
  matugen image "$frame" --source-color-index 0 >/dev/null
}

# screen: a picture of the screen under the mouse, then its colors.
screen() {
  local shot=$cache/screen.png
  wait_for_monitor
  grim "$shot" 2>/dev/null || { say "could not take a picture of the screen"; return 1; }
  colors "$shot"
}

wait_for_monitor() {
  for _ in {1..40}; do
    hyprctl monitors 2>/dev/null | grep -q '^Monitor' && return 0
    sleep 0.25
  done
}

# rotation_dir DIR: when DIR/enabled exists, rotation reads only from DIR/enabled; otherwise
# DIR itself (keeping plain flat folders working as before).
rotation_dir() {
  local dir=${1%/}
  if [[ -d $dir/enabled ]]; then
    printf '%s' "$dir/enabled"
  else
    printf '%s' "$dir"
  fi
}

# pick DIR: the next wallpaper. One queue per folder; a finished round starts again, never
# with the wallpaper shown last.
pick() {
  local dir key queue last next f
  local -a all=()
  dir=$(rotation_dir "$1")
  shopt -s nullglob nocaseglob
  for f in "$dir"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do [[ -f $f ]] && all+=("$f"); done
  shopt -u nullglob nocaseglob
  (( ${#all[@]} )) || return 1
  key=$(realpath "$dir" | sha256sum | cut -c1-12)
  queue=$state/wallpapers-$key.queue last=$state/wallpapers-$key.last
  touch "$queue"
  # Drop files that are gone; refill when the round is over.
  grep -sxFf <(printf '%s\n' "${all[@]}") "$queue" > "$queue.tmp" || true
  if [[ ! -s $queue.tmp ]]; then
    printf '%s\n' "${all[@]}" | grep -vxF -- "$(cat "$last" 2>/dev/null)" > "$queue.tmp" || true
    [[ -s $queue.tmp ]] || printf '%s\n' "${all[@]}" > "$queue.tmp"
  fi
  next=$(shuf -n 1 "$queue.tmp")
  grep -vxF -- "$next" "$queue.tmp" > "$queue" || true
  rm -f "$queue.tmp"
  printf '%s\n' "$next" > "$last"
  printf '%s' "$next"
}

# show FILE: the new wallpaper starts before the old one stops, so nothing flashes.
show() {
  local file=$1 old
  old=$(pgrep -x -u "$(id -u)" 'swaybg|mpvpaper' | tr '\n' ' ')
  wait_for_monitor
  if is_video "$file"; then
    if command -v mpvpaper >/dev/null; then
      setsid -f mpvpaper -p -o "no-audio loop" ALL "$file" >/dev/null 2>&1
    else
      [[ -s $cache/wallpaper-frame.jpg ]] || extract_frame "$file" "$cache/wallpaper-frame.jpg" || true
      setsid -f swaybg -m fill -i "$cache/wallpaper-frame.jpg" >/dev/null 2>&1
    fi
  else
    setsid -f swaybg -m fill -i "$file" >/dev/null 2>&1
  fi
  sleep 1
  # shellcheck disable=SC2086  # a list of process ids
  [[ -n $old ]] && kill $old 2>/dev/null
  return 0
}

set_wallpaper() {
  local file=$1
  colors "$file"
  show "$file"
}

next() {
  local dir=${1:-$folder} file
  if ! file=$(pick "$dir"); then
    [[ -f $default ]] || { say "No wallpapers in $dir yet. Add pictures there, then press Super+Alt+B."; return 1; }
    file=$default
  fi
  colors "$file"
  show "$file"
}

# browser: matugen has written the toolbar color to ~/.local/state/demiarch/brave-color. A root
# path unit (demiarch-browser-color.path) puts it into Brave's policy; no sudo here. Once the
# policy has it, a running Brave Origin is told to read it again.
browser() {
  local hex policy=/etc/brave/policies/managed/color.json
  hex=$(head -c 64 "$state/brave-color" 2>/dev/null | tr -d '#[:space:]')
  hex=${hex,,}
  [[ $hex =~ ^[0-9a-f]{6}$ ]] || return 0
  pgrep -u "$(id -u)" -f '/opt/brave-origin(-bin)?/brave' >/dev/null || return 0
  for _ in {1..20}; do
    grep -qi "#$hex" "$policy" 2>/dev/null && break
    sleep 0.25
  done
  brave-origin --refresh-platform-policy --no-startup-window >/dev/null 2>&1 &
  return 0
}

case ${1:-next} in
  start)
    mkdir -p "$folder"
    if file=$(pick "$folder"); then
      colors "$file"
      show "$file"
    elif [[ -f $default ]]; then
      # Nothing in the folder yet: the demiArch default wallpaper and its colors.
      colors "$default"
      show "$default"
    else
      # No default either: give the desktop a moment to draw, then use the screen.
      sleep 2
      screen
    fi ;;
  next)    next "${2:-$folder}" ;;
  set)     [[ -n ${2:-} && -f $2 ]] || { echo "usage: ${0##*/} set FILE" >&2; exit 1; }
           set_wallpaper "$2" ;;
  screen)  screen ;;
  colors)  [[ -n ${2:-} && -f $2 ]] || { echo "usage: ${0##*/} colors FILE" >&2; exit 1; }
           colors "$2" ;;
  browser) browser ;;
  theme)   file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null)
           [[ -f $file ]] || file=$default
           [[ -f $file ]] && colors "$file" ;;
  *)       sed -n '2,20p' "$0" >&2; exit 1 ;;
esac
