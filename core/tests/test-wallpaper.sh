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
trap 'pkill -u "$(id -u)" -f "$work/bin(-nompv)?/(swaybg|mpvpaper)" 2>/dev/null; pkill -u "$(id -u)" -x swaybg 2>/dev/null; pkill -u "$(id -u)" -x mpvpaper 2>/dev/null; rm -rf "$work"' EXIT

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

mkdir -p "$work/bin" "$work/mock" "$work/hypr" "$work/home/.config/hypr/wallpapers" "$work/home/Pictures/Wallpapers" "$work/run"
cp "$shared/hypr/wallpaper.sh" "$shared/hypr/wallpaper-manager.sh" "$shared/hypr/wallpaper-manager.py" "$shared/hypr/demiarch_gtk.py" "$work/hypr/"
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
[[ -n ${MOCK_SWAYBG_FAIL:-} ]] && exit 1
while :; do /bin/sleep 60; done
MOCK

cat > "$work/bin/mpvpaper" <<'MOCK'
#!/usr/bin/env bash
printf 'mpvpaper %s\n' "$*" >> "$MOCK/log"
while :; do /bin/sleep 60; done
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
export WALLPAPER_NO_SYSTEMD=1
export PYTHONDONTWRITEBYTECODE=1

wm=$work/hypr/wallpaper-manager.sh
wp=$work/hypr/wallpaper.sh
lib=$HOME/Pictures/Wallpapers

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

# ───────────────────────────────────────────── Super+Alt+B and the rotation list (#193) ──
state_dir=$XDG_STATE_HOME/demiarch
default_wp=$XDG_CONFIG_HOME/hypr/wallpapers/demiarch-default.jpg

mkdir -p "$work/empty-enabled-lib/enabled"
printf 'disabled-only' > "$work/empty-enabled-lib/disabled.jpg"
printf '%s\n' "$work/empty-enabled-lib/disabled.jpg" > "$state_dir/wallpaper-current"
reset_mock
bash "$wp" next "$work/empty-enabled-lib"
check "#193 next: enabled/ exists but is empty, so the active wallpaper is shown again (never a disabled one)" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$work/empty-enabled-lib/disabled.jpg" ]] && grep -q "^swaybg -m fill -i $work/empty-enabled-lib/disabled.jpg$" "$MOCK/log"'
check "#193 next: enabled/ exists but is empty, so the active wallpaper's colors are taken again" \
  'grep -q "^matugen image $work/empty-enabled-lib/disabled.jpg --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log"'

mkdir -p "$work/flat-lib"
printf 'flat' > "$work/flat-lib/only.jpg"
printf 'flat2' > "$work/flat-lib/other.png"
printf '%s\n' "$default_wp" > "$state_dir/wallpaper-current"
reset_mock
flat_changed=0
for _ in 1 2 3 4; do
  bash "$wp" next "$work/flat-lib"
  [[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] || flat_changed=1
done
check "#193 next: no enabled/ folder means 0 in rotation, so the active wallpaper stays (no random pick)" \
  '[[ $flat_changed == 0 ]] && ! grep -q "$work/flat-lib/" "$MOCK/log"'
check "#193 next: no enabled/ folder refreshes the active wallpaper's colors" \
  '[[ $(grep -c "^matugen image $default_wp --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log") == 4 ]]'

mkdir -p "$work/rot-lib/enabled"
printf 'a' > "$work/rot-lib/enabled/one.jpg"
printf 'b' > "$work/rot-lib/enabled/two.png"
printf 'c' > "$work/rot-lib/enabled/three.webp"
printf 'off' > "$work/rot-lib/off.jpg"
printf '%s\n' "$work/rot-lib/off.jpg" > "$state_dir/wallpaper-current"
reset_mock
rot_outside=0
declare -A rot_seen=()
bash "$wp" next "$work/rot-lib"
first=$(cat "$state_dir/wallpaper-current")
[[ $first == "$work/rot-lib/enabled/"* ]] || rot_outside=1
for _ in 1 2 3 4 5 6 7 8; do
  bash "$wp" next "$work/rot-lib"
  cur=$(cat "$state_dir/wallpaper-current")
  [[ $cur == "$work/rot-lib/enabled/"* ]] || rot_outside=1
  rot_seen[$cur]=1
done
check "#193 next: 3 in rotation, active not in rotation: moves into the rotation list and stays there" \
  '[[ $rot_outside == 0 ]]'
check "#193 next: 3 in rotation cycles through every rotation wallpaper" '[[ ${#rot_seen[@]} == 3 ]]'
check "#193 next: rotation never shows the wallpaper that is out of rotation" '! grep -q "off.jpg" "$MOCK/log"'

# Stale queue entries: a wallpaper removed from enabled/ after it was queued is skipped.
key=$(realpath "$work/rot-lib/enabled" | sha256sum | cut -c1-12)
printf '%s\n' "$work/rot-lib/enabled/gone.jpg" "$work/rot-lib/enabled/two.png" > "$state_dir/wallpapers-$key.queue"
reset_mock
stale_bad=0
for _ in 1 2 3 4; do
  bash "$wp" next "$work/rot-lib"
  cur=$(cat "$state_dir/wallpaper-current")
  [[ -f $cur && $cur == "$work/rot-lib/enabled/"* ]] || stale_bad=1
done
check "#193 next: stale queue entries for deleted rotation wallpapers are skipped" '[[ $stale_bad == 0 ]] && ! grep -q "gone.jpg" "$MOCK/log"'

mkdir -p "$work/one-lib/enabled"
printf 'solo' > "$work/one-lib/enabled/solo.jpg"
printf 'off' > "$work/one-lib/solo-off.png"
printf '%s\n' "$work/one-lib/solo-off.png" > "$state_dir/wallpaper-current"
reset_mock
bash "$wp" next "$work/one-lib"
check "#193 next: 1 in rotation, active elsewhere: switches to the rotation wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$work/one-lib/enabled/solo.jpg" ]]'
reset_mock
bash "$wp" next "$work/one-lib"
bash "$wp" next "$work/one-lib"
check "#193 next: 1 in rotation re-applies that wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$work/one-lib/enabled/solo.jpg" ]] && [[ $(grep -c "^swaybg -m fill -i $work/one-lib/enabled/solo.jpg$" "$MOCK/log") == 2 ]]'
check "#193 next: 1 in rotation takes that wallpaper's colors again" \
  '[[ $(grep -c "^matugen image $work/one-lib/enabled/solo.jpg --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log") == 2 ]]'

# The rotation wallpaper itself was taken out of rotation and is still active: refresh it.
WALLPAPER_DIR=$work/one-lib bash "$wm" disable "$work/one-lib/enabled/solo.jpg" >/dev/null
reset_mock
bash "$wp" next "$work/one-lib"
check "#403 disable: switching off the last rotation wallpaper shows the default dA wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && [[ -f $work/one-lib/solo.jpg && ! -e $work/one-lib/enabled/solo.jpg ]]'
reset_mock
bash "$wp" next "$work/one-lib"
check "#403 next: rotation emptied, so the default dA wallpaper is shown instead of the former one" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && grep -q "^swaybg -m fill -i $default_wp$" "$MOCK/log" && grep -q "^matugen image $default_wp --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log" && ! grep -q "$work/one-lib/solo.jpg" "$MOCK/log"'

mkdir -p "$work/none-lib"
rm -f "$state_dir/wallpaper-current"
reset_mock
bash "$wp" next "$work/none-lib"
rc=$?
check "#193 next: 0 in rotation and nothing recorded yet falls back to the default wallpaper" \
  '[[ $rc == 0 && $(cat "$state_dir/wallpaper-current") == "$default_wp" ]]'
printf '%s\n' "$work/none-lib/deleted.jpg" > "$state_dir/wallpaper-current"
reset_mock
bash "$wp" next "$work/none-lib"
rc=$?
check "#193 next: 0 in rotation and the recorded wallpaper is gone falls back to the default" \
  '[[ $rc == 0 && $(cat "$state_dir/wallpaper-current") == "$default_wp" ]]'
