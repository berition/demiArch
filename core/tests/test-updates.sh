#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2034  # the checks are eval strings, expanded when they run
# The bar's update counter counts demiArch releases behind (demiArch #35): runs
# shared/waybar/updates.sh against mocked checkupdates, pacman, curl and vercmp.
# No network, no pacman, no Waybar.
#
#   core/tests/test-updates.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$tests_directory/..
script=$repo/desktops/shared/waybar/updates.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok() { echo "ok   $1"; passed=$(( passed + 1 )); }
bad() { echo "FAIL $1"; failed=$(( failed + 1 )); }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

bin=$work/bin mock=$work/mock tb=$work/tb
mkdir -p "$bin" "$mock" "$tb/packages" "$work/cache"
printf 'foo  someone  vetted\n' > "$tb/packages/aur-vetted.list"

# checkupdates prints the lines in $MOCK/pacman (exit 2 when there are none, like the real one).
cat > "$bin/checkupdates" <<'MOCK'
#!/bin/sh
[ -s "$MOCK/pacman" ] || exit 2
cat "$MOCK/pacman"
MOCK
# pacman: the vetted foo is installed when $MOCK/foo-installed exists, at version 1.0-1.
cat > "$bin/pacman" <<'MOCK'
#!/bin/sh
[ -e "$MOCK/foo-installed" ] || exit 1
case "$1" in -Qq) exit 0 ;; -Q) echo "$3 1.0-1" ;; esac
MOCK
# vercmp A B: pacman's ordering, close enough here through sort -V (numeric, dotted versions).
cat > "$bin/vercmp" <<'MOCK'
#!/bin/sh
[ "$1" = "$2" ] && { echo 0; exit 0; }
first=$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)
[ "$first" = "$1" ] && echo -1 || echo 1
MOCK
# curl: the AUR RPC answers from $MOCK/aur, the GitHub releases list from $MOCK/releases;
# $MOCK/offline makes every request fail, and the requested URLs are logged.
cat > "$bin/curl" <<'MOCK'
#!/bin/sh
echo "$*" >> "$MOCK/curl.log"
[ -e "$MOCK/offline" ] && exit 6
case "$*" in
  *aur.archlinux.org*) cat "$MOCK/aur" ;;
  *api.github.com/repos/berition/demiArch/releases*) cat "$MOCK/releases" || exit 22 ;;
