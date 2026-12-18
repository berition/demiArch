#!/usr/bin/env bash
# Wallpaper Manager: browse the wallpaper library, toggle individual wallpapers in or out of
# rotation (enabled/ subfolder), and switch to or preview any wallpaper right away (demiArch #32).
# Opened from the dA Settings Hub (settings.sh) or the main app launcher.
#
#   wallpaper-manager.sh [menu [DIR]]   interactive rofi wallpaper manager
#   wallpaper-manager.sh list [DIR]     list wallpapers as:
#                                       STATUS<TAB>KIND<TAB>ACTIVE<TAB>NAME<TAB>PATH
#   wallpaper-manager.sh enable FILE    move a library wallpaper into enabled/
#   wallpaper-manager.sh disable FILE   move an enabled wallpaper back to the library (never deletes)
#   wallpaper-manager.sh toggle FILE    toggle FILE between enabled/ and the library folder
#   wallpaper-manager.sh apply FILE     immediately switch to / preview FILE (colors + wallpaper)
#   wallpaper-manager.sh next [DIR]     switch to the next wallpaper in rotation
#   wallpaper-manager.sh thumb FILE     print the icon/thumbnail path for FILE
#
# Rotation pattern:
#   - Library folder: ~/Pictures/wallpapers (override with WALLPAPER_DIR or DIR argument)
#   - Rotation folder: ~/Pictures/wallpapers/enabled
#   Toggled-on wallpapers live in enabled/ and are rotated by wallpaper.sh. Toggled-off wallpapers
#   stay in the library folder without ever being deleted. Supports images (png, jpg, jpeg, webp)
#   and videos (mp4, mov, webm, mkv).
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
pictures=${XDG_PICTURES_DIR:-$HOME/Pictures}
folder=${WALLPAPER_DIR:-$pictures/wallpapers}
folder=${folder%/}
[[ -n $folder ]] || folder=/
state=${XDG_STATE_HOME:-$HOME/.local/state}/demiarch
cache=${XDG_CACHE_HOME:-$HOME/.cache}/demiarch
thumb_dir=$cache/wallpaper-thumbs
runtime=${XDG_RUNTIME_DIR:-/tmp}
uid=$(id -u)

mkdir -p "$state" "$thumb_dir"

notify() { command -v notify-send >/dev/null && notify-send -a demiArch "Wallpaper Manager" "$1" 2>/dev/null; return 0; }
die() { echo "wallpaper-manager.sh: $*" >&2; notify "$*"; exit 1; }

# One interactive manager at a time; CLI helpers still answer while a menu is open.
if [[ ${1:-menu} == menu ]]; then
  exec 9>"$runtime/demiarch-wallpaper-manager.$uid.lock"
  flock -n 9 || exit 0
fi

# ─────────────────────────────────────────────────────────────────────── media helpers ──
media_kind() {
  case ${1,,} in
    *.png|*.jpg|*.jpeg|*.webp) printf 'image' ;;
    *.mp4|*.mov|*.webm|*.mkv)  printf 'video' ;;
    *) return 1 ;;
  esac
}

set_folder() {
  local dir=${1:-$folder}
  dir=${dir%/}
  [[ -n $dir ]] || dir=/
  folder=$dir
}

current_wallpaper() {
  local cur
  cur=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  [[ -n $cur ]] || return 0
  realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur"
}