mv "$default_wp" "$work/default-saved.jpg"
rm -f "$state_dir/wallpaper-current"
reset_mock
bash "$wp" next "$work/none-lib"
rc=$?
check "#193 next: 0 in rotation, nothing recorded, no default: succeeds without changing anything" \
  '[[ $rc == 0 && ! -e $state_dir/wallpaper-current ]] && ! grep -q "^swaybg" "$MOCK/log"'
mv "$work/default-saved.jpg" "$default_wp"

# Login keeps its own behavior: without enabled/, start still picks from the folder.
rm -rf "$state_dir"/wallpapers-*.queue "$state_dir"/wallpapers-*.last
reset_mock
bash "$wp" start
check "#193 start: login without enabled/ still picks a wallpaper from the folder" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$lib/"* ]]'

# Login with an empty rotation: enabled/ exists but holds nothing, so start must not replace
# the wallpaper the user chose with the default on every login.
mkdir -p "$work/start-empty-lib/enabled"
printf 'chosen' > "$work/start-empty-lib/chosen.jpg"
printf '%s\n' "$work/start-empty-lib/chosen.jpg" > "$state_dir/wallpaper-current"
reset_mock
WALLPAPER_DIR=$work/start-empty-lib bash "$wp" start
check "start: empty enabled/ and a recorded active wallpaper keeps that wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$work/start-empty-lib/chosen.jpg" ]] && grep -q "^swaybg -m fill -i $work/start-empty-lib/chosen.jpg$" "$MOCK/log" && ! grep -q "demiarch-default.jpg" "$MOCK/log"'
check "start: empty enabled/ and a recorded active wallpaper takes that wallpaper's colors again" \
  'grep -q "^matugen image $work/start-empty-lib/chosen.jpg --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log"'

rm -f "$state_dir/wallpaper-current"
reset_mock
WALLPAPER_DIR=$work/start-empty-lib bash "$wp" start
check "start: empty enabled/ and nothing recorded falls back to the default wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]]'
printf '%s\n' "$work/start-empty-lib/deleted.jpg" > "$state_dir/wallpaper-current"
reset_mock
WALLPAPER_DIR=$work/start-empty-lib bash "$wp" start
check "start: empty enabled/ and a deleted recorded wallpaper falls back to the default wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]]'

# Login when no wallpaper was ever toggled into rotation: enabled/ does not exist at all, and
# the library folder still holds wallpapers. start must keep the recorded active wallpaper
# instead of picking a random one from the library folder.
mkdir -p "$work/start-no-enabled-lib"
printf 'lib-a' > "$work/start-no-enabled-lib/one.jpg"
printf 'lib-b' > "$work/start-no-enabled-lib/two.png"
printf 'chosen' > "$work/start-no-enabled-lib/chosen.jpg"
printf '%s\n' "$work/start-no-enabled-lib/chosen.jpg" > "$state_dir/wallpaper-current"
rm -rf "$state_dir"/wallpapers-*.queue "$state_dir"/wallpapers-*.last
reset_mock
WALLPAPER_DIR=$work/start-no-enabled-lib bash "$wp" start
check "start: no enabled/ and a recorded active wallpaper keeps that wallpaper" \
  '[[ ! -d $work/start-no-enabled-lib/enabled && $(cat "$state_dir/wallpaper-current") == "$work/start-no-enabled-lib/chosen.jpg" ]] && grep -q "^swaybg -m fill -i $work/start-no-enabled-lib/chosen.jpg$" "$MOCK/log" && ! grep -q "$work/start-no-enabled-lib/one.jpg" "$MOCK/log" && ! grep -q "$work/start-no-enabled-lib/two.png" "$MOCK/log" && ! grep -q "demiarch-default.jpg" "$MOCK/log"'
check "start: no enabled/ and a recorded active wallpaper takes that wallpaper's colors again" \
  'grep -q "^matugen image $work/start-no-enabled-lib/chosen.jpg --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log" && ! grep -q "$work/start-no-enabled-lib/one.jpg" "$MOCK/log" && ! grep -q "$work/start-no-enabled-lib/two.png" "$MOCK/log"'

# Nothing recorded yet (or the recorded file is gone): a flat folder still picks from itself.
rm -f "$state_dir/wallpaper-current"
reset_mock
WALLPAPER_DIR=$work/start-no-enabled-lib bash "$wp" start
check "start: no enabled/ and nothing recorded still picks a wallpaper from the folder" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$work/start-no-enabled-lib/"* ]] && grep -q "^swaybg " "$MOCK/log" && ! grep -q "demiarch-default.jpg" "$MOCK/log"'
printf '%s\n' "$work/start-no-enabled-lib/deleted.jpg" > "$state_dir/wallpaper-current"
reset_mock
WALLPAPER_DIR=$work/start-no-enabled-lib bash "$wp" start
check "start: no enabled/ and a deleted recorded wallpaper still picks a wallpaper from the folder" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$work/start-no-enabled-lib/"* && $(cat "$state_dir/wallpaper-current") != "$work/start-no-enabled-lib/deleted.jpg" ]] && ! grep -q "demiarch-default.jpg" "$MOCK/log"'

check "#193 binds: Super+Alt+B still runs wallpaper.sh next" \
  'grep -q '\''"SUPER + ALT + B", hl.dsp.exec_cmd(hypr .. "wallpaper.sh next")'\'' "$shared/hypr/binds.lua"'

reset_mock
bash "$wp" set "$lib/My Space Pic.png"
check "wallpaper.sh set: image runs matugen on the image and starts swaybg" \
  'grep -q "^matugen image $lib/My Space Pic.png --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log" && grep -q "^swaybg -m fill -i $lib/My Space Pic.png$" "$MOCK/log"'

reset_mock
bash "$wp" set "$lib/enabled/neon-loop.mov"
check "wallpaper.sh set: .mov video extracts frame for matugen and plays via mpvpaper" \
  'grep -q "^ffmpeg .*-i $lib/enabled/neon-loop.mov " "$MOCK/log" && grep -q "^matugen image $XDG_CACHE_HOME/demiarch/wallpaper-frame.jpg --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log" && grep -q "^mpvpaper -p -o no-audio loop quiet ALL $lib/enabled/neon-loop.mov$" "$MOCK/log"'

mkdir -p "$work/bin-nompv"
for t in hyprctl matugen swaybg ffmpeg notify-send sleep; do
  ln -s "$work/bin/$t" "$work/bin-nompv/$t"
done
reset_mock
PATH="$work/bin-nompv:/usr/bin:/bin" bash "$wp" set "$lib/wave.mp4"
check "wallpaper.sh set: video without mpvpaper falls back cleanly to swaybg with extracted frame" \
  'grep -q "^swaybg -m fill -i $XDG_CACHE_HOME/demiarch/wallpaper-frame.jpg$" "$MOCK/log" && ! grep -q "^mpvpaper " "$MOCK/log"'

# Regression (PR #56 review): no mpvpaper, a corrupt video, and a frame left by an earlier
# video. The stale frame must not be shown, and nothing may change.
frame=$XDG_CACHE_HOME/demiarch/wallpaper-frame.jpg
pkill -u "$(id -u)" -f "$work/bin(-nompv)?/(swaybg|mpvpaper)" 2>/dev/null; pkill -u "$(id -u)" -f '^sleep 60$' 2>/dev/null; sleep 0.2
PATH="$work/bin-nompv:/usr/bin:/bin" swaybg -m fill -i "$lib/My Space Pic.png" &
sleep 0.2
printf '%s\n' "$lib/My Space Pic.png" > "$XDG_STATE_HOME/demiarch/wallpaper-current"
mkdir -p "$XDG_CACHE_HOME/demiarch"
printf 'STALE-FRAME-OF-EARLIER-VIDEO' > "$frame"
printf 'corrupt' > "$lib/broken.mov"
old_pids=$(ps -u "$(id -u)" -o pid=,args= | grep -E "(^|/)(bash )?[^ ]*(swaybg|mpvpaper)( |$)" | awk '{print $1}' | sort | tr '\n' ' ')
reset_mock
PATH="$work/bin-nompv:/usr/bin:/bin" MOCK_FFMPEG_FAIL=1 bash "$wp" set "$lib/broken.mov" 2>/dev/null; rc=$?
sleep 0.2
new_pids=$(ps -u "$(id -u)" -o pid=,args= | grep -E "(^|/)(bash )?[^ ]*(swaybg|mpvpaper)( |$)" | awk '{print $1}' | sort | tr '\n' ' ')
check "stale frame: corrupt video without mpvpaper exits non-zero and keeps the running renderer" \
  '[[ $rc != 0 && -n ${old_pids// } && $new_pids == "$old_pids" ]]'
