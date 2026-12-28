#!/usr/bin/env bash
# Tests for the wallpaper library rename from ~/Pictures/wallpapers to ~/Pictures/Wallpapers
# (#457): the migration on update/converge and at login, saved state and rotation symlinks,
# and the fallback when the wallpaper recorded in wallpaper-current is gone.
# Offline, with mocked swaybg, mpvpaper, matugen, hyprctl, ffmpeg and notify-send.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared
work=$(mktemp -d)
trap 'pkill -u "$(id -u)" -f "$work/.*/bin/(swaybg|mpvpaper)" 2>/dev/null; rm -rf "$work"' EXIT

passed=0
failed=0
check() {
  local name=$1; shift
  if "$@"; then
    printf 'ok   %s\n' "$name"
    passed=$(( passed + 1 ))
  else
    printf 'FAIL %s\n' "$name"
    failed=$(( failed + 1 ))
  fi
}

# new_home NAME: a fresh account home with mocked tools; sets H (home) and BIN.
new_home() {
  H=$work/$1
  BIN=$H/bin
  mkdir -p "$BIN" "$H/home/.config/hypr/wallpapers" "$H/home/Pictures" "$H/home/.local/state/demiarch" "$H/run" "$H/mock"
  cp "$shared/wallpapers/demiarch-default.jpg" "$H/home/.config/hypr/wallpapers/demiarch-default.jpg"
  cat > "$BIN/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'Monitor DP-1 (ID 0):\n'
MOCK
  cat > "$BIN/matugen" <<'MOCK'
#!/usr/bin/env bash
printf 'matugen %s\n' "$*" >> "$MOCK/log"
MOCK
  cat > "$BIN/swaybg" <<'MOCK'
#!/usr/bin/env bash
printf 'swaybg %s\n' "$*" >> "$MOCK/log"
while :; do /bin/sleep 60; done
MOCK
  cat > "$BIN/mpvpaper" <<'MOCK'
#!/usr/bin/env bash
printf 'mpvpaper %s\n' "$*" >> "$MOCK/log"
while :; do /bin/sleep 60; done
MOCK
  cat > "$BIN/ffmpeg" <<'MOCK'
#!/usr/bin/env bash
out=${!#}
mkdir -p "$(dirname "$out")"
printf 'JPEG-FRAME' > "$out"
MOCK
  cat > "$BIN/notify-send" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
  cat > "$BIN/sleep" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
  chmod +x "$BIN"/*
  : > "$H/mock/log"
}

# run_wp ARGS: wallpaper.sh from the repo, as the account in H.
run_wp() {
  env -u WALLPAPER_DIR HOME="$H/home" XDG_CONFIG_HOME="$H/home/.config" XDG_STATE_HOME="$H/home/.local/state" \
    XDG_CACHE_HOME="$H/home/.cache" XDG_PICTURES_DIR="$H/home/Pictures" XDG_RUNTIME_DIR="$H/run" \
    MOCK="$H/mock" PATH="$BIN:$PATH" WALLPAPER_NO_SYSTEMD=1 \
    bash "$shared/hypr/wallpaper.sh" "$@"
}

run_wm() {
  env -u WALLPAPER_DIR HOME="$H/home" XDG_CONFIG_HOME="$H/home/.config" XDG_STATE_HOME="$H/home/.local/state" \
    XDG_CACHE_HOME="$H/home/.cache" XDG_PICTURES_DIR="$H/home/Pictures" XDG_RUNTIME_DIR="$H/run" \
    MOCK="$H/mock" PATH="$BIN:$PATH" WALLPAPER_NO_SYSTEMD=1 \
    bash "$shared/hypr/wallpaper-manager.sh" "$@"
}

# run_setup: desktop_colors_setup (the matugen module setup that converge and update run).
run_setup() {
  (
    unset XDG_PICTURES_DIR XDG_STATE_HOME
    local user
    user=$(id -un)
    export HOME="$H/home" USER="$user" DEMIARCH_USER="$user"
    export DEMIARCH_ROOT="$repo" MOCK="$H/mock" PATH="$BIN:$PATH"
    # shellcheck source=/dev/null
    source "$repo/lib/common.sh"
    # shellcheck source=/dev/null
    source "$repo/lib/desktop.sh"
    desktop_colors_setup
  ) > "$H/setup.out" 2>&1
}

stop_renderers() { pkill -u "$(id -u)" -f "$BIN/(swaybg|mpvpaper)" 2>/dev/null; sleep 0.2; }

cur() { head -n 1 "$H/home/.local/state/demiarch/wallpaper-current" 2>/dev/null; }

# old_library: a library as older installs have it, with enabled/, a subfolder, and rotation
# symlinks (one relative, as the Wallpaper Manager makes them, one absolute).
old_library() {
  local old=$H/home/Pictures/wallpapers
  mkdir -p "$old/enabled" "$old/nature"
  printf 'a' > "$old/a.jpg"
  printf 'b' > "$old/enabled/b.png"
  printf 'n' > "$old/nature/n.png"
  printf 'm' > "$old/nature/m.mov"
  ln -s -- ../nature/n.png "$old/enabled/folder--6--nature--n.png"
  ln -s -- "$old/nature/m.mov" "$old/enabled/folder--6--nature--m.mov"
}

case_1() { [[ -f $new/a.jpg && -f $new/enabled/b.png && -f $new/nature/n.png && ! -e $H/home/Pictures/wallpapers ]]; }
case_2() { [[ $(cur) == "$new/enabled/b.png" ]]; }
case_3() { [[ $(cat "$st/wallpapers-abc.queue") == "$new/nature/n.png" && $(cat "$st/wallpapers-abc.last") == "$new/a.jpg" ]]; }
case_4() { [[ $(readlink "$new/enabled/folder--6--nature--n.png") == ../nature/n.png && -f $new/enabled/folder--6--nature--n.png ]]; }
case_5() { [[ $(readlink "$new/enabled/folder--6--nature--m.mov") == "$new/nature/m.mov" && -f $new/enabled/folder--6--nature--m.mov ]]; }
case_6() { [[ $before == "$after" ]]; }
case_7() { [[ $(cat "$new/enabled/b.png") == b && $(cat "$new/nature/m.mov") == m && -L $new/enabled/folder--6--nature--n.png ]]; }
case_8() { [[ $(cat "$new/a.jpg") == keep-a && $(cat "$new/nature/n.png") == keep-n && $(cat "$new/c.webp") == only-new ]]; }
case_9() { [[ $(cat "$old/a.jpg") == a && $(cat "$old/nature/n.png") == n ]]; }
case_10() { [[ ! -e $old/enabled ]]; }
case_11() { [[ -L $H/home/Pictures/wallpapers && $(readlink "$H/home/Pictures/wallpapers") == "$H/external" && -f $H/external/x.jpg ]]; }
case_12() { [[ -L $H/home/Pictures/Wallpapers && -f $H/home/Pictures/Wallpapers/x.jpg ]]; }
case_13() { ! [[ -L $H/home/Pictures/Wallpapers && $(readlink "$H/home/Pictures/Wallpapers") == Wallpapers ]] && [[ -L $H/home/Pictures/wallpapers ]]; }
case_14() { [[ -d $H/home/Pictures/wallpapers && ! -L $H/home/Pictures/wallpapers && -L $H/home/Pictures/Wallpapers && -f $H/home/Pictures/wallpapers/a.jpg && -f $H/home/Pictures/wallpapers/enabled/b.png ]]; }
case_15() { [[ -d $H/home/Pictures/Wallpapers && ! -e $H/home/Pictures/wallpapers ]]; }
case_16() { [[ $(cur) == "$H/home/Pictures/Wallpapers/a.jpg" ]]; }
case_17() { [[ -f $H/home/Pictures/Wallpapers/enabled/b.png && ! -e $H/home/Pictures/wallpapers ]]; }
case_18() { ! grep -q "/Pictures/wallpapers/" "$H/home/.local/state/demiarch/wallpaper-current"; }
case_19() { [[ -f $H/home/Pictures/Wallpapers/enabled/b.png && ! -e $H/home/Pictures/wallpapers ]]; }
case_20() { [[ -d $H/home/Pictures/wallpapers ]]; }
case_21() { ! grep -q "deleted.mov" "$H/mock/log"; }
case_22() { grep -q "swaybg .*demiarch-default.jpg" "$H/mock/log" && [[ $(cur) == "$H/home/.config/hypr/wallpapers/demiarch-default.jpg" ]]; }
case_23() { grep -q "rot.mov" "$H/mock/log" && [[ $(cur) == "$H/home/Pictures/Wallpapers/enabled/rot.mov" ]] && ! grep -q "gone.jpg" "$H/mock/log"; }
case_24() { grep -q "mpvpaper .*lib.mp4" "$H/mock/log" && [[ $(cur) == "$H/home/Pictures/Wallpapers/lib.mp4" ]]; }
case_25() { grep -q "demiarch-default.jpg" "$H/mock/log" && ! grep -q "gone.mov" "$H/mock/log"; }
case_26() { grep -q "swaybg .*keep.jpg" "$H/mock/log" && [[ $(cur) == "$H/home/Pictures/Wallpapers/keep.jpg" ]]; }

# ───────────────────────────────────────────── migration through desktop_colors_setup ──
new_home setup-rename
old_library
st=$H/home/.local/state/demiarch
printf '%s\n' "$H/home/Pictures/wallpapers/enabled/b.png" > "$st/wallpaper-current"
printf '%s\n' "$H/home/Pictures/wallpapers/nature/n.png" > "$st/wallpapers-abc.queue"
printf '%s\n' "$H/home/Pictures/wallpapers/a.jpg" > "$st/wallpapers-abc.last"
run_setup
new=$H/home/Pictures/Wallpapers
check "#457 setup: ~/Pictures/wallpapers is renamed to ~/Pictures/Wallpapers" case_1
check "#457 setup: wallpaper-current points into ~/Pictures/Wallpapers" case_2
check "#457 setup: rotation queue and last files point into ~/Pictures/Wallpapers" case_3
check "#457 setup: relative rotation symlink still resolves after the rename" case_4
check "#457 setup: absolute rotation symlink into the old folder points into the new one" case_5
before=$(cd "$H/home" && find Pictures .local -printf '%p %l\n' | LC_ALL=C sort; cat "$st/wallpaper-current")
run_setup
after=$(cd "$H/home" && find Pictures .local -printf '%p %l\n' | LC_ALL=C sort; cat "$st/wallpaper-current")
check "#457 setup: a second run after the migration changes nothing" case_6

# Merge when both folders exist.
new_home setup-merge
old_library
mkdir -p "$H/home/Pictures/Wallpapers/enabled" "$H/home/Pictures/Wallpapers/nature"
printf 'keep-a' > "$H/home/Pictures/Wallpapers/a.jpg"
printf 'keep-n' > "$H/home/Pictures/Wallpapers/nature/n.png"
printf 'only-new' > "$H/home/Pictures/Wallpapers/c.webp"
run_setup
old=$H/home/Pictures/wallpapers
new=$H/home/Pictures/Wallpapers
check "#457 merge: files only in the old folder move into ~/Pictures/Wallpapers" case_7
check "#457 merge: files already in ~/Pictures/Wallpapers are not replaced" case_8
check "#457 merge: conflicting files stay in the old folder, which is kept" case_9
check "#457 merge: emptied subfolders of the old folder are removed" case_10

# Merge with a conflicting filename: saved state and an absolute rotation symlink point at the
# old file that stayed in the old folder, and must not switch to the different file of the same
# name in ~/Pictures/Wallpapers. A file that moved without a conflict is still rewritten.
new_home setup-merge-conflict
old_library
mkdir -p "$H/home/Pictures/Wallpapers/enabled"
printf 'other-a' > "$H/home/Pictures/Wallpapers/a.jpg"
ln -s -- "$H/home/Pictures/wallpapers/a.jpg" "$H/home/Pictures/wallpapers/enabled/abs-a.jpg"
st=$H/home/.local/state/demiarch
printf '%s\n' "$H/home/Pictures/wallpapers/a.jpg" > "$st/wallpaper-current"
printf '%s\n' "$H/home/Pictures/wallpapers/a.jpg" > "$st/wallpapers-abc.queue"
printf '%s\n' "$H/home/Pictures/wallpapers/nature/n.png" > "$st/wallpapers-abc.last"
run_setup
old=$H/home/Pictures/wallpapers
new=$H/home/Pictures/Wallpapers
case_27() { [[ $(cat "$old/a.jpg") == a && $(cat "$new/a.jpg") == other-a ]]; }
case_28() { [[ $(cur) == "$old/a.jpg" ]]; }
case_29() { [[ $(cat "$st/wallpapers-abc.queue") == "$old/a.jpg" ]]; }
case_30() { [[ $(cat "$st/wallpapers-abc.last") == "$new/nature/n.png" ]]; }
case_31() { [[ $(readlink "$new/enabled/abs-a.jpg") == "$old/a.jpg" && $(cat "$new/enabled/abs-a.jpg") == a ]]; }
check "#457 merge conflict: both files are kept, each with its own contents" case_27
check "#457 merge conflict: wallpaper-current still points at the old conflicting file" case_28
check "#457 merge conflict: the rotation queue still points at the old conflicting file" case_29
check "#457 merge conflict: a saved path whose file moved is rewritten to the new folder" case_30
check "#457 merge conflict: an absolute rotation symlink still points at the old conflicting file" case_31

# Old folder is a symlink.
new_home setup-symlink
mkdir -p "$H/external" "$H/home/Pictures"
printf 'x' > "$H/external/x.jpg"
ln -s -- "$H/external" "$H/home/Pictures/wallpapers"
run_setup
check "#457 symlink: the old symlink and its target are left alone" case_11
check "#457 symlink: ~/Pictures/Wallpapers reaches the same library" case_12

new_home setup-symlink-loop
mkdir -p "$H/home/Pictures"
ln -s -- Wallpapers "$H/home/Pictures/wallpapers"
run_setup
check "#457 symlink: a symlink to the new name never becomes a loop" case_13

# Same inode under both names (case-insensitive filesystem), simulated with a bind mount is not
# possible here; a symlink at the new name to the old folder gives both names the same inode.
new_home setup-same-inode
old_library
ln -s -- wallpapers "$H/home/Pictures/Wallpapers"
run_setup
check "#457 same inode: both names stay, and no file is moved or lost" case_14

# Fresh install: no old folder, the new one is made.
new_home setup-fresh
run_setup
check "#457 fresh: ~/Pictures/Wallpapers is created and no lowercase folder appears" case_15

# Saved state left behind after the folder was already renamed by hand.
new_home setup-state-only
mkdir -p "$H/home/Pictures/Wallpapers"
printf 'a' > "$H/home/Pictures/Wallpapers/a.jpg"
printf '%s\n' "$H/home/Pictures/wallpapers/a.jpg" > "$H/home/.local/state/demiarch/wallpaper-current"
run_setup
check "#457 state: wallpaper-current is rewritten when only the saved path uses the old name" case_16

# ───────────────────────────────────────────────────────── migration at login and in the manager ──
new_home login
old_library
printf '%s\n' "$H/home/Pictures/wallpapers/enabled/b.png" > "$H/home/.local/state/demiarch/wallpaper-current"
run_wp start >/dev/null 2>&1
stop_renderers
check "#457 login: wallpaper.sh start migrates the library" case_17
check "#457 login: wallpaper-current no longer points into the old folder" case_18

new_home manager
old_library
run_wm list >/dev/null 2>&1
check "#457 manager: wallpaper-manager.sh migrates the library before listing" case_19
new_home manager-dry
old_library
run_wm mode off --dry-run >/dev/null 2>&1
check "#457 manager: a dry run leaves the old folder alone" case_20

# ───────────────────────────────────────────── recorded wallpaper gone (#457) ──
# custom mode, nothing in rotation, recorded file deleted: the default is shown.
new_home missing-default
mkdir -p "$H/home/Pictures/Wallpapers/enabled"
printf 'a' > "$H/home/Pictures/Wallpapers/a.jpg"
printf '%s\n' "$H/home/Pictures/Wallpapers/enabled/deleted.mov" > "$H/home/.local/state/demiarch/wallpaper-current"
run_wp next >/dev/null 2>&1
stop_renderers
check "#457 missing: next never passes a deleted recorded file to mpvpaper or swaybg" case_21
check "#457 missing: next falls back to the default wallpaper and records it" case_22

# custom mode with wallpapers in rotation, recorded file deleted: start picks one from rotation.
new_home missing-rotation
mkdir -p "$H/home/Pictures/Wallpapers/enabled"
printf 'r' > "$H/home/Pictures/Wallpapers/enabled/rot.mov"
printf '%s\n' custom > "$H/home/.local/state/demiarch/wallpaper-mode"
printf '%s\n' "$H/home/Pictures/Wallpapers/gone.jpg" > "$H/home/.local/state/demiarch/wallpaper-current"
run_wp start >/dev/null 2>&1
stop_renderers
check "#457 missing: start shows a wallpaper from rotation and records it" case_23

# on mode, recorded file deleted: next picks one from the whole library.
new_home missing-on
mkdir -p "$H/home/Pictures/Wallpapers/enabled"
printf 'l' > "$H/home/Pictures/Wallpapers/lib.mp4"
printf '%s\n' on > "$H/home/.local/state/demiarch/wallpaper-mode"
printf '%s\n' "$H/home/Pictures/Wallpapers/gone.mov" > "$H/home/.local/state/demiarch/wallpaper-current"
run_wp next >/dev/null 2>&1
stop_renderers
check "#457 missing: mode on picks from the whole library" case_24

# off mode: the default, never the missing file.
new_home missing-off
mkdir -p "$H/home/Pictures/Wallpapers"
printf '%s\n' off > "$H/home/.local/state/demiarch/wallpaper-mode"
printf '%s\n' "$H/home/Pictures/Wallpapers/gone.mov" > "$H/home/.local/state/demiarch/wallpaper-current"
run_wp start >/dev/null 2>&1
stop_renderers
check "#457 missing: mode off keeps the default wallpaper" case_25

# A recorded file that is still there stays.
new_home present
mkdir -p "$H/home/Pictures/Wallpapers/enabled"
printf 'k' > "$H/home/Pictures/Wallpapers/keep.jpg"
printf '%s\n' "$H/home/Pictures/Wallpapers/keep.jpg" > "$H/home/.local/state/demiarch/wallpaper-current"
run_wp next >/dev/null 2>&1
stop_renderers
check "#457 present: an existing recorded wallpaper is shown again" case_26

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