esac
MOCK
# No real Waybar gets a refresh signal from the tests.
printf '#!/bin/sh\nexit 0\n' > "$bin/pkill"
chmod +x "$bin"/*

export MOCK=$mock
run_env=(env "PATH=$bin:$PATH" "XDG_CACHE_HOME=$work/cache" "DEMIARCH_TOOLBOX_DIR=$tb" "DEMIARCH_STATE_FILE=$work/state.conf")
cache=$work/cache/demiarch/updates.cache

# releases TAG[:flag]... writes the GitHub releases list; flag is draft or pre.
releases() {
  local item tag flag first=1
  printf '[' > "$mock/releases"
  for item in "$@"; do
    tag=${item%%:*} flag=${item#*:}; [[ $flag == "$item" ]] && flag=
    (( first )) || printf ',' >> "$mock/releases"; first=0
    printf '{"tag_name":"%s","draft":%s,"prerelease":%s}' "$tag" \
      "$([[ $flag == draft ]] && echo true || echo false)" "$([[ $flag == pre ]] && echo true || echo false)" >> "$mock/releases"
  done
  printf ']\n' >> "$mock/releases"
}
installed() { printf 'DEMIARCH_VERSION="%s"\n' "$1" > "$work/state.conf"; }
pacman_updates() { printf '%s' "$1" > "$mock/pacman"; }
aur_update() { # yes: foo 2-1 on the AUR and installed; no: foo not installed
  if [[ $1 == yes ]]; then touch "$mock/foo-installed"; else rm -f "$mock/foo-installed"; fi
  printf '%s' '{"results":[{"Name":"foo","Version":"2-1","Maintainer":"someone"}]}' > "$mock/aur"
}
refresh() { rm -f "$work/cache/demiarch/updates.lock"; "${run_env[@]}" bash "$script" refresh; }
show() { "${run_env[@]}" bash "$script" show; }
field() { show | jq -r "$1"; }
reset() { rm -rf "$work/cache"; mkdir -p "$work/cache"; rm -f "$mock/offline" "$mock/curl.log"; }

icon=$(printf '\xf3\xb0\x9a\xb0')
all=(v0.1.5 v0.1.4 v0.1.3 v0.1.2 v0.1.1 iso-latest v0.1.0)

# Up to date, with package updates waiting: the badge stays quiet.
reset; installed 0.1.5; releases "${all[@]}"; pacman_updates $'linux 1 -> 2\nbar 1 -> 2\n'; aur_update yes
refresh
check "up to date: the badge is the icon alone, idle, even with pacman and AUR updates waiting" \
  '[[ $(field .text) == "$icon" && $(field .class) == idle ]]'
check "up to date: the tooltip says so and still shows the pacman and AUR breakdown" \
  'tip=$(field .tooltip); [[ $tip == *"demiArch is up to date with the latest release (v0.1.5)"* && $tip == *"System packages: 2 (linux, bar)"* && $tip == *"Vetted AUR packages: 1 (foo)"* ]]'
check "the releases list is asked for (per_page=100), not releases/latest" \
  'grep -q "releases?per_page=100" "$mock/curl.log" && ! grep -q "releases/latest" "$mock/curl.log"'

# 1 release behind.
reset; installed 0.1.4; releases "${all[@]}"; pacman_updates ''; aur_update no
refresh
check "1 release behind: the badge shows 1 and is pending" \
  '[[ $(field .text) == "$icon 1" && $(field .class) == pending ]]'
check "1 release behind: the tooltip says how many releases behind and the latest" \
  '[[ $(field .tooltip) == *"demiArch releases behind: 1 (latest v0.1.5)"* ]]'

# N releases behind, with packages waiting too: only the releases are counted.
reset; installed 0.1.1; releases "${all[@]}"; pacman_updates $'linux 1 -> 2\nbar 1 -> 2\nmesa 1 -> 2\n'; aur_update yes
refresh
check "N releases behind: 0.1.1 is 4 releases behind, and the 4 package updates are not added" \
  '[[ $(field .text) == "$icon 4" && $(field .class) == pending ]]'
check "N releases behind: the tooltip keeps the package breakdown" \
  'tip=$(field .tooltip); [[ $tip == *"demiArch releases behind: 4 (latest v0.1.5)"* && $tip == *"System packages: 3 (linux, bar, mesa)"* && $tip == *"Vetted AUR packages: 1 (foo)"* ]]'

# Numeric ordering: 0.1.10 is newer than 0.1.9.
reset; installed 0.1.9; releases v0.1.10 v0.1.9 v0.1.8; pacman_updates ''; aur_update no
refresh
check "versions compare numerically: 0.1.9 is 1 behind v0.1.10" '[[ $(field .text) == "$icon 1" ]]'

# Drafts, prereleases and iso-latest are ignored.
reset; installed 0.1.5; releases v0.2.0-rc1:pre v0.3.0:draft iso-latest v0.1.5 v0.1.4; pacman_updates $'linux 1 -> 2\n'; aur_update no
refresh
check "drafts, prereleases and iso-latest are not counted as newer releases" \
  '[[ $(field .text) == "$icon" && $(field .class) == idle ]] && grep -q "^release_tag=v0.1.5$" "$cache"'
reset; installed 0.1.4; releases v0.2.0:draft v0.1.6:pre iso-latest v0.1.5 v0.1.4; pacman_updates ''; aur_update no
refresh
check "with drafts and prereleases newer still, only the published v0.1.5 counts (1 behind)" \
  '[[ $(field .text) == "$icon 1" ]] && grep -q "^release_tag=v0.1.5$" "$cache"'

# A development build is never behind.
reset; installed 0.0.0-dev; releases "${all[@]}"; pacman_updates $'linux 1 -> 2\n'; aur_update no
refresh
check "a 0.0.0-dev build: the badge stays idle and the tooltip says releases are not counted" \
  '[[ $(field .text) == "$icon" && $(field .class) == idle && $(field .tooltip) == *"development build"* && $(field .tooltip) == *"System packages: 1 (linux)"* ]]'

# Offline: the last answers stay.
reset; installed 0.1.3; releases "${all[@]}"; pacman_updates $'linux 1 -> 2\n'; aur_update yes
refresh
touch "$mock/offline"
refresh
check "offline: the last release count stays on the badge (2 behind)" \
  '[[ $(field .text) == "$icon 2" && $(field .class) == pending ]]'
check "offline: the tooltip keeps the breakdown and notes the failed checks" \
  'tip=$(field .tooltip); [[ $tip == *"System packages: 1 (linux)"* && $tip == *"could not reach the network"* ]]'
check "offline: the cache is retried sooner (ttl 300)" 'grep -q "^ttl=300$" "$cache"'

# Offline with nothing cached yet: no number, valid JSON.
reset; touch "$mock/offline"; installed 0.1.3
refresh
check "offline with no earlier answer: the badge is idle and the JSON is valid" \
  '[[ $(field .class) == idle && $(field .text) == "$icon" ]]'

# An API error body (not a releases list) keeps the last answer.
reset; installed 0.1.3; releases "${all[@]}"; pacman_updates ''; aur_update no
refresh
printf '%s' '{"message":"API rate limit exceeded"}' > "$mock/releases"
refresh
check "an API error answer keeps the last release count" '[[ $(field .text) == "$icon 2" ]] && grep -q "^failed=1$" "$cache"'

# A cache from before #35 (no release_state) still reads sensibly.
reset; mkdir -p "$work/cache/demiarch"
printf 'pacman=3\naur=1\nrelease=1\nrelease_tag=v0.1.5\nfailed=0\nchecked=%s\nttl=99999\n' "$(date +%s)" > "$cache"
check "an old cache with release=1 shows 1 release behind" '[[ $(field .text) == "$icon 1" && $(field .class) == pending ]]'
printf 'pacman=3\naur=1\nrelease=0\nfailed=0\nchecked=%s\nttl=99999\n' "$(date +%s)" > "$cache"
check "an old cache with release=0 and package updates stays idle" '[[ $(field .text) == "$icon" && $(field .class) == idle ]]'

# No cache at all: answers at once, icon only.
reset
check "with no cache the badge answers at once with the icon only" '[[ $(field .text) == "$icon" && $(field .tooltip) == "Looking for updates…"* ]]'

# Right click opens the releases page through the menu (demiArch #128, #182). xdg-open is
# mocked and records the URL it was given.
printf '#!/bin/sh\nprintf "%%s\\n" "$@" > "$MOCK/xdg-open.log"\n' > "$bin/xdg-open"
chmod +x "$bin/xdg-open"
reset; installed 0.1.5; releases "${all[@]}"; pacman_updates ''; aur_update no
refresh
check "the tooltip says right click opens Releases and the update channel" '[[ $(field .tooltip) == *"Right click: Releases, update channel"* && $(field .tooltip) != *"Roadmap"* ]]'
rm -f "$mock/xdg-open.log"
"${run_env[@]}" bash "$script" releases
check "right click (releases) opens the releases page" '[[ $(cat "$mock/xdg-open.log" 2>/dev/null) == "https://github.com/berition/demiArch/releases" ]]'
rm -f "$mock/xdg-open.log"
"${run_env[@]}" bash "$script" roadmap
check "the old right-click name (roadmap) also opens the releases page" '[[ $(cat "$mock/xdg-open.log" 2>/dev/null) == "https://github.com/berition/demiArch/releases" ]]'
check "the bar's right click opens the updates menu in the bottom-right corner" 'python3 - "$repo/desktops/shared/hypr/demiarch-bar.py" <<'\''PY'\''
import sys
src = open(sys.argv[1], encoding="utf-8").read()
i = src.index("def _on_updates_button_press")
body = src[i:i + 400]
assert "event.button == 3" in body and "\"waybar\", \"updates.sh\"" in body and "\"menu\"" in body and "\"southeast\"" in body, body
PY'


# Right-click menu (demiArch #182): Releases and Update channel. The script runs from a copy
# of the shared desktop folders, so the mocked channel menu never replaces the checkout's
# channel.sh. rofi and xdg-open are mocked; no network, no real desktop.
lay=$work/layout
mkdir -p "$lay/waybar" "$lay/hypr" "$work/run"
cp "$script" "$lay/waybar/updates.sh"
cp "$repo/desktops/shared/hypr/demiarch_menu.py" "$repo/desktops/shared/hypr/demiarch_gtk.py" "$lay/hypr/"
channel_log=$mock/channel.log
printf '#!/bin/sh\nprintf "%%s\n" "$*" > %q\n' "$channel_log" > "$lay/hypr/channel.sh"
chmod +x "$lay/hypr/channel.sh"
menu_script=$lay/waybar/updates.sh

printf '#!/bin/sh\nprintf "%%s\n" "$*" > "$MOCK/xdg-open.log"\n' > "$bin/xdg-open"
printf '#!/bin/sh\nprintf "%%s\n" "$@" > "$MOCK/menu.args"\ncat > "$MOCK/menu.in"\nif [ -f "$MOCK/menu.choice" ]; then cat "$MOCK/menu.choice"; exit 0; fi\nexit 1\n' > "$bin/mock-menu"
chmod +x "$bin/xdg-open" "$bin/mock-menu"
menu_env=(env -u DISPLAY -u WAYLAND_DISPLAY "PATH=$bin:$PATH" "XDG_CACHE_HOME=$work/cache" "XDG_RUNTIME_DIR=$work/run" "DEMIARCH_TOOLBOX_DIR=$tb" "DEMIARCH_STATE_FILE=$work/state.conf" "MOCK=$mock" "DEMIARCH_MENU_BIN=$bin/mock-menu")
menu() { rm -f "$mock/menu.args" "$mock/menu.in" "$mock/xdg-open.log" "$channel_log"; "${menu_env[@]}" bash "$menu_script" menu "$@"; }

printf 'releases\n' > "$mock/menu.choice"
menu
check "menu offers Releases and Update channel" \
  'grep -q "\"Releases\"" "$mock/menu.in" && grep -q "\"Update channel\"" "$mock/menu.in"'
check "menu runs demiarch_menu with --menu-id updates and --title Updates" \
  'grep -qx -- "--menu-id" "$mock/menu.args" && grep -qx -- "updates" "$mock/menu.args" && grep -qx -- "Updates" "$mock/menu.args"'
check "menu opens in the bottom-right corner (southeast) by default" \
  'grep -qx -- "--anchor" "$mock/menu.args" && grep -qx -- "southeast" "$mock/menu.args"'
check "choosing Releases opens the demiArch GitHub releases page" \
  '[[ $(cat "$mock/xdg-open.log" 2>/dev/null) == "https://github.com/berition/demiArch/releases" ]]'

printf 'channel\n' > "$mock/menu.choice"
menu
check "choosing Update channel opens channel.sh in the same bottom-right corner" \
  '[[ $(cat "$channel_log" 2>/dev/null) == "--anchor southeast" ]]'

menu --anchor northeast
check "menu forwards an explicit --anchor corner to channel.sh" \
  'grep -qx -- "northeast" "$mock/menu.args" && [[ $(cat "$channel_log" 2>/dev/null) == "--anchor northeast" ]]'

menu --anchor center
check "--anchor center opens the menu centred" \
  'grep -qx -- "center" "$mock/menu.args"'

rm -f "$mock/menu.choice"
menu
check "closing the menu without a choice (Escape) does nothing" \
  '[[ ! -e $mock/xdg-open.log && ! -e $channel_log ]]'

check "dry-run validates the Updates menu without opening GTK" \
  'XDG_RUNTIME_DIR="$work/run" bash "$menu_script" menu --dry-run --anchor southeast | grep -q "menu=updates"'
# Left click is unchanged: it still runs demiarch update in a terminal.
printf '#!/bin/sh\nprintf "%%s\\n" "$*" > "$MOCK/ghostty.log"\n' > "$bin/ghostty"
chmod +x "$bin/ghostty"
"${menu_env[@]}" bash "$script" update
check "left click still runs demiarch update in a terminal" \
  'grep -q -- "--title=demiArch update" "$mock/ghostty.log" && grep -q "demiarch update" "$repo/desktops/shared/waybar/updates.sh" && grep -qF "\"waybar\", \"updates.sh\"), \"update\", \"--anchor\", anchor]" "$repo/desktops/shared/hypr/demiarch-bar.py"'

# A second right click while the menu is open closes it (a toggle, like the power menu).
check "a second right click while the menu is open closes it (native menu-id toggle)" \
  'grep -q -- "--menu-id updates" "$script"'

# Left click opens a fresh update terminal (#246). The mocked Ghostty records its arguments
# one per line and then runs the -e command, like a Ghostty that is not in single-instance
# mode. Its stdin is a fifo held open, like a window waiting at its end prompt.
cat > "$bin/ghostty" <<'MOCK'
#!/usr/bin/env python3
# A Ghostty window is a terminal, and the end prompt only asks on a terminal (#272), so the
# mocked window runs the command on a pty and passes the fifo's input on to it.
import os, pty, sys, select, signal
args = sys.argv[1:]
mock = os.environ["MOCK"]
with open(os.path.join(mock, "ghostty.args"), "w") as f:
    f.write("".join(a + "\n" for a in args))
with open(os.path.join(mock, "ghostty.launches"), "a") as f:
    f.write(" ".join(args) + "\n")
cmd = args[args.index("-e") + 1:]
pid, fd = pty.fork()
if pid == 0:
    # A real terminal starts its command with default signal dispositions; a test runner
    # (e.g. under nohup) may have SIGHUP ignored.
    for s in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
        signal.signal(s, signal.SIG_DFL)
    os.execvp(cmd[0], cmd)

def hangup(signum, frame):
    try:
        os.killpg(pid, signal.SIGHUP)
    except ProcessLookupError:
        pass
    # Keep the pty open until the command (and its EXIT trap) has finished, like a window
    # whose processes end on the hangup; closing it now would hang up the trap's refresh.
signal.signal(signal.SIGHUP, hangup)

stdin_open = True
status = 0
while True:
    watch = [fd] + ([0] if stdin_open else [])
    r, _, _ = select.select(watch, [], [], 0.2)
    if 0 in r:
        data = os.read(0, 1024)
        if data:
            os.write(fd, data)
        else:
            stdin_open = False
            try:
                os.write(fd, b"\x04")  # the window's input ended: Ctrl+D
            except OSError:
                pass
    if fd in r:
        try:
            data = os.read(fd, 4096)
        except OSError:
            data = b""
        if data:
            os.write(1, data)
    w, st = os.waitpid(pid, os.WNOHANG)
    if w:
        status = os.waitstatus_to_exitcode(st)
        break
sys.exit(status if status >= 0 else 128 - status)
MOCK
chmod +x "$bin/ghostty"
printf '#!/bin/sh\nprintf "demiarch %%s\\n" "$*" >> "$MOCK/order"\n' > "$bin/demiarch"
chmod +x "$bin/demiarch"

# refresh rewrites the cache; a changed timestamp (nanoseconds) means it ran.
cache_stamp() { stat -c '%y' "$work/cache/demiarch/updates.cache" 2>/dev/null || echo none; }
cache_changed() { for _ in $(seq 80); do [[ $(cache_stamp) != "$1" ]] && return 0; sleep 0.1; done; return 1; }
# Hold a fifo open for writing without keeping a background job (a job that dies of SIGHUP
# would be reported by the shell).
hold_fifo() { exec 8<> "$1"; }  # fd 8: first window, fd 9: second
hold_open() { exec 9<> "$1"; }
# The window waits at its end prompt once "Type exit, logout or reboot:" is on screen (#272, #38).
waiting_at_prompt() { local out=$2; for _ in $(seq 50); do grep -q 'Type exit, logout or reboot:' "$out" 2>/dev/null && kill -0 "$1" 2>/dev/null && return 0; sleep 0.1; done; return 1; }

rm -f "$mock/ghostty.args" "$mock/ghostty.launches" "$mock/order"
before=$(cache_stamp)
mkfifo "$work/enter"
hold_fifo "$work/enter"
"${menu_env[@]}" bash "$script" update < "$work/enter" > "$mock/update.out" 2>&1 &
update_pid=$!
disown "$update_pid" 2>/dev/null || true

check "left click starts Ghostty as its own instance (--gtk-single-instance=false)" \
  'for _ in $(seq 50); do [[ -s $mock/ghostty.args ]] && break; sleep 0.1; done
   grep -qx -- "--gtk-single-instance=false" "$mock/ghostty.args" &&
   [[ $(grep -nx -- "-e" "$mock/ghostty.args" | cut -d: -f1) -gt $(grep -nx -- "--gtk-single-instance=false" "$mock/ghostty.args" | cut -d: -f1) ]]'
check "the update terminal keeps its floating class and title" \
  'grep -qx -- "--class=org.demiarch.float" "$mock/ghostty.args" && grep -qx -- "--title=demiArch update" "$mock/ghostty.args"'
check "demiarch update runs in that terminal" \
  'for _ in $(seq 50); do grep -qx "demiarch update" "$mock/order" 2>/dev/null && break; sleep 0.1; done
   grep -qx "demiarch update" "$mock/order"'
check "the badge refreshes once demiarch update finishes, while the window still waits at its end prompt" \
  'cache_changed "$before" && waiting_at_prompt "$update_pid" "$mock/update.out" && kill -0 "$update_pid" 2>/dev/null'

# A second click while the first window sits at the prompt launches Ghostty again, the same way.
rm -f "$mock/ghostty.args"
mkfifo "$work/enter2"
hold_open "$work/enter2"
"${menu_env[@]}" bash "$script" update < "$work/enter2" > "$mock/update2.out" 2>&1 &
update_pid2=$!
disown "$update_pid2" 2>/dev/null || true
check "a second click launches another fresh Ghostty with --gtk-single-instance=false" \
  'for _ in $(seq 50); do [[ -s $mock/ghostty.args ]] && break; sleep 0.1; done
   grep -qx -- "--gtk-single-instance=false" "$mock/ghostty.args" && [[ $(grep -c -- "--gtk-single-instance=false" "$mock/ghostty.launches") -eq 2 ]]'
check "the second click runs demiarch update again" \
  'for _ in $(seq 50); do [[ $(grep -cx "demiarch update" "$mock/order") -eq 2 ]] && break; sleep 0.1; done
   [[ $(grep -cx "demiarch update" "$mock/order") -eq 2 ]] && waiting_at_prompt "$update_pid2" "$mock/update2.out"'

# Closing the window instead of pressing Enter hangs up the command; the badge still refreshes.
waiting_at_prompt "$update_pid2" "$mock/update2.out" || true
sleep 0.2
before=$(cache_stamp)
kill -HUP "$update_pid2" 2>/dev/null || true
check "closing the update window without pressing Enter still refreshes the badge" \
  'cache_changed "$before"'

# Typing exit closes the first window normally; Enter alone would ask again (#38).
printf 'exit\n' >&8
for _ in $(seq 50); do kill -0 "$update_pid" 2>/dev/null || break; sleep 0.1; done
check "typing exit closes the update terminal (#272, #38)" '! kill -0 "$update_pid" 2>/dev/null'
wait "$update_pid2" 2>/dev/null || true

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
