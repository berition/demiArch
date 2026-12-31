#!/usr/bin/env bash
# Minimize and restore for both Floating and Tiling modes, shared by every trigger: the hyprbars
# minimize button, an app's own minimize request and clicks in the taskbar
# (waybar/taskbar.sh).
#
#   minimize.sh minimize [ADDRESS]   minimize the window (default: the focused one)
#   minimize.sh restore ADDRESS      bring a minimized window back and focus it
#   minimize.sh toggle [ADDRESS]     minimize it, or restore it when it is minimized
#   minimize.sh show-desktop         show or hide the minimized windows (no key binding)
#   minimize.sh adopt                tag windows left on special:minimized (older sessions)
#   minimize.sh clear-all            un-minimize every window (switching to Tiling mode)
#
# --keep-cursor (before or after the command) keeps the pointer where it is when minimize or
# restore focuses a window, the way a taskbar click does. The position is read right before
# that focus dispatch, after the magic-lamp animation, and put back right after it, so
# pointer movement during the animation is kept (#539). taskbar.sh passes it.
#
# A minimized window stays on its own workspace, so it stays in that workspace's inline
# taskbar. It is tagged "demiarch-minimized"; a window rule in mode-common.lua makes tagged
# windows invisible and deaf to clicks and focus. show-desktop swaps the tag for
# "demiarch-revealed", which shows them again, still minimized.
#
# The workspace each window was minimized from, the maximized or fullscreen state it had, and
# whether show-desktop is showing them, are kept in $XDG_RUNTIME_DIR/demiarch (session state; falls
# back to the state directory).
#
# Hyprland 0.57.2 hit-tests a workspace's maximized or fullscreen window before it looks at
# no_focus (ViewHitTester.cpp), so a minimized window that is still maximized or fullscreen
# would swallow clicks and scrolls. Minimizing therefore saves that state and takes the window
# out of it; restoring puts it back. While show-desktop shows the minimized windows they get their
# state back, and lose it again when they are hidden.
set -uo pipefail

MIN_TAG=demiarch-minimized
SHOW_TAG=demiarch-revealed

if [[ -n ${XDG_RUNTIME_DIR:-} ]]; then
  run_dir=$XDG_RUNTIME_DIR/demiarch
else
  run_dir=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch/runtime
fi
origins=$run_dir/minimized-origins
revealed_flag=$run_dir/minimized-revealed
fullscreen_states=$run_dir/minimized-fullscreen
tiled_states=$run_dir/minimized-tiled
saved_rects=$run_dir/minimized-rects

command -v hyprctl >/dev/null && command -v jq >/dev/null || exit 0

dispatch() { hyprctl dispatch "$1" >/dev/null 2>&1 || true; }

# --keep-cursor: remember the pointer and put it back after a focus dispatch, which warps
# the cursor unless cursor.no_warps is set. Saved as late as possible, just before the
# dispatch that can warp, so it never reaches back across the magic-lamp animation (#539).
keep_cursor=0
cursor_x=''
cursor_y=''
save_cursor() {
  (( keep_cursor )) || return 0
  local pos
  cursor_x=''
  cursor_y=''
  pos=$(hyprctl -j cursorpos 2>/dev/null) || return 0
  cursor_x=$(jq -r '.x // empty' <<< "$pos" 2>/dev/null)
  cursor_y=$(jq -r '.y // empty' <<< "$pos" 2>/dev/null)
  [[ $cursor_x =~ ^-?[0-9]+([.][0-9]+)?$ && $cursor_y =~ ^-?[0-9]+([.][0-9]+)?$ ]] || {
    cursor_x=''
    cursor_y=''
  }
}
restore_cursor() {
  (( keep_cursor )) || return 0
  [[ -n $cursor_x && -n $cursor_y ]] || return 0
  dispatch "hl.dsp.cursor.move({ x = $cursor_x, y = $cursor_y })"
  cursor_x=''
  cursor_y=''
}

clients=''
load_clients() { clients=$(hyprctl clients -j 2>/dev/null) || clients='[]'; }

active_address() { hyprctl activewindow -j 2>/dev/null | jq -r '.address // empty'; }

# field ADDRESS JQ: one field of that window, empty when it is gone.
field() {
  jq -r --arg a "$1" ".[] | select(.address == \$a) | $2" <<< "$clients" 2>/dev/null
}

tags_of() { field "$1" '[(.tags // [])[] | sub("\\*$"; "")] | join(" ")'; }
window_exists() { [[ -n $(field "$1" '.address') ]]; }
window_workspace() { field "$1" '.workspace.name'; }
has_tag() { [[ " $(tags_of "$1") " == *" $2 "* ]]; }
is_minimized() {
  has_tag "$1" "$MIN_TAG" || has_tag "$1" "$SHOW_TAG" || [[ $(window_workspace "$1") == special:minimized ]]
}

tag() { dispatch "hl.dsp.window.tag({ window = \"address:$1\", tag = \"$2\" })"; }

sel() { printf 'window = "address:%s"' "$1"; }

focus() { dispatch "hl.dsp.focus({ $(sel "$1") })"; }

# Hyprland window animation suppression while magic-lamp owns the transition (#315).
# The window's no_anim property is set before the window is hidden or shown and is only
# released after the funnel overlay has finished (plus a short settle delay), because
# Hyprland checks no_anim on animation ticks: clearing it right after the tag change can
# let the fade/resize animation run alongside the funnel.
#
# Suppression is released with "unset", which drops only the set_prop override, so a
# window rule that sets no_anim (for example games) keeps applying.
#
# Each suppressed window has a record in $run_dir/magic-lamp/no-anim/ADDRESS holding a
# token. A detached releaser clears the property only while the record still carries its
# own token, so a newer minimize/restore of the same window takes ownership and an older
# releaser never clears it early. If minimize.sh dies before handing off, the EXIT trap
# releases the property; if it is killed outright, or the releaser dies, the next
# minimize.sh run releases records whose owner and releaser are both gone.
no_anim_dir=$run_dir/magic-lamp/no-anim
NO_ANIM_SETTLE_S=0.15
# A restore overlay can live for the longest animation (duration_ms up to 1200) plus its
# watchdog slack and the 1 s hold, so a live record can be older than a few seconds (#481).
NO_ANIM_STALE_S=16
# Longest time the restore overlay keeps its final frame waiting for the live window.
RESTORE_HOLD_MS=1000

