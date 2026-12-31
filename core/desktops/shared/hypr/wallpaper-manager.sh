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
#   wallpaper-manager.sh mode [on|custom|off] [--dry-run]
#                                       print the global mode, or set it (#415):
#                                       on rotates every library wallpaper, including folders;
#                                       custom rotates only wallpapers switched on;
#                                       off shows the demiArch default and stops rotation.
#                                       No saved mode means custom.
#   wallpaper-manager.sh status         mode, rotation count, library count, folders, active
#   wallpaper-manager.sh last           the last mode or folder change, or none
#   wallpaper-manager.sh folders        NAME<TAB>COUNT<TAB>PATH for each library subfolder
#   wallpaper-manager.sh list-all       like list, plus a FOLDER column ("." or the subfolder)
#   wallpaper-manager.sh folder-create NAME [--dry-run]
#   wallpaper-manager.sh folder-rename OLD NEW [--dry-run]
#   wallpaper-manager.sh folder-delete NAME [--dry-run]
#                                       move its wallpapers back to the library, then remove it
#   wallpaper-manager.sh delete FILE [--dry-run]
#                                       remove a library wallpaper (and its rotation symlink)
#   wallpaper-manager.sh move FILE FOLDER [--dry-run]
#                                       move a wallpaper into FOLDER, or to the library with .
#                                       Rotation state is kept. FILE may be in a subfolder.
#
#   The global mode is saved in ~/.local/state/demiarch/wallpaper-mode. Subfolder wallpapers
#   switched on in custom mode stay in their folder; enabled/ gets a symlink to them.
#
# Rotation pattern:
#   - Library folder: ~/Pictures/Wallpapers (override with WALLPAPER_DIR or DIR argument)
#   - Rotation folder: ~/Pictures/Wallpapers/enabled
#   Toggled-on wallpapers live in enabled/ and are rotated by wallpaper.sh. Toggled-off wallpapers
#   stay in the library folder without ever being deleted. Supports images (png, jpg, jpeg, webp)
#   and videos (mp4, mov, webm, mkv).
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
pictures=${XDG_PICTURES_DIR:-$HOME/Pictures}
folder=${WALLPAPER_DIR:-$pictures/Wallpapers}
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
        real=$(realpath -m -- "$f" 2>/dev/null || printf '%s' "$f")
        # A symlink from a subfolder is listed by the wallpaper's own name, not the link name.
        name=$(basename "$real")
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
  local real status base dest where mode
  real=$(resolve_any "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  status=$(status_any "$real") || die "file is outside wallpaper library ($folder): $real"
  where=$(folder_of "$real")
  mode=$(current_mode)
  if [[ $mode == on ]]; then
    printf '%s\n' "$real"
    return 0
  fi
  if [[ $mode == off ]]; then
    # Switching one wallpaper on while wallpapers are off globally selects custom (#415).
    switch_to_custom_from off "$real"
    status=$(status_any "$real")
  fi
  if [[ $status == enabled ]]; then
    printf '%s\n' "$real"
    return 0
  fi
  normalize_links
  if [[ $where != . ]]; then
    put_in_rotation "$real" || die "could not put $(basename "$real") into rotation"
    printf '%s\n' "$real"
    return 0
  fi
  base=$(basename "$real")
  mkdir -p "$folder/enabled"
  dest=$folder/enabled/$base
  [[ ! -e $dest && ! -L $dest ]] || die "cannot enable $base: already exists in $folder/enabled"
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
  local real status base dest cur cur_real was_active=0 where mode link
  normalize_links
  real=$(resolve_any "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  status=$(status_any "$real") || die "file is outside wallpaper library ($folder): $real"
  where=$(folder_of "$real")
  mode=$(current_mode)
  if [[ $mode == off ]]; then
    printf '%s\n' "$real"
    return 0
  fi
  if [[ $mode == on ]]; then
    # Switching one wallpaper off while every wallpaper is on selects custom (#415).
    switch_to_custom_from on "$real"
    status=$(status_any "$real")
    real=$(realpath -m -- "$real")
    if [[ $where == . && -f $folder/enabled/$(basename "$real") && ! -L $folder/enabled/$(basename "$real") ]]; then
      real=$folder/enabled/$(basename "$real")
    fi
    status=$(status_any "$real")
  fi
  if [[ $status == disabled ]]; then
    printf '%s\n' "$real"
    return 0
  fi
  base=$(basename "$real")
  cur=$(recorded_current)
  if [[ -n $cur ]]; then
    cur_real=$(realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur")
    [[ $cur_real == "$(realpath -m -- "$real")" ]] && was_active=1
  fi
  if [[ $where != . ]]; then
    link=$(enabled_link_for "$real") || die "could not move $base out of rotation"
    rm -f -- "$link" || die "could not move $base out of rotation"
    dest=$real
  else
    dest=$folder/$base
    [[ ! -e $dest ]] || die "cannot disable $base: already exists in $folder"
    mv -- "$real" "$dest" || die "could not move $base out of rotation"
    update_current_if_moved "$real" "$dest"
  fi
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
  local real status mode
  real=$(resolve_any "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  status=$(status_any "$real") || die "file is outside wallpaper library ($folder): $real"
  mode=$(current_mode)
  # In global on every wallpaper rotates; in global off none does (#415).
  [[ $mode == on ]] && status=enabled
  [[ $mode == off ]] && status=disabled
  if [[ $status == enabled ]]; then
    disable_wallpaper "$real"
  else
    enable_wallpaper "$real"
  fi
}

apply_wallpaper() {
  local real
  real=$(resolve_any "$1")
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

# ───────────────────────────────────────────────────────── global mode and folders (#415) ──
mode_file=$state/wallpaper-mode
last_file=$state/wallpaper-manager-last
dry_run=0

record_last() {
  printf '%s\n' "$*" > "$last_file.tmp" && mv -f "$last_file.tmp" "$last_file"
}

# current_mode: on, custom, or off. No saved mode means custom, the behavior before #415.
current_mode() {
  local m
  m=$(head -n 1 "$mode_file" 2>/dev/null | tr -d '[:space:]' || true)
  case $m in
    on|off|custom) printf '%s' "$m" ;;
    *) printf 'custom' ;;
  esac
}

save_mode() {
  printf '%s\n' "$1" > "$mode_file.tmp" && mv -f "$mode_file.tmp" "$mode_file"
}

lib_real() { realpath -m -- "$folder" 2>/dev/null || printf '%s' "$folder"; }

# library_folders: names of the subfolders of the library, one per line, sorted. enabled/ and
# hidden folders are not library folders, and symlinked folders are skipped.
library_folders() {
  local d name
  [[ -d $folder ]] || return 0
  shopt -s nullglob
  for d in "$folder"/*/; do
    d=${d%/}
    [[ -L $d ]] && continue
    name=${d##*/}
    [[ $name == enabled || $name == .* ]] && continue
    printf '%s\n' "$name"
  done | LC_ALL=C sort
  shopt -u nullglob
}

# check_folder_name NAME: a folder name is one path component, not enabled, not hidden.
check_folder_name() {
  local name=$1
  [[ -n $name ]] || die "missing folder name"
  [[ $name != */* && $name != . && $name != .. ]] || die "invalid folder name: $name"
  [[ $name != .* ]] || die "invalid folder name (hidden): $name"
  [[ ${name,,} != enabled ]] || die "\"enabled\" is reserved for rotation"
}

# folder_of PATH: prints the library folder holding PATH: "." for the library root and
# enabled/, or the subfolder name. Fails outside the library.
folder_of() {
  local real=$1 parent grand lib
  lib=$(lib_real)
  parent=$(dirname "$real")
  grand=$(dirname "$parent")
  if [[ $parent == "$lib" || $parent == "$lib/enabled" ]]; then
    printf '.'
  elif [[ $grand == "$lib" && ${parent##*/} != enabled && ${parent##*/} != .* && ! -L $parent ]]; then
    printf '%s' "${parent##*/}"
  else
    return 1
  fi
}

# enabled_link_for PATH: prints the symlink in enabled/ that points at PATH, if any.
enabled_link_for() {
  local real=$1 f target
  [[ -d $folder/enabled ]] || return 1
  real=$(realpath -m -- "$real" 2>/dev/null || printf '%s' "$real")
  shopt -s nullglob
  for f in "$folder/enabled"/*; do
    [[ -L $f ]] || continue
    target=$(realpath -m -- "$f" 2>/dev/null || true)
    if [[ $target == "$real" ]]; then
      shopt -u nullglob
      printf '%s' "$f"
      return 0
    fi
  done
  shopt -u nullglob
  return 1
}

# resolve_any ARG: like resolve_target, but also finds a basename in a library subfolder.
resolve_any() {
  local arg=$1 f
  local -a hits=()
  [[ -n $arg ]] || die "missing wallpaper file"
  if [[ $arg != */* ]]; then
    if [[ -e $folder/enabled/$arg || -L $folder/enabled/$arg || -e $folder/$arg ]]; then
      resolve_target "$arg"
      return
    fi
    while IFS= read -r f; do
      [[ -n $f && -f $folder/$f/$arg ]] && hits+=("$folder/$f/$arg")
    done < <(library_folders)
    if (( ${#hits[@]} != 1 )); then
      (( ${#hits[@]} )) && die "more than one wallpaper named $arg; use its path"
      die "wallpaper not found in $folder: $arg"
    fi
    realpath -m -- "${hits[0]}" 2>/dev/null || printf '%s' "${hits[0]}"
    return
  fi
  [[ -e $arg || -L $arg ]] || die "wallpaper file not found: $arg"
  # A symlink in enabled/ stands for the wallpaper it points at.
  if [[ -L $arg ]] && [[ $(dirname "$(realpath -m -- "$arg")") == "$(lib_real)/enabled" ]]; then
    f=$(realpath -e -- "$arg" 2>/dev/null) || die "wallpaper file not found: $arg"
    printf '%s' "$f"
    return
  fi
  realpath -m -- "$arg" 2>/dev/null || printf '%s' "$arg"
}

# status_any PATH: enabled or disabled, for library root, enabled/, and subfolder wallpapers.
status_any() {
  local real=$1 where
  where=$(folder_of "$real") || return 1
  if [[ $where == . ]]; then
    target_status "$real"
    return
  fi
  if enabled_link_for "$real" >/dev/null; then printf 'enabled'; else printf 'disabled'; fi
}

# each_library_file: prints every library wallpaper path (root, enabled/, subfolders), one per
# line. Symlinks in enabled/ are printed as their targets.
each_library_file() {
  local f name real
  shopt -s nullglob nocaseglob
  for f in "$folder"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv} "$folder/enabled"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
    [[ -f $f ]] || continue
    if [[ -L $f ]]; then
      real=$(realpath -e -- "$f" 2>/dev/null) || continue
      printf '%s\n' "$real"
    else
      printf '%s\n' "$f"
    fi
  done
  shopt -u nullglob nocaseglob
  while IFS= read -r name; do
    [[ -n $name ]] || continue
    shopt -s nullglob nocaseglob
    for f in "$folder/$name"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
      [[ -f $f && ! -L $f ]] && printf '%s\n' "$f"
    done
    shopt -u nullglob nocaseglob
  done < <(library_folders)
}

# link_prefix_for FOLDER: the prefix every rotation symlink for FOLDER's wallpapers starts
# with: "folder--<length of FOLDER>--<FOLDER>--". The length makes the split between folder
# and wallpaper name unambiguous.
link_prefix_for() {
  printf 'folder--%s--%s--' "${#1}" "$1"
}

# link_name_for PATH: the name in enabled/ for a symlink to a subfolder wallpaper. It is always
# folder-prefixed ("folder--6--nature--same.png"), never the bare basename, so a library-root
# wallpaper with the same basename can always move into enabled/ under its own name (#415).
# No leading dot, so the rotation globs in enabled/ see it. Only when a library-root wallpaper
# happens to be named like that prefixed name does it get " (2)", " (3)", and so on.
link_name_for() {
  local real=$1 base stem ext prefix cand n=2
  base=$(basename "$real")
  prefix=$(link_prefix_for "$(folder_of "$real")")
  if [[ $base == *.* ]]; then stem=${base%.*}; ext=.${base##*.}; else stem=$base; ext=; fi
  # Keep the name within the 255-byte filename limit, and keep its extension so the
  # rotation globs still match it.
  while (( $(printf '%s' "$prefix$stem$ext" | wc -c) > 255 )) && [[ -n $stem ]]; do
    stem=${stem%?}
  done
  cand=$prefix$stem$ext
  while [[ -e $folder/enabled/$cand || -L $folder/enabled/$cand ]]; do
    cand="$prefix$stem ($n)$ext"
    while (( $(printf '%s' "$cand" | wc -c) > 255 )); do
      stem=${stem%?}
      cand="$prefix$stem ($n)$ext"
    done
    n=$(( n + 1 ))
  done
  printf '%s' "$cand"
}

# normalize_links: give every rotation symlink to a subfolder wallpaper its folder-prefixed
# name. Links made before the prefix was always used carry the bare basename, which blocks a
# library-root wallpaper of the same name. Links are found by target everywhere, so renaming
# them changes nothing else.
normalize_links() {
  local f target where name
  [[ -d $folder/enabled ]] || return 0
  shopt -s nullglob
  for f in "$folder/enabled"/*; do
    [[ -L $f ]] || continue
    target=$(realpath -e -- "$f" 2>/dev/null) || continue
    where=$(folder_of "$target") || continue
    [[ $where != . ]] || continue
    name=${f##*/}
    [[ $name == "$(link_prefix_for "$where")"* ]] && continue
    mv -n -- "$f" "$folder/enabled/$(link_name_for "$target")" || true
  done
  shopt -u nullglob
}

# put_in_rotation PATH: make one library wallpaper rotate in custom mode. Top-level files move
# into enabled/ as before; subfolder files get a symlink in enabled/ and stay in their folder.
put_in_rotation() {
  local real=$1 where base dest
  normalize_links
  where=$(folder_of "$real") || return 1
  [[ $(status_any "$real") == enabled ]] && return 0
  mkdir -p "$folder/enabled"
  if [[ $where == . ]]; then
    base=$(basename "$real")
    dest=$folder/enabled/$base
    [[ ! -e $dest && ! -L $dest ]] || return 1
    mv -- "$real" "$dest" || return 1
    update_current_if_moved "$real" "$dest"
  else
    ln -s -- "../$where/$(basename "$real")" "$folder/enabled/$(link_name_for "$real")" || return 1
  fi
}

# take_out_of_rotation PATH: the reverse of put_in_rotation.
take_out_of_rotation() {
  local real=$1 where base dest link
  where=$(folder_of "$real") || return 1
  [[ $(status_any "$real") == enabled ]] || return 0
  if [[ $where == . ]]; then
    base=$(basename "$real")
    dest=$folder/$base
    [[ ! -e $dest ]] || return 1
    mv -- "$real" "$dest" || return 1
    update_current_if_moved "$real" "$dest"
  else
    link=$(enabled_link_for "$real") || return 1
    rm -f -- "$link" || return 1
  fi
}

# switch_to_custom_from MODE EXCEPT: leaving global on or off by toggling one wallpaper.
# From on, every library wallpaper goes into rotation first, so only the toggled one changes.
# From off, nothing is in rotation, so only the wallpaper switched on rotates.
switch_to_custom_from() {
  local from=$1 except=$2 f ex
  ex=$(realpath -m -- "$except")
  while IFS= read -r f; do
    [[ -n $f ]] || continue
    [[ $(realpath -m -- "$f") == "$ex" ]] && continue
    if [[ $from == on ]]; then
      put_in_rotation "$f" || true
    elif [[ $from == off ]]; then
      take_out_of_rotation "$f" || true
    fi
  done < <(each_library_file | LC_ALL=C sort -u)
  save_mode custom
}

# rotation_count: wallpapers that rotate in the given mode.
rotation_count() {
  local mode=$1 n=0 f
  case $mode in
    off) printf '0'; return ;;
    on) each_library_file | LC_ALL=C sort -u | grep -c . || true; return ;;
  esac
  [[ -d $folder/enabled ]] || { printf '0'; return; }
  shopt -s nullglob nocaseglob
  for f in "$folder/enabled"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
    [[ -f $f ]] && n=$(( n + 1 ))
  done
  shopt -u nullglob nocaseglob
  printf '%s' "$n"
}

show_status() {
  local mode cur folders library
  mode=$(current_mode)
  cur=$(recorded_current)
  folders=$(library_folders | grep -c . || true)
  library=$(each_library_file | LC_ALL=C sort -u | grep -c . || true)
  printf 'mode\t%s\n' "$mode"
  printf 'rotation\t%s\n' "$(rotation_count "$mode")"
  printf 'library\t%s\n' "$library"
  printf 'folders\t%s\n' "$folders"
  printf 'active\t%s\n' "${cur:--}"
}

show_last() {
  if [[ -s $last_file ]]; then cat "$last_file"; else printf 'none\n'; fi
}

# set_mode MODE: save the global mode and show what it means right away. off shows the
# demiArch default; on and custom show the next wallpaper of that rotation (or keep the
# active one when nothing rotates).
set_mode() {
  local want=${1:-} before
  case $want in
    on|custom|off) ;;
    '') current_mode; printf '\n'; return 0 ;;
    *) die "unknown mode $want (on, custom, off)" ;;
  esac
  before=$(current_mode)
  if (( dry_run )); then
    printf 'dry-run: mode %s -> %s\n' "$before" "$want"
    return 0
  fi
  if [[ $before == "$want" && -f $mode_file ]]; then
    printf '%s\n' "$want"
    return 0
  fi
  save_mode "$want"
  if [[ $want == off ]]; then
    restore_default
  elif [[ $before != "$want" ]]; then
    "$here/wallpaper.sh" next "$folder" >/dev/null 2>&1 || true
  fi
  record_last "mode $want"
  printf '%s\n' "$want"
}

list_folders() {
  local name count f
  while IFS= read -r name; do
    [[ -n $name ]] || continue
    count=0
    shopt -s nullglob nocaseglob
    for f in "$folder/$name"/*.{png,jpg,jpeg,webp,mp4,mov,webm,mkv}; do
      [[ -f $f && ! -L $f ]] && count=$(( count + 1 ))
    done
    shopt -u nullglob nocaseglob
    printf '%s\t%s\t%s\n' "$name" "$count" "$folder/$name"
  done < <(library_folders)
}

# list_all: STATUS KIND ACTIVE NAME PATH FOLDER for every library wallpaper. FOLDER is "."
# for the library root (and enabled/) or the subfolder name.
list_all() {
  local cur f name real active status where
  cur=$(current_wallpaper)
  {
    while IFS= read -r f; do
      [[ -n $f ]] || continue
      real=$(realpath -m -- "$f" 2>/dev/null || printf '%s' "$f")
      where=$(folder_of "$real") || continue
      status=$(status_any "$real") || continue
      name=$(basename "$f")
      active=-
      [[ -n $cur && $real == "$cur" ]] && active=active
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "${name,,}" "$status" "$(media_kind "$f")" "$active" "$name" "$f" "$where"
    done < <(each_library_file | LC_ALL=C sort -u)
  } | LC_ALL=C sort -t$'\t' -k1,1 -k7,7 | cut -f2-
}

folder_create() {
  local name=$1
  check_folder_name "$name"
  [[ ! -e $folder/$name && ! -L $folder/$name ]] || die "folder already exists: $name"
  if (( dry_run )); then printf 'dry-run: create folder %s\n' "$name"; return 0; fi
  mkdir -p "$folder" "$folder/$name" || die "could not create folder $name"
  record_last "folder-create $name"
  printf '%s\n' "$folder/$name"
}

folder_rename() {
  local old=$1 new=$2 f target base
  check_folder_name "$old"
  check_folder_name "$new"
  [[ -d $folder/$old && ! -L $folder/$old ]] || die "folder not found: $old"
  if [[ $old == "$new" ]]; then printf '%s\n' "$folder/$old"; return 0; fi
  [[ ! -e $folder/$new && ! -L $folder/$new ]] || die "folder already exists: $new"
  if (( dry_run )); then printf 'dry-run: rename folder %s -> %s\n' "$old" "$new"; return 0; fi
  mv -- "$folder/$old" "$folder/$new" || die "could not rename folder $old"
  # Point rotation symlinks and the recorded active wallpaper at the new folder name.
  shopt -s nullglob
  for f in "$folder/enabled"/*; do
    [[ -L $f ]] || continue
    target=$(readlink -- "$f")
    if [[ $target == "../$old/"* ]]; then
      ln -sfn -- "../$new/${target#"../$old/"}" "$f"
    fi
  done
  shopt -u nullglob
  normalize_links
  base=$(recorded_current)
  if [[ -n $base ]]; then
    target=$(realpath -m -- "$base" 2>/dev/null || printf '%s' "$base")
    if [[ $target == "$(lib_real)/$old/"* ]]; then
      printf '%s\n' "$(lib_real)/$new/${target#"$(lib_real)/$old/"}" > "$state/wallpaper-current"
    fi
  fi
  record_last "folder-rename $old $new"
  printf '%s\n' "$folder/$new"
}

# free_name DIR NAME: NAME, or "stem (2).ext" etc. when DIR already has it.
free_name() {
  local dir=$1 name=$2 stem ext n=2 cand
  cand=$name
  stem=${name%.*}; ext=${name##*.}
  while [[ -e $dir/$cand || -L $dir/$cand ]]; do
    if [[ $stem == "$name" ]]; then cand="$name ($n)"; else cand="$stem ($n).$ext"; fi
    n=$(( n + 1 ))
  done
  printf '%s' "$cand"
}

# folder_delete NAME: move the folder's wallpapers back to the library root, keeping each
# one's rotation state, then remove the folder. Other files in it move back too. Nothing is
# deleted except the emptied folder.
folder_delete() {
  local name=$1 f base dest link enabled_before rest
  check_folder_name "$name"
  [[ -d $folder/$name && ! -L $folder/$name ]] || die "folder not found: $name"
  if (( dry_run )); then printf 'dry-run: delete folder %s (contents move to the library)\n' "$name"; return 0; fi
  normalize_links
  shopt -s nullglob dotglob
  for f in "$folder/$name"/*; do
    [[ -f $f && ! -L $f ]] || continue
    base=$(basename "$f")
    enabled_before=0
    link=''
    if media_kind "$f" >/dev/null && link=$(enabled_link_for "$f"); then
      enabled_before=1
      # Drop the symlink first so it does not reserve the wallpaper's own name.
      rm -f -- "$link"
    fi
    if (( enabled_before )); then
      mkdir -p "$folder/enabled"
      dest=$folder/enabled/$(free_name "$folder/enabled" "$base")
    else
      dest=$folder/$(free_name "$folder" "$base")
    fi
    mv -- "$f" "$dest" || die "could not move $base out of $name"
    update_current_if_moved "$f" "$dest"
  done
  shopt -u nullglob dotglob
  # Anything left (subfolders) goes back to the library root under a free name.
  shopt -s nullglob dotglob
  for f in "$folder/$name"/*; do
    rest=$(free_name "$folder" "$(basename "$f")")
    mv -- "$f" "$folder/$rest" || die "could not move ${f##*/} out of $name"
  done
  shopt -u nullglob dotglob
  rmdir -- "$folder/$name" || die "could not remove folder $name"
  record_last "folder-delete $name"
  printf '%s\n' "$folder"
}

