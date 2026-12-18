#!/usr/bin/env bash
# shellcheck disable=SC2034
# Tests for the Wallpaper Manager (wallpaper-manager.sh) and wallpaper.sh rotation/set/video
# behavior (demiArch #32). Runs completely offline with mocked rofi, matugen, swaybg, mpvpaper,
# ffmpeg, hyprctl, and notify-send.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0
failed=0
check() {
  local name=$1; shift
  if eval "$1"; then
    printf 'ok   %s\n' "$name"
    passed=$(( passed + 1 ))
  else
    printf 'FAIL %s\n' "$name"
    failed=$(( failed + 1 ))
  fi
}

mkdir -p "$work/bin" "$work/mock" "$work/hypr" "$work/home/.config/hypr/wallpapers" "$work/home/Pictures/wallpapers" "$work/run"
cp "$shared/hypr/wallpaper.sh" "$shared/hypr/wallpaper-manager.sh" "$work/hypr/"
cp "$shared/wallpapers/demiarch-default.jpg" "$work/home/.config/hypr/wallpapers/demiarch-default.jpg"
cat > "$work/hypr/rofi-backdrop.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'rofi-backdrop.sh\n' >> "$MOCK/log"
MOCK
chmod +x "$work/hypr/wallpaper.sh" "$work/hypr/wallpaper-manager.sh" "$work/hypr/rofi-backdrop.sh"

cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'Monitor DP-1 (ID 0):\n'
MOCK

cat > "$work/bin/matugen" <<'MOCK'
#!/usr/bin/env bash
printf 'matugen %s\n' "$*" >> "$MOCK/log"
MOCK

cat > "$work/bin/swaybg" <<'MOCK'
#!/usr/bin/env bash
printf 'swaybg %s\n' "$*" >> "$MOCK/log"
MOCK

cat > "$work/bin/mpvpaper" <<'MOCK'
#!/usr/bin/env bash
printf 'mpvpaper %s\n' "$*" >> "$MOCK/log"
MOCK