set_no_anim() {
  dispatch "hl.dsp.window.set_prop({ $(sel "$1"), prop = \"no_anim\", value = \"$2\" })"
}

_no_anim_addr=''
_no_anim_token=''
_no_anim_seq=0

no_anim_record() { printf '%s/%s' "$no_anim_dir" "$1"; }

# Record format: TOKEN OWNER_PID RELEASER_PID START_EPOCH
#
# Every change to a record (claim, hand-off, release, stale recovery) is made while holding
# $no_anim_dir/.lock, so a releaser that finishes early can never race with the hand-off and
# leave a record behind, and two runs never interleave a read and a write of one record.
read_no_anim_record() {
  rec_token='' rec_owner='' rec_releaser='' rec_started=''
  [[ -r $1 ]] && read -r rec_token rec_owner rec_releaser rec_started < "$1"
  return 0
}

write_no_anim_record() {
  local file tmp
  file=$(no_anim_record "$1")
  mkdir -p "$no_anim_dir" 2>/dev/null || return 0
  tmp=$(mktemp "$file.XXXXXX" 2>/dev/null) || return 0
  printf '%s %s %s %s\n' "$2" "$3" "$4" "$5" > "$tmp"
  mv -f "$tmp" "$file"
}

# PID 0 means "no process" in a record; kill -0 0 would signal the caller's own process group.
pid_alive() { [[ $1 =~ ^[1-9][0-9]*$ ]] && kill -0 "$1" 2>/dev/null; }

# Holders run in the foreground shell (or the releaser subshell), never in a background job of
# their own, so a waiter never keeps a caller's pipe or command substitution open.
no_anim_locked() { [[ ${_no_anim_locked:-0} == 1 ]]; }

lock_no_anim() {
  no_anim_locked && return 0
  mkdir -p "$no_anim_dir" 2>/dev/null || return 0
  if exec 8>"$no_anim_dir/.lock" 2>/dev/null && flock -w 5 8 2>/dev/null; then
    _no_anim_locked=1
  fi
  return 0
}

unlock_no_anim() {
  no_anim_locked || return 0
  _no_anim_locked=0
  flock -u 8 2>/dev/null
  exec 8>&-
  return 0
}

# Drop the record and the set_prop override. "unset" leaves window rules that set no_anim
# (for example games) in effect, unlike "0", which would override them.
release_no_anim_record() {
  local address=$1 file
  file=$(no_anim_record "$address")
  rm -f "$file"
  window_exists "$address" && set_no_anim "$address" unset
  return 0
}

_cleanup_no_anim() {
  local a=$_no_anim_addr
  [[ -n $a ]] || return 0
  _no_anim_addr=''
  load_clients
  lock_no_anim
  read_no_anim_record "$(no_anim_record "$a")"
  # Only release if this run still owns the record (it was not handed to a releaser, and no
  # newer transition of the same window took it over).
  if [[ -z $rec_token || $rec_token == "$_no_anim_token" ]]; then
    release_no_anim_record "$a"
  fi
  unlock_no_anim
  return 0
}

on_signal() {
  trap - EXIT
  _cleanup_no_anim
  exit 0
}
trap _cleanup_no_anim EXIT
trap on_signal HUP INT TERM

# Release records left behind by a killed minimize.sh or releaser. A record is stale once its
# owner and releaser are both gone, or once it is older than NO_ANIM_STALE_S: a transition
# never lasts that long, so an old record whose PID now belongs to an unrelated process (PID
# reuse) is still cleaned up. A live transition refreshes the time when it claims the record.
recover_stale_no_anim() {
  local file address now age
  [[ -d $no_anim_dir ]] || return 0
  now=$(date +%s)
  lock_no_anim
  for file in "$no_anim_dir"/0x*; do
    [[ -e $file ]] || continue
    address=${file##*/}
    [[ $address =~ ^0x[0-9a-fA-F]+$ ]] || continue
    read_no_anim_record "$file"
    age=''
    [[ $rec_started =~ ^[0-9]+$ ]] && age=$(( now - rec_started ))
    if [[ -z $age ]] || (( age >= NO_ANIM_STALE_S )); then
      release_no_anim_record "$address"
      continue
    fi
    pid_alive "$rec_owner" && continue
    pid_alive "$rec_releaser" && continue
    release_no_anim_record "$address"
  done
  unlock_no_anim
  return 0
}

suppress_window_anim() {
  local address=$1
  _no_anim_seq=$(( _no_anim_seq + 1 ))
  _no_anim_token="$$.$RANDOM.$_no_anim_seq"
  _no_anim_addr=$address
  lock_no_anim
  # A new token takes the record over from any earlier transition of the same window, whose
  # releaser then leaves no_anim alone. The claim time is refreshed for stale recovery.
  write_no_anim_record "$address" "$_no_anim_token" "$$" 0 "$(date +%s)"
  set_no_anim "$address" 1
  unlock_no_anim
}

# Hand the suppressed window to a detached releaser that waits for the overlay process
# (if any) to exit, waits a short settle delay, and then releases no_anim unless a newer
# transition has taken over the record.
release_window_anim_later() {
  local address=$1 overlay_pid=${2:-} token=$_no_anim_token started releaser
  [[ $_no_anim_addr == "$address" ]] || return 0
  _no_anim_addr=''
  lock_no_anim
  read_no_anim_record "$(no_anim_record "$address")"
  if [[ -n $rec_token && $rec_token != "$token" ]]; then
    # A newer transition already owns the window; leave its suppression in place.
    unlock_no_anim
    return 0
  fi
  started=${rec_started:-$(date +%s)}
  [[ $started =~ ^[0-9]+$ ]] || started=$(date +%s)
  (
    # This subshell inherits _no_anim_locked=1 from the parent, but not the lock itself
    # (fd 8 is closed above), so it must take .lock on its own before touching the record.
    _no_anim_locked=0
    # Wait up to ~8 s for the overlay: the longest restore is 1200 ms of animation plus the
    # 1 s hold, the handoff settle and the overlay watchdog slack (#481, #495).
    local n=0 limit=160
    if [[ $overlay_pid =~ ^[0-9]+$ ]]; then
      while (( n < limit )) && kill -0 "$overlay_pid" 2>/dev/null; do
        sleep 0.05
        n=$(( n + 1 ))
      done
    fi
    sleep "$NO_ANIM_SETTLE_S"
    load_clients
    lock_no_anim
    read_no_anim_record "$(no_anim_record "$address")"
    [[ $rec_token == "$token" ]] && release_no_anim_record "$address"
    unlock_no_anim
    exit 0
  ) 9>&- 8>&- >/dev/null 2>&1 &
  releaser=$!
  # Record the releaser while still holding the lock, so a releaser that has already
  # finished cannot have its removed record written back.
  read_no_anim_record "$(no_anim_record "$address")"
  if [[ $rec_token == "$token" ]]; then
    write_no_anim_record "$address" "$token" "$$" "$releaser" "$started"
  fi
  unlock_no_anim
  return 0
}

# ── remembered state (one "address<TAB>value" file per kind) ──────────────────────────────
remember() {
  local file=$1 address=$2 value=$3 tmp
  mkdir -p "$run_dir"
  tmp=$(mktemp "$file.XXXXXX" 2>/dev/null) || return 0
  { [[ -r $file ]] && awk -v a="$address" '$1 != a' "$file"; printf '%s\t%s\n' "$address" "$value"; } > "$tmp"
  mv -f "$tmp" "$file"
}

recall() {
  [[ -r $1 ]] && awk -v a="$2" '$1 == a { print $2; exit }' "$1"
  return 0
}

forget() {
  local tmp
  [[ -r $1 ]] || return 0
  tmp=$(mktemp "$1.XXXXXX" 2>/dev/null) || return 0
  awk -v a="$2" '$1 != a' "$1" > "$tmp"
  mv -f "$tmp" "$1"
}

# Drop entries of windows that are closed or no longer minimized.
prune() {
  local file=$1 tmp address keep=''
  [[ -r $file ]] || return 0
  while read -r address _; do
    if [[ -n $address ]] && window_exists "$address" && is_minimized "$address"; then
      keep+="$address "
    fi
  done < "$file"
  tmp=$(mktemp "$file.XXXXXX" 2>/dev/null) || return 0
  awk -v keep=" $keep " 'index(keep, " " $1 " ")' "$file" > "$tmp"
  mv -f "$tmp" "$file"
}

remember_origin() { remember "$origins" "$1" "$2"; }
origin_of() { recall "$origins" "$1"; }
forget_origin() { forget "$origins" "$1"; }
prune_origins() { prune "$origins"; prune "$fullscreen_states"; prune "$tiled_states"; prune "$saved_rects"; prune "$saved_frames"; }

# ── maximized / fullscreen ───────────────────────────────────────────────────────────────
# fullscreen_mode ADDRESS: 1 maximized, 2 fullscreen, 0 otherwise (hyprctl clients -j).
fullscreen_mode() { local m; m=$(field "$1" '.fullscreen // 0'); [[ $m =~ ^[0-9]+$ ]] && echo "$m" || echo 0; }

# set_fullscreen ADDRESS MODE ACTION: hl.dsp.window.fullscreen takes a window selector, so it
# acts on that window whether or not it has focus (Hyprland 0.57.2 LuaBindingsDispatchers.cpp).
set_fullscreen() {
  local mode
  case $2 in
    1) mode=maximized ;;
    2) mode=fullscreen ;;
    *) return 0 ;;
  esac
  dispatch "hl.dsp.window.fullscreen({ $(sel "$1"), mode = \"$mode\", action = \"$3\" })"
}