check "stale frame: corrupt video without mpvpaper leaves wallpaper-current and the cached frame untouched" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$lib/My Space Pic.png" && $(cat "$frame") == STALE-FRAME-OF-EARLIER-VIDEO ]]'
check "stale frame: corrupt video without mpvpaper never starts swaybg with the stale frame" \
  '! grep -q "^swaybg " "$MOCK/log"'
check "stale frame: no temp frame file is left behind" \
  '! compgen -G "$XDG_CACHE_HOME/demiarch/wallpaper-frame.tmp.*.jpg" >/dev/null'
rm -f "$lib/broken.mov"
pkill -u "$(id -u)" -f "$work/bin(-nompv)?/(swaybg|mpvpaper)" 2>/dev/null; pkill -u "$(id -u)" -f '^sleep 60$' 2>/dev/null; sleep 0.2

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

# ─────────────────────────────────────────────────────────── apply bug (#46) ──
kill_renderers() { pkill -u "$(id -u)" -f "$work/bin(-nompv)?/(swaybg|mpvpaper)" 2>/dev/null; pkill -u "$(id -u)" -f '^sleep 60$' 2>/dev/null; pkill -x -u "$(id -u)" swaybg 2>/dev/null; pkill -x -u "$(id -u)" mpvpaper 2>/dev/null; sleep 0.2; }
renderers() { ps -u "$(id -u)" -o args= | grep -cE "(^|/)(bash )?[^ ]*(swaybg|mpvpaper)( |$)" || true; }
renderer_args() { ps -u "$(id -u)" -o args= | grep -E "(^|/)(bash )?[^ ]*$1( |$)" || true; }
kill_renderers

# The login default is on screen.
swaybg -m fill -i "$XDG_CONFIG_HOME/hypr/wallpapers/demiarch-default.jpg" &
printf '%s\n' "$XDG_CONFIG_HOME/hypr/wallpapers/demiarch-default.jpg" > "$XDG_STATE_HOME/demiarch/wallpaper-current"
sleep 0.2
reset_mock
bash "$wm" apply "$lib/enabled/neon-loop.mov"; rc=$?
sleep 0.2
check "apply bug: applying a .mov replaces the default renderer (only the new one stays)"  \
  '[[ $rc == 0 && $(renderers) == 1 ]] && renderer_args mpvpaper | grep -q .'
check "apply bug: wallpaper-current names the wallpaper that is really shown"  \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$lib/enabled/neon-loop.mov" ]]'

reset_mock
bash "$wp" set "$lib/My Space Pic.png"
sleep 0.2
check "switch: video -> image stops mpvpaper and leaves one swaybg showing the image"  \
  '[[ $(renderers) == 1 ]] && renderer_args swaybg | grep -q "My Space Pic.png" && ! renderer_args mpvpaper | grep -q .'

reset_mock
bash "$wp" set "$lib/wave.mp4" 2>/dev/null || bash "$wp" set "$lib/enabled/wave.mp4"
sleep 0.2
check "switch: image -> video stops swaybg and starts mpvpaper"  \
  '[[ $(renderers) == 1 ]] && renderer_args mpvpaper | grep -q . && ! renderer_args swaybg | grep -q .'

reset_mock
MOCK_SWAYBG_FAIL=1 bash "$wp" set "$lib/My Space Pic.png" 2>/dev/null; rc=$?
sleep 0.2
check "apply failure: a renderer that does not start fails, keeps the old one and wallpaper-current"  \
  '[[ $rc != 0 && $(renderers) == 1 ]] && renderer_args mpvpaper | grep -q . && [[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == *wave.mp4 ]]'

# Closing the caller (its whole process group) must not abort the switch.
reset_mock
setsid bash -c "bash '$wp' set '$lib/My Space Pic.png'" & caller=$!
# Wait until the new renderer is up, so the kill lands while the switch is still settling.
mid_start=$(date +%s%N)
mid_deadline_ms=8000
mid_seen=no
while :; do
  if renderer_args swaybg | grep -q "My Space Pic.png"; then mid_seen=yes; break; fi
  mid_waited=$(( ($(date +%s%N) - mid_start) / 1000000 ))
  (( mid_waited >= mid_deadline_ms )) && break
  /bin/sleep 0.05
done
kill -TERM -- "-$caller" 2>/dev/null
finish_start=$(date +%s%N)
finish_deadline_ms=8000
finish_ok=no
current=
sway=
n=
while :; do
  current=$(cat "$XDG_STATE_HOME/demiarch/wallpaper-current" 2>/dev/null || true)
  sway=$(renderer_args swaybg || true)
  n=$(renderers)
  if [[ $current == "$lib/My Space Pic.png" ]] && grep -q "My Space Pic.png" <<< "$sway" && [[ $n == 1 ]]; then
    finish_ok=yes
    break
  fi
  finish_waited=$(( ($(date +%s%N) - finish_start) / 1000000 ))
  (( finish_waited >= finish_deadline_ms )) && break
  /bin/sleep 0.05
done
finish_waited=$(( ($(date +%s%N) - finish_start) / 1000000 ))
if [[ $finish_ok == yes ]]; then
  check "apply bug: killing the caller mid-switch still finishes the switch" true
else
  printf 'FAIL %s\n' "apply bug: killing the caller mid-switch still finishes the switch"
  printf '     expected wallpaper-current and one swaybg showing %s\n' "$lib/My Space Pic.png"
  printf '     saw wallpaper-current=%s renderers=%s swaybg=%s\n' "${current:-<missing>}" "${n:-?}" "${sway:-<none>}"
  printf '     waited %s ms (deadline %s ms); mid-switch renderer seen=%s\n' "$finish_waited" "$finish_deadline_ms" "$mid_seen"
  failed=$(( failed + 1 ))
fi
kill_renderers

# ─────────────────────────────────────────────────── GTK3 gallery model (#46) ──
py=$work/hypr/wallpaper-manager.py
check "gallery: --dump lists every wallpaper with status, kind, active flag and thumbnail"  \
  'python3 "$py" --dump "$lib" | grep -q "^enabled	video	.*neon-loop\.mov	" && [[ $(python3 "$py" --dump "$lib" | wc -l) == $(bash "$wm" list | wc -l) ]]'
check "gallery: video cards use a cached ffmpeg frame as thumbnail"  \
  'python3 "$py" --dump "$lib" | grep -qP "^[^\t]*\tvideo\t[^\t]*\tneon-loop\.mov\t[^\t]*\t.*wallpaper-thumbs/.*\.jpg$"'
check "gallery: marks the active wallpaper"  \
  'python3 "$py" --dump "$lib" | grep -q "active	My Space Pic\.png"'

python3 "$py" --dump "$lib" >/dev/null
bash "$wm" toggle "$lib/wave.mp4" >/dev/null 2>&1 || bash "$wm" toggle "$lib/enabled/wave.mp4" >/dev/null
check "gallery: In Rotation switch moves a wallpaper between enabled/ and the library folder"  \
  'before_en=$([[ -f $lib/enabled/alpha.jpg ]] && echo y); bash "$wm" toggle "$lib/enabled/alpha.jpg" >/dev/null && [[ -f $lib/alpha.jpg && ! -e $lib/enabled/alpha.jpg ]] && bash "$wm" toggle "$lib/alpha.jpg" >/dev/null && [[ -f $lib/enabled/alpha.jpg && ! -e $lib/alpha.jpg ]]'

mkdir -p "$work/import"
printf 'new' > "$work/import/fresh.png"
printf 'dup' > "$work/import/alpha.jpg"
printf 'clip' > "$work/import/clip.mov"
printf 'x' > "$work/import/readme.txt"
WALLPAPER_DIR=$lib python3 "$py" --import "$work/import/fresh.png" "$work/import/clip.mov" >/dev/null
check "gallery: Add Wallpaper copies pictures and videos into the library folder"  \
  '[[ $(cat "$lib/fresh.png") == new && -f "$lib/clip.mov" && -f "$work/import/fresh.png" ]]'
