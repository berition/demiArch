#!/usr/bin/env bash
# Wallpaper and wallpaper colors: pick a wallpaper, let matugen take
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
#   wallpaper.sh restore      show the current wallpaper again if a monitor has no wallpaper surface (#611)
#   wallpaper.sh watch        watch for monitors reconnecting and restore a missing wallpaper (#611)
#   wallpaper.sh migrate      move ~/Pictures/wallpapers and saved wallpaper paths to ~/Pictures/Wallpapers (#457)
#   wallpaper.sh scheme       print the matugen color scheme in use (scheme-expressive by default)
#   wallpaper.sh scheme NAME  save a color scheme and re-theme the active wallpaper with it
#                             (NAME is scheme-vibrant, or vibrant, Vibrant, tonal_spot, ...)
#   wallpaper.sh schemes      list the supported matugen color schemes
#   wallpaper.sh rotation-images
#                             print the pictures in rotation, separated by NUL bytes (no videos);
#                             changes nothing
#   wallpaper.sh browser      tell a running Brave Origin about a new toolbar color (matugen runs it)
#
# Wallpapers live in ~/Pictures/Wallpapers (pictures, or .mp4/.mov/.webm/.mkv videos when mpvpaper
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
folder=${WALLPAPER_DIR:-$pictures/Wallpapers}
default=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/wallpapers/demiarch-default.jpg
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
cache=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch
if [[ ${1:-} == migrate-color-scheme ]]; then
  [[ ! -e $state/color-scheme-expressive-migrated && ! -L $state/color-scheme-expressive-migrated ]] || exit 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} && ${DEMIARCH_DRY_RUN:-} != 0 ]]; then
    echo "would switch the color scheme to scheme-expressive once"
    exit 0
  fi
fi
[[ ${1:-} == rotation-images ]] || mkdir -p "$state" "$cache"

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

# Color scheme (#574): the matugen scheme type (-t) used for every palette. Saved in
# color-scheme; scheme-expressive when nothing is saved, or the saved value is not one of
# the supported schemes.
color_schemes=(scheme-fruit-salad scheme-tonal-spot scheme-vibrant scheme-expressive
               scheme-rainbow scheme-fidelity scheme-content scheme-neutral scheme-monochrome)

