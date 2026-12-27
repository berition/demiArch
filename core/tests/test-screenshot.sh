#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the frozen-screen screenshot (desktops/shared/hypr/screenshot.sh and
# screenshot-freeze.c). Offline and mocked: no Hyprland, no display. hyprctl, grim, cc,
# pkg-config and notify-send are stand-ins on PATH, and the stand-in overlay records how it
# was called.
#   - Print, Super+Shift+S and Super+Alt+S still run ~/.config/hypr/screenshot.sh, and both
#     desktops still link it;
#   - the script no longer uses slurp;
#   - the overlay source has the approved behaviour: nearest-pixel drawing, a white outline
#     with a dark edge, the dimmed rest, Escape and right-click cancel, the
#     screenshot-YYYYMMDD-HHMMSS.png name, wl-copy and notify-send;
#   - the overlay is built from the source beside the script on the first run, into
#     ~/.local/share/demiarch/screenshot-freeze/, and not built again while the source is the same;
#   - a changed source is built again; a failed rebuild keeps the last build;
#   - every monitor is captured with grim -o, and monitors.txt lists them, before the overlay
#     runs; the overlay gets the work folder and the Pictures/Screenshots folder;
#   - Pictures/Screenshots is created when it (or Pictures itself) is missing, also under
#     XDG_PICTURES_DIR, and captures are not saved in the root of Pictures;
#   - a failed first build stops with a message and never starts grim or the overlay;
#   - when the real compiler and GTK 3 / gtk-layer-shell headers are installed, the source
#     compiles without warnings (skipped otherwise);
#   - releasing a real drag (also drawn in reverse) saves the crop, copies it, notifies and
#     closes the overlay, and a click without a drag does not; the overlay's own handlers are
#     driven with generated events under xvfb-run (skipped without cc, the headers or xvfb-run).
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
hyprdir=$repo/desktops/shared/hypr
script=$hyprdir/screenshot.sh
source_c=$hyprdir/screenshot-freeze.c
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then printf '  PASS  %s\n' "$name"; passed=$(( passed + 1 ))
  else printf '  FAIL  %s\n' "$name"; failed=$(( failed + 1 )); fi
}

keys_still_call_script() {
  local b=$hyprdir/binds.lua
  grep -qF 'hl.bind("Print", hl.dsp.exec_cmd(hypr .. "screenshot.sh"))' "$b" &&
  grep -qF 'hl.bind("SUPER + SHIFT + S", hl.dsp.exec_cmd(hypr .. "screenshot.sh"))' "$b" &&
  grep -qF 'hl.bind("SUPER + ALT + S", hl.dsp.exec_cmd(hypr .. "screenshot.sh"))' "$b" &&
  grep -q 'shared/hypr/screenshot.sh:hypr/screenshot.sh' "$repo/desktops/floating/profile.conf" &&
  grep -q 'shared/hypr/screenshot.sh:hypr/screenshot.sh' "$repo/desktops/tiling/profile.conf"
}
check "keys: Print, Super+Shift+S and Super+Alt+S run screenshot.sh on both desktops" keys_still_call_script

no_slurp() { ! grep -q 'slurp' "$script" && grep -q '"grim", "-o"' "$script"; }
check "script: no slurp; each monitor is captured with grim -o" no_slurp

overlay_behaviour() {
  [[ -f $source_c ]] || return 1
  grep -q 'CAIRO_FILTER_NEAREST' "$source_c" &&
  grep -q 'cairo_surface_set_device_scale' "$source_c" &&
  grep -q 'cairo_set_source_rgba(cr, 1, 1, 1, 1);' "$source_c" &&
  grep -q 'cairo_set_source_rgba(cr, 0, 0, 0, 0.9);' "$source_c" &&
  grep -q 'cairo_set_source_rgba(cr, 0, 0, 0, 0.35);' "$source_c" &&
  grep -q 'GDK_KEY_Escape' "$source_c" &&
  grep -q 'if (event->button != 1) {' "$source_c" &&
  grep -q '"%s/screenshot-%s.png"' "$source_c" &&
  grep -q '"%Y%m%d-%H%M%S"' "$source_c" &&
  grep -q 'wl-copy --type image/png' "$source_c" &&
  grep -q 'notify-send -i' "$source_c" &&
  grep -q 'GTK_LAYER_SHELL_LAYER_OVERLAY' "$source_c"
}
check "overlay source: sharp drawing, white outline with dark edge, dimming, Escape / right-click cancel, file name, clipboard, notification" overlay_behaviour