# move_wallpaper FILE FOLDER: move a library wallpaper into a subfolder, or to the library
# root with ".". Its rotation state is kept.
move_wallpaper() {
  local real status where dest_folder=${2:-} base dest link='' enabled_before=0
  [[ -n $dest_folder ]] || die "missing destination folder (a folder name or .)"
  real=$(resolve_any "$1")
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  where=$(folder_of "$real") || die "file is outside wallpaper library ($folder): $real"
  status=$(status_any "$real") || die "file is outside wallpaper library ($folder): $real"
  [[ $status == enabled ]] && enabled_before=1
  if [[ $dest_folder != . ]]; then
    check_folder_name "$dest_folder"
    [[ -d $folder/$dest_folder && ! -L $folder/$dest_folder ]] || die "folder not found: $dest_folder"
  fi
  if [[ $where == "$dest_folder" ]]; then printf '%s\n' "$real"; return 0; fi
  base=$(basename "$real")
  if (( dry_run )); then printf 'dry-run: move %s from %s to %s\n' "$base" "$where" "$dest_folder"; return 0; fi
  normalize_links
  if (( enabled_before )) && [[ $where != . ]]; then
    link=$(enabled_link_for "$real" || true)
  fi
  if [[ $dest_folder == . ]]; then
    if (( enabled_before )); then
      mkdir -p "$folder/enabled"
      dest=$folder/enabled/$(free_name "$folder/enabled" "$base")
    else
      dest=$folder/$(free_name "$folder" "$base")
    fi
  else
    dest=$folder/$dest_folder/$(free_name "$folder/$dest_folder" "$base")
  fi
  [[ -n $link ]] && rm -f -- "$link"
  if [[ $dest_folder == . ]]; then
    if (( enabled_before )); then
      dest=$folder/enabled/$(free_name "$folder/enabled" "$base")
    else
      dest=$folder/$(free_name "$folder" "$base")
    fi
  else
    dest=$folder/$dest_folder/$(free_name "$folder/$dest_folder" "$base")
  fi
  mv -- "$real" "$dest" || die "could not move $base"
  update_current_if_moved "$real" "$dest"
  # Into a subfolder while in rotation: keep it in rotation with a symlink.
  if (( enabled_before )) && [[ $dest_folder != . ]]; then
    mkdir -p "$folder/enabled"
    ln -s -- "../$dest_folder/$(basename "$dest")" "$folder/enabled/$(link_name_for "$dest")"
  fi
  record_last "move $base $dest_folder"
  printf '%s\n' "$dest"
}


