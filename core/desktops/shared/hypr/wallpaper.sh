#!/usr/bin/env bash
# Wallpaper and wallpaper colors, the way berition does it: pick a wallpaper, let matugen take
# the colors from it, and every program that follows matugen recolors (Hyprland borders, Ghostty,
# the bar, notifications, the launcher, the Brave Origin toolbar).
#
#   The global mode saved by the Wallpaper Manager (#415) changes start and next: "on" rotates
#   every library wallpaper, including subfolders; "custom" (the default) is the behavior
#   described above; "off" keeps the demiArch default wallpaper on screen.
#
#   wallpaper.sh start        at login: the next wallpaper in rotation (enabled/), or, with none
#                             in rotation, the active wallpaper and its colors again; with
#                             nothing recorded yet, a wallpaper from a flat folder, else the
#                             demiArch default wallpaper and its colors
#   wallpaper.sh next [DIR]   show the next wallpaper in rotation (DIR/enabled) and take its
#                             colors; with none in rotation, show the active wallpaper again
#                             and take its colors again (Super+Alt+B)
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
# any repeats. Super+Alt+B only uses wallpapers in enabled/; with none there it refreshes the
# active wallpaper instead (#193). Login (start) picks from the folder itself only when there is
# no enabled/ folder and no active wallpaper is recorded yet. A different folder:
# wallpaper.sh next /some/folder. The default wallpaper is
# ~/.config/hypr/wallpapers/demiarch-default.jpg; your own folder is never written to.
set -uo pipefail

pictures=${XDG_PICTURES_DIR:-$HOME/Pictures}
folder=${WALLPAPER_DIR:-$pictures/wallpapers}
default=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/wallpapers/demiarch-default.jpg
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
cache=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch
mkdir -p "$state" "$cache"

# One wallpaper change at a time (#160). A swap, a Wallpaper Manager apply, login, and the
# recolor at the end of demiarch update (theme) can overlap. Without a lock, two switches each
# see the other's renderer as new and leave both running, and a slower earlier matugen run can
# finish last and paint the previous wallpaper's colors over the new one's. The lock is fd 9;
# wallpaper renderers and background jobs close it so they never keep it held.
lock_wallpaper() {
  command -v flock >/dev/null 2>&1 || return 0
  exec 9>"$state/wallpaper.lock" || return 0
  flock -w 60 9 || true
}

protected_signals=0

# say MESSAGE: a wallpaper warning or error; critical urgency shows it in red and keeps it (#417).
say() { notify-send -a demiArch -u critical "Wallpaper" "$1" 2>/dev/null || echo "$1" >&2; }

is_video() {
  case ${1,,} in
    *.mp4|*.mov|*.webm|*.mkv) return 0 ;;
    *) return 1 ;;
  esac
}

extract_frame() {
  local file=$1 out=$2
  command -v ffmpeg >/dev/null || return 1
  ffmpeg -nostdin -y -loglevel error -i "$file" -vframes 1 -q:v 2 "$out" </dev/null
}

# run_matugen FRAME: run matugen in its own session with /dev/null stdio, so closing or killing
# whatever started wallpaper.sh (or breaking its pipes) cannot kill matugen partway through its
# templates (#160, #192). Close fd 9 so no post_hook daemon can leak the lock, while this shell
# holds fd 9 until matugen finishes. Restore TERM inside the detached session so timeout(1) in
# matugen post_hooks still works.
run_matugen() {
  local frame=$1
  if command -v setsid >/dev/null 2>&1; then
    setsid -w bash -c '
      exec 9>&- 2>/dev/null || true
      trap "" HUP INT PIPE
      trap - TERM
      exec matugen image "$1" --source-color-index 0 </dev/null >/dev/null 2>&1
    ' _ "$frame"
  else
    (
      exec 9>&- 2>/dev/null || true
      trap '' HUP INT PIPE
      trap - TERM
      exec matugen image "$frame" --source-color-index 0 </dev/null >/dev/null 2>&1
    )
  fi
}