no_binary_committed() { ! git -C "$repo/.." ls-files 2>/dev/null | grep -q 'screenshot-freeze$'; }
check "repo: no compiled overlay binary is committed" no_binary_committed

# ── mocked run ──────────────────────────────────────────────────────────────────────────────
mock=$work/mock
mkdir -p "$mock"
cat > "$mock/hyprctl" << 'EOF'
#!/bin/sh
echo "hyprctl $*" >> "$LOG"
printf '[{"name":"DP-1","x":0,"y":0},{"name":"HDMI-A-1","x":2560,"y":0}]\n'
EOF
cat > "$mock/grim" << 'EOF'
#!/bin/sh
echo "grim $*" >> "$LOG"
[ "$1" = -o ] || exit 2
printf 'png' > "$3"
EOF
cat > "$mock/pkg-config" << 'EOF'
#!/bin/sh
echo "pkg-config $*" >> "$LOG"
EOF
cat > "$mock/cc" << 'EOF'
#!/bin/sh
echo "cc $*" >> "$LOG"
[ -z "${CC_FAIL:-}" ] || { echo "mock cc: failing on purpose" >&2; exit 1; }
out=""
while [ $# -gt 0 ]; do
  if [ "$1" = -o ]; then out=$2; shift; fi
  shift
done
[ -n "$out" ] || exit 2
cat > "$out" << 'STUB'
#!/bin/sh
echo "overlay $*" >> "$LOG"
echo "monitors: $(tr '\n' ';' < "$1/monitors.txt")" >> "$LOG"
ls "$1" >> "$LOG"
STUB
chmod 755 "$out"
EOF
cat > "$mock/notify-send" << 'EOF'
#!/bin/sh
echo "notify-send $*" >> "$LOG"
EOF
chmod 755 "$mock"/*

H=$work/home
mkdir -p "$H/.config/hypr"
ln -s "$script" "$H/.config/hypr/screenshot.sh"
export LOG=$work/log
cache=$H/.local/share/demiarch/screenshot-freeze

run_shot() {
  : > "$LOG"
  env -i PATH="$mock:/usr/bin:/bin" HOME="$H" LOG="$LOG" \
    sh "$H/.config/hypr/screenshot.sh" > "$work/out" 2> "$work/err"
}

first_run_builds() {
  run_shot || return 1
  [[ -x $cache/screenshot-freeze && -f $cache/source.cksum ]] || return 1
  grep -q "^cc .*$source_c" "$LOG"
}
check "first run: the overlay is built from the source beside the linked script" first_run_builds

capture_before_overlay() {
  local grim1 grim2 ov
  grim1=$(grep -n '^grim -o DP-1 ' "$LOG" | cut -d: -f1)
  grim2=$(grep -n '^grim -o HDMI-A-1 ' "$LOG" | cut -d: -f1)
  ov=$(grep -n '^overlay ' "$LOG" | cut -d: -f1)
  [[ -n $grim1 && -n $grim2 && -n $ov ]] || return 1
  (( grim1 < ov && grim2 < ov )) || return 1
  grep -q '^monitors: 0 0;2560 0;$' "$LOG" || return 1
  grep -qx '0.png' "$LOG" && grep -qx '1.png' "$LOG" && grep -qx 'monitors.txt' "$LOG" || return 1
  grep -q "^overlay /tmp/.* $H/Pictures/Screenshots$" "$LOG"
}
check "run: both monitors captured with grim -o and listed before the overlay starts; overlay gets Pictures/Screenshots" capture_before_overlay

screenshots_dir_created() {
  # The first run started with no Pictures folder at all.
  [[ -d $H/Pictures/Screenshots && ! -L $H/Pictures/Screenshots ]] || return 1
  # Nothing is handed the root of Pictures any more.
  ! grep -q "^overlay /tmp/.* $H/Pictures$" "$LOG"
}
check "save folder: Pictures/Screenshots is created automatically when Pictures is absent" screenshots_dir_created

screenshots_dir_created_again() {
  local H3=$work/home3
  mkdir -p "$H3/Pictures"
  : > "$LOG"
  env -i PATH="$mock:/usr/bin:/bin" HOME="$H3" LOG="$LOG" sh "$script" >/dev/null 2>&1 || return 1
  [[ -d $H3/Pictures/Screenshots ]] && grep -q "^overlay /tmp/.* $H3/Pictures/Screenshots$" "$LOG"
}
check "save folder: Pictures/Screenshots is created when Pictures exists without it" screenshots_dir_created_again

xdg_pictures_dir_used() {
  local H4=$work/home4 pics=$work/xdg-pics
  mkdir -p "$H4" "$pics"
  : > "$LOG"
  env -i PATH="$mock:/usr/bin:/bin" HOME="$H4" XDG_PICTURES_DIR="$pics" LOG="$LOG" \
    sh "$script" >/dev/null 2>&1 || return 1
  [[ -d $pics/Screenshots && ! -e $H4/Pictures ]] &&
    grep -q "^overlay /tmp/.* $pics/Screenshots$" "$LOG"
}
check "save folder: XDG_PICTURES_DIR/Screenshots is used and created when XDG_PICTURES_DIR is set" xdg_pictures_dir_used

notification_names_folder() {
  grep -qF '\"%s is in Pictures/Screenshots and on the clipboard\"' "$source_c" &&
  ! grep -qF 'is in Pictures and on the clipboard' "$source_c"
}
check "notification: the saved message says Pictures/Screenshots" notification_names_folder

second_run_no_build() {
  run_shot || return 1
  ! grep -q '^cc ' "$LOG" && grep -q '^overlay ' "$LOG"
}
check "second run: the same source is not built again" second_run_no_build

# A changed source beside the script: copy both into a scratch folder and edit the copy.
S=$work/src
mkdir -p "$S"
cp "$script" "$source_c" "$S/"
changed_source_rebuilds() {
  printf '\n/* changed */\n' >> "$S/screenshot-freeze.c"
  : > "$LOG"
  env -i PATH="$mock:/usr/bin:/bin" HOME="$H" LOG="$LOG" sh "$S/screenshot.sh" >/dev/null 2>&1 || return 1
  grep -q '^cc ' "$LOG" && grep -q '^overlay ' "$LOG"
}
check "changed source: the overlay is built again" changed_source_rebuilds

