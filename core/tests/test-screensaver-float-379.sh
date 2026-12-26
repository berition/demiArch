#!/usr/bin/env bash
# Screensaver always floating (demiArch #379): the screensaver window rule floats the
# screensaver in both modes, and start, preview and run float every screensaver window before
# making it fullscreen, so in Tiling mode it never takes a tile slot and closing it does not
# reflow the tiled windows underneath. Mock hyprctl and tte in a temporary HOME. No Hyprland,
# no display.
#
#   core/tests/test-screensaver-float-379.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
ss=$hypr/screensaver.sh
rules=$hypr/rules.lua
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/run" "$work/mock"
ln -s "$hypr/screensaver.txt" "$work/home/.config/hypr/screensaver.txt"
ln -s "$hypr/screensaver-small.txt" "$work/home/.config/hypr/screensaver-small.txt"
export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_STATE_HOME=$work/home/.local/state
export XDG_RUNTIME_DIR=$work/run

# hyprctl: logs every call. Two screens. clients -j lists one screensaver window per screen
# when $MOCK/ss-windows exists, plus another window. The active window is the screensaver
# when $MOCK/ss-active exists.
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
case "$*" in
  "monitors -j") printf '[{"name":"DP-1","focused":true},{"name":"HDMI-A-1","focused":false}]' ;;
  "activewindow -j")
    if [[ -e $MOCK/ss-active ]]; then printf '{"class":"org.demiarch.screensaver"}'; else printf '{"class":"other"}'; fi ;;
  "clients -j")
    if [[ -e $MOCK/ss-windows ]]; then
      printf '[{"address":"0x5a1","class":"org.demiarch.screensaver","initialClass":"org.demiarch.screensaver","floating":false},'
      printf '{"address":"0x5a2","class":"org.demiarch.screensaver","initialClass":"org.demiarch.screensaver","floating":false},'
      printf '{"address":"0x111","class":"other","initialClass":"other","floating":false}]'
    else printf '[]'; fi ;;
  "layers -j") printf '{"DP-1":{"levels":{}}}' ;;
  cursorpos) printf '100, 100' ;;
esac
MOCK
cat > "$work/bin/tte" <<'MOCK'
#!/usr/bin/env bash
sleep 0.5
MOCK
chmod +x "$work/bin/"*
export PATH=$work/bin:$PATH

# ─────────────────────────────────────────────── window rule ──
screensaver_rule() {
  awk '/name = "screensaver"/ { on = 1 } on { print } on && /\}\)/ { exit }' "$rules"
}
check "rules: the screensaver rule matches the current and the older screensaver class" \
  'screensaver_rule | grep -qF "class = \"^(org.demiarch.screensaver|demiarch-screensaver)$\""'
check "rules: the screensaver window floats (#379)" 'screensaver_rule | grep -qE "^[[:space:]]*float = true,"'
check "rules: the screensaver window is still fullscreen" 'screensaver_rule | grep -qE "^[[:space:]]*fullscreen = true,"'
check "rules: the screensaver rule does not disable animations (close animation is handled on stop)" \
  '! screensaver_rule | grep -q "no_anim"'

rules_after_mode() {
  local m r
  m=$(grep -n '^require("mode")' "$hypr/hyprland.lua" | cut -d: -f1)
  r=$(grep -n '^require("rules")' "$hypr/hyprland.lua" | cut -d: -f1)
  [[ -n $m && -n $r ]] && (( r > m ))
}

# Both profiles link the same shared rules.lua, so Floating and Tiling installs get the rule.
for profile in floating tiling; do
  check "profiles: the $profile profile links the shared rules.lua" \
    'grep -q "shared/hypr/rules.lua:hypr/rules.lua" "$repo/desktops/$profile/profile.conf"'
done
# rules.lua is loaded after mode.lua, so its float wins over the Tiling default.
check "config: rules.lua is loaded after mode.lua" \
  'rules_after_mode'

# ─────────────────────────────────────────────── start and preview ──
float_line() { grep -nF "hl.dsp.window.float({ window = \"address:$1\", action = \"set\" })" "$MOCK/hyprctl" | head -n1 | cut -d: -f1; }
fullscreen_line() { grep -nF "window.fullscreen({ window = \"address:$1\", mode = \"fullscreen\", action = \"set\" })" "$MOCK/hyprctl" | head -n1 | cut -d: -f1; }
floated_before_fullscreen() {
  local f s
  f=$(float_line "$1"); s=$(fullscreen_line "$1")
  [[ -n $f && -n $s ]] && (( f < s ))
}

touch "$MOCK/ss-windows"
: > "$MOCK/hyprctl"
bash "$ss" start >/dev/null 2>&1
check "start: every screensaver window is floated (#379)" \
  '[[ -n $(float_line 0x5a1) && -n $(float_line 0x5a2) ]]'
check "start: each screensaver window is floated before it is made fullscreen (#379)" \
  'floated_before_fullscreen 0x5a1 && floated_before_fullscreen 0x5a2'
check "start: other windows are not floated or touched" '! grep -q "0x111" "$MOCK/hyprctl"'
check "start: a screensaver window is still focused" 'grep -qF "hl.dsp.focus({ window = \"address:0x5a1\" })" "$MOCK/hyprctl"'

: > "$MOCK/hyprctl"
bash "$ss" preview >/dev/null 2>&1
check "preview: the screensaver windows are floated before fullscreen too (#379)" \
  'floated_before_fullscreen 0x5a1 && floated_before_fullscreen 0x5a2'

# No screensaver window yet: nothing is floated.
rm -f "$MOCK/ss-windows"
: > "$MOCK/hyprctl"
bash "$ss" start >/dev/null 2>&1
check "start: no screensaver window listed, no float dispatched" '! grep -q "window.float" "$MOCK/hyprctl"'

# ─────────────────────────────────────────────── run ──
# run re-applies show_on_top for the first seconds, which covers a window that mapped late.
if command -v script >/dev/null; then
  touch "$MOCK/ss-windows" "$MOCK/ss-active"
  : > "$MOCK/hyprctl"
  timeout 4 script -qec "stty cols 120 rows 40; bash '$ss' run" "$work/typescript" >/dev/null 2>&1
  check "run: the screensaver window is floated before fullscreen (#379)" 'floated_before_fullscreen 0x5a1'
else
  echo "skip: script (util-linux) is missing, run not checked"
fi

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