# refuse_symlink_entry ARG: refuse to delete when the library entry ARG names is itself a
# symlink, looking it up the way resolve_any does but before symlinks are followed. A bare
# basename is looked up in enabled/, then the library root, then the subfolders; a path is the
# path as given. A rotation symlink in enabled/ stands for its wallpaper and is allowed.
refuse_symlink_entry() {
  local arg=$1 f entry
  local -a hits=()
  [[ -n $arg ]] || return 0
  if [[ $arg != */* ]]; then
    if [[ -e $folder/enabled/$arg || -L $folder/enabled/$arg || -e $folder/$arg ]]; then
      if [[ -f $folder/enabled/$arg ]]; then
        return 0
      fi
      entry=$folder/$arg
    elif [[ -L $folder/$arg ]]; then
      entry=$folder/$arg
    else
      while IFS= read -r f; do
        [[ -n $f && ( -f $folder/$f/$arg || -L $folder/$f/$arg ) ]] && hits+=("$folder/$f/$arg")
      done < <(library_folders)
      (( ${#hits[@]} == 1 )) || return 0
      entry=${hits[0]}
    fi
  else
    entry=$arg
    if [[ ! -e $entry && ! -L $entry && ( -e $folder/$arg || -L $folder/$arg ) ]]; then
      entry=$folder/$arg
    fi
    if [[ -L $entry ]] && [[ $(realpath -m -- "$(dirname -- "$entry")") == "$(lib_real)/enabled" ]]; then
      return 0
    fi
  fi
  [[ ! -L $entry ]] || die "refusing to delete a symlink: $arg"
}

# delete_wallpaper FILE: remove a library wallpaper from disk (#458). Its rotation symlink in
# enabled/, if any, is removed too. Only a regular file inside the library is removed, never a
# symlink. When the deleted wallpaper was the one on screen, the next wallpaper in rotation is
# shown, or the demiArch default when nothing is left to rotate.
delete_wallpaper() {
  local real where status base link cur was_active=0 mode
  refuse_symlink_entry "$1"
  real=$(resolve_any "$1")
  [[ ! -L $real ]] || die "refusing to delete a symlink: $real"
  [[ -f $real ]] || die "wallpaper file not found: $real"
  media_kind "$real" >/dev/null || die "unsupported wallpaper format: $real"
  where=$(folder_of "$real") || die "file is outside wallpaper library ($folder): $real"
  status=$(status_any "$real") || die "file is outside wallpaper library ($folder): $real"
  base=$(basename "$real")
  cur=$(recorded_current)
  if [[ -n $cur ]]; then
    [[ $(realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur") == "$(realpath -m -- "$real")" ]] && was_active=1
  fi
  if (( dry_run )); then printf 'dry-run: delete %s\n' "$base"; return 0; fi
  normalize_links
  if [[ $where != . && $status == enabled ]]; then
    link=$(enabled_link_for "$real" || true)
    [[ -n $link ]] && rm -f -- "$link"
  fi
  rm -f -- "$real" || die "could not delete $base"
  if (( was_active )); then
    mode=$(current_mode)
    if [[ $mode == off ]] || { [[ $mode != on ]] && rotation_empty; }; then
      restore_default
    else
      "$here/wallpaper.sh" next "$folder" >/dev/null 2>&1 || true
      cur=$(recorded_current)
      if [[ -z $cur || ! -e $cur ]]; then
        restore_default
      fi
    fi
    # Showing the next wallpaper or the default records it only once its renderer is running.
    # If that did not happen, never leave the deleted file recorded as the active wallpaper.
    cur=$(recorded_current)
    if [[ -n $cur && $(realpath -m -- "$cur" 2>/dev/null || printf '%s' "$cur") == "$(realpath -m -- "$real")" ]]; then
      default=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/wallpapers/demiarch-default.jpg
      if [[ -f $default ]]; then
        printf '%s\n' "$default" > "$state/wallpaper-current"
      else
        rm -f -- "$state/wallpaper-current"
      fi
    fi
  fi
  record_last "delete $base"
  printf '%s\n' "$base"
}

# ─────────────────────────────────────────────────────────────────────── GTK3 window ──
interactive() {
  if command -v python3 >/dev/null && [[ -f $here/wallpaper-manager.py ]]; then
    if [[ -f $here/settings-window.py ]]; then
      # Open this panel as a page of the combined Settings window (#661).
      export WALLPAPER_DIR="$folder"
      unset DEMIARCH_ROFI_ANCHOR
      exec python3 "$here/settings-window.py" wallpaper
    fi
    exec python3 "$here/wallpaper-manager.py" "$folder"
  fi
  die "python3 or wallpaper-manager.py is missing, so the Wallpaper Manager window cannot open"
}

# --dry-run may appear anywhere after the command.
args=()
for a in "$@"; do
  if [[ $a == --dry-run ]]; then dry_run=1; else args+=("$a"); fi
done
set -- "${args[@]}"

# Move an older ~/Pictures/wallpapers library to ~/Pictures/Wallpapers first (#457), except on
# a dry run, which changes nothing.
if (( ! dry_run )) && [[ -f $here/wallpaper.sh ]]; then
  bash "$here/wallpaper.sh" migrate >/dev/null 2>&1 || true
fi

case ${1:-menu} in
  menu)    [[ -n ${2:-} ]] && set_folder "$2"; interactive ;;
  list)    [[ -n ${2:-} ]] && set_folder "$2"; list_wallpapers "$folder" ;;
  enable)  enable_wallpaper "${2:-}" ;;
  disable) disable_wallpaper "${2:-}" ;;
  toggle)  toggle_wallpaper "${2:-}" ;;
  apply)   apply_wallpaper "${2:-}" ;;
  next)    [[ -n ${2:-} ]] && set_folder "$2"; next_wallpaper "$folder" ;;
  thumb)   thumb_for "${2:?usage: wallpaper-manager.sh thumb FILE}" ;;
  mode)    set_mode "${2:-}" ;;
  status)  show_status ;;
  last)    show_last ;;
  folders) list_folders ;;
  list-all) list_all ;;
  folder-create) folder_create "${2:-}" ;;
  folder-rename) folder_rename "${2:-}" "${3:-}" ;;
  folder-delete) folder_delete "${2:-}" ;;
  move)    move_wallpaper "${2:-}" "${3:-}" ;;
  delete)  delete_wallpaper "${2:-}" ;;
  -h|--help) sed -n '2,/^set /{ /^#/s/^# \{0,1\}//p }' "$0"; exit 0 ;;
  *) echo "wallpaper-manager.sh: unknown command $1 (menu, list, list-all, enable, disable, toggle, apply, next, thumb, mode, status, last, folders, folder-create, folder-rename, folder-delete, move, delete)" >&2; exit 1 ;;
esac