WALLPAPER_DIR=$lib python3 "$py" --import "$work/import/alpha.jpg" >/dev/null
check "gallery: import never overwrites a same-named wallpaper (adds a numbered copy)"  \
  '[[ $(cat "$lib/enabled/alpha.jpg") == img1 && $(cat "$lib/alpha (2).jpg") == dup ]]'
WALLPAPER_DIR=$lib python3 "$py" --import "$work/import/readme.txt" >/dev/null 2>&1; rc=$?
check "gallery: import refuses unsupported files" '[[ $rc != 0 && ! -e "$lib/readme.txt" ]]'

check "gallery: the window is a GTK3 app using the shared demiArch GTK helper"  \
  'grep -q "import demiarch_gtk" "$py" && grep -q "open_in_files" "$py" && ! grep -q "Gtk.FileChooserDialog" "$py" && grep -q "Gtk.Switch" "$py" && ! grep -q "rofi" "$work/hypr/wallpaper-manager.sh"'
check "gallery: shared helper uses the org.demiarch.float class and the demiArch palette"  \
  'grep -q "org.demiarch.float" "$work/hypr/demiarch_gtk.py" && grep -q "#131318" "$work/hypr/demiarch_gtk.py" && grep -q "waybar/colors.css" "$work/hypr/demiarch_gtk.py"'
python3 "$wm" 2>/dev/null
check "gallery: wallpaper-manager.sh menu launches the GTK3 app"  \
  'grep -qF "wallpaper-manager.py" "$work/hypr/wallpaper-manager.sh"'
for d in floating tiling; do
  links_ok=1
  grep -q 'shared/hypr/wallpaper-manager.py:hypr/wallpaper-manager.py' "$shared/../$d/profile.conf" || links_ok=0
  grep -q 'shared/hypr/demiarch_gtk.py:hypr/demiarch_gtk.py' "$shared/../$d/profile.conf" || links_ok=0
done
check "gallery: wallpaper-manager.py and demiarch_gtk.py are linked into ~/.config/hypr in both profiles" '[[ $links_ok == 1 ]]'
# Colors hang (#73): ffmpeg never reads the caller's stdin, and the backgrounded Brave Origin
# refresh gets /dev/null, so neither can hold on to matugen's or the update's pipes.
check "colors hang: extract_frame runs ffmpeg with -nostdin (#73)" \
  'grep -q "^  ffmpeg -nostdin " "$repo/desktops/shared/hypr/wallpaper.sh"'
check "colors hang: browser backgrounds brave-origin with stdin from /dev/null (#73)" \
  'grep -q "brave-origin --refresh-platform-policy --no-startup-window </dev/null >/dev/null 2>&1 &" "$repo/desktops/shared/hypr/wallpaper.sh"'



# ───────────────────────────────────────────── GTK3 app id, live matugen, stay open (#120) ──
check "gallery: demiarch_gtk sets Wayland prgname and X11 program class to org.demiarch.float (#120)"   'python3 -c "import sys; sys.path.insert(0, \"$work/hypr\"); import demiarch_gtk as dg; from gi.repository import Gdk, GLib; dg.init(); assert GLib.get_prgname() == \"org.demiarch.float\", GLib.get_prgname(); assert Gdk.get_program_class() == \"org.demiarch.float\", Gdk.get_program_class()"'

check "rules: utilities-float matches org.demiarch.float with float, center, and no-place (#120)"   'awk "/name = \"utilities-float\"/{f=1} f{print} f && /\}\)/{exit}" "$shared/hypr/rules.lua" | { out=$(cat); grep -q "org.demiarch.float" <<< "$out" && grep -q "float = true" <<< "$out" && grep -q "center = true" <<< "$out" && grep -q "no-place" <<< "$out"; }'

if command -v xvfb-run >/dev/null; then
  mkdir -p "$XDG_CONFIG_HOME/waybar"
  cat > "$XDG_CONFIG_HOME/waybar/colors.css" <<'CSS'
@define-color surface #131318;
@define-color container #1f1f25;
@define-color text #e4e1e9;
@define-color muted #918f9a;
@define-color primary #c1c1ff;
@define-color tertiary #e9b9d3;
@define-color urgent #ffb4ab;
CSS
  cat > "$work/bin/matugen" <<'MOCK'
#!/usr/bin/env bash
printf 'matugen %s
' "$*" >> "$MOCK/log"
mkdir -p "$XDG_CONFIG_HOME/waybar"
tmp="$XDG_CONFIG_HOME/waybar/.colors.css.tmp.$"
cat > "$tmp" <<'CSS'
@define-color surface #223344;
@define-color container #334455;
@define-color text #f0f0f5;
@define-color muted #8899aa;
@define-color primary #55aaff;
@define-color tertiary #ff88cc;
@define-color urgent #ff5566;
CSS
mv -f "$tmp" "$XDG_CONFIG_HOME/waybar/colors.css"
MOCK
  chmod +x "$work/bin/matugen"
  reset_mock
  check "gallery: selecting a wallpaper keeps the window open and recolors live from matugen (#120)"     'xvfb-run -a python3 - "$work/hypr" "$lib" "$lib/enabled/alpha.jpg" "$XDG_CONFIG_HOME/waybar/colors.css" <<"PY"
import importlib.util, os, sys
hypr_dir, lib_dir, target, colors_file = sys.argv[1:5]
sys.path.insert(0, hypr_dir)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, GLib, Gtk

spec = importlib.util.spec_from_file_location("wm", os.path.join(hypr_dir, "wallpaper-manager.py"))
wm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wm)

def bg_hex(widget):
    rgba = widget.get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
    return "#{:02x}{:02x}{:02x}".format(
        int(round(rgba.red * 255)), int(round(rgba.green * 255)), int(round(rgba.blue * 255)))

dg.init()
app = wm.Gallery(dg, Gtk, GLib, GdkPixbuf, lib_dir)
app.show_all()
assert app.win.get_visible(), "window not visible initially"
assert bg_hex(app.win) == "#131318", f"initial bg {bg_hex(app.win)}"

result = {"ok": False, "err": "timed out"}

def start_apply():
    app.on_apply(target)
    return False

def poll_done():
    if not app.busy and bg_hex(app.win) == "#223344":
        assert app.win.get_visible(), "window closed after apply"
        # Also verify in-place write recolors live without atomic rename.
        with open(colors_file, "w", encoding="utf-8") as fh:
            fh.write("@define-color surface #332211;\n@define-color primary #ffaa55;\n")
        GLib.timeout_add(150, finish_inplace)
        return False
    return True

def finish_inplace():
    try:
        assert app.win.get_visible(), "window closed after live recolor"
        assert bg_hex(app.win) == "#332211", f"in-place bg {bg_hex(app.win)}"
        result["ok"] = True
        result["err"] = None
    except AssertionError as exc:
        result["err"] = str(exc)
    Gtk.main_quit()
    return False

def fail_timeout():
    result["err"] = f"timeout: busy={app.busy} visible={app.win.get_visible()} bg={bg_hex(app.win)}"
    Gtk.main_quit()
    return False

GLib.timeout_add(50, start_apply)
GLib.timeout_add(50, poll_done)
GLib.timeout_add(5000, fail_timeout)
Gtk.main()
if not result["ok"]:
    print(result["err"], file=sys.stderr)
    sys.exit(1)
PY'
fi

# ───────────────────────────────────────────── overlapping wallpaper changes (#160) ──
# Two changes at once (a swap and a Wallpaper Manager apply, or the update recolor) used to
# leave both renderers running, and the earlier, slower matugen run could finish last and put
# the previous wallpaper's colors back. matugen here records the picture it colored last, and
# the fire picture takes a moment, so an unlocked earlier run would finish after the later one.
kill_renderers
cat > "$work/bin/matugen" <<'MOCK'
#!/usr/bin/env bash
printf 'matugen %s\n' "$*" >> "$MOCK/log"
case $* in *fire*) /bin/sleep 1.5 ;; esac
printf '%s\n' "$2" > "$MOCK/last-colored"
MOCK
chmod +x "$work/bin/matugen"
printf 'fire' > "$lib/fire.png"
printf 'couples' > "$lib/couples.png"
bash "$wp" set "$lib/couples.png" 2>/dev/null
/bin/sleep 0.2
: > "$MOCK/log"
bash "$wp" set "$lib/fire.png" >/dev/null 2>&1 &
first=$!
/bin/sleep 0.3
bash "$wm" apply "$lib/couples.png" >/dev/null 2>&1
wait "$first"
/bin/sleep 0.3
check "overlap: the later change's wallpaper is the one recorded" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$lib/couples.png" ]]'
check "overlap: the colors come from the wallpaper recorded as current" \
  '[[ $(cat "$MOCK/last-colored") == "$lib/couples.png" ]]'