saved_fullscreen() { recall "$fullscreen_states" "$1"; }

# Record a window's current maximized/fullscreen state and unset it while hidden.
hide_fullscreen() {
  local m
  m=$(fullscreen_mode "$1")
  if [[ $m == 1 || $m == 2 ]]; then
    remember "$fullscreen_states" "$1" "$m"
    set_fullscreen "$1" "$m" unset
  else
    forget "$fullscreen_states" "$1"
  fi
  return 0
}

# Give a revealed or restored window back its maximized/fullscreen state.
show_fullscreen() {
  local m
  m=$(saved_fullscreen "$1")
  [[ -n $m ]] && set_fullscreen "$1" "$m" set
  return 0
}

# Tiled windows float while hidden so they vacate their tile slot, then tile again when
# restored or revealed by show-desktop.
is_floating() { [[ $(field "$1" '.floating // false') == true ]]; }
set_float() { dispatch "hl.dsp.window.float({ $(sel "$1"), action = \"$2\" })"; }
hide_tiled() {
  if ! is_floating "$1"; then
    remember "$tiled_states" "$1" 1
    set_float "$1" set
  else
    forget "$tiled_states" "$1"
  fi
  return 0
}
show_tiled() {
  [[ -n $(recall "$tiled_states" "$1") ]] && set_float "$1" unset
  return 0
}

revealed() { [[ -e $revealed_flag ]]; }

# Magic-lamp funnel animation into taskbar pills (#279, #315).
# Enabled by default again after v0.1.24. Opt out with DEMIARCH_MAGIC_LAMP_DISABLE=1,
# DEMIARCH_MAGIC_LAMP=0, or "enabled": false in $XDG_CONFIG_HOME/demiarch/magic-lamp.json
# (written by `magic-lamp.py disable`). DEMIARCH_MAGIC_LAMP=1 forces it on even when the
# config disables it. Also skipped when no Wayland session is active or when magic-lamp.py
# is absent, and the overlay is skipped when frame capture fails (for example when neither
# grim nor wayshot is installed); normal minimize and restore always run unchanged.
magic_lamp_enabled() {
  [[ ${DEMIARCH_MAGIC_LAMP_DISABLE:-0} == 1 ]] && return 1
  case ${DEMIARCH_MAGIC_LAMP:-} in
    1|true|yes|on) return 0 ;;
    0|false|no|off) return 1 ;;
  esac
  local cfg=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch/magic-lamp.json
  if [[ -r $cfg ]] && jq -e '.enabled == false' "$cfg" >/dev/null 2>&1; then
    return 1
  fi
  return 0
}

magic_lamp_bin() {
  magic_lamp_enabled || return 1
  if [[ -n ${DEMIARCH_MAGIC_LAMP_BIN:-} && -x ${DEMIARCH_MAGIC_LAMP_BIN} ]]; then
    printf '%s' "$DEMIARCH_MAGIC_LAMP_BIN"
    return 0
  fi
  [[ -n ${WAYLAND_DISPLAY:-} ]] || return 1
  local here installed
  here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/magic-lamp.py
  installed=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/magic-lamp.py
  if [[ -x $installed ]]; then
    printf '%s' "$installed"
    return 0
  elif [[ -x $here ]]; then
    printf '%s' "$here"
    return 0
  fi
  return 1
}