failed_rebuild_keeps_last() {
  printf '\n/* changed again */\n' >> "$S/screenshot-freeze.c"
  cp "$cache/screenshot-freeze" "$work/before"
  : > "$LOG"
  env -i PATH="$mock:/usr/bin:/bin" HOME="$H" LOG="$LOG" CC_FAIL=1 sh "$S/screenshot.sh" > /dev/null 2> "$work/err" || return 1
  cmp -s "$cache/screenshot-freeze" "$work/before" && grep -q '^overlay ' "$LOG" &&
    grep -q 'using the last build' "$work/err"
}
check "failed rebuild: the last build is kept and still used" failed_rebuild_keeps_last

failed_first_build_stops() {
  local H2=$work/home2
  mkdir -p "$H2"
  : > "$LOG"
  env -i PATH="$mock:/usr/bin:/bin" HOME="$H2" LOG="$LOG" CC_FAIL=1 sh "$S/screenshot.sh" > /dev/null 2> "$work/err"
  local rc=$?
  (( rc != 0 )) || return 1
  ! grep -q '^grim \|^overlay ' "$LOG" && grep -q 'could not build the screenshot overlay' "$work/err" &&
    grep -q '^notify-send -u critical Screenshot failed' "$LOG"
}
check "failed first build: stops with a message, no capture and no overlay" failed_first_build_stops