check "overlap: only one wallpaper renderer is left running" \
  '[[ $(renderers) == 1 ]] && renderer_args swaybg | grep -q "couples.png"'

# The recolor at the end of an update (theme) waits for a running change and then colors the
# wallpaper that change recorded, not the one recorded before it.
kill_renderers
bash "$wp" set "$lib/fire.png" 2>/dev/null
/bin/sleep 0.2
bash "$wp" set "$lib/couples.png" >/dev/null 2>&1 &
first=$!
/bin/sleep 0.1
bash "$wp" theme >/dev/null 2>&1
wait "$first"
/bin/sleep 0.3
check "overlap: theme after a change colors the wallpaper that change recorded" \
  '[[ $(cat "$XDG_STATE_HOME/demiarch/wallpaper-current") == "$lib/couples.png" && $(cat "$MOCK/last-colored") == "$lib/couples.png" ]]'

# A finished change does not leave its lock held by the renderer it started.
check "overlap: the wallpaper lock is free once a change is done" \
  'flock -n "$XDG_STATE_HOME/demiarch/wallpaper.lock" true'
kill_renderers

# ──────────────────────────────────────── protected/detached colors() & matugen (#160, #192) ──
# Killing or closing the caller (or sending HUP/INT/TERM or closing stdout/stderr pipes) right
# after show() switches the wallpaper must not interrupt matugen before all 17 templates finish.
tpl_dir=$work/matugen-templates
mkdir -p "$tpl_dir"
cat > "$work/bin/matugen" <<'MOCK'
#!/usr/bin/env bash
printf 'matugen %s\n' "$*" >> "$MOCK/log"
printf 'started\n' > "$MOCK/matugen-started"
for i in $(seq 1 17); do
  printf 'stderr noise %d\n' "$i" >&2
  printf '%s\n' "$2" > "$TPL_DIR/tpl-$i"
  /bin/sleep 0.05
done
# Verify timeout(1) still stops a hung post_hook inside the detached session (TERM not ignored).
if timeout 0.3 /bin/sleep 5; then
  printf 'hung\n' > "$MOCK/hook-timeout"
else
  printf 'stopped\n' > "$MOCK/hook-timeout"
fi
printf 'done\n' > "$MOCK/matugen-done"
MOCK
chmod +x "$work/bin/matugen"
export TPL_DIR=$tpl_dir

rm -f "$tpl_dir"/tpl-* "$MOCK/matugen-started" "$MOCK/matugen-done" "$MOCK/hook-timeout"
# Run wallpaper.sh behind a piped caller that exits as soon as matugen starts, while also
# sending HUP and TERM to wallpaper.sh mid-matugen.
bash "$wp" set "$lib/fire.png" 2>&1 | {
  for _ in {1..40}; do
    [[ -f $MOCK/matugen-started ]] && break
    /bin/sleep 0.05
  done
  exit 0
} &
pipe_pid=$!
for _ in {1..40}; do
  [[ -f $MOCK/matugen-started ]] && break
  /bin/sleep 0.05
done
wp_pid=$(pgrep -u "$(id -u)" -f "$wp set $lib/fire.png" | head -n 1 || true)
[[ -n $wp_pid ]] && kill -HUP "$wp_pid" 2>/dev/null || true
[[ -n $wp_pid ]] && kill -TERM "$wp_pid" 2>/dev/null || true
wait "$pipe_pid" 2>/dev/null || true
for _ in {1..60}; do
  [[ -f $MOCK/matugen-done ]] && break
  /bin/sleep 0.1
done
tpl_count=$(find "$tpl_dir" -maxdepth 1 -name 'tpl-*' | wc -l)
check "colors protection: killing caller and sending HUP/TERM mid-matugen still writes all 17 templates (#160, #192)" \
  '[[ $tpl_count == 17 && -f $MOCK/matugen-done ]]'
check "colors protection: timeout(1) in matugen post_hooks still works inside detached session (#160)" \
  '[[ $(cat "$MOCK/hook-timeout" 2>/dev/null) == stopped ]]'
check "colors protection: wallpaper lock is free after protected matugen finishes" \
  'flock -n "$XDG_STATE_HOME/demiarch/wallpaper.lock" true'

# Direct theme recolor is also protected from HUP/TERM.
rm -f "$tpl_dir"/tpl-* "$MOCK/matugen-started" "$MOCK/matugen-done"
bash "$wp" theme >/dev/null 2>&1 &
theme_pid=$!
for _ in {1..40}; do
  [[ -f $MOCK/matugen-started ]] && break
  /bin/sleep 0.05
done
kill -HUP "$theme_pid" 2>/dev/null || true
kill -TERM "$theme_pid" 2>/dev/null || true
wait "$theme_pid" 2>/dev/null || true
tpl_count=$(find "$tpl_dir" -maxdepth 1 -name 'tpl-*' | wc -l)
check "colors protection: wallpaper.sh theme finishes all 17 templates even on HUP/TERM (#160)" \
  '[[ $tpl_count == 17 && -f $MOCK/matugen-done ]]'
kill_renderers

# ──────────────────────────────────────── Wallpaper Manager multi-apply & close (#192) ──
if command -v xvfb-run >/dev/null; then
  cat > "$work/bin/matugen" <<'MOCK'
#!/usr/bin/env bash
printf 'matugen %s\n' "$*" >> "$MOCK/log"
printf 'started\n' > "$MOCK/matugen-started"
mkdir -p "$XDG_CONFIG_HOME/waybar"
case $* in
  *fire*)    bg="#441111"; pri="#ff6644" ;;
  *couples*) bg="#2b193d"; pri="#c988ff" ;;
  *)         bg="#223344"; pri="#55aaff" ;;
esac
for i in $(seq 1 17); do
  printf '%s\n' "$2" > "$TPL_DIR/tpl-$i"
  if [[ $i == 5 ]]; then
    printf '@define-color surface %s;\n@define-color primary %s;\n' "$bg" "$pri" > "$XDG_CONFIG_HOME/waybar/colors.css"
  fi
  /bin/sleep 0.02
done
printf 'done\n' > "$MOCK/matugen-done"
MOCK
  chmod +x "$work/bin/matugen"

  check "gallery: repeated applies, busy clicks, invalid UTF-8 colors.css, and closing mid-apply stay clean (#192)" \
    'xvfb-run -a python3 - "$work/hypr" "$lib" "$lib/fire.png" "$lib/couples.png" "$XDG_CONFIG_HOME/waybar/colors.css" "$MOCK" "$tpl_dir" <<"PY"
import glob, importlib.util, os, sys, time
hypr_dir, lib_dir, fire, couples, colors_file, mock_dir, tpl_dir = sys.argv[1:8]
sys.path.insert(0, hypr_dir)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, GLib, Gtk

spec = importlib.util.spec_from_file_location("wm", os.path.join(hypr_dir, "wallpaper-manager.py"))
wm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wm)

def bg_hex(widget):
    rgba = widget.get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
    return "#{:02x}{:02x}{:02x}".format(
        int(round(rgba.red * 255)), int(round(rgba.green * 255)), int(round(rgba.blue * 255)))

dg.init()
app = wm.Gallery(dg, Gtk, GLib, GdkPixbuf, lib_dir)
app.show_all()

state = {"step": 0, "ok": False, "err": "timed out"}

