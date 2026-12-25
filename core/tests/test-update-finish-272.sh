#!/usr/bin/env bash
# shellcheck disable=SC2034  # finish_rc, window_rc and nontty_rc are read inside the eval checks
# shellcheck disable=SC2016  # the checks are eval strings, expanded when they run
# The update window's end prompt (demiArch #272): once demiarch update has finished, whether
# it succeeded or failed, the window offers Exit, Relog (log out) and Reboot instead of
# "Press Enter to close.". Exit is the safe default. Runs shared/waybar/updates.sh on a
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
while b"Choose [1] Exit:" not in out and time.time() < ready:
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
# No input at all: close the prompt with Enter once it has been shown.
if not os.environ.get("FINISH_INPUT"):
    os.write(fd, b"\n")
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

run_env=(env "PATH=$bin:$PATH" "XDG_CACHE_HOME=$work/cache" "XDG_RUNTIME_DIR=$work" "DEMIARCH_TOOLBOX_DIR=$tb" "DEMIARCH_STATE_FILE=$work/state.conf" "MOCK=$mock")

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
prompt_shown() { grep -q '1) Exit' "$mock/out" && grep -q '2) Relog (log out)' "$mock/out" && grep -q '3) Reboot' "$mock/out" && grep -q 'Choose \[1\] Exit:' "$mock/out"; }

finish_with ''
check "the end prompt lists Exit, Relog (log out) and Reboot, with Exit as the default" \
  'prompt_shown && ! grep -q "Press Enter to close" "$mock/out"'

finish_with '\n'
check "Enter chooses Exit: neither relog nor reboot, and the prompt ends cleanly" \
  '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '1\n'
check "1 chooses Exit" '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '2\n'
check "2 chooses Relog, which runs hyprctl dispatch \"hl.dsp.exit()\"" \
  '[[ $finish_rc -eq 0 ]] && logged_out'

finish_with 'relog\n'
check "typing relog chooses Relog" '[[ $finish_rc -eq 0 ]] && logged_out'

finish_with '3\n'
check "3 chooses Reboot, which runs systemctl reboot" \
  '[[ $finish_rc -eq 0 ]] && rebooted'

finish_with 'Reboot\n'
check "typing Reboot chooses Reboot" '[[ $finish_rc -eq 0 ]] && rebooted'

finish_with '\x1b'
check "Esc chooses Exit" '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with 'q'
check "q chooses Exit" '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '\x04'
check "Ctrl+D (end of input) chooses Exit" '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '\x1b[B;;\n'
check "an arrow key is ignored, and Enter afterwards still chooses Exit" \
  '[[ $finish_rc -eq 0 ]] && no_session_action'

finish_with '9\n;;\n'
check "an unknown answer asks again, and Enter afterwards chooses Exit" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Please choose 1 (Exit), 2 (Relog) or 3 (Reboot)." "$mock/out" && no_session_action'

finish_with '2\x7f\n'
check "backspace removes a typed 2, so Enter afterwards chooses Exit" \
  '[[ $finish_rc -eq 0 ]] && no_session_action'

# Not a terminal: nothing is asked, nothing is done, and it does not wait for input.
reset_logs
timeout 5 "${run_env[@]}" bash "$script" finish < /dev/null > "$mock/out" 2>&1
nontty_rc=$?
check "non-TTY stdin with no input: returns at once, asks nothing, no relog or reboot" \
  '[[ $nontty_rc -eq 0 && ! -s $mock/out ]] && no_session_action'
reset_logs
printf '3\n2\n' | timeout 5 "${run_env[@]}" bash "$script" finish > "$mock/out" 2>&1
nontty_rc=$?
check "non-TTY stdin with 3 and 2 piped in: still no prompt, no relog or reboot" \
  '[[ $nontty_rc -eq 0 && ! -s $mock/out ]] && no_session_action'

# The update window itself, after demiarch update succeeds and after it fails.
for rc in 0 1; do
  if [[ $rc -eq 0 ]]; then outcome=succeeds; else outcome=fails; fi

  window_with "$rc" '\n'
  check "update $outcome: the window shows the end prompt, and Enter exits without relog or reboot" \
    '[[ $window_rc -eq 0 ]] && grep -qx "demiarch update" "$mock/order" && prompt_shown && no_session_action'

  window_with "$rc" '2\n'
  check "update $outcome: choosing Relog runs hyprctl dispatch \"hl.dsp.exit()\"" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && logged_out'

  window_with "$rc" '3\n'
  check "update $outcome: choosing Reboot runs systemctl reboot" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && rebooted'

  window_with "$rc" '\x1b'
  check "update $outcome: Esc exits without relog or reboot" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && no_session_action'

  window_with "$rc" 'q'
  check "update $outcome: q exits without relog or reboot" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && no_session_action'

  window_with "$rc" '@eof'
  check "update $outcome: end of input exits without hanging, relog or reboot" \
    '[[ $window_rc -eq 0 ]] && prompt_shown && no_session_action'
done

# A failed relog says so and still closes the prompt instead of asking again.
printf '#!/bin/sh\nprintf "%%s\\n" "$*" >> "$MOCK/hyprctl.log"\nexit 1\n' > "$bin/hyprctl"
finish_with '2\n'
check "when hyprctl fails, Relog reports it and the prompt still ends" \
  '[[ $finish_rc -eq 0 ]] && grep -q "Could not log out" "$mock/out" && [[ $(grep -c "Choose \[1\] Exit:" "$mock/out") -eq 1 ]]'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