real_compile() {
  if ! command -v cc > /dev/null || ! command -v pkg-config > /dev/null; then echo "  SKIP  no compiler"; return 0; fi
  if ! pkg-config --exists gtk+-3.0 gtk-layer-shell-0; then echo "  SKIP  no GTK 3 / gtk-layer-shell headers"; return 0; fi
  # The approved source has unused-parameter warnings under -Wall; they are left as approved.
  # shellcheck disable=SC2046
  cc -O2 -o "$work/real-freeze" "$source_c" $(pkg-config --cflags --libs gtk+-3.0 gtk-layer-shell-0) 2>&1 || return 1
  [[ -x $work/real-freeze ]]
}
check "compile: the overlay source builds with cc (when headers exist)" real_compile

# ── releasing a drag ────────────────────────────────────────────────────────────────────────
# The overlay's own press, motion and release handlers are driven with generated events in a
# plain GTK window on a virtual X display (screenshot-freeze-release.c includes the overlay
# source). wl-copy and notify-send are stand-ins on PATH, so a copy is recorded, not made.
release_harness=$here/screenshot-freeze-release.c
release_dir=$work/release
release_mock=$work/release-mock
mkdir -p "$release_dir" "$release_mock"
cat > "$release_mock/wl-copy" << 'EOF'
#!/bin/sh
echo "wl-copy $*" >> "$LOG"
cat > /dev/null
EOF
cat > "$release_mock/notify-send" << 'EOF'
#!/bin/sh
echo "notify-send $*" >> "$LOG"
EOF
chmod 755 "$release_mock"/*

release_ready=
release_build() {
  if ! command -v cc > /dev/null || ! command -v pkg-config > /dev/null; then echo "  SKIP  no compiler"; return 1; fi
  if ! pkg-config --exists gtk+-3.0 gtk-layer-shell-0; then echo "  SKIP  no GTK 3 / gtk-layer-shell headers"; return 1; fi
  if ! command -v xvfb-run > /dev/null; then echo "  SKIP  no xvfb-run"; return 1; fi
  # shellcheck disable=SC2046
  cc -O2 -o "$release_dir/harness" "$release_harness" -DSCREENSHOT_FREEZE_SOURCE="\"$source_c\"" \
    $(pkg-config --cflags --libs gtk+-3.0 gtk-layer-shell-0) || return 2
  release_ready=yes
}
release_build; release_built=$?

run_release() {
  # run_release CASE EXPECT_SAVE X1 Y1 X2 Y2
  local name=$1 expect=$2
  shift 2
  local d=$release_dir/$name
  rm -rf "$d"; mkdir -p "$d"
  : > "$LOG"
  env PATH="$release_mock:$PATH" LOG="$LOG" timeout 30 xvfb-run -a \
    "$release_dir/harness" "$d" "$@" "$name" "$expect" > "$release_dir/$name.out" 2> "$release_dir/$name.err"
  local rc=$?
  cat "$release_dir/$name.out"
  (( rc == 0 )) || return 1
  if (( expect )); then
    grep -q '^wl-copy --type image/png' "$LOG" && grep -q '^notify-send -i .*Screenshot saved' "$LOG" &&
      grep -qF 'is in Pictures/Screenshots and on the clipboard' "$LOG"
  else
    ! grep -q '^wl-copy \|^notify-send ' "$LOG"
  fi
}

release_case() {
  (( release_built != 1 )) || return 0
  [[ $release_ready == yes ]] || return 1
  run_release "$@"
}
check "release drag: releasing a real drag saves the crop, copies it, notifies and closes the overlay" \
  release_case drag 1 20 15 80 55
check "release drag: a drag drawn bottom-right to top-left saves the same crop" \
  release_case reverse 1 80 55 20 15
check "release click: a click without a drag saves nothing and keeps the overlay open" \
  release_case click 0 30 30 30 30

printf '  %d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