def tick():
    s = state["step"]
    if s == 0:
        # Apply fire, and immediately try a busy click on couples (must be ignored cleanly).
        app.on_apply(fire)
        app.on_apply(couples)
        assert "fire.png" in app.win.status.get_text(), app.win.status.get_text()
        state["step"] = 1
    elif s == 1:
        if not app.busy and bg_hex(app.win) == "#441111":
            assert app.win.get_visible(), "window closed after first apply"
            # Write invalid UTF-8 to colors.css to ensure palette() never crashes the watcher.
            with open(colors_file, "wb") as fh:
                fh.write(b"\xff\xfe@define-color surface #000000;\n")
            app.on_apply(couples)
            state["step"] = 2
    elif s == 2:
        if not app.busy and bg_hex(app.win) == "#2b193d":
            assert app.win.get_visible(), "window closed after second apply"
            # Now start a third apply and close the window mid-matugen; matugen must still finish.
            for p in glob.glob(os.path.join(tpl_dir, "tpl-*")):
                os.unlink(p)
            for name in ("matugen-started", "matugen-done"):
                p = os.path.join(mock_dir, name)
                if os.path.exists(p):
                    os.unlink(p)
            app.on_apply(fire)
            state["step"] = 3
    elif s == 3:
        if os.path.exists(os.path.join(mock_dir, "matugen-started")):
            app.win.destroy()
            assert app._destroyed, "destroy flag not set"
            state["ok"] = True
            state["err"] = None
            return False
    return True

def fail_timeout():
    state["err"] = f"timeout at step {state['step']}: busy={app.busy} bg={bg_hex(app.win)}"
    Gtk.main_quit()
    return False

GLib.timeout_add(50, tick)
GLib.timeout_add(10000, fail_timeout)
Gtk.main()
if not state["ok"]:
    print(state["err"], file=sys.stderr)
    sys.exit(1)
# Wait for detached matugen to finish all 17 templates after the window closed.
deadline = time.time() + 5
while time.time() < deadline and not os.path.exists(os.path.join(mock_dir, "matugen-done")):
    time.sleep(0.05)
tpls = glob.glob(os.path.join(tpl_dir, "tpl-*"))
assert os.path.exists(os.path.join(mock_dir, "matugen-done")), "matugen did not finish after window close"
assert len(tpls) == 17, f"expected 17 templates, got {len(tpls)}"
PY'
  kill_renderers
fi

# ─────────────────────────────────── motionbgs.com link and drag-and-drop import (#198) ──
dnd=$work/dnd
mkdir -p "$dnd/drop" "$dnd/lib" "$dnd/bin"
printf 'pic' > "$dnd/drop/My Pic.png"
printf 'clip' > "$dnd/drop/loop.mp4"
printf 'txt' > "$dnd/drop/notes.txt"
cat > "$dnd/bin/mock-open" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$MOCK_OPEN_LOG"
MOCK
chmod +x "$dnd/bin/mock-open"
check "link: dropped file:// URIs decode to local paths and non-local URIs are skipped (#198)" \
  'python3 - "$work/hypr" <<"PY"
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("wm", os.path.join(sys.argv[1], "wallpaper-manager.py"))
wm = importlib.util.module_from_spec(spec); spec.loader.exec_module(wm)
paths, skipped = wm.paths_from_uris(["file:///tmp/My%20Pic.png", "file://localhost/tmp/a%23b.mp4",
                                     "https://example.com/x.png", "file://otherhost/tmp/y.jpg",
                                     "", "# comment"])
assert paths == ["/tmp/My Pic.png", "/tmp/a#b.mp4"], paths
assert skipped == ["https://example.com/x.png", "file://otherhost/tmp/y.jpg"], skipped
PY'
if command -v xvfb-run >/dev/null; then
  check "link: motionbgs.com header button renders and opens https://motionbgs.com (#198)" \
    'MOCK_OPEN_LOG="$dnd/open.log" WALLPAPER_URL_OPENER="$dnd/bin/mock-open" xvfb-run -a python3 - "$work/hypr" "$dnd/lib" <<"PY"
import importlib.util, os, sys, time
hypr_dir, lib = sys.argv[1:3]
sys.path.insert(0, hypr_dir)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, GLib, Gtk
spec = importlib.util.spec_from_file_location("wm", os.path.join(hypr_dir, "wallpaper-manager.py"))
wm = importlib.util.module_from_spec(spec); spec.loader.exec_module(wm)
dg.init()
app = wm.Gallery(dg, Gtk, GLib, GdkPixbuf, lib)
app.show_all()
b = app.link_button
assert b.get_visible() and b.get_label() == "motionbgs.com", b.get_label()
assert b.get_parent() is app.win.header, "button is not in the header bar"
tip = b.get_tooltip_text() or ""
assert "motionbgs.com" in tip and "affiliat" not in tip.lower(), tip
b.clicked()
log = os.environ["MOCK_OPEN_LOG"]
deadline = time.time() + 5
while time.time() < deadline and not os.path.exists(log):
    time.sleep(0.05)
with open(log, encoding="utf-8") as fh:
    assert fh.read().split() == ["https://motionbgs.com"], "opener args"
PY'
  check "drop: window accepts text/uri-list drops and imports dropped pictures and videos (#198)" \
    'xvfb-run -a python3 - "$work/hypr" "$dnd/lib" "$dnd/drop" <<"PY"
import importlib.util, os, sys
from urllib.parse import quote
hypr_dir, lib, drop = sys.argv[1:4]
sys.path.insert(0, hypr_dir)
import demiarch_gtk as dg
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
spec = importlib.util.spec_from_file_location("wm", os.path.join(hypr_dir, "wallpaper-manager.py"))
wm = importlib.util.module_from_spec(spec); spec.loader.exec_module(wm)
dg.init()
app = wm.Gallery(dg, Gtk, GLib, GdkPixbuf, lib)
app.show_all()
for w in (app.win, app.scroll):
    targets = w.drag_dest_get_target_list()
    assert targets is not None, "no drop target list"
    found, _info = targets.find(Gdk.Atom.intern("text/uri-list", False))
    assert found, "text/uri-list missing"

def uri(name):
    return "file://" + quote(os.path.join(drop, name))

def cards():
    child = app.scroll.get_child()
    if isinstance(child, Gtk.Viewport):
        child = child.get_child()
    return len(child.get_children()) if isinstance(child, Gtk.FlowBox) else 0

before = cards()
assert app.import_dropped([uri("My Pic.png"), uri("loop.mp4")])
assert os.path.isfile(os.path.join(lib, "My Pic.png")), "picture not imported"
assert os.path.isfile(os.path.join(lib, "loop.mp4")), "video not imported"
assert cards() == before + 2, f"grid not refreshed: {before} -> {cards()}"
status = app.win.status.get_text()
assert status.startswith("Added 2 wallpaper(s)."), status

# Same name again: numbered copy, like Add Wallpaper.
assert app.import_dropped([uri("My Pic.png")])
assert os.path.isfile(os.path.join(lib, "My Pic (2).png")), "collision handling differs"

# Unsupported, missing and non-local drops are refused with an error status.
n = cards()
assert not app.import_dropped([uri("notes.txt"), uri("missing.png"), "https://example.com/a.png"])
assert not os.path.exists(os.path.join(lib, "notes.txt"))
assert cards() == n, "grid changed on a rejected drop"
status = app.win.status.get_text()
assert status.startswith("Could not add: "), status
assert "notes.txt: not a supported picture or video" in status, status
assert "missing.png: not a file" in status, status
assert "https://example.com/a.png: not a local file" in status, status
assert app.win.status.get_style_context().has_class("error"), "error status not marked"

# Mixed drop: good file imported, bad one reported.
assert app.import_dropped([uri("loop.mp4"), "https://example.com/b.mp4"])
assert os.path.isfile(os.path.join(lib, "loop (2).mp4"))
status = app.win.status.get_text()
assert status.startswith("Added 1 wallpaper(s). Could not add: "), status
PY'
else
  echo "skip xvfb-run not installed: #198 GTK checks"
fi