# normalize_scheme NAME: print the canonical scheme-* name for NAME, accepting the full name
# or the shorthand without "scheme-", in any case, with spaces or underscores for hyphens.
# Returns 1 for an unknown name.
normalize_scheme() {
  local name=${1,,} s
  name=${name#"${name%%[![:space:]]*}"}
  name=${name%"${name##*[![:space:]]}"}
  name=${name//_/-}
  name=${name// /-}
  [[ $name == scheme-* ]] || name=scheme-$name
  for s in "${color_schemes[@]}"; do
    [[ $name == "$s" ]] && { printf '%s' "$s"; return 0; }
  done
  return 1
}

# color_scheme: the saved scheme, or scheme-expressive when it is unset, empty, invalid, or
# a symlink.
color_scheme() {
  local saved=''
  if [[ -f $state/color-scheme && ! -L $state/color-scheme ]]; then
    saved=$(head -n 1 "$state/color-scheme" 2>/dev/null || true)
  fi
  normalize_scheme "$saved" 2>/dev/null || printf 'scheme-expressive'
}

# save_color_scheme SCHEME: write SCHEME atomically (temp file + rename). A symlink at
# color-scheme is replaced by the rename, never written through.
save_color_scheme() {
  local tmp
  [[ -d $state && ! -L $state ]] || { echo "${0##*/}: $state is not a directory" >&2; return 1; }
  tmp=$(mktemp "$state/.color-scheme.XXXXXX") || return 1
  if printf '%s\n' "$1" > "$tmp" && chmod 644 "$tmp" && mv -fT -- "$tmp" "$state/color-scheme"; then
    return 0
  fi
  rm -f -- "$tmp"
  return 1
}

# scheme [NAME]: without NAME, print the active scheme. With NAME, save it and re-theme the
# wallpaper shown last (like theme), so the new scheme shows right away. With nothing recorded
# yet, the demiArch default wallpaper is re-themed; with no wallpaper at all, the scheme is
# still saved.
scheme_command() {
  local name scheme file
  if (( $# == 0 )); then
    color_scheme; printf '\n'
    return 0
  fi
  if (( $# > 1 )); then
    echo "usage: ${0##*/} scheme [NAME]" >&2
    return 1
  fi
  name=$1
  if [[ -z $name ]] || ! scheme=$(normalize_scheme "$name"); then
    echo "${0##*/}: unknown color scheme: $name (see ${0##*/} schemes)" >&2
    return 1
  fi
  save_color_scheme "$scheme" || { echo "${0##*/}: could not save the color scheme" >&2; return 1; }
  # A choice made with this version stays through later updates.
  if [[ ! -e $color_scheme_marker && ! -L $color_scheme_marker ]]; then
    write_color_scheme_marker || { echo "${0##*/}: could not record the color scheme choice" >&2; return 1; }
  fi
  printf '%s\n' "$scheme"
  lock_wallpaper
  file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  [[ -f $file && -r $file ]] || file=$default
  if [[ -f $file && -r $file ]]; then
    colors "$file"
  fi
  return 0
}


# migrate_color_scheme [deferred]: switch an existing install to Expressive once. The rebuild
# uses deferred because it regenerates the colors right afterwards. The marker keeps later
# choices made in Settings or from the command line.
color_scheme_marker=$state/color-scheme-expressive-migrated
write_color_scheme_marker() {
  local tmp
  [[ -d $state && ! -L $state ]] || return 1
  tmp=$(mktemp "$state/.color-scheme.XXXXXX") || return 1
  if printf 'scheme-expressive\n' > "$tmp" && chmod 644 "$tmp" \
      && mv -fT -- "$tmp" "$color_scheme_marker"; then
    return 0
  fi
  rm -f -- "$tmp"
  return 1
}

migrate_color_scheme() {
  [[ ! -e $color_scheme_marker && ! -L $color_scheme_marker ]] || return 0
  if [[ -n ${DEMIARCH_DRY_RUN:-} && ${DEMIARCH_DRY_RUN:-} != 0 ]]; then
    echo "would switch the color scheme to scheme-expressive once"
    return 0
  fi
  if ! save_color_scheme scheme-expressive || ! write_color_scheme_marker; then
    echo "${0##*/}: could not switch the color scheme to scheme-expressive" >&2
    return 1
  fi
  [[ ${1:-} != deferred ]] || return 0
  local file
  file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  [[ -f $file && -r $file ]] || file=$default
  if [[ -f $file && -r $file ]]; then
    colors "$file"
  fi
  return 0
}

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
  local frame=$1 scheme
  scheme=$(color_scheme)
  if command -v setsid >/dev/null 2>&1; then
    setsid -w bash -c '
      exec 9>&- 2>/dev/null || true
      trap "" HUP INT PIPE
      trap - TERM
      exec matugen image "$1" --source-color-index 0 -t "$2" </dev/null >/dev/null 2>&1
    ' _ "$frame" "$scheme"
  else
    (
      exec 9>&- 2>/dev/null || true
      trap '' HUP INT PIPE
      trap - TERM
      exec matugen image "$frame" --source-color-index 0 -t "$scheme" </dev/null >/dev/null 2>&1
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

# rotation_images: the still pictures that next rotates, as NUL-separated real paths (#599).
# Read only: no lock, no migration, and the rotation queue is left alone.
rotation_images() {
  local dir=${folder%/} mode f real seen=$'\n'
  local -a all=()
  [[ -n $dir ]] || dir=/
  # Before the folder migration, read the old library without moving it.
  if [[ -z ${WALLPAPER_DIR:-} && ! -e $dir && -d ${pictures%/}/wallpapers ]]; then
    dir=${pictures%/}/wallpapers
  fi
  mode=$(wallpaper_mode)
  if [[ $mode == on ]]; then
    collect_all "$dir"
  elif [[ $mode == custom && -d $dir/enabled ]]; then
    collect_media "$(rotation_dir "$dir")"
  fi
  for f in "${all[@]}"; do
    [[ -f $f && -r $f ]] || continue
    is_video "$f" && continue
    real=$(realpath -- "$f" 2>/dev/null) || continue
    is_video "$real" && continue
    [[ $seen == *$'\n'"$real"$'\n'* ]] && continue
    seen+=$real$'\n'
    printf '%s\0' "$real"
  done
  return 0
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
  for pid in $(pgrep -u "$(id -u)" -f 'swaybg|mpvpaper' 2>/dev/null | sort -n); do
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
  # The monitor watcher holds its single-instance lock on fd 8 (#611).
  exec 8>&- 2>/dev/null || true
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
  # Never hand a missing or unreadable file to swaybg or mpvpaper (#457).
  if [[ ! -f $file || ! -r $file ]]; then
    if (( restore )); then
      protected_signals=0
      trap - HUP INT TERM PIPE
    fi
    return 1
  fi
  old=$(renderer_pids)
  wait_for_monitor
  if is_video "$file" && command -v mpvpaper >/dev/null; then
    launch mpvpaper -p -o "no-audio loop quiet" ALL "$file"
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

# Monitor reconnect (#611): turning a monitor off disconnects its output. Hyprland then sends
# "closed" to the layer surfaces on it (Hyprland 0.57.2 Monitor.cpp onDisconnect), and mpvpaper
# 1.9 drops that output (main.c layer_surface_closed / handle_global_remove) but keeps running
# and playing. When the monitor comes back, the mpvpaper process is still alive while
# hyprctl layers has no mpvpaper surface, so checking the process misses this. Watch Hyprland's
# event socket for monitor-added events and show the current wallpaper again when a monitor
# has no wallpaper surface, without advancing the rotation and without re-theming.

# wallpaper_surface_missing: exit 0 when at least one enabled monitor has no wallpaper on its
# background layer (namespace "mpvpaper" for videos, "wallpaper" for swaybg pictures), 1 when
# every enabled monitor has one, 2 when that cannot be told (no hyprctl, bad output, no
# enabled monitor).
wallpaper_surface_missing() {
  command -v hyprctl >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1 || return 2
  python3 - <<'PY'
import json
import subprocess
import sys


def load(*args):
    try:
        out = subprocess.run(["hyprctl", "-j", *args], capture_output=True, timeout=5, check=False)
        return json.loads(out.stdout or b"null")
    except Exception:
        return None


monitors = load("monitors")
layers = load("layers")
if not isinstance(monitors, list) or not isinstance(layers, dict):
    sys.exit(2)
enabled = [m.get("name") for m in monitors if isinstance(m, dict) and not m.get("disabled")]
enabled = [n for n in enabled if isinstance(n, str)]
if not enabled:
    sys.exit(2)
for name in enabled:
    levels = (layers.get(name) or {}).get("levels") or {}
    background = levels.get("0") or []
    namespaces = {item.get("namespace") for item in background if isinstance(item, dict)}
    if not namespaces & {"mpvpaper", "wallpaper"}:
        sys.exit(0)
sys.exit(1)
PY
}

# restore_missing: show the wallpaper recorded as current again (the demiArch default when
# nothing usable is recorded, as refresh_active does) if a monitor has no wallpaper surface.
# show() starts the new renderer before stopping the old one, so a leftover mpvpaper that lost
# its surface is replaced. The rotation queue is not touched.
restore_missing() {
  local file
  wallpaper_surface_missing || return 0
  lock_wallpaper
  # Check again under the lock: a wallpaper change may have finished meanwhile.
  wallpaper_surface_missing || return 0
  file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  if [[ -z $file || ! -f $file || ! -r $file ]]; then
    file=$default
  fi
  [[ -f $file && -r $file ]] || return 0
  show "$file"
}

# watch_events: print "check" shortly after each monitor-added event on Hyprland's event
# socket, so the new monitor has time to settle. Ends when Hyprland closes the socket.
watch_events() {
  python3 - "$1" <<'PY'
import selectors
import socket
import sys
import time

SETTLE = 1.5
sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    sock.connect(sys.argv[1])
except OSError:
    sys.exit(0)
sock.setblocking(False)
sel = selectors.DefaultSelector()
sel.register(sock, selectors.EVENT_READ)
buf = b""
deadline = None
while True:
    timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
    events = sel.select(timeout)
    if deadline is not None and time.monotonic() >= deadline:
        deadline = None
        print("check", flush=True)
    if not events:
        continue
    try:
        chunk = sock.recv(65536)
    except BlockingIOError:
        continue
    if not chunk:
        break
    buf += chunk
    while b"\n" in buf:
        line, buf = buf.split(b"\n", 1)
        if line.startswith((b"monitoradded>>", b"monitoraddedv2>>")):
            deadline = time.monotonic() + SETTLE
PY
}

# watch: one watcher per user session. Started by start (login) and theme (the recolor at the
# end of demiarch update / rebuild), so an updated install gets it without logging in again.
watch_lock_file() {
  printf '%s/wallpaper-watch.lock' "$state"
}

watch_running() {
  local lock
  command -v flock >/dev/null 2>&1 || return 1
  lock=$(watch_lock_file)
  [[ -e $lock ]] || return 1
  (
    exec 8>>"$lock" 2>/dev/null || exit 1
    ! flock -n 8
  )
}

watch() {
  local sig=${HYPRLAND_INSTANCE_SIGNATURE:-} sock lock watch_pid="" event
  # launch closes fd 9 too; make sure a watcher started any other way cannot keep the
  # wallpaper lock for the whole session.
  exec 9>&-
  [[ -n $sig && -n ${XDG_RUNTIME_DIR:-} ]] || return 0
  sock=${XDG_RUNTIME_DIR}/hypr/${sig}/.socket2.sock
  [[ -S $sock ]] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  if command -v flock >/dev/null 2>&1; then
    lock=$(watch_lock_file)
    exec 8>"$lock" || return 0
    flock -n 8 || return 0
  fi
  # Keep fd 8 only in this watcher process and stop the socket reader on exit.
  exec 7< <(watch_events "$sock" 8>&-)
  watch_pid=$!
  trap '[[ -n ${watch_pid:-} ]] && kill "$watch_pid" 2>/dev/null || true' EXIT INT TERM
  while read -r -u 7 event; do
    # Run each restore in a subshell so fd 9 is closed on every exit path, while the
    # watcher keeps running. Renderers and other detached children close fd 9 themselves.
    [[ $event == check ]] && ( restore_missing 8>&- )
  done
  exec 7<&-
  wait "$watch_pid" 2>/dev/null || true
  return 0
}

start_watch() {
  local self
  watch_running && return 0
  self=$(realpath "$0" 2>/dev/null) || self=$0
  launch bash "$self" watch 9>&-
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
# When nothing is recorded yet, or the recorded file is gone (moved or deleted) or unreadable,
# the demiArch default wallpaper is used (#457). refresh_active only runs when nothing is in
# rotation, so it never picks a wallpaper that is not in rotation (#193). With no default
# either, nothing changes and the command still succeeds.
refresh_active() {
  local file
  file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  if [[ -z $file || ! -f $file || ! -r $file ]]; then
    file=$default
  fi
  [[ -f $file && -r $file ]] || return 0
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

# migrate_wallpapers_dir: move the library from ~/Pictures/wallpapers to ~/Pictures/Wallpapers
# (#457), with its saved state. Idempotent: once nothing is left under the old name, nothing
# changes. Never loses files:
#   - the old folder is a symlink: left alone; when the new name is free, the new name gets a
#     symlink to the same target, unless that would point the new name at itself
#   - both names are the same directory (case-insensitive filesystem): nothing is moved
#   - only the old folder exists: renamed
#   - both exist as separate folders: the old one's contents move into the new one without
#     replacing anything already there; entries whose names are taken stay, and the old folder
#     is removed only once it is empty
migrate_merge_dir() {
  local src=$1 dst=$2 entry name
  shopt -s nullglob dotglob
  for entry in "$src"/*; do
    name=${entry##*/}
    if [[ ! -e $dst/$name && ! -L $dst/$name ]]; then
      mv -n -- "$entry" "$dst/$name" 2>/dev/null || true
    elif [[ -d $entry && ! -L $entry && -d $dst/$name && ! -L $dst/$name ]]; then
      migrate_merge_dir "$entry" "$dst/$name"
    fi
  done
  shopt -u nullglob dotglob
  rmdir -- "$src" 2>/dev/null || true
}

# migrate_rewrite_path PATH OLD NEW: PATH with the OLD prefix replaced by NEW, printed.
migrate_rewrite_path() {
  local path=$1 old=$2 new=$3
  if [[ $path == "$old" ]]; then printf '%s' "$new"
  elif [[ $path == "$old/"* ]]; then printf '%s/%s' "$new" "${path#"$old"/}"
  else printf '%s' "$path"
  fi
}

# migrate_same_file OLD NEW: true when OLD and NEW name the same file (hard link, symlink, or
# the same directory under both names).
migrate_same_file() {
  [[ -e $1 || -L $1 ]] && [[ $1 -ef $2 ]]
}

# migrate_state_file FILE OLD NEW: rewrite saved paths under OLD to NEW, line by line. A path
# is rewritten when the old path is gone (the file moved with its folder), or when the old and
# new paths are the same file; a path whose file is still at the old place, such as a file left
# there by a name conflict during a merge, stays as it is.
migrate_state_file() {
  local file=$1 old=$2 new=$3 line rewritten changed=0
  local -a lines=()
  [[ -f $file && ! -L $file ]] || return 0
  while IFS= read -r line || [[ -n $line ]]; do
    rewritten=$(migrate_rewrite_path "$line" "$old" "$new")
    if [[ $rewritten != "$line" ]] && { { [[ ! -e $line && ! -L $line ]]; } || migrate_same_file "$line" "$rewritten"; }; then
      line=$rewritten
      changed=1
    fi
    lines+=("$line")
  done < "$file"
  (( changed )) || return 0
  if (( ${#lines[@]} )); then printf '%s\n' "${lines[@]}" > "$file.tmp.$$" && mv -f -- "$file.tmp.$$" "$file"
  else : > "$file"
  fi
}

# migrate_links DIR OLD NEW: rotation symlinks in DIR/enabled with an absolute target under OLD
# point at NEW instead, under the same rule as migrate_state_file. Relative targets
# (../FOLDER/FILE) move with the folder and stay valid.
migrate_links() {
  local dir=$1 old=$2 new=$3 f target rewritten
  [[ -d $dir/enabled ]] || return 0
  shopt -s nullglob dotglob
  for f in "$dir/enabled"/*; do
    [[ -L $f ]] || continue
    target=$(readlink -- "$f") || continue
    rewritten=$(migrate_rewrite_path "$target" "$old" "$new")
    [[ $rewritten != "$target" ]] || continue
    if [[ ! -e $target && ! -L $target ]] || migrate_same_file "$target" "$rewritten"; then
      ln -sfn -- "$rewritten" "$f" || true
    fi
  done
  shopt -u nullglob dotglob
}

migrate_wallpapers_dir() {
  local old=${pictures%/}/wallpapers new=${pictures%/}/Wallpapers target resolved f
  local -a state_files=()
  if [[ -L $old ]]; then
    if [[ ! -e $new && ! -L $new ]]; then
      target=$(readlink -- "$old")
      if [[ $target == /* ]]; then resolved=$(realpath -m -- "$target" 2>/dev/null || printf '%s' "$target")
      else resolved=$(realpath -m -- "${pictures%/}/$target" 2>/dev/null || printf '%s' "$target")
      fi
      # A target that is the new name itself (or leads back to it) would make a loop.
      # Compared with the names themselves, not realpath: realpath follows the old symlink.
      if [[ $resolved != "$new" && $resolved != "$old" && $resolved != "$(dirname -- "$new")" ]]; then
        ln -s -- "$target" "$new" 2>/dev/null || true
      fi
    fi
  elif [[ -d $old ]]; then
    if [[ -e $new || -L $new ]] && [[ $old -ef $new ]]; then
      : # Same directory under both names: nothing to move.
    elif [[ ! -e $new && ! -L $new ]]; then
      mv -T -- "$old" "$new" 2>/dev/null || true
    elif [[ -d $new && ! -L $new ]]; then
      migrate_merge_dir "$old" "$new"
    fi
  fi
  # Saved state follows the new name once the new folder is reachable.
  [[ -d $new ]] || return 0
  state_files=("$state/wallpaper-current" "$state/wallpaper-manager-last")
  shopt -s nullglob
  state_files+=("$state"/wallpapers-*.queue "$state"/wallpapers-*.last)
  shopt -u nullglob
  for f in "${state_files[@]}"; do
    migrate_state_file "$f" "$old" "$new"
  done
  migrate_links "$new" "$old" "$new"
  if [[ -d $old && ! -L $old ]] && ! [[ $old -ef $new ]]; then
    migrate_links "$old" "$old" "$new"
  fi
}

case ${1:-next} in
  start|next|set|screen|colors|theme|migrate|migrate-color-scheme|restore) lock_wallpaper ;;
esac

case ${1:-next} in
  start)
    migrate_wallpapers_dir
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
    fi
    start_watch ;;
  next)    migrate_wallpapers_dir
           next "${2:-$folder}" ;;
  set)     [[ -n ${2:-} && -f $2 ]] || { echo "usage: ${0##*/} set FILE" >&2; exit 1; }
           apply "$2" ;;
  screen)  screen ;;
  colors)  [[ -n ${2:-} && -f $2 ]] || { echo "usage: ${0##*/} colors FILE" >&2; exit 1; }
           colors "$2" ;;
  browser) browser ;;
  theme)   migrate_wallpapers_dir
           file=$(head -n 1 "$state/wallpaper-current" 2>/dev/null)
           [[ -f $file && -r $file ]] || file=$default
           [[ -f $file ]] && colors "$file"
           start_watch ;;
  migrate) migrate_wallpapers_dir ;;
  restore) restore_missing ;;
  watch)   watch ;;
  scheme)  shift; scheme_command "$@" ;;
  migrate-color-scheme) shift; migrate_color_scheme "$@" ;;
  rotation-images) rotation_images ;;
  schemes) printf '%s\n' "${color_schemes[@]}" ;;
  *)       sed -n '2,31p' "$0" >&2; exit 1 ;;
esac
