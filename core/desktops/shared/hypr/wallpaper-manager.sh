#!/usr/bin/env bash
# Wallpaper Manager: browse the wallpaper library, toggle individual wallpapers in or out of
# rotation (enabled/ subfolder), and switch to or preview any wallpaper right away (demiArch #32).
# Opened from the dA Settings Hub (settings.sh) or the main app launcher. The window is the
# native GTK3 thumbnail gallery wallpaper-manager.py (demiArch #46); this script keeps the
# library actions it uses.
#
#   wallpaper-manager.sh [menu [DIR]]   the GTK3 Wallpaper Manager window
#   wallpaper-manager.sh list [DIR]     list wallpapers as:
#                                       STATUS<TAB>KIND<TAB>ACTIVE<TAB>NAME<TAB>PATH
#   wallpaper-manager.sh enable FILE    move a library wallpaper into enabled/
#   wallpaper-manager.sh disable FILE   move an enabled wallpaper back to the library, never deleting it;
#                                       when that leaves none in rotation and it was the
#                                       active wallpaper, show the demiArch default (#403)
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

mkdir -p "$state" "$thumb_dir"

notify() { command -v notify-send >/dev/null && notify-send -a demiArch -u critical "Wallpaper Manager" "$1" 2>/dev/null; return 0; }
die() { echo "wallpaper-manager.sh: $*" >&2; notify "$*"; exit 1; }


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
    # Same lock as wallpaper.sh, so a move cannot race a switch recording the old path.
    if command -v flock >/dev/null 2>&1 && { exec 9>"$state/wallpaper.lock"; } 2>/dev/null; then
      flock -w 60 9 || true
      cur=$(head -n 1 "$state/wallpaper-current" 2>/dev/null || true)
      cur_real=$(realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur")
    fi
    [[ $cur_real == "$old_real" ]] && printf '%s\n' "$new" > "$state/wallpaper-current"
    exec 9>&- 2>/dev/null || true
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

# rotation_empty: enabled/ exists (some wallpaper was switched on at least once) but holds no
# supported wallpaper, so every wallpaper has been switched off.
rotation_empty() {
  local f
  [[ -d $folder/enabled ]] || return 1
  shopt -s nullglob nocaseglob
  for f in "$folder/enabled"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
    if [[ -f $f ]] && media_kind "$f" >/dev/null; then
      shopt -u nullglob nocaseglob
      return 1
    fi
  done
  shopt -u nullglob nocaseglob
  return 0
}

# restore_default: show the demiArch default wallpaper and take its colors. wallpaper.sh set
# records it as the active wallpaper, so login (start) and Super+Alt+B (next) keep showing it
# while nothing is in rotation (#403). Nothing changes when the default file is missing.
restore_default() {
  local default=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/wallpapers/demiarch-default.jpg
  [[ -f $default ]] || return 0
  "$here/wallpaper.sh" set "$default" >/dev/null 2>&1 || true
}

# recorded_current: the active wallpaper recorded in wallpaper-current, or nothing.
recorded_current() {
  head -n 1 "$state/wallpaper-current" 2>/dev/null || true
}

disable_wallpaper() {
  local real status base dest cur cur_real was_active=0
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
  # Was the wallpaper being switched off the one on screen? Checked before the move, while it
  # is still at its enabled/ path.
  cur=$(recorded_current)
  if [[ -n $cur ]]; then
    cur_real=$(realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur")
    [[ $cur_real == "$real" ]] && was_active=1
  fi
  mv -- "$real" "$dest" || die "could not move $base out of rotation"
  update_current_if_moved "$real" "$dest"
  # The last wallpaper in rotation was switched off (#403). Show the default dA wallpaper when
  # that wallpaper was the one on screen, or when nothing usable is recorded as active. A
  # different library wallpaper chosen with Set Now stays on screen.
  if rotation_empty; then
    cur=$(recorded_current)
    if (( was_active )) || [[ -z $cur || ! -f $cur ]]; then
      restore_default
    fi
  fi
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

# thumb_for FILE: path to an image that can be shown as a thumbnail. Images use themselves; videos cache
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
    if timeout 5 ffmpeg -y -loglevel error -i "$file" -vframes 1 -q:v 4 -vf 'scale=256:-1' "$tmp" 2>/dev/null && [[ -s $tmp ]]; then
      mv -f -- "$tmp" "$thumb"
      printf '%s' "$thumb"
      return 0
    fi
    rm -f -- "$tmp"
  fi
  printf 'video-x-generic'
}

# ─────────────────────────────────────────────────────────────────────── GTK3 window ──
interactive() {
  if command -v python3 >/dev/null && [[ -f $here/wallpaper-manager.py ]]; then
    exec python3 "$here/wallpaper-manager.py" "$folder"
  fi
  die "python3 or wallpaper-manager.py is missing, so the Wallpaper Manager window cannot open"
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