# ───────────────────────────────────── disabling all wallpapers falls back to default (#403) ──
# Every wallpaper can be switched off. When the last one in rotation is switched off, the
# demiArch default wallpaper and its colors come back right away; next (Super+Alt+B) and login
# keep showing it while enabled/ stays empty; switching a wallpaper back on brings rotation back.
all_lib=$work/all-off-lib
mkdir -p "$all_lib/enabled"
printf 'one' > "$all_lib/enabled/one.jpg"
printf 'two' > "$all_lib/enabled/two.png"
printf 'three' > "$all_lib/three.webp"
reset_mock
WALLPAPER_DIR=$all_lib bash "$wp" set "$all_lib/enabled/one.jpg"
WALLPAPER_DIR=$all_lib bash "$wm" disable "$all_lib/enabled/two.png" >/dev/null
check "#403 disable: switching off one of two rotation wallpapers does not change the wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$all_lib/enabled/one.jpg" ]] && ! grep -q "demiarch-default.jpg" "$MOCK/log"'

reset_mock
out=$(WALLPAPER_DIR=$all_lib bash "$wm" toggle "$all_lib/enabled/one.jpg")
check "#403 toggle: the last wallpaper in rotation can be switched off (no guard keeps one on)" \
  '[[ $out == "$all_lib/one.jpg" && -f $all_lib/one.jpg && -d $all_lib/enabled ]] && ! compgen -G "$all_lib/enabled/*" >/dev/null'
check "#403 toggle: switching off the last wallpaper shows the default dA wallpaper right away" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && grep -q "^swaybg -m fill -i $default_wp$" "$MOCK/log"'
check "#403 toggle: switching off the last wallpaper takes the default dA wallpaper's colors" \
  'grep -q "^matugen image $default_wp --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log"'
check "#403 toggle: the switched-off wallpapers are kept in the library, not deleted" \
  '[[ $(WALLPAPER_DIR=$all_lib bash "$wm" list | grep -c "^disabled") == 3 ]] && ! WALLPAPER_DIR=$all_lib bash "$wm" list | grep -q "^enabled"'
check "#403 gallery: with all wallpapers off, no card is marked active" \
  '! python3 "$work/hypr/wallpaper-manager.py" --dump "$all_lib" | grep -q "	active	"'

reset_mock
WALLPAPER_DIR=$all_lib bash "$wm" next >/dev/null
check "#403 next: the Wallpaper Manager's Next in Rotation keeps the default while all are off" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && ! grep -q "$all_lib/" "$MOCK/log"'
reset_mock
WALLPAPER_DIR=$all_lib bash "$wp" start
check "#403 start: login keeps the default dA wallpaper while all wallpapers are off" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && ! grep -q "$all_lib/" "$MOCK/log"'

# Switching a wallpaper that is already off changes nothing.
reset_mock
WALLPAPER_DIR=$all_lib bash "$wm" disable "$all_lib/three.webp" >/dev/null
check "#403 disable: an already switched-off wallpaper stays a no-op while all are off" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && ! grep -q "^swaybg " "$MOCK/log"'

# Re-enabling: rotation works again, and next/start pick from it instead of the default.
WALLPAPER_DIR=$all_lib bash "$wm" enable "$all_lib/two.png" >/dev/null
check "#403 enable: switching a wallpaper back on moves it into enabled/ again" \
  '[[ -f $all_lib/enabled/two.png && ! -e $all_lib/two.png ]]'
reset_mock
WALLPAPER_DIR=$all_lib bash "$wp" next
check "#403 next: after re-enabling, the rotation wallpaper is shown instead of the default" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$all_lib/enabled/two.png" ]] && grep -q "^swaybg -m fill -i $all_lib/enabled/two.png$" "$MOCK/log"'
reset_mock
WALLPAPER_DIR=$all_lib bash "$wp" start
check "#403 start: after re-enabling, login picks from rotation instead of the default" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$all_lib/enabled/two.png" ]] && ! grep -q "demiarch-default.jpg" "$MOCK/log"'

# Switching the re-enabled wallpaper off again returns to the default.
reset_mock
WALLPAPER_DIR=$all_lib bash "$wm" disable "$all_lib/enabled/two.png" >/dev/null
check "#403 disable: switching the re-enabled wallpaper off again returns to the default" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && grep -q "^matugen image $default_wp --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log"'

# Videos count as rotation too: switching off the last video falls back the same way.
vid_lib=$work/all-off-video-lib
mkdir -p "$vid_lib/enabled"
printf 'vid' > "$vid_lib/enabled/loop.mp4"
reset_mock
WALLPAPER_DIR=$vid_lib bash "$wp" set "$vid_lib/enabled/loop.mp4"
WALLPAPER_DIR=$vid_lib bash "$wm" disable "$vid_lib/enabled/loop.mp4" >/dev/null
check "#403 disable: switching off the last video wallpaper shows the default dA wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" && -f $vid_lib/loop.mp4 ]]'

# Without the default file, switching off the last wallpaper still succeeds and leaves the
# wallpaper on screen as it was.
nodef_lib=$work/all-off-nodefault-lib
mkdir -p "$nodef_lib/enabled"
printf 'solo' > "$nodef_lib/enabled/solo.jpg"
WALLPAPER_DIR=$nodef_lib bash "$wp" set "$nodef_lib/enabled/solo.jpg"
mv "$default_wp" "$work/default-saved.jpg"
WALLPAPER_DIR=$nodef_lib bash "$wm" disable "$nodef_lib/enabled/solo.jpg" >/dev/null; rc=$?
check "#403 disable: without the default file, switching off the last wallpaper still succeeds" \
  '[[ $rc == 0 && -f $nodef_lib/solo.jpg && $(cat "$state_dir/wallpaper-current") == "$nodef_lib/solo.jpg" ]]'
mv "$work/default-saved.jpg" "$default_wp"

# Set Now on a library wallpaper after all wallpapers were switched off: that choice is the
# recorded active wallpaper, so login and Super+Alt+B keep it instead of the default (#337).
setnow_lib=$work/all-off-setnow-lib
mkdir -p "$setnow_lib/enabled"
printf 'rot' > "$setnow_lib/enabled/rot.jpg"
printf 'lib' > "$setnow_lib/lib.png"
reset_mock
WALLPAPER_DIR=$setnow_lib bash "$wp" set "$setnow_lib/enabled/rot.jpg"
WALLPAPER_DIR=$setnow_lib bash "$wm" disable "$setnow_lib/enabled/rot.jpg" >/dev/null
check "#403 Set Now: switching off the last (active) rotation wallpaper shows the default" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]]'
reset_mock
WALLPAPER_DIR=$setnow_lib bash "$wp" start
check "#403 Set Now: login keeps the default after all wallpapers were switched off" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && ! grep -q "$setnow_lib/" "$MOCK/log"'
reset_mock
WALLPAPER_DIR=$setnow_lib bash "$wp" next
check "#403 Set Now: next keeps the default after all wallpapers were switched off" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]] && ! grep -q "$setnow_lib/" "$MOCK/log"'
WALLPAPER_DIR=$setnow_lib bash "$wm" apply "$setnow_lib/lib.png" >/dev/null
check "#403 Set Now: applying a library wallpaper while all are off shows it" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$setnow_lib/lib.png" ]]'
reset_mock
WALLPAPER_DIR=$setnow_lib bash "$wp" start
check "#403 Set Now: login keeps the library wallpaper chosen with Set Now (empty enabled/)" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$setnow_lib/lib.png" ]] && grep -q "^swaybg -m fill -i $setnow_lib/lib.png$" "$MOCK/log" && ! grep -q "demiarch-default.jpg" "$MOCK/log"'
reset_mock
WALLPAPER_DIR=$setnow_lib bash "$wp" next
check "#403 Set Now: next keeps the library wallpaper chosen with Set Now (empty enabled/)" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$setnow_lib/lib.png" ]] && grep -q "^swaybg -m fill -i $setnow_lib/lib.png$" "$MOCK/log" && ! grep -q "demiarch-default.jpg" "$MOCK/log"'