# colors FILE: one frame of FILE (a picture, or a video's first frame) through matugen.
colors() {
  local file=$1 frame=$cache/wallpaper-frame.jpg rc=0 restore=0
  if (( ! protected_signals )); then
    protected_signals=1
    restore=1
    trap '' HUP INT TERM PIPE
  fi
  if is_video "$file"; then
    extract_frame "$file" "$frame" || rc=1
  else
    case ${file,,} in
      *.png|*.jpg|*.jpeg|*.webp) frame=$file ;;
      *) extract_frame "$file" "$frame" || rc=1 ;;
    esac
  fi
  if (( rc == 0 )); then
    if command -v matugen >/dev/null; then
      run_matugen "$frame" || rc=$?
    else
      say "matugen is not installed: demiarch converge adds it"
      rc=1
    fi
  fi
  if (( restore )); then
    protected_signals=0
    trap - HUP INT TERM PIPE
  fi
  return "$rc"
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

# Global Wallpaper Manager mode (#415), saved in wallpaper-mode: on (every library wallpaper
# rotates, including the ones in subfolders), custom (only enabled/ rotates, the behavior
# before #415), or off (the demiArch default wallpaper stays on screen). With no saved mode,
# custom keeps the earlier behavior unchanged.
wallpaper_mode() {
  local m
  m=$(head -n 1 "$state/wallpaper-mode" 2>/dev/null | tr -d '[:space:]' || true)
  case $m in
    on|off|custom) printf '%s' "$m" ;;
    *) printf 'custom' ;;
  esac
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

# collect_media DIR: append the supported wallpapers directly inside DIR to the array "all".
# A symlink counts only while its target exists, and is listed by its target path, so a
# wallpaper linked into enabled/ from a subfolder is the same entry as the file itself.
collect_media() {
  local dir=$1 f real
  [[ -d $dir ]] || return 0
  shopt -s nullglob nocaseglob
  for f in "$dir"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
    [[ -f $f ]] || continue
    if [[ -L $f ]]; then
      real=$(realpath -- "$f" 2>/dev/null) || continue
      all+=("$real")
    else
      all+=("$f")
    fi
  done
  shopt -u nullglob nocaseglob
}

# collect_all DIR: every library wallpaper for mode on: DIR, DIR/enabled, and each subfolder
# of DIR (one level; enabled/ and hidden folders are not library folders). Duplicates by real
# path are dropped.
collect_all() {
  local dir=$1 d name real seen=$'\n'
  local -a uniq=()
  collect_media "$dir"
  collect_media "$dir/enabled"
  shopt -s nullglob dotglob
  for d in "$dir"/*/; do
    d=${d%/}
    [[ -L $d ]] && continue
    name=${d##*/}
    [[ $name == enabled || $name == .* ]] && continue
    collect_media "$d"
  done
  shopt -u nullglob dotglob
  for f in "${all[@]}"; do
    real=$(realpath -m -- "$f" 2>/dev/null || printf '%s' "$f")
    [[ $seen == *$'\n'"$real"$'\n'* ]] && continue
    seen+=$'\n'"$real"$'\n'
    uniq+=("$f")
  done
  all=("${uniq[@]}")
}