update_current_if_moved() {
  local old=$1 new=$2 cur cur_real old_real
  cur=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
  [[ -n $cur ]] || return 0
  cur_real=$(realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur")
  old_real=$(realpath -m -- "$old" 2>/dev/null || printf '%s' "$old")
  if [[ $cur_real == "$old_real" ]]; then
    printf '%s\n' "$new" > "$state/wallpaper-current"
  fi
}

# resolve_target ARG: resolve a wallpaper path or basename inside $folder or $folder/enabled.
resolve_target() {
  local arg=$1 candidate
  [[ -n $arg ]] || die "missing wallpaper file"
  if [[ $arg != */* ]]; then
    if [[ -f $folder/enabled/$arg ]]; then
      candidate=$folder/enabled/$arg
    elif [[ -f $folder/$arg ]]; then
      candidate=$folder/$arg
    else
      die "wallpaper not found in $folder: $arg"
    fi
  else
    [[ -f $arg ]] || die "wallpaper file not found: $arg"
    candidate=$arg
  fi
  realpath -m -- "$candidate" 2>/dev/null || printf '%s' "$candidate"
}

# target_status PATH: prints "enabled" if directly in $folder/enabled, "disabled" if directly in
# $folder, or fails if outside the wallpaper library.
target_status() {
  local real=$1 lib_real en_real parent
  lib_real=$(realpath -m -- "$folder" 2>/dev/null || printf '%s' "$folder")
  en_real=$(realpath -m -- "$folder/enabled" 2>/dev/null || printf '%s' "$folder/enabled")
  parent=$(dirname "$real")
  if [[ $parent == "$en_real" ]]; then
    printf 'enabled'
  elif [[ $parent == "$lib_real" ]]; then
    printf 'disabled'
  else
    return 1
  fi
}

# ──────────────────────────────────────────────────────────────────── library actions ──
# list_wallpapers [DIR]: STATUS<TAB>KIND<TAB>ACTIVE<TAB>NAME<TAB>PATH, sorted by filename.
list_wallpapers() {
  local dir=${1:-$folder} cur f kind name real active
  dir=${dir%/}
  [[ -n $dir ]] || dir=/
  cur=$(current_wallpaper)
  shopt -s nullglob nocaseglob
  {
    if [[ -d $dir/enabled ]]; then
      for f in "$dir/enabled"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
        [[ -f $f ]] || continue
        kind=$(media_kind "$f") || continue
        name=$(basename "$f")
        real=$(realpath -m -- "$f" 2>/dev/null || printf '%s' "$f")
        active=-
        [[ -n $cur && $real == "$cur" ]] && active=active
        printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${name,,}" "enabled" "$kind" "$active" "$name" "$f"
      done
    fi
    if [[ -d $dir ]]; then
      for f in "$dir"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
        [[ -f $f ]] || continue
        kind=$(media_kind "$f") || continue
        name=$(basename "$f")
        real=$(realpath -m -- "$f" 2>/dev/null || printf '%s' "$f")
        active=-
        [[ -n $cur && $real == "$cur" ]] && active=active
        printf '%s\t%s\t%s\t%s\t%s\t%s\n' "${name,,}" "disabled" "$kind" "$active" "$name" "$f"
      done
    fi
  } | LC_ALL=C sort -t$'\t' -k1,1 -k2,2 | cut -f2-
  shopt -u nullglob nocaseglob
}

enable_wallpaper() {
  local real status base dest
  real=$(resolve_target "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  status=$(target_status "$real") || die "file is outside wallpaper library ($folder): $real"
  if [[ $status == enabled ]]; then
    printf '%s\n' "$real"
    return 0
  fi
  base=$(basename "$real")
  mkdir -p "$folder/enabled"
  dest=$folder/enabled/$base
  [[ ! -e $dest ]] || die "cannot enable $base: already exists in $folder/enabled"
  mv -- "$real" "$dest" || die "could not move $base into rotation"
  update_current_if_moved "$real" "$dest"
  printf '%s\n' "$dest"
}

disable_wallpaper() {
  local real status base dest
  real=$(resolve_target "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  status=$(target_status "$real") || die "file is outside wallpaper library ($folder): $real"
  if [[ $status == disabled ]]; then
    printf '%s\n' "$real"
    return 0
  fi
  base=$(basename "$real")
  dest=$folder/$base
  [[ ! -e $dest ]] || die "cannot disable $base: already exists in $folder"
  mv -- "$real" "$dest" || die "could not move $base out of rotation"
  update_current_if_moved "$real" "$dest"
  printf '%s\n' "$dest"
}

toggle_wallpaper() {
  local real status
  real=$(resolve_target "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  status=$(target_status "$real") || die "file is outside wallpaper library ($folder): $real"
  if [[ $status == enabled ]]; then
    disable_wallpaper "$real"
  else
    enable_wallpaper "$real"
  fi
}

apply_wallpaper() {
  local real
  real=$(resolve_target "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  "$here/wallpaper.sh" set "$real"
}

next_wallpaper() {
  local dir=${1:-$folder}
  "$here/wallpaper.sh" next "$dir"
}

# thumb_for FILE: path to an image rofi can show as an icon. Images use themselves; videos cache
# a 256px-wide JPEG frame via ffmpeg, falling back to the generic video icon name.
thumb_for() {
  local file=$1 kind meta key thumb tmp
  kind=$(media_kind "$file") || { printf 'image-x-generic'; return 0; }
  if [[ $kind == image ]]; then
    printf '%s' "$file"
    return 0
  fi
  meta=$(stat -c '%s:%Y' "$file" 2>/dev/null || printf '0:0')
  key=$(printf '%s|%s' "$file" "$meta" | sha256sum | cut -c1-16)
  thumb=$thumb_dir/$key.jpg
  if [[ -s $thumb ]]; then
    printf '%s' "$thumb"
    return 0
  fi
  if command -v ffmpeg >/dev/null; then
    tmp=$thumb_dir/.$key.$$.tmp.jpg
    if ffmpeg -y -loglevel error -i "$file" -vframes 1 -q:v 4 -vf 'scale=256:-1' "$tmp" 2>/dev/null && [[ -s $tmp ]]; then
      mv -f -- "$tmp" "$thumb"
      printf '%s' "$thumb"
      return 0
    fi
    rm -f -- "$tmp"
  fi
  printf 'video-x-generic'
}

# ──────────────────────────────────────────────────────────────────────────── rofi UI ──
menu_theme() {
  local rows=$1 width=${2:-560} icon_size=${3:-42}
  printf 'window { width: %spx; height: 0px; } mainbox { children: [ inputbar, message, listview ]; } message { padding: 4px 10px; border-radius: 7px; } textbox { text-color: @text; } listview { lines: %s; fixed-height: false; } element-icon { size: %spx; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; } entry { placeholder: "Filter wallpapers"; }'     "$width" "$rows" "$icon_size"
}

action_theme() {
  local rows=$1 width=${2:-420}
  printf 'window { width: %spx; height: 0px; } listview { lines: %s; fixed-height: false; } inputbar { children: [ prompt, entry ]; spacing: 8px; } prompt { text-color: @primary; } entry { placeholder: ""; }'     "$width" "$rows"
}

item_action_menu() {
  local status=$1 kind=$2 name=$3 path=$4
  local toggle_label choice
  if [[ $status == enabled ]]; then
    toggle_label="Remove from rotation"
  else
    toggle_label="Add to rotation"
  fi
  choice=$(printf '%s\n' "$toggle_label" "Set as wallpaper now" "Back"     | rofi -dmenu -i -no-custom -p "$name ($kind)"         -theme-str "$(action_theme 3 440)") || return 0
  case $choice in
    "Add to rotation")
      enable_wallpaper "$path" >/dev/null && notify "Enabled in rotation: $name"
      ;;
    "Remove from rotation")
      disable_wallpaper "$path" >/dev/null && notify "Removed from rotation: $name"
      ;;
    "Set as wallpaper now")
      apply_wallpaper "$path" && notify "Applied wallpaper: $name"
      ;;
    *) ;;
  esac
}

interactive() {
  local selected=0
  "$here/rofi-backdrop.sh"  # blur and dim behind the bars while rofi is open (#29)

  while true; do
    local -a statuses=() kinds=() actives=() names=() paths=()
    local st kd ac nm pt icon badge active_tag meta enabled_count=0 total_count=0
    while IFS=$'\t' read -r st kd ac nm pt; do
      [[ -n $nm ]] || continue
      statuses+=("$st")
      kinds+=("$kd")
      actives+=("$ac")
      names+=("$nm")
      paths+=("$pt")
      (( total_count++ ))
      [[ $st == enabled ]] && (( enabled_count++ ))
    done < <(list_wallpapers "$folder")

    if (( total_count == 0 )); then
      notify "No wallpapers in $folder yet. Add pictures or videos there, then open Wallpaper Manager."
      return 0
    fi

    local -a labels=() icons=() metas=()
    # Row 0: quick action to advance rotation immediately.
    labels+=("Next wallpaper in rotation")
    icons+=("media-playlist-shuffle")
    metas+=("next,rotate,random,shuffle")

    local i
    for (( i = 0; i < total_count; i++ )); do
      icon=$(thumb_for "${paths[$i]}")
      if [[ ${statuses[$i]} == enabled ]]; then
        badge="[on]"
      else
        badge="[off]"
      fi
      active_tag=""
      [[ ${actives[$i]} == active ]] && active_tag=" · active"
      meta="${statuses[$i]},${kinds[$i]}"
      [[ ${actives[$i]} == active ]] && meta="$meta,active,current"
      labels+=("$badge  ${names[$i]}  (${kinds[$i]}$active_tag)")
      icons+=("$icon")
      metas+=("$meta")
    done

    local row_count=${#labels[@]}
    local lines=$row_count
    (( lines > 9 )) && lines=9
    (( selected >= row_count )) && selected=$(( row_count - 1 ))
    (( selected < 0 )) && selected=0

    local mesg index rc=0
    mesg="$enabled_count in rotation · $total_count total  |  Enter: actions · Alt+Enter: toggle · Alt+P: apply"
    index=$(for (( i = 0; i < row_count; i++ )); do
        printf '%s\0icon\x1f%s\x1fmeta\x1f%s\n' "${labels[$i]}" "${icons[$i]}" "${metas[$i]}"
      done \
      | rofi -dmenu -i -no-custom -show-icons -format i -p "Wallpapers"           -selected-row "$selected"           -mesg "$mesg"           -kb-custom-1 "Alt+Return"           -kb-custom-2 "Alt+p"           -theme-str "$(menu_theme "$lines" 600 42)") || rc=$?

    case $rc in
      0|10|11) ;;
      *) return 0 ;;
    esac

    [[ $index =~ ^[0-9]+$ && $index -lt $row_count ]] || return 0
    selected=$index

    if (( index == 0 )); then
      next_wallpaper "$folder" && notify "Switched to next wallpaper in rotation"
      continue
    fi

    local wi=$(( index - 1 ))
    case $rc in
      10)
        # Alt+Enter: fast toggle in rotation without leaving the list.
        if [[ ${statuses[$wi]} == enabled ]]; then
          disable_wallpaper "${paths[$wi]}" >/dev/null
        else
          enable_wallpaper "${paths[$wi]}" >/dev/null
        fi
        ;;
      11)
        # Alt+P: immediate switch / preview without leaving the list.
        apply_wallpaper "${paths[$wi]}"
        ;;
      0)
        item_action_menu "${statuses[$wi]}" "${kinds[$wi]}" "${names[$wi]}" "${paths[$wi]}"
        ;;
    esac
  done
}

case ${1:-menu} in
  menu)    [[ -n ${2:-} ]] && set_folder "$2"; interactive ;;
  list)    [[ -n ${2:-} ]] && set_folder "$2"; list_wallpapers "$folder" ;;
  enable)  enable_wallpaper "${2:-}" ;;
  disable) disable_wallpaper "${2:-}" ;;
  toggle)  toggle_wallpaper "${2:-}" ;;
  apply)   apply_wallpaper "${2:-}" ;;
  next)    [[ -n ${2:-} ]] && set_folder "$2"; next_wallpaper "$folder" ;;
  thumb)   thumb_for "${2:?usage: wallpaper-manager.sh thumb FILE}" ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) echo "wallpaper-manager.sh: unknown command $1 (menu, list, enable, disable, toggle, apply, next, thumb)" >&2; exit 1 ;;
esac