# magic-lamp.py writes its fallbacks and errors to this log; its stderr goes there too, so
# tracebacks and tool errors are kept instead of being discarded.
magic_lamp_log() {
  local dir=$run_dir/magic-lamp
  mkdir -p "$dir" 2>/dev/null || return 1
  [[ -w $dir ]] || return 1
  printf '%s' "$dir/magic-lamp.log"
}

window_rect() {
  field "$1" 'if (.at | length) == 2 and (.size | length) == 2 and (.size[0] > 0) and (.size[1] > 0) then "\(.at[0]),\(.at[1]),\(.size[0]),\(.size[1])" else empty end'
}

window_workspace_id() { field "$1" '.workspace.id // empty'; }

# Run magic-lamp.py with a hard time limit; a hung helper can never stall minimize/restore.
run_lamp() {
  local limit=$1
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout -k 0.5 "$limit" "$@"
  else
    "$@"
  fi
}

# Set _now_ms to current epoch milliseconds without forking on bash 5+ ($EPOCHREALTIME).
_now_ms=0
read_now_ms() {
  local t=${EPOCHREALTIME:-} s ms
  if [[ $t =~ ^([0-9]+)[.,]([0-9]{3}) ]]; then
    s=${BASH_REMATCH[1]}
    ms=${BASH_REMATCH[2]}
    _now_ms=$(( 10#$s * 1000 + 10#$ms ))
  else
    _now_ms=$(date +%s%3N)
  fi
}

# Wait up to TIMEOUT_MS (wall clock) for FILE to appear or PID to exit.
# Uses a wall-clock deadline instead of counting fixed sleeps so fork/load overhead
# cannot stretch the wait past TIMEOUT_MS (#315). Returns 0 only when FILE exists.
wait_lamp_file() {
  local file=$1 pid=$2 timeout_ms=$3 deadline
  read_now_ms
  deadline=$(( _now_ms + timeout_ms ))
  while true; do
    [[ -e $file ]] && return 0
    if ! kill -0 "$pid" 2>/dev/null; then
      [[ -e $file ]]
      return
    fi
    read_now_ms
    (( _now_ms >= deadline )) && return 1
    sleep 0.02
  done
}

# Wait briefly (at most 600 ms) until the minimize overlay has painted its first frame over
# the still-visible window, or until it exits on fallback, so hiding the window does not
# leave a blank gap. GTK startup alone can take well over 100 ms, so a shorter wait could
# hide the window before the overlay maps (#481). Never waits longer than that.
wait_lamp_ready() {
  wait_lamp_file "$1" "$2" 600
}

# Wait (at most 3 s) until the restore overlay has painted its final frame, or until it
# exits. Returns 0 only when the final frame is on screen. The default animation is 1000 ms
# (up to 1200 ms), plus overlay startup, so the wait leaves comfortable slack (#481).
wait_lamp_done() {
  wait_lamp_file "$1" "$2" 3000
}

# ── window borders in the captured frame (#495) ──────────────────────────────────────────
# The capture is expanded outward by the window's border thickness (general:border_size plus
# any borders-plus-plus borders) and clamped to the monitor, and the outer corner radius is
# handed to magic-lamp.py, which masks the corners transparent. The frame is computed once
# while the window is still visible and reused on restore, because a minimized window has
# no border of its own.
#
# hyprbars title bars sit above at/size, and with bar_precedence_over_border the top border
# runs above that bar. Either way the outer top is the client top minus the bar and the border.
# bar_padding is horizontal padding inside the bar, and bar_part_of_window only reserves space.
#
# Frame record: PAD_L,PAD_T,PAD_R,PAD_B,OUTER_ROUNDING,ROUNDING_POWER,CLIP_L,CLIP_T,CLIP_R,CLIP_B
# Frames with a title bar append TITLE_BAR_HEIGHT,TOP_BORDER. Older ten-field records stay valid.
# The pads are signed: a negative pad trims a part of the client rect that lies off the
# monitor. The clips are how far the true outer rect extends past the captured one.
saved_frames=$run_dir/minimized-frames

magic_lamp_borders_enabled() {
  local cfg=${XDG_CONFIG_HOME:-$HOME/.config}/demiarch/magic-lamp.json
  if [[ -r $cfg ]] && jq -e '(.borders | tostring | ascii_downcase) | IN("false", "0", "no", "off")' "$cfg" >/dev/null 2>&1; then
    return 1
  fi
  return 0
}

# hypr_option NAME: the option's numeric value (booleans as 1/0), or empty when unavailable.
hypr_option() {
  hyprctl getoption "$1" -j 2>/dev/null | jq -r '
    if type != "object" then empty
    elif (.int | type) == "number" then .int
    elif (.float | type) == "number" then .float
    elif (.bool | type) == "boolean" then (if .bool then 1 else 0 end)
    else empty end' 2>/dev/null
  return 0
}

# window_monitor_bounds ADDRESS: "X Y W H" of the window's monitor in logical pixels.
window_monitor_bounds() {
  local id
  id=$(field "$1" '.monitor // empty')
  [[ $id =~ ^-?[0-9]+$ ]] || return 0
  hyprctl monitors -j 2>/dev/null | jq -r --argjson id "$id" '
    if type != "array" then empty else
    .[] | select(.id == $id)
    | ((.scale // 1) | if . > 0 then . else 1 end) as $s
    | (if ((.transform // 0) % 2) == 1 then [.height, .width] else [.width, .height] end) as $d
    | "\(.x // 0 | floor) \(.y // 0 | floor) \($d[0] / $s | floor) \($d[1] / $s | floor)"
    end' 2>/dev/null
  return 0
}

# window_decorations ADDRESS: JSON {border?, bar_height, bar_precedence} for that window.
# The patched hyprbars plugin reports the decorations the window really has, including bars
# hidden by client-side decorations. Without that answer, apply the saved setting and the
# window rules of mode-common.lua and rules.lua.
window_decorations() {
  local address=$1 height actual enabled precedence setting mode
  local cfg="${XDG_CONFIG_HOME:-$HOME/.config}" state="${XDG_STATE_HOME:-$HOME/.local/state}"
  height=$(hypr_option plugin:hyprbars:bar_height)
  if [[ $height =~ ^[0-9]+$ ]]; then
    actual=$(hyprctl hyprbars-decorations "$address" 2>/dev/null | jq -c '
      if type == "object" and (.border | type) == "number" and (.bar_height | type) == "number"
         and (.bar_precedence | type) == "boolean"
         and .border >= 0 and .bar_height >= 0
         and .border == (.border | floor) and .bar_height == (.bar_height | floor)
      then {border, bar_height, bar_precedence} else empty end' 2>/dev/null)
    if [[ -n $actual ]]; then
      printf '%s' "$actual"
      return 0
    fi
  else
    height=0
  fi

  precedence=1
  if (( height > 0 )); then
    enabled=$(hypr_option plugin:hyprbars:enabled)
    [[ $(hypr_option plugin:hyprbars:bar_precedence_over_border) == 0 ]] && precedence=0
    setting=floating mode=''
    if [[ -r $cfg/demiarch/hyprbars ]]; then
      setting=''; read -r setting _ < "$cfg/demiarch/hyprbars" || true
    fi
    if [[ -r $state/demiarch/desktop-mode ]]; then
      read -r mode _ < "$state/demiarch/desktop-mode" || true
    fi
    case $setting in both|tiling|floating|never) ;; *) setting=floating ;; esac
    [[ $mode == standard ]] && mode=floating
    case $mode in
      tiling|floating) ;;
      *)
        case $(readlink "$HOME/.config/hypr/mode.lua" 2>/dev/null) in
          */tiling/*) mode=tiling ;;
          *) mode=floating ;;
        esac ;;
    esac
    if [[ $enabled == 0 || ( $setting != both && $setting != "$mode" ) ]]; then
      height=0
    fi
  fi

  jq -c --arg a "$address" --argjson h "$height" --argjson p "$precedence" '
    ([.[] | select(.address == $a)][0] // {}) as $c
    | [($c.tags // [])[] | rtrimstr("*")] as $tags
    | ($c.class // "") as $cls
    | (if ($tags | index("game")) != null or ($tags | index("demiarch-minimized")) != null
         or ($c.title // "") == "Picture-in-Picture"
         or ($cls | test("^(org.demiarch.screensaver|demiarch-screensaver)$"))
         or ($cls | test("^org[.]demiarch[.]panel([.].+)?$"))
       then 0 else $h end) as $bar
    | {bar_height: $bar, bar_precedence: ($p == 1)}
      + (if ($cls | test("^org[.]demiarch[.]panel([.][a-z0-9_-]+)?$")) then {border: 0} else {} end)
    ' <<< "$clients" 2>/dev/null
  return 0
}

# border_frame contains decorated_frame, the pure rectangle math. Every coordinate is a
# logical pixel, as hyprctl and grim use.

# border_frame ADDRESS RECT: the frame record for that window, or empty for a plain capture.
border_frame() {
  local address=$1 rect=$2 border rounding power extra=0 count i size natural=1 bounds
  local decor bar=0 precedence=1 effective_border
  magic_lamp_borders_enabled || return 0
  # Fullscreen windows are drawn square and without borders.
  [[ $(fullscreen_mode "$address") == 2 ]] && return 0
  border=$(hypr_option general:border_size)
  [[ $border =~ ^[0-9]+$ ]] || return 0
  decor=$(window_decorations "$address")
  if [[ -n $decor ]]; then
    effective_border=$(jq -r '.border // empty' <<< "$decor" 2>/dev/null)
    [[ $effective_border =~ ^[0-9]+$ ]] && border=$effective_border
    bar=$(jq -r '.bar_height // 0' <<< "$decor" 2>/dev/null)
    [[ $bar =~ ^[0-9]+$ ]] || bar=0
    [[ $(jq -r '.bar_precedence' <<< "$decor" 2>/dev/null) == false ]] && precedence=0
  fi
  bounds=$(window_monitor_bounds "$address")
  [[ $bounds =~ ^-?[0-9]+\ -?[0-9]+\ [0-9]+\ [0-9]+$ ]] || return 0
  rounding=$(hypr_option decoration:rounding)
  [[ $rounding =~ ^[0-9]+$ ]] || rounding=0
  # Games are drawn with square corners (rules.lua).
  has_tag "$address" game && rounding=0
  power=$(hypr_option decoration:rounding_power)
  [[ $power =~ ^[0-9]+(\.[0-9]+)?$ ]] || power=2
  count=$(hypr_option plugin:borders-plus-plus:add_borders)
  [[ $count =~ ^[0-9]+$ ]] || count=0
  (( count > 9 )) && count=9
  for (( i = 1; i <= count; i++ )); do
    size=$(hypr_option "plugin:borders-plus-plus:border_size_$i")
    [[ $size =~ ^-?[0-9]+$ ]] || size=-1
    (( size < 0 )) && size=$border
    extra=$(( extra + size ))
  done
  if (( extra > 0 )); then
    natural=$(hypr_option plugin:borders-plus-plus:natural_rounding)
    [[ $natural == 0 ]] || natural=1
  fi
  (( border + extra > 0 || rounding > 0 || bar > 0 )) || return 0
  jq -rn --arg rect "$rect" --arg mon "$bounds" --argjson b "$border" --argjson e "$extra" \
    --argjson r "$rounding" --argjson p "$power" --argjson n "$natural" \
    --argjson bar "$bar" --argjson precedence "$precedence" '
    def decorated_frame($rect; $mon; $t; $bar; $fullscreen):
      ($rect | split(",") | map(tonumber | round)) as [$x, $y, $w, $h]
      | ($mon | split(" ") | map(tonumber)) as [$mx, $my, $mw, $mh]
      | (if $fullscreen then 0 else ([$t, 0] | max) end) as $bt
      | (if $fullscreen then 0 else ([$bar, 0] | max) end) as $bh
      | ($x - $bt) as $ox0 | ($y - $bt - $bh) as $oy0
      | ($x + $w + $bt) as $ox1 | ($y + $h + $bt) as $oy1
      | ([$ox0, $mx] | max) as $cx0 | ([$oy0, $my] | max) as $cy0
      | ([$ox1, $mx + $mw] | min) as $cx1 | ([$oy1, $my + $mh] | min) as $cy1
      | if $cx1 <= $cx0 or $cy1 <= $cy0 then empty else
        {pads: [$x - $cx0, $y - $cy0, $cx1 - ($x + $w), $cy1 - ($y + $h)],
         clips: [$cx0 - $ox0, $cy0 - $oy0, $ox1 - $cx1, $oy1 - $cy1]}
        end;
    def r2: (. * 100 | round) / 100;
    ($b + $e) as $t
    | ([$p, 1] | max | [., 10] | min) as $pw
    | ($r * $pw / 2) as $base
    | (if $r <= 0 then 0
       elif $e > 0 and $n == 1 then $base + $b
       elif $e > 0 then $base + $t
       else $base + $b - ($b * (1.41421356 - 1) * ([2 - $pw, 0] | max)) end) as $outer
    | decorated_frame($rect; $mon; $t; $bar; false)
    | . as $d
    | ($d.pads + [($outer | r2), ($pw | r2)] + $d.clips)
      + (if $bar > 0 then
           [$bar, (if $precedence == 1 then ([$t - $d.clips[1], 0] | max) else 0 end)]
         else [] end)
    | map(tostring) | join(",")
    ' 2>/dev/null
  return 0
}

FRAME_RE='^-?[0-9]+,-?[0-9]+,-?[0-9]+,-?[0-9]+,[0-9]+(\.[0-9]+)?,[0-9]+(\.[0-9]+)?,[0-9]+,[0-9]+,[0-9]+,[0-9]+(,[0-9]+,[0-9]+)?$'

# frame_rect RECT FRAME: RECT expanded by the frame's pads.
frame_rect() {
  local rect=$1 frame=$2 x y w h pad_l pad_t pad_r pad_b _rest
  if [[ ! $frame =~ $FRAME_RE ]]; then printf '%s' "$rect"; return 0; fi
  IFS=, read -r x y w h <<< "$rect"
  IFS=, read -r pad_l pad_t pad_r pad_b _rest <<< "$frame"
  if [[ ! $x =~ ^-?[0-9]+$ || ! $y =~ ^-?[0-9]+$ || ! $w =~ ^[0-9]+$ || ! $h =~ ^[0-9]+$ ]]; then
    printf '%s' "$rect"; return 0
  fi
  printf '%d,%d,%d,%d' $(( x - pad_l )) $(( y - pad_t )) $(( w + pad_l + pad_r )) $(( h + pad_t + pad_b ))
}

# frame_args FRAME: set the frame_flags array with the corner mask flags for magic-lamp.py.
frame_flags=()
frame_args() {
  local frame=$1 f=()
  frame_flags=()
  [[ $frame =~ $FRAME_RE ]] || return 0
  IFS=, read -r -a f <<< "$frame"
  # Border pads let magic-lamp.py keep the captured border width on screen (#558).
  # The title bar is content, not part of the top border.
  (( ${#f[@]} > 10 )) && f[1]=${f[11]}
  if [[ ${f[0]},${f[1]},${f[2]},${f[3]} != 0,0,0,0 ]]; then
    frame_flags=(--border-pads "${f[0]},${f[1]},${f[2]},${f[3]}")
  fi
  [[ ${f[4]} == 0 ]] && return 0
  frame_flags+=(--outer-rounding "${f[4]}" --rounding-power "${f[5]}")
  if [[ ${f[6]},${f[7]},${f[8]},${f[9]} != 0,0,0,0 ]]; then
    frame_flags+=(--corner-clip "${f[6]},${f[7]},${f[8]},${f[9]}")
  fi
  return 0
}


# show_restore_workspace ADDRESS DEST: before the restore funnel starts, switch the window's
# monitor to DEST (the workspace the window comes back on) when that monitor shows another
# workspace. The overlay is a layer surface on the monitor, so otherwise the funnel plays over
# the workspace in view and only the final focus switches (#564). Switching with the workspace
# dispatcher posts the workspace event the bar follows. Does nothing when DEST is already in
# view, unknown, or special. hyprctl dispatch returns once the switch is applied.
show_restore_workspace() {
  local address=$1 dest=$2 mon_id shown
  [[ $dest =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ && $dest != special* ]] || return 0
  mon_id=$(field "$address" '.monitor // empty')
  if [[ $mon_id =~ ^-?[0-9]+$ ]]; then
    shown=$(hyprctl monitors -j 2>/dev/null | jq -r --argjson id "$mon_id" '
      if type != "array" then empty else .[] | select(.id == $id) | .activeWorkspace.name // empty end' 2>/dev/null)
  fi
  [[ -n ${shown:-} ]] || shown=$(hyprctl activeworkspace -j 2>/dev/null | jq -r '.name // empty')
  [[ -n $shown && $shown != "$dest" ]] || return 0
  # A bare non-numeric selector such as "next" or "empty" is relative in Hyprland; name: picks
  # the workspace with that name.
  [[ $dest =~ ^[0-9]+$ ]] || dest=name:$dest
  # The switch can warp the pointer (another monitor, or warp_on_change_workspace), so keep
  # it in place for --keep-cursor. Nothing saves the pointer earlier in restore, so this does
  # not nest with the save around the final focus, which happens after the animation (#539).
  save_cursor
  dispatch "hl.dsp.focus({ workspace = \"$dest\" })"
  restore_cursor
}

# ── actions ──────────────────────────────────────────────────────────────────────────────
minimize() {
  local address=$1 ws active next lamp='' rect='' ws_id='' lamp_log=/dev/null
  local captured=0 ready_file='' lamp_pid='' suppress_anim=0 frame='' lamp_rect=''
  window_exists "$address" || return 0
  is_minimized "$address" && return 0
  ws=$(window_workspace "$address")
  [[ $ws == special:* ]] && return 0
  rect=$(window_rect "$address")
  if [[ -n $rect ]]; then
    remember "$saved_rects" "$address" "$rect"
  else
    forget "$saved_rects" "$address"
  fi
  forget "$saved_frames" "$address"
  if ! revealed && [[ -n $rect ]] && lamp=$(magic_lamp_bin); then
    lamp_log=$(magic_lamp_log) || lamp_log=/dev/null
    ws_id=$(window_workspace_id "$address")
    frame=$(border_frame "$address" "$rect")
    lamp_rect=$(frame_rect "$rect" "$frame")
    local -a capture_flags=()
    if [[ $frame =~ $FRAME_RE ]]; then
      local -a captured_frame=()
      IFS=, read -r -a captured_frame <<< "$frame"
      (( ${#captured_frame[@]} > 10 )) && capture_flags=(--title-bar-height "${captured_frame[10]}")
    fi
    # Capture before hiding. A failed capture (missing grim, timeout, error) exits non-zero,
    # and the overlay is then skipped entirely: plain minimize, no extra delay.
    if run_lamp 2.5 "$lamp" capture "$address" --rect "$lamp_rect" "${capture_flags[@]}" >/dev/null 2>>"$lamp_log"; then
      captured=1
      [[ $frame =~ $FRAME_RE ]] && remember "$saved_frames" "$address" "$frame"
    fi
    if (( captured )); then
      local -a lamp_args=(animate minimize "$address" --source "$lamp_rect")
      [[ -n $ws_id ]] && lamp_args+=(--workspace "$ws_id")
      frame_args "$frame"
      lamp_args+=("${frame_flags[@]}")
      mkdir -p "$run_dir/magic-lamp" 2>/dev/null || true
      ready_file=$run_dir/magic-lamp/ready-$address
      rm -f "$ready_file"
      lamp_args+=(--ready-file "$ready_file")
      # Start the overlay before hiding the window and wait briefly for its first frame.
      # fd 9 is closed so the overlay never keeps minimize.lock held.
      # Bounded above the overlay watchdog and hard timer for the longest duration_ms (1200):
      # 1.2 s + 2 s + 1 s, plus startup (#481).
      run_lamp 6 "$lamp" "${lamp_args[@]}" >/dev/null 2>>"$lamp_log" 9>&- &
      lamp_pid=$!
      # Only treat the funnel as active when the overlay really painted its first frame;
      # if it fell back, Hyprland's own animation stays as usual.
      if wait_lamp_ready "$ready_file" "$lamp_pid"; then
        suppress_anim=1
      fi
      rm -f "$ready_file"
    fi
  fi
  remember_origin "$address" "$ws"
  # Keep Hyprland's own fade/resize animation from playing behind the funnel (#315).
  (( suppress_anim )) && suppress_window_anim "$address"
  active=$(active_address)
  # Hide the window before changing its geometry, so leaving maximized/fullscreen or
  # floating a tiled window never shows on screen (#481).
  if revealed; then tag "$address" "+$SHOW_TAG"; else tag "$address" "+$MIN_TAG"; fi
  local fs
  fs=$(fullscreen_mode "$address")
  if [[ $fs == 1 || $fs == 2 ]]; then
    remember "$fullscreen_states" "$address" "$fs"
    revealed || set_fullscreen "$address" "$fs" unset
  else
    forget "$fullscreen_states" "$address"
  fi
  if ! is_floating "$address"; then
    remember "$tiled_states" "$address" 1
    revealed || set_float "$address" set
  else
    forget "$tiled_states" "$address"
  fi
  # The hidden window must not keep the keyboard: focus the most recently used (lowest
  # focusHistoryID) window of the same workspace that is not minimized. Focusing the workspace
  # itself would do nothing, since it is already active.
  if [[ $active == "$address" ]] && ! revealed; then
    next=$(jq -r --arg a "$address" --arg ws "$ws" --arg m "$MIN_TAG" --arg s "$SHOW_TAG" '
      [ .[]
        | select(.address != $a and .workspace.name == $ws)
        | select([ (.tags // [])[] | sub("\\*$"; "") ] | (index($m) or index($s)) | not) ]
      | sort_by(.focusHistoryID // 1000000) | .[0].address // empty' <<< "$clients" 2>/dev/null)
    if [[ -n $next ]]; then
      # Read the pointer after the overlay wait and right before the focus that can warp
      # it, then put it back right after (#539).
      save_cursor
      focus "$next"
      restore_cursor
    fi
  fi
  # Release only after the funnel overlay has finished and a short settle delay (#315).
  (( suppress_anim )) && release_window_anim_later "$address" "$lamp_pid"
  load_clients
  prune_origins
}

restore() {
  local address=$1 ws origin lamp='' rect='' ws_id='' lamp_log=/dev/null suppress_anim=0
  local lamp_pid='' done_file='' hold_file='' lamp_dir=$run_dir/magic-lamp status=0 frame=''
  window_exists "$address" || { forget_origin "$address"; forget "$fullscreen_states" "$address"; forget "$tiled_states" "$address"; forget "$saved_rects" "$address"; forget "$saved_frames" "$address"; return 0; }
  ws=$(window_workspace "$address")
  if ! revealed && has_tag "$address" "$MIN_TAG" && lamp=$(magic_lamp_bin); then
    lamp_log=$(magic_lamp_log) || lamp_log=/dev/null
    # Prefer the rect saved before minimizing for windows whose hidden geometry differs
    # (tiled windows float while hidden; maximized/fullscreen windows are un-maximized).
    if [[ -n $(saved_fullscreen "$address") || -n $(recall "$tiled_states" "$address") ]]; then
      rect=$(recall "$saved_rects" "$address")
      [[ -n $rect ]] || rect=$(window_rect "$address")
    else
      rect=$(window_rect "$address")
      [[ -n $rect ]] || rect=$(recall "$saved_rects" "$address")
    fi
    ws_id=$(window_workspace_id "$address")
    if [[ -n $rect ]]; then
      # Play the funnel on the window's own workspace, not the one in view (#564).
      [[ $ws == special:minimized ]] || show_restore_workspace "$address" "$ws"
      mkdir -p "$lamp_dir" 2>/dev/null || true
      done_file=$lamp_dir/done-$address
      hold_file=$lamp_dir/hold-$address
      rm -f "$done_file" "$hold_file"
      frame=$(recall "$saved_frames" "$address")
      local -a lamp_args=(animate restore "$address" --source "$(frame_rect "$rect" "$frame")")
      [[ -n $ws_id ]] && lamp_args+=(--workspace "$ws_id")
      frame_args "$frame"
      lamp_args+=("${frame_flags[@]}")
      # The overlay paints its final frame (the full window image), signals --done-file and
      # keeps that frame on screen until --hold-file appears or the hold times out, so the
      # live window can be shown underneath it without a gap (#315). Once --hold-file
      # appears, the overlay holds that frame for its own settle window (120 ms by default)
      # before closing, so minimize.sh does not wait for it (#495).
      lamp_args+=(--done-file "$done_file" --hold-file "$hold_file" --hold-timeout-ms "$RESTORE_HOLD_MS")
      # Bounded so a hung overlay can never block un-minimizing or hold minimize.lock.
      # fd 9 is closed so the overlay never keeps the lock.
      # Bounded above the overlay watchdog and hard timer for the longest duration_ms (1200)
      # plus the hold and the handoff settle: 1.2 s + 2 s + 1 s + 0.3 s + 1 s, plus startup
      # (#481, #495).
      run_lamp 8 "$lamp" "${lamp_args[@]}" >/dev/null 2>>"$lamp_log" 9>&- &
      lamp_pid=$!
      if wait_lamp_done "$done_file" "$lamp_pid"; then
        suppress_anim=1
      elif ! kill -0 "$lamp_pid" 2>/dev/null; then
        # No final-frame signal: an older magic-lamp.py without --done-file that played the
        # whole animation still exits 0, and its overlay is already gone.
        status=0
        wait "$lamp_pid" 2>/dev/null || status=$?
        lamp_pid=''
        (( status == 0 )) && suppress_anim=1
      fi
    fi
  fi
  # Suppress Hyprland's fade-in as the live window replaces the overlay's final frame (#315).
  (( suppress_anim )) && suppress_window_anim "$address"
  if [[ $ws == special:minimized ]]; then
    # Minimized by an older config: put it back on the workspace it came from.
    origin=$(origin_of "$address")
    [[ $origin =~ ^[0-9]+$ ]] || origin=$(hyprctl activeworkspace -j 2>/dev/null | jq -r '.name // empty')
    [[ -n $origin ]] && dispatch "hl.dsp.window.move({ $(sel "$address"), workspace = \"$origin\", follow = false })"
  fi
  # Put tiled and maximized/fullscreen geometry back while the window is still hidden, so
  # it reappears in its final geometry instead of jumping into it (#481).
  show_tiled "$address"
  forget "$tiled_states" "$address"
  show_fullscreen "$address"
  forget "$fullscreen_states" "$address"
  tag "$address" "-$MIN_TAG"
  tag "$address" "-$SHOW_TAG"
  forget_origin "$address"
  forget "$saved_rects" "$address"
  forget "$saved_frames" "$address"
  # The restore animation has finished by now: read the pointer here, not before it (#539).
  save_cursor
  focus "$address"
  restore_cursor
  # The live window is shown: let the overlay drop its held final frame after its settle
  # window and close. The hold timeout covers this if minimize.sh dies before getting here.
  if [[ -n $hold_file ]]; then
    touch "$hold_file" 2>/dev/null || true
  fi
  # Release only after the overlay has closed and a short settle delay (#315).
  (( suppress_anim )) && release_window_anim_later "$address" "$lamp_pid"
  load_clients
  prune_origins
}

toggle() {
  if is_minimized "$1"; then restore "$1"; else minimize "$1"; fi
}

# show-desktop: show the minimized windows where they are, or hide them again.
show_desktop() {
  local address
  mkdir -p "$run_dir"
  if revealed; then
    rm -f "$revealed_flag"
    for address in $(jq -r '.[] | .address' <<< "$clients"); do
      if has_tag "$address" "$SHOW_TAG"; then
        tag "$address" "-$SHOW_TAG"
        tag "$address" "+$MIN_TAG"
        hide_fullscreen "$address"
        hide_tiled "$address"
      fi
    done
  else
    touch "$revealed_flag"
    for address in $(jq -r '.[] | .address' <<< "$clients"); do
      if has_tag "$address" "$MIN_TAG"; then
        tag "$address" "-$MIN_TAG"
        tag "$address" "+$SHOW_TAG"
        show_tiled "$address"
        show_fullscreen "$address"
      fi
    done
  fi
}

# Windows left on special:minimized by an older config come back to the workspace in view,
# minimized, so they show up in its taskbar.
adopt() {
  local address target
  target=$(hyprctl activeworkspace -j 2>/dev/null | jq -r '.name // empty')
  [[ $target =~ ^[0-9]+$ ]] || return 0
  for address in $(jq -r '.[] | select(.workspace.name == "special:minimized") | .address' <<< "$clients"); do
    dispatch "hl.dsp.window.move({ $(sel "$address"), workspace = \"$target\", follow = false })"
    if revealed; then tag "$address" "+$SHOW_TAG"; else tag "$address" "+$MIN_TAG"; fi
    remember_origin "$address" "$target"
  done
}

# Switching to Tiling mode: tags survive a reload, so windows minimized in Floating would show
# up tiled in Tiling and vanish again on the way back. Un-minimize everything and drop the
# saved state. Legacy windows on special:minimized go back to their workspace.
clear_all() {
  local address origin
  for address in $(jq -r '.[] | .address' <<< "$clients"); do
    if [[ $(window_workspace "$address") == special:minimized ]]; then
      origin=$(origin_of "$address")
      [[ $origin =~ ^[0-9]+$ ]] || origin=$(hyprctl activeworkspace -j 2>/dev/null | jq -r '.name // empty')
      [[ -n $origin ]] && dispatch "hl.dsp.window.move({ $(sel "$address"), workspace = \"$origin\", follow = false })"
    elif has_tag "$address" "$MIN_TAG"; then
      show_tiled "$address"
      show_fullscreen "$address"
    fi
    if has_tag "$address" "$MIN_TAG" || has_tag "$address" "$SHOW_TAG"; then
      tag "$address" "-$MIN_TAG"
      tag "$address" "-$SHOW_TAG"
    fi
  done
  rm -f "$origins" "$fullscreen_states" "$tiled_states" "$saved_rects" "$saved_frames" "$revealed_flag"
  local lamp=''
  if lamp=$(magic_lamp_bin); then
    "$lamp" clear-cache >/dev/null 2>&1 || true
  fi
}

# Pull --keep-cursor out wherever it appears; the rest keeps its positional meaning.
args=()
for a in "$@"; do
  if [[ $a == --keep-cursor ]]; then keep_cursor=1; else args+=("$a"); fi
done
set -- "${args[@]}"

cmd=${1:-}
arg=${2:-}
[[ -z $arg || $arg =~ ^0x[0-9a-fA-F]+$ ]] || exit 1

mkdir -p "$run_dir" 2>/dev/null
exec 9>"$run_dir/minimize.lock" 2>/dev/null && flock -w 5 9 2>/dev/null

load_clients
recover_stale_no_anim

case $cmd in
  minimize|toggle)
    [[ -n $arg ]] || arg=$(active_address)
    [[ $arg =~ ^0x[0-9a-fA-F]+$ ]] || exit 0
    if [[ $cmd == minimize ]]; then minimize "$arg"; else toggle "$arg"; fi ;;
  restore)
    [[ $arg =~ ^0x[0-9a-fA-F]+$ ]] || exit 1
    restore "$arg" ;;
  show-desktop)
    show_desktop ;;
  adopt)
    adopt ;;
  clear-all)
    clear_all ;;
  *)
    echo "usage: minimize.sh minimize|toggle [ADDRESS] | restore ADDRESS | show-desktop | adopt | clear-all" >&2
    exit 1 ;;
esac
