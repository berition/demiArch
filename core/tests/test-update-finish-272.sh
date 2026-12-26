#!/usr/bin/env bash
# shellcheck disable=SC2034  # finish_rc, window_rc and nontty_rc are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# The update window's end prompt (demiArch #272, #38): once demiarch update has finished,
# whether it succeeded or failed, the window asks the user to type exit, logout or reboot,
# with a plain description of each. Enter alone or anything else asks again. Runs shared/waybar/updates.sh on a
# pseudo-terminal with mocked ghostty, demiarch, hyprctl and systemctl.
# No network, no Hyprland, no systemd, no Waybar.
#
#   core/tests/test-update-finish-272.sh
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

# The update check behind the badge: nothing to report, and no network.
printf '#!/bin/sh\nexit 2\n' > "$bin/checkupdates"
printf '#!/bin/sh\nexit 1\n' > "$bin/pacman"
printf '#!/bin/sh\nexit 22\n' > "$bin/curl"
chmod +x "$bin/checkupdates" "$bin/pacman" "$bin/curl"

# hyprctl and systemctl record their arguments; nothing is logged out or rebooted.
for tool in hyprctl systemctl; do
  printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "$MOCK/%s.log"\n' "$tool" > "$bin/$tool"
  chmod +x "$bin/$tool"
done

# demiarch update records that it ran and exits with $MOCK/demiarch.rc (0 when unset).
cat > "$bin/demiarch" <<'MOCK'
#!/bin/sh
printf 'demiarch %s\n' "$*" >> "$MOCK/order"
exit "$(cat "$MOCK/demiarch.rc" 2>/dev/null || echo 0)"
MOCK
chmod +x "$bin/demiarch"

# Input steps, shared by both runners, separated by ";;": text is typed (with \n, \e, \x04
# and \x7f escapes), @sleep N waits N seconds, and @eof ends the window's input (Ctrl+D, the
# terminal's end-of-input key).
cat > "$work/pty-runner.py" <<'PY'
import os, pty, sys, select, time
cmd = sys.argv[1:]
pid, fd = pty.fork()
if pid == 0:
    os.execvp(cmd[0], cmd)
out = b""

def pump(seconds):
    global out
    end = time.time() + seconds
    while time.time() < end:
        r, _, _ = select.select([fd], [], [], 0.05)
        if fd in r:
            try:
                data = os.read(fd, 4096)
            except OSError:
                return
            if data:
                out += data
                os.write(1, data)

# Type only once the prompt is on screen, so keys such as Ctrl+D are not lost while the
# terminal is still switching to single-key input.
ready = time.time() + 5
while b"Type exit, logout or reboot:" not in out and time.time() < ready:
    pump(0.1)
for step in os.environ.get("FINISH_INPUT", "").split(";;"):
    if step == "":
        continue
    if step.startswith("@sleep "):
        time.sleep(float(step[7:]))
        continue
    if step == "@eof":
        try:
            os.write(fd, b"\x04")
        except OSError:
            pass
        continue
    os.write(fd, step.encode().decode("unicode_escape").encode("latin-1"))
    pump(0.3)
# No input at all: type exit once the prompt has been shown, so the window closes.
if not os.environ.get("FINISH_INPUT"):
    os.write(fd, b"exit\n")
deadline = time.time() + 15
status = 0
while True:
    if time.time() > deadline:
        os.kill(pid, 9)
        status = 124
        break
    pump(0.1)
    w, st = os.waitpid(pid, os.WNOHANG)
    if w:
        status = os.waitstatus_to_exitcode(st)
        break
sys.exit(status if status >= 0 else 128 - status)
PY