# Set Now on library wallpaper B while rotation wallpaper A is enabled: switching A off empties
# rotation, but B is on screen and was not switched off, so B stays.
keep_lib=$work/all-off-keep-lib
mkdir -p "$keep_lib/enabled"
printf 'a' > "$keep_lib/enabled/a.jpg"
printf 'b' > "$keep_lib/b.png"
reset_mock
WALLPAPER_DIR=$keep_lib bash "$wp" set "$keep_lib/enabled/a.jpg"
WALLPAPER_DIR=$keep_lib bash "$wm" apply "$keep_lib/b.png" >/dev/null
check "#403 Set Now: library wallpaper B is active while rotation wallpaper A is enabled" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$keep_lib/b.png" && -f $keep_lib/enabled/a.jpg ]]'
reset_mock
WALLPAPER_DIR=$keep_lib bash "$wm" disable "$keep_lib/enabled/a.jpg" >/dev/null
check "#403 Set Now: switching off the last rotation wallpaper keeps a different Set Now wallpaper" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$keep_lib/b.png" && -f $keep_lib/a.jpg ]] && ! grep -q "demiarch-default.jpg" "$MOCK/log"'
reset_mock
WALLPAPER_DIR=$keep_lib bash "$wp" start
WALLPAPER_DIR=$keep_lib bash "$wp" next
check "#403 Set Now: login and next keep that Set Now wallpaper after rotation was emptied" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$keep_lib/b.png" ]] && ! grep -q "demiarch-default.jpg" "$MOCK/log"'

# Nothing recorded as active when the last rotation wallpaper is switched off: the default.
nocur_lib=$work/all-off-nocurrent-lib
mkdir -p "$nocur_lib/enabled"
printf 'solo' > "$nocur_lib/enabled/solo.jpg"
rm -f "$state_dir/wallpaper-current"
WALLPAPER_DIR=$nocur_lib bash "$wm" disable "$nocur_lib/enabled/solo.jpg" >/dev/null
check "#403 disable: switching off the last rotation wallpaper with nothing recorded shows the default" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$default_wp" ]]'
kill_renderers

# ───────────────────────────────────────────────────────── matugen color scheme (#574) ──
kill_renderers
scheme_file=$state_dir/color-scheme
rm -f "$scheme_file"
scheme_lib=$work/scheme-lib
mkdir -p "$scheme_lib"
printf 'pic' > "$scheme_lib/pic.jpg"
printf '%s\n' "$scheme_lib/pic.jpg" > "$state_dir/wallpaper-current"

check "#574 schemes: lists the 9 supported matugen schemes, fruit-salad first" \
  '[[ $(bash "$wp" schemes) == "$(printf "scheme-fruit-salad\nscheme-tonal-spot\nscheme-vibrant\nscheme-expressive\nscheme-rainbow\nscheme-fidelity\nscheme-content\nscheme-neutral\nscheme-monochrome")" ]]'
check "#574 scheme: prints scheme-fruit-salad when no scheme is saved" \
  '[[ $(bash "$wp" scheme) == scheme-fruit-salad && ! -e $scheme_file ]]'
check "#574 help: usage lists the scheme and schemes commands" \
  'usage=$(bash "$wp" --help 2>&1 || true); [[ $usage == *"wallpaper.sh scheme NAME"* && $usage == *"wallpaper.sh schemes"* && $usage == *"wallpaper.sh browser"* ]]'

reset_mock
WALLPAPER_DIR=$scheme_lib bash "$wp" set "$scheme_lib/pic.jpg"
check "#574 default: matugen image gets -t scheme-fruit-salad when no scheme is saved" \
  'grep -q "^matugen image $scheme_lib/pic.jpg --source-color-index 0 -t scheme-fruit-salad$" "$MOCK/log"'

reset_mock
out=$(bash "$wp" scheme vibrant); rc=$?
check "#574 scheme NAME: shorthand saves scheme-vibrant and re-themes the active wallpaper" \
  '[[ $rc == 0 && $out == scheme-vibrant && $(cat "$scheme_file") == scheme-vibrant && $(bash "$wp" scheme) == scheme-vibrant ]] && grep -q "^matugen image $scheme_lib/pic.jpg --source-color-index 0 -t scheme-vibrant$" "$MOCK/log"'
check "#574 scheme NAME: re-theming does not change the wallpaper on screen" \
  '[[ $(cat "$state_dir/wallpaper-current") == "$scheme_lib/pic.jpg" ]] && ! grep -q "^swaybg" "$MOCK/log"'

reset_mock
out=$(bash "$wp" scheme scheme-tonal-spot); rc=$?
check "#574 scheme NAME: full scheme-* name saves and re-themes with -t scheme-tonal-spot" \
  '[[ $rc == 0 && $(cat "$scheme_file") == scheme-tonal-spot ]] && grep -q -- "-t scheme-tonal-spot$" "$MOCK/log"'

reset_mock
bash "$wp" scheme 'Tonal Spot' >/dev/null; bash "$wp" scheme SCHEME-RAINBOW >/dev/null
out=$(bash "$wp" scheme '  mono_chrome ' 2>/dev/null); rc=$?
bash "$wp" scheme '  Monochrome ' >/dev/null; rc2=$?
check "#574 scheme NAME: accepts case, spaces, and underscores; rejects unknown shorthand" \
  '[[ $rc != 0 && $rc2 == 0 && $(cat "$scheme_file") == scheme-monochrome ]]'
bash "$wp" scheme 'tonal_spot' >/dev/null
check "#574 scheme NAME: tonal_spot normalizes to scheme-tonal-spot" '[[ $(cat "$scheme_file") == scheme-tonal-spot ]]'
bash "$wp" scheme 'Fruit Salad' >/dev/null
check "#574 scheme NAME: \"Fruit Salad\" normalizes to scheme-fruit-salad" '[[ $(cat "$scheme_file") == scheme-fruit-salad ]]'

bash "$wp" scheme scheme-expressive >/dev/null
reset_mock
err=$(bash "$wp" scheme chartreuse 2>&1 >/dev/null); rc=$?
bash "$wp" scheme 'scheme-' >/dev/null 2>&1; rc2=$?
bash "$wp" scheme vibrant extra >/dev/null 2>&1; rc3=$?
check "#574 scheme NAME: unknown names and extra arguments fail without changing the scheme" \
  '[[ $rc != 0 && $rc2 != 0 && $rc3 != 0 && $err == *"unknown color scheme: chartreuse"* && $(cat "$scheme_file") == scheme-expressive ]] && ! grep -q "^matugen" "$MOCK/log"'

for bad in '' 'scheme-nope' 'vibrant; rm' 'scheme-vibrant extra'; do
  printf '%s\n' "$bad" > "$scheme_file"
  reset_mock
  WALLPAPER_DIR=$scheme_lib bash "$wp" colors "$scheme_lib/pic.jpg"
  check "#574 invalid state [$bad]: falls back to -t scheme-fruit-salad" \
    '[[ $(bash "$wp" scheme) == scheme-fruit-salad ]] && grep -q -- "-t scheme-fruit-salad$" "$MOCK/log"'
done

printf 'scheme-neutral\n' > "$work/scheme-target"
ln -sfn "$work/scheme-target" "$scheme_file"
check "#574 symlink state: a symlinked color-scheme is ignored when reading" '[[ $(bash "$wp" scheme) == scheme-fruit-salad ]]'
bash "$wp" scheme content >/dev/null
check "#574 symlink state: saving replaces the symlink and leaves its target alone" \
  '[[ ! -L $scheme_file && $(cat "$scheme_file") == scheme-content && $(cat "$work/scheme-target") == scheme-neutral ]]'
check "#574 save: no temporary files are left behind" '! ls -A "$state_dir" | grep -q "^.color-scheme."'

reset_mock
WALLPAPER_DIR=$scheme_lib bash "$wp" theme
check "#574 theme: demiarch rebuild re-theme keeps the saved scheme" \
  'grep -q "^matugen image $scheme_lib/pic.jpg --source-color-index 0 -t scheme-content$" "$MOCK/log"'

# Nothing recorded as active and no default wallpaper: the scheme is still saved.
mv "$default_wp" "$work/default-hidden.jpg"
rm -f "$state_dir/wallpaper-current"
out=$(bash "$wp" scheme rainbow 2>/dev/null); rc=$?
check "#574 scheme NAME: with no active wallpaper recorded, the scheme is saved without crashing" \
  '[[ $rc == 0 && $out == scheme-rainbow && $(cat "$scheme_file") == scheme-rainbow ]]'
mv "$work/default-hidden.jpg" "$default_wp"
rm -f "$scheme_file"
kill_renderers

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
