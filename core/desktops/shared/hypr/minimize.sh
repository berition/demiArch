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
# The EXIT trap guarantees no_anim is cleared even if the script is interrupted.
set_no_anim() {
  dispatch "hl.dsp.window.set_prop({ $(sel "$1"), prop = \"no_anim\", value = \"$2\" })"
}

_no_anim_addr=''
_cleanup_no_anim() {
  if [[ -n $_no_anim_addr ]]; then
    local a=$_no_anim_addr
    _no_anim_addr=''
    set_no_anim "$a" 0
  fi
}
trap _cleanup_no_anim EXIT

suppress_window_anim() {
  _no_anim_addr=$1
  set_no_anim "$1" 1
}

restore_window_anim() {
  if [[ $_no_anim_addr == "$1" ]]; then
    _no_anim_addr=''
    set_no_anim "$1" 0
  fi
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
prune_origins() { prune "$origins"; prune "$fullscreen_states"; prune "$tiled_states"; prune "$saved_rects"; }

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

# Wait briefly (at most ~250 ms) until the minimize overlay has painted its first frame over
# the still-visible window, or until it exits on fallback, so hiding the window does not
# leave a blank gap. Never waits longer than that.
wait_lamp_ready() {
  local ready=$1 pid=$2 n=0
  while (( n < 25 )); do
    [[ -e $ready ]] && return 0
    kill -0 "$pid" 2>/dev/null || return 1
    sleep 0.01
    n=$(( n + 1 ))
  done
  return 1
}


# ── actions ──────────────────────────────────────────────────────────────────────────────
minimize() {
  local address=$1 ws active next lamp='' rect='' ws_id='' lamp_log=/dev/null
  local captured=0 ready_file='' lamp_pid='' suppress_anim=0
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
  if ! revealed && [[ -n $rect ]] && lamp=$(magic_lamp_bin); then
    lamp_log=$(magic_lamp_log) || lamp_log=/dev/null
    ws_id=$(window_workspace_id "$address")
    # Capture before hiding. A failed capture (missing grim, timeout, error) exits non-zero,
    # and the overlay is then skipped entirely: plain minimize, no extra delay.
    if run_lamp 2.5 "$lamp" capture "$address" --rect "$rect" >/dev/null 2>>"$lamp_log"; then
      captured=1
    fi
    if (( captured )); then
      local -a lamp_args=(animate minimize "$address" --source "$rect")
      [[ -n $ws_id ]] && lamp_args+=(--workspace "$ws_id")
      mkdir -p "$run_dir/magic-lamp" 2>/dev/null || true
      ready_file=$run_dir/magic-lamp/ready-$address
      rm -f "$ready_file"
      lamp_args+=(--ready-file "$ready_file")
      # Start the overlay before hiding the window and wait briefly for its first frame.
      # fd 9 is closed so the overlay never keeps minimize.lock held.
      run_lamp 4 "$lamp" "${lamp_args[@]}" >/dev/null 2>>"$lamp_log" 9>&- &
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
  active=$(active_address)
  if revealed; then tag "$address" "+$SHOW_TAG"; else tag "$address" "+$MIN_TAG"; fi
  # The hidden window must not keep the keyboard: focus the most recently used (lowest
  # focusHistoryID) window of the same workspace that is not minimized. Focusing the workspace
  # itself would do nothing, since it is already active.
  if [[ $active == "$address" ]] && ! revealed; then
    next=$(jq -r --arg a "$address" --arg ws "$ws" --arg m "$MIN_TAG" --arg s "$SHOW_TAG" '
      [ .[]
        | select(.address != $a and .workspace.name == $ws)
        | select([ (.tags // [])[] | sub("\\*$"; "") ] | (index($m) or index($s)) | not) ]
      | sort_by(.focusHistoryID // 1000000) | .[0].address // empty' <<< "$clients" 2>/dev/null)
    [[ -n $next ]] && focus "$next"
  fi
  (( suppress_anim )) && restore_window_anim "$address"
  load_clients
  prune_origins
}

restore() {
  local address=$1 ws origin lamp='' rect='' ws_id='' lamp_log=/dev/null suppress_anim=0
  window_exists "$address" || { forget_origin "$address"; forget "$fullscreen_states" "$address"; forget "$tiled_states" "$address"; forget "$saved_rects" "$address"; return 0; }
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
      local -a lamp_args=(animate restore "$address" --source "$rect")
      [[ -n $ws_id ]] && lamp_args+=(--workspace "$ws_id")
      # Bound the synchronous restore animation so a hung overlay can never block
      # un-minimizing the window or hold minimize.lock (max duration_ms is 1200).
      # The window is un-minimized below no matter how the overlay exits.
      if run_lamp 3 "$lamp" "${lamp_args[@]}" >/dev/null 2>>"$lamp_log"; then
        suppress_anim=1
      fi
    fi
  fi
  # Suppress Hyprland's fade-in as the live window replaces the finished overlay (#315).
  (( suppress_anim )) && suppress_window_anim "$address"
  if [[ $ws == special:minimized ]]; then
    # Minimized by an older config: put it back on the workspace it came from.
    origin=$(origin_of "$address")
    [[ $origin =~ ^[0-9]+$ ]] || origin=$(hyprctl activeworkspace -j 2>/dev/null | jq -r '.name // empty')
    [[ -n $origin ]] && dispatch "hl.dsp.window.move({ $(sel "$address"), workspace = \"$origin\", follow = false })"
  fi
  tag "$address" "-$MIN_TAG"
  tag "$address" "-$SHOW_TAG"
  forget_origin "$address"
  forget "$saved_rects" "$address"
  show_tiled "$address"
  forget "$tiled_states" "$address"
  focus "$address"
  show_fullscreen "$address"
  forget "$fullscreen_states" "$address"
  (( suppress_anim )) && restore_window_anim "$address"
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
  rm -f "$origins" "$fullscreen_states" "$tiled_states" "$saved_rects" "$revealed_flag"
  local lamp=''
  if lamp=$(magic_lamp_bin); then
    "$lamp" clear-cache >/dev/null 2>&1 || true
  fi
}

cmd=${1:-}
arg=${2:-}
[[ -z $arg || $arg =~ ^0x[0-9a-fA-F]+$ ]] || exit 1

mkdir -p "$run_dir" 2>/dev/null
exec 9>"$run_dir/minimize.lock" 2>/dev/null && flock -w 5 9 2>/dev/null

load_clients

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
