#!/usr/bin/env bash
# shellcheck disable=SC2034  # variables are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# Screensaver terminal scrolling (demiArch #194): every screensaver Ghostty, on start and on
# preview and on every screen, is launched with --scrollbar=never (hides the scrollbar) and
# --scrollback-limit=0 (keeps no scrollback, so nothing can scroll). The flags are on that
# Ghostty command line only; the Ghostty config files in the toolbox and the user's own
# ~/.config/ghostty files are not written. Mock hyprctl, tte, ghostty, pgrep and pkill in a
# temporary HOME. No Hyprland, no display.
#
#   core/tests/test-screensaver-scroll-194.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
hypr=$repo/desktops/shared/hypr
ss=$hypr/screensaver.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
pass_() { echo "ok   $1"; passed=$(( passed + 1 )); }
fail_() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then pass_ "$1"; else fail_ "$1"; fi; }

mkdir -p "$work/bin" "$work/home/.config/hypr" "$work/home/.config/ghostty" "$work/run" "$work/mock"
ln -s "$hypr/screensaver.txt" "$work/home/.config/hypr/screensaver.txt"
ln -s "$hypr/screensaver-small.txt" "$work/home/.config/hypr/screensaver-small.txt"

# The user's own Ghostty settings, which the screensaver must leave alone.
printf 'font-size = 13\nscrollbar = system\nscrollback-limit = 5000000\n' > "$work/home/.config/ghostty/config"
printf 'theme = user\n' > "$work/home/.config/ghostty/demiarch"

cat > "$work/bin/tte" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
cat > "$work/bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
case "$*" in
  "monitors -j") printf '[{"name":"DP-1","focused":true},{"name":"HDMI-A-1","focused":false}]' ;;
  "activewindow -j") printf '{"class":"other"}' ;;
esac
MOCK
cat > "$work/bin/ghostty" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
# No screensaver is running and no rofi is open.
cat > "$work/bin/pgrep" <<'MOCK'
#!/usr/bin/env bash
exit 1
MOCK
cat > "$work/bin/pkill" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$work/bin/"*
export MOCK=$work/mock HOME=$work/home XDG_CONFIG_HOME=$work/home/.config XDG_STATE_HOME=$work/home/.local/state
export XDG_RUNTIME_DIR=$work/run PATH=$work/bin:$PATH

ghostty_files=("$repo/desktops/shared/ghostty/demiarch.conf" "$repo/desktops/shared/ghostty/matugen"
  "$work/home/.config/ghostty/config" "$work/home/.config/ghostty/demiarch")
sums_before=$(sha256sum "${ghostty_files[@]}")
listing_before=$(ls -A "$work/home/.config/ghostty")

# launches FILE: the Ghostty command lines recorded by the mock hyprctl, one per line.
launches() { grep -o 'ghostty --class=org.demiarch.screensaver[^"]*' "$1"; }

for cmd in start preview; do
  : > "$MOCK/hyprctl"
  bash "$ss" "$cmd" > "$work/out" 2> "$work/err"
  launches "$MOCK/hyprctl" > "$work/launches-$cmd"
  n=$(grep -c . "$work/launches-$cmd")
  check "$cmd: one screensaver Ghostty per screen (2 screens)" '[[ $n == 2 ]]'
  check "$cmd: every screensaver Ghostty hides the scrollbar (--scrollbar=never)" \
    '(( n == 2 )) && [[ $(grep -c -- " --scrollbar=never\( \|$\)" "$work/launches-$cmd") == 2 ]]'
  check "$cmd: every screensaver Ghostty keeps no scrollback (--scrollback-limit=0)" \
    '(( n == 2 )) && [[ $(grep -c -- " --scrollback-limit=0\( \|$\)" "$work/launches-$cmd") == 2 ]]'
  check "$cmd: the flags come before -e, so Ghostty reads them and the screensaver still runs" \
    '(( n == 2 )) && [[ $(grep -cE -- "--scrollbar=never .*--scrollback-limit=0 -e .*screensaver\.sh run$" "$work/launches-$cmd") == 2 ]]'
  check "$cmd: the earlier screensaver options are still passed" \
    '(( n == 2 )) && [[ $(grep -c -- "--gtk-single-instance=false" "$work/launches-$cmd") == 2 ]] && [[ $(grep -c -- "--window-padding-balance=equal" "$work/launches-$cmd") == 2 ]]'
done

sums_after=$(sha256sum "${ghostty_files[@]}")
listing_after=$(ls -A "$work/home/.config/ghostty")
check "normal terminal: the toolbox and user Ghostty config files are unchanged" '[[ $sums_before == "$sums_after" ]]'
check "normal terminal: no Ghostty config file is added or removed" '[[ $listing_before == "$listing_after" ]]'
check "normal terminal: the toolbox Ghostty config does not set scrollbar or scrollback" \
  '! grep -qE "^[[:space:]]*(scrollbar|scrollback-limit|scrollback-limit-bytes|scrollback-limit-lines)[[:space:]]*=" "$repo/desktops/shared/ghostty/demiarch.conf" "$repo/desktops/shared/ghostty/matugen"'
check "screensaver: the flags are only on the screensaver Ghostty command line" \
  '[[ $(grep -rl -- "--scrollbar=never" "$repo/desktops" "$repo/packages" 2>/dev/null) == "$ss" ]]'

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