# The mocked Ghostty window runs the update command on a pty through the same runner.
cat > "$bin/ghostty" <<MOCK
#!/bin/sh
while [ \$# -gt 0 ]; do
  if [ "\$1" = -e ]; then shift; exec python3 "$work/pty-runner.py" "\$@"; fi
  shift
done
exit 1
MOCK
chmod +x "$bin/ghostty"

# The terminal end prompt is under test. With a display set, updates.sh update opens the
# native GTK updater instead of the Ghostty window, so hide the display here.
run_env=(env -u DISPLAY -u WAYLAND_DISPLAY "PATH=$bin:$PATH" "XDG_CACHE_HOME=$work/cache" "XDG_RUNTIME_DIR=$work" "DEMIARCH_TOOLBOX_DIR=$tb" "DEMIARCH_STATE_FILE=$work/state.conf" "MOCK=$mock")

reset_logs() { rm -f "$mock/hyprctl.log" "$mock/systemctl.log" "$mock/order" "$mock/out"; }

# finish_with INPUT: run the end prompt itself on a terminal with the given input steps.
finish_with() {
  reset_logs
  FINISH_INPUT=$1 timeout 20 "${run_env[@]}" python3 "$work/pty-runner.py" bash "$script" finish > "$mock/out" 2>&1
  finish_rc=$?
}

# window_with RC INPUT: left click on the badge, with demiarch update exiting RC.
window_with() {
  reset_logs
  printf '%s\n' "$1" > "$mock/demiarch.rc"
  FINISH_INPUT=$2 timeout 25 "${run_env[@]}" bash "$script" update < /dev/null > "$mock/out" 2>&1
  window_rc=$?
}

no_session_action() { [[ ! -s $mock/hyprctl.log && ! -s $mock/systemctl.log ]]; }
logged_out() { [[ $(cat "$mock/hyprctl.log" 2>/dev/null) == "dispatch hl.dsp.exit()" && ! -s $mock/systemctl.log ]]; }
rebooted() { [[ $(cat "$mock/systemctl.log" 2>/dev/null) == "reboot" && ! -s $mock/hyprctl.log ]]; }
prompt_shown() { grep -q 'exit    closes the update terminal' "$mock/out" && grep -q 'logout  logs out of the session' "$mock/out" && grep -q 'reboot  reboots the system' "$mock/out" && grep -q 'Type exit, logout or reboot:' "$mock/out"; }

finish_with ''
check "the end prompt describes exit, logout and reboot in plain words (#38)" \
  'prompt_shown && ! grep -q "Press Enter to close" "$mock/out" && ! grep -q "1) Exit" "$mock/out"'

finish_with 'exit\n'
check "exit closes the prompt: neither logout nor reboot" \
  '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with 'EXIT\n'
check "EXIT (upper case) closes the prompt" '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '  Exit  \n'
check "exit with leading and trailing spaces closes the prompt" '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with 'logout\n'
check "logout runs hyprctl dispatch \"hl.dsp.exit()\"" \
  '[[ $finish_rc -eq 0 ]] && logged_out'

finish_with ' LogOut \n'
check "logout in mixed case with spaces runs the logout command" '[[ $finish_rc -eq 0 ]] && logged_out'

finish_with 'reboot\n'
check "reboot runs systemctl reboot" \
  '[[ $finish_rc -eq 0 ]] && rebooted'

finish_with 'REBOOT\n'
check "REBOOT (upper case) runs systemctl reboot" '[[ $finish_rc -eq 0 ]] && rebooted'

finish_with '\n;;exit\n'
check "Enter alone asks again instead of closing, then exit closes" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Please type exit, logout or reboot" "$mock/out" && [[ $(grep -c "Type exit, logout or reboot:" "$mock/out") -eq 2 ]] && no_session_action'

finish_with 'maybe\n;;\n;;logout\n'
check "unrecognized text and Enter ask again, then logout runs" \
  '[[ $finish_rc -eq 0 ]] && [[ $(grep -c "Please type exit, logout or reboot" "$mock/out") -eq 2 ]] && logged_out'

finish_with '2\n;;3\n;;reboot\n'
check "the old numbers 2 and 3 are not commands any more: they ask again" \
  '[[ $finish_rc -eq 0 ]] && [[ $(grep -c "Please type exit, logout or reboot" "$mock/out") -eq 2 ]] && rebooted'

finish_with 'q\n;;exit\n'
check "q is not a command any more: it asks again, then exit closes" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Please type exit, logout or reboot" "$mock/out" && no_session_action'

finish_with '\x04'
check "Ctrl+D (end of input) ends the prompt cleanly without logout or reboot" \
  '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '\n;;\x04'
check "end of input after an empty Enter ends the prompt without looping" \
  '[[ $finish_rc -eq 0 ]] && no_session_action'

# Not a terminal: nothing is asked, nothing is done, and it does not wait for input.
reset_logs
timeout 5 "${run_env[@]}" bash "$script" finish < /dev/null > "$mock/out" 2>&1
nontty_rc=$?
check "non-TTY stdin with no input: returns at once, asks nothing, no logout or reboot" \
  '[[ $nontty_rc -eq 0 && ! -s $mock/out ]] && no_session_action'
reset_logs
printf 'reboot\nlogout\n' | timeout 5 "${run_env[@]}" bash "$script" finish > "$mock/out" 2>&1
nontty_rc=$?
check "non-TTY stdin with reboot and logout piped in: still no prompt, no logout or reboot" \
  '[[ $nontty_rc -eq 0 && ! -s $mock/out ]] && no_session_action'

# The update window itself, after demiarch update succeeds and after it fails.
for rc in 0 1; do
  if [[ $rc -eq 0 ]]; then outcome=succeeds; else outcome=fails; fi

  window_with "$rc" 'exit\n'
  check "update $outcome: the window shows the end prompt, and exit closes without logout or reboot" \
    '[[ $window_rc -eq 0 ]] && grep -qx "demiarch update" "$mock/order" && prompt_shown && no_session_action'

  window_with "$rc" '\n;;exit\n'
  check "update $outcome: Enter alone keeps the window open and asks again" \
    '[[ $window_rc -eq 0 ]] && grep -q "Please type exit, logout or reboot" "$mock/out" && no_session_action'

  window_with "$rc" 'logout\n'
  check "update $outcome: typing logout runs hyprctl dispatch \"hl.dsp.exit()\"" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && logged_out'

  window_with "$rc" 'reboot\n'
  check "update $outcome: typing reboot runs systemctl reboot" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && rebooted'

  window_with "$rc" '@eof'
  check "update $outcome: end of input exits without hanging, logout or reboot" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && no_session_action'
done

# A failed logout says so and still closes the prompt instead of asking again.
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "$MOCK/hyprctl.log"\nexit 1\n' > "$bin/hyprctl"
finish_with 'logout\n'
check "when hyprctl fails, logout reports it and the prompt still ends" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Could not log out" "$mock/out" && [[ $(grep -c "Type exit, logout or reboot:" "$mock/out") -eq 1 ]]'

# Colors (#38): logout in yellow and reboot in red on a terminal with color enabled, and no
# ANSI escapes at all with NO_COLOR=1. The pty makes stdout a terminal.
esc=$(printf '\033')
finish_color() {
  reset_logs
  FINISH_INPUT='exit
' timeout 20 "${run_env[@]}" "$@" python3 "$work/pty-runner.py" bash "$script" finish > "$mock/out" 2>&1
  finish_rc=$?
}
has_ansi() { grep -q "$esc\[" "$mock/out"; }

finish_color env -u NO_COLOR
check "with color on a terminal, logout is yellow and reboot is red, and exit is not colored (#38)" \
  '[[ $finish_rc -eq 0 ]] && grep -q "${esc}\[33mlogout${esc}\[0m  logs out of the session" "$mock/out" && grep -q "${esc}\[31mreboot${esc}\[0m  reboots the system" "$mock/out" && grep -q "^    exit    closes the update terminal" <(tr -d "\r" < "$mock/out") && ! grep -q "${esc}\[[0-9;]*mexit" "$mock/out"'

finish_color env -u NO_COLOR FINISH_INPUT='huh
;;exit
'
check "with color on a terminal, the reminder colors logout yellow and reboot red (#38)" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Please type exit, ${esc}\[33mlogout${esc}\[0m or ${esc}\[31mreboot${esc}\[0m, or close" "$mock/out"'

finish_color env NO_COLOR=1
check "NO_COLOR=1 on a terminal: the end prompt has no ANSI escapes (#38)" \
  '[[ $finish_rc -eq 0 ]] && prompt_shown && ! has_ansi'

finish_color env -u NO_COLOR NO_COLOR=1 FINISH_INPUT='huh
;;exit
'
check "NO_COLOR=1 on a terminal: the reminder has no ANSI escapes either (#38)" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Please type exit, logout or reboot" "$mock/out" && ! has_ansi'

# stdout not a terminal while stdin is: no colors even with color enabled. The prompt reads
# from a pseudo-terminal, but its output goes to a pipe.
reset_logs
timeout 20 "${run_env[@]}" env -u NO_COLOR python3 - bash "$script" finish > "$mock/out" 2>&1 <<'PY'
import os, pty, subprocess, sys, time
master, slave = pty.openpty()
p = subprocess.Popen(sys.argv[1:], stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
os.close(slave)
time.sleep(0.5)
os.write(master, b"huh\n")
time.sleep(0.5)
os.write(master, b"exit\n")
out, _ = p.communicate(timeout=10)
sys.stdout.buffer.write(out)
sys.exit(p.returncode)
PY
nontty_rc=$?
check "output that is not a terminal: the end prompt and its reminder have no ANSI escapes (#38)"   '[[ $nontty_rc -eq 0 ]] && grep -q "logout  logs out of the session" "$mock/out" && grep -q "Please type exit, logout or reboot" "$mock/out" && ! has_ansi'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