# pick DIR: the next wallpaper. One queue per folder; a finished round starts again, never
# with the wallpaper shown last.
pick() {
  local dir key queue last next f
  local -a all=()
  dir=${1%/}
  [[ -n $dir ]] || dir=/
  if [[ $(wallpaper_mode) == on ]]; then
    # Mode on rotates the whole library, so the queue is keyed by the library folder.
    collect_all "$dir"
  else
    dir=$(rotation_dir "$dir")
    collect_media "$dir"
  fi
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

# renderer_pids: the wallpaper renderers of this user (swaybg for pictures, mpvpaper for videos).
renderer_pids() {
  local pid cmdline first second
  for pid in $(pgrep -u "$(id -u)" 2>/dev/null | sort -n); do
    cmdline=$( (tr "\0" "\n" < "/proc/$pid/cmdline") 2>/dev/null ) || continue
    first=${cmdline%%$'\n'*}; first=${first##*/}
    second=''
    [[ $cmdline == *$'\n'* ]] && { second=${cmdline#*$'\n'}; second=${second%%$'\n'*}; second=${second##*/}; }
    case $first in swaybg|mpvpaper) printf '%s ' "$pid"; continue ;; esac
    # A script run through its interpreter (the test mocks): the script is the second argument.
    case $first in bash|sh|dash) case $second in swaybg|mpvpaper) printf '%s ' "$pid" ;; esac ;; esac
  done
}

# launch CMD...: start a wallpaper renderer that outlives whatever started wallpaper.sh (the
# Wallpaper Manager, a menu, a keybind). As a transient systemd user service it lives outside
# the caller's session, so closing the caller cannot take the new wallpaper down with it (#46).
# Without a user systemd (tests, a TTY) it falls back to setsid.
launch() {
  # Not in this shell: it ignores HUP/INT/TERM during the switch, and a renderer would inherit
  # that and ignore the TERM that stops it later. The subshell puts the defaults back.
  (
  trap - HUP INT TERM PIPE
  exec 9>&- 2>/dev/null || true
  if [[ -z ${WALLPAPER_NO_SYSTEMD:-} ]] && command -v systemd-run >/dev/null \
      && [[ -n ${XDG_RUNTIME_DIR:-} && -S $XDG_RUNTIME_DIR/systemd/private ]]; then
    systemd-run --user --quiet --collect "$@" >/dev/null 2>&1 && return 0
  fi
  setsid -f "$@" >/dev/null 2>&1
  )
}

# new_renderer OLD: the pid of a renderer that is running now but was not in OLD, or nothing.
new_renderer() {
  local old=" $1 " pid
  for pid in $(renderer_pids); do
    [[ $old == *" $pid "* ]] || { printf '%s' "$pid"; return 0; }
  done
  return 1
}

# show FILE: start the new wallpaper, make sure it is really running, and only then stop the
# old one and record FILE in wallpaper-current, so "active" always means what is on screen
# (#46). Closing whatever started wallpaper.sh cannot interrupt the switch (HUP/INT/TERM are
# ignored until it is done). Returns 1, leaving the old wallpaper and wallpaper-current alone,
# when the new renderer does not start.
show() {
  local file=$1 old new='' image='' frame_tmp rc=0 restore=0
  if (( ! protected_signals )); then
    protected_signals=1
    restore=1
    trap '' HUP INT TERM PIPE
  fi
  old=$(renderer_pids)
  wait_for_monitor
  if is_video "$file" && command -v mpvpaper >/dev/null; then
    launch mpvpaper -p -o "no-audio loop" ALL "$file"
  else
    if is_video "$file"; then
      # No mpvpaper: a video shows its first frame. Extract into a temp file first, so a video
      # that fails to decode never falls back to the frame left by an earlier video. On failure
      # the old wallpaper and wallpaper-current stay as they were.
      frame_tmp=$cache/wallpaper-frame.tmp.$$.jpg
      rm -f "$frame_tmp"
      if extract_frame "$file" "$frame_tmp" && [[ -s $frame_tmp ]]; then
        mv -f "$frame_tmp" "$cache/wallpaper-frame.jpg"
        image=$cache/wallpaper-frame.jpg
      else
        rm -f "$frame_tmp"
        say "Could not show ${file##*/}: the wallpaper on screen stays as it was."
        if (( restore )); then
          protected_signals=0
          trap - HUP INT TERM PIPE
        fi
        return 1
      fi
    else
      image=$file
    fi
    if [[ -s $image ]] && command -v swaybg >/dev/null; then
      launch swaybg -m fill -i "$image"
    fi
  fi
  # Give the new renderer a moment to map, then check that it is still there.
  for _ in {1..20}; do
    new=$(new_renderer "$old") && break
    sleep 0.1
  done
  sleep 0.5
  if [[ -n $new ]] && kill -0 "$new" 2>/dev/null; then
    # shellcheck disable=SC2086  # a list of process ids
    [[ -n ${old// /} ]] && kill $old 2>/dev/null
    printf '%s\n' "$file" > "$state/wallpaper-current"
  else
    say "Could not show ${file##*/}: the wallpaper on screen stays as it was."
    rc=1
  fi
  if (( restore )); then
    protected_signals=0
    trap - HUP INT TERM PIPE
  fi
  return $rc
}

# apply FILE: show FILE, then take its colors. Signals stay ignored across both phases so a
# caller closing or crashing after show() cannot interrupt colors() / matugen (#160, #192).
apply() {
  local rc=0 restore=0
  if (( ! protected_signals )); then
    protected_signals=1
    restore=1
    trap '' HUP INT TERM PIPE
  fi
  if show "$1"; then
    colors "$1" || true
  else
    rc=1
  fi
  if (( restore )); then
    protected_signals=0
    trap - HUP INT TERM PIPE
  fi
  return "$rc"
}

# refresh_active: show the wallpaper recorded as current again and take its colors again (#193).
# When nothing is recorded yet, or the recorded file is gone, the demiArch default wallpaper is
# used; with no default either, nothing changes and the command still succeeds.
refresh_active() {
  local file
  file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  if [[ -z $file || ! -f $file ]]; then
    file=$default
  fi
  [[ -f $file ]] || return 0
  apply "$file"
}

# next DIR: Super+Alt+B and the Wallpaper Manager's "Next in Rotation" (#193). Wallpapers in
# rotation are the ones in DIR/enabled. With one or more there, show the next of them (one
# re-applies itself). With none there, or no enabled/ folder at all, refresh the active
# wallpaper and its colors instead of picking a wallpaper that is not in rotation.
next() {
  local dir=${1:-$folder} file mode
  dir=${dir%/}
  [[ -n $dir ]] || dir=/
  mode=$(wallpaper_mode)
  if [[ $mode == off ]]; then
    # Wallpapers are switched off globally (#415): keep the demiArch default on screen.
    [[ -f $default ]] && apply "$default"
    return
  fi
  if [[ $mode == on ]] && file=$(pick "$dir"); then
    apply "$file"
    return
  fi
  if [[ $mode != on && -d $dir/enabled ]] && file=$(pick "$dir"); then
    apply "$file"
    return
  fi
  refresh_active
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
  8>&- 9>&- brave-origin --refresh-platform-policy --no-startup-window </dev/null >/dev/null 2>&1 &
  return 0
}

case ${1:-next} in
  start|next|set|screen|colors|theme) lock_wallpaper ;;
esac

case ${1:-next} in
  start)
    mkdir -p "$folder"
    # The wallpaper recorded as active, if it is still there.
    current=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
    mode=$(wallpaper_mode)
    if [[ $mode == off ]]; then
      # Wallpapers are switched off globally (#415): the demiArch default and its colors.
      if [[ -f $default ]]; then
        apply "$default"
      else
        sleep 2
        screen
      fi
    elif [[ $mode == on ]] && file=$(pick "$folder"); then
      apply "$file"
    elif [[ $mode != on && -d $folder/enabled ]] && file=$(pick "$folder"); then
      # Wallpapers in rotation: the next one.
      apply "$file"
    elif [[ -n $current && -f $current ]]; then
      # Nothing in rotation, whether enabled/ is empty or was never created (no wallpaper was
      # ever toggled into rotation): keep the active wallpaper and its colors, like next does
      # (#193). Without this, a missing enabled/ made pick fall back to the library folder and
      # replace the chosen wallpaper on every login.
      refresh_active
    elif [[ ! -d $folder/enabled ]] && file=$(pick "$folder"); then
      # A flat folder with nothing recorded yet: pick from the folder.
      apply "$file"
    elif [[ -f $default ]]; then
      # Nothing to show yet: the demiArch default wallpaper and its colors.
      apply "$default"
    else
      # No default either: give the desktop a moment to draw, then use the screen.
      sleep 2
      screen
    fi ;;
  next)    next "${2:-$folder}" ;;
  set)     [[ -n ${2:-} && -f $2 ]] || { echo "usage: ${0##*/} set FILE" >&2; exit 1; }
           apply "$2" ;;
  screen)  screen ;;
  colors)  [[ -n ${2:-} && -f $2 ]] || { echo "usage: ${0##*/} colors FILE" >&2; exit 1; }
           colors "$2" ;;
  browser) browser ;;
  theme)   file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null)
           [[ -f $file ]] || file=$default
           [[ -f $file ]] && colors "$file" ;;
  *)       sed -n '2,20p' "$0" >&2; exit 1 ;;
esac