cat > "$work/bin/ffmpeg" <<'MOCK'
#!/usr/bin/env bash
printf 'ffmpeg %s\n' "$*" >> "$MOCK/log"
if [[ -n ${MOCK_FFMPEG_FAIL:-} ]]; then exit 1; fi
out=${!#}
mkdir -p "$(dirname "$out")"
printf 'JPEG-FRAME' > "$out"
MOCK

cat > "$work/bin/notify-send" <<'MOCK'
#!/usr/bin/env bash
printf 'notify %s\n' "$*" >> "$MOCK/log"
MOCK

cat > "$work/bin/pgrep" <<'MOCK'
#!/usr/bin/env bash
exit 1
MOCK

cat > "$work/bin/sleep" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK

# Mock rofi: answers file has lines of "RC:OUTPUT" (default RC=0 if no colon, or "1:" for Escape).
cat > "$work/bin/rofi" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK/rofi-args"
cat > "$MOCK/rofi-rows"
[[ -s $MOCK/answers ]] || exit 1
line=$(head -n 1 "$MOCK/answers")
tail -n +2 "$MOCK/answers" > "$MOCK/answers.next" && mv "$MOCK/answers.next" "$MOCK/answers"
if [[ $line == *:* ]]; then
  rc=${line%%:*}
  out=${line#*:}
else
  rc=0
  out=$line
fi
[[ -n $out ]] && printf '%s\n' "$out"
exit "$rc"
MOCK

chmod +x "$work/bin/"*

export MOCK=$work/mock
export HOME=$work/home
export XDG_CONFIG_HOME=$work/home/.config
export XDG_STATE_HOME=$work/home/.local/state
export XDG_CACHE_HOME=$work/home/.cache
export XDG_PICTURES_DIR=$work/home/Pictures
export XDG_RUNTIME_DIR=$work/run
export PATH=$work/bin:$PATH

wm=$work/hypr/wallpaper-manager.sh
wp=$work/hypr/wallpaper.sh
lib=$HOME/Pictures/wallpapers

reset_mock() {
  : > "$MOCK/log"
  : > "$MOCK/answers"
  : > "$MOCK/rofi-args"
  : > "$MOCK/rofi-rows"
}
answers() { printf '%s\n' "$@" > "$MOCK/answers"; }
rows_text() { tr '\0\037' '|' < "$MOCK/rofi-rows"; }

# ────────────────────────────────────────────────────────── library & rotation toggles ──
printf 'img1' > "$lib/alpha.jpg"
printf 'img2' > "$lib/My Space Pic.png"
printf 'vid1' > "$lib/neon-loop.mov"
printf 'vid2' > "$lib/wave.mp4"
printf 'ignore' > "$lib/notes.txt"

check "list: shows all supported image and video wallpapers sorted by name, ignoring unsupported files" \
  '[[ $(bash "$wm" list | cut -f1,2,4) == "$(printf "disabled\timage\talpha.jpg\ndisabled\timage\tMy Space Pic.png\ndisabled\tvideo\tneon-loop.mov\ndisabled\tvideo\twave.mp4")" ]]'

out=$(bash "$wm" enable "$lib/alpha.jpg")
check "enable: creates enabled/ and moves the wallpaper into it" \
  '[[ $out == "$lib/enabled/alpha.jpg" && -f "$lib/enabled/alpha.jpg" && ! -e "$lib/alpha.jpg" ]]'

out=$(bash "$wm" enable "neon-loop.mov")
check "enable: accepts a basename and moves video wallpapers (.mov) into enabled/" \
  '[[ $out == "$lib/enabled/neon-loop.mov" && -f "$lib/enabled/neon-loop.mov" && ! -e "$lib/neon-loop.mov" ]]'

out=$(bash "$wm" toggle "My Space Pic.png")
check "toggle: moves a filename with spaces into enabled/" \
  '[[ $out == "$lib/enabled/My Space Pic.png" && -f "$lib/enabled/My Space Pic.png" && ! -e "$lib/My Space Pic.png" ]]'

out=$(bash "$wm" disable "$lib/enabled/My Space Pic.png")
check "disable: moves an enabled wallpaper back to the library folder without deleting it" \
  '[[ $out == "$lib/My Space Pic.png" && -f "$lib/My Space Pic.png" && ! -e "$lib/enabled/My Space Pic.png" && $(cat "$lib/My Space Pic.png") == img2 ]]'

out=$(bash "$wm" enable "$lib/enabled/alpha.jpg")
check "enable: already-enabled file is a safe no-op" \
  '[[ $out == "$lib/enabled/alpha.jpg" && -f "$lib/enabled/alpha.jpg" ]]'
out=$(bash "$wm" disable "$lib/wave.mp4")
check "disable: already-disabled file is a safe no-op" \
  '[[ $out == "$lib/wave.mp4" && -f "$lib/wave.mp4" ]]'

printf 'duplicate' > "$lib/alpha.jpg"
bash "$wm" disable "$lib/enabled/alpha.jpg" 2>/dev/null; rc=$?
check "disable: refuses to overwrite an existing same-named file in the library" \
  '[[ $rc != 0 && -f "$lib/enabled/alpha.jpg" && $(cat "$lib/alpha.jpg") == duplicate ]]'
rm -f "$lib/alpha.jpg"

printf 'outside' > "$work/outside.jpg"
bash "$wm" enable "$work/outside.jpg" 2>/dev/null; rc=$?
check "safety: refuses files outside the wallpaper library" '[[ $rc != 0 && -f "$work/outside.jpg" ]]'
bash "$wm" enable "$lib/notes.txt" 2>/dev/null; rc=$?
check "safety: refuses unsupported file extensions" '[[ $rc != 0 && -f "$lib/notes.txt" ]]'

mkdir -p "$XDG_STATE_HOME/demiarch"
printf '%s\n' "$lib/enabled/alpha.jpg" > "$XDG_STATE_HOME/demiarch/wallpaper-current"
check "list: marks the current wallpaper as active" \
  'bash "$wm" list | grep -q "^enabled	image	active	alpha\.jpg	"'
bash "$wm" toggle "$lib/enabled/alpha.jpg" >/dev/null
check "toggle: updates wallpaper-current when the active wallpaper moves out of rotation" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$lib/alpha.jpg" ]] && bash "$wm" list | grep -q "^disabled	image	active	alpha\.jpg	"'
bash "$wm" enable "$lib/alpha.jpg" >/dev/null

# ───────────────────────────────────────────────── wallpaper.sh enabled/ & set & video ──
reset_mock
picked_outside=0
for _ in 1 2 3 4 5 6; do
  bash "$wp" next "$lib"
  cur=$(cat "$XDG_STATE_HOME/demiarch/wallpaper-current")
  [[ $cur == "$lib/enabled/"* ]] || picked_outside=1
done
check "wallpaper.sh next: picks only from enabled/ when enabled/ exists" '[[ $picked_outside == 0 ]]'

mkdir -p "$work/empty-enabled-lib/enabled"
printf 'disabled-only' > "$work/empty-enabled-lib/disabled.jpg"
reset_mock
bash "$wp" next "$work/empty-enabled-lib"
check "wallpaper.sh next: when enabled/ exists and is empty, falls back to default (never disabled files)" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$XDG_CONFIG_HOME/hypr/wallpapers/demiarch-default.jpg" ]]'

mkdir -p "$work/flat-lib"
printf 'flat' > "$work/flat-lib/only.jpg"
reset_mock
bash "$wp" next "$work/flat-lib"
check "wallpaper.sh next: flat folder without enabled/ keeps rotating directly" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$work/flat-lib/only.jpg" ]]'

reset_mock
bash "$wp" set "$lib/My Space Pic.png"
check "wallpaper.sh set: image runs matugen on the image and starts swaybg" \
  'grep -q "^matugen image $lib/My Space Pic.png --source-color-index 0$" "$MOCK/log" && grep -q "^swaybg -m fill -i $lib/My Space Pic.png$" "$MOCK/log"'

reset_mock
bash "$wp" set "$lib/enabled/neon-loop.mov"
check "wallpaper.sh set: .mov video extracts frame for matugen and plays via mpvpaper" \
  'grep -q "^ffmpeg .*-i $lib/enabled/neon-loop.mov " "$MOCK/log" && grep -q "^matugen image $XDG_CACHE_HOME/demiarch/wallpaper-frame.jpg --source-color-index 0$" "$MOCK/log" && grep -q "^mpvpaper -p -o no-audio loop ALL $lib/enabled/neon-loop.mov$" "$MOCK/log"'

mkdir -p "$work/bin-nompv"
for t in hyprctl matugen swaybg ffmpeg notify-send pgrep sleep rofi; do
  ln -s "$work/bin/$t" "$work/bin-nompv/$t"
done
reset_mock
PATH="$work/bin-nompv:/usr/bin:/bin" bash "$wp" set "$lib/wave.mp4"
check "wallpaper.sh set: video without mpvpaper falls back cleanly to swaybg with extracted frame" \
  'grep -q "^swaybg -m fill -i $XDG_CACHE_HOME/demiarch/wallpaper-frame.jpg$" "$MOCK/log" && ! grep -q "^mpvpaper " "$MOCK/log"'

# ──────────────────────────────────────────────────────────────────── video thumbnails ──
check "thumb: image returns its own file path" \
  '[[ $(bash "$wm" thumb "$lib/enabled/alpha.jpg") == "$lib/enabled/alpha.jpg" ]]'

reset_mock
t1=$(bash "$wm" thumb "$lib/enabled/neon-loop.mov")
t2=$(bash "$wm" thumb "$lib/enabled/neon-loop.mov")
check "thumb: video caches a JPEG thumbnail on first call and reuses cache on second call" \
  '[[ $t1 == "$XDG_CACHE_HOME/demiarch/wallpaper-thumbs/"*.jpg && -s $t1 && $t1 == "$t2" && $(grep -c "^ffmpeg " "$MOCK/log") == 1 ]]'

reset_mock
t_fail=$(MOCK_FFMPEG_FAIL=1 bash "$wm" thumb "$lib/wave.mp4")
check "thumb: video falls back to video-x-generic when ffmpeg fails" \
  '[[ $t_fail == "video-x-generic" ]]'

# ────────────────────────────────────────────────────────────────── interactive rofi UI ──
reset_mock
answers "10:4" "1:"
bash "$wm" menu "$lib"
check "menu: calls rofi-backdrop.sh and uses non-fullscreen rofi (height: 0px, no fullscreen padding)" \
  'grep -qx "rofi-backdrop.sh" "$MOCK/log" && grep -q "height: 0px" "$MOCK/rofi-args" && grep -q "fixed-height: false" "$MOCK/rofi-args" && ! grep -q "padding: calc((100%" "$MOCK/rofi-args"'
check "menu: Alt+Return (code 10) fast-toggles the selected wallpaper into enabled/" \
  '[[ -f "$lib/enabled/wave.mp4" && ! -e "$lib/wave.mp4" ]]'
check "menu: rows include thumbnail icons and status badges for both images and videos" \
  'rows_text | grep -q "^\[on\]  alpha\.jpg  (image.*|icon|$lib/enabled/alpha\.jpg|meta|enabled,image" && rows_text | grep -q "^\[on\]  neon-loop\.mov  (video)|icon|$XDG_CACHE_HOME/demiarch/wallpaper-thumbs/.*\.jpg|meta|enabled,video"'

reset_mock
answers "0:4" "0:Remove from rotation" "1:"
bash "$wm" menu "$lib"
check "menu: Enter -> Remove from rotation moves wallpaper back to library without deleting" \
  '[[ -f "$lib/wave.mp4" && ! -e "$lib/enabled/wave.mp4" ]]'

reset_mock
answers "11:2" "1:"
bash "$wm" menu "$lib"
check "menu: Alt+P (code 11) immediately previews/applies the selected wallpaper" \
  'grep -q "^swaybg -m fill -i $lib/My Space Pic.png$" "$MOCK/log"'

reset_mock
answers "0:3" "0:Set as wallpaper now" "1:"
bash "$wm" menu "$lib"
check "menu: Enter -> Set as wallpaper now applies a video wallpaper immediately" \
  'grep -q "^mpvpaper -p -o no-audio loop ALL $lib/enabled/neon-loop.mov$" "$MOCK/log"'

reset_mock
answers "0:0" "1:"
bash "$wm" menu "$lib"
check "menu: selecting Next wallpaper in rotation switches to a wallpaper from enabled/" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$lib/enabled/"* ]]'

mkdir -p "$work/empty-dir"
reset_mock
bash "$wm" menu "$work/empty-dir"
check "menu: empty library notifies and exits cleanly without opening rofi" \
  'grep -q "^notify .*No wallpapers in $work/empty-dir" "$MOCK/log" && [[ ! -s "$MOCK/rofi-args" ]]'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
