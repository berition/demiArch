#!/usr/bin/env bash
# demiarch update asks whether to go on before sudo asks for the password (demiArch #207).
# Runs the update tool on a fake machine with stubbed sudo, curl and git, on a pseudo-terminal
# when the run has to be interactive. No network, no real sudo.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

stubs=$work/stubs
mkdir -p "$stubs"
# sudo: record every call, and mark in the output where the password would be asked.
cat > "$stubs/sudo" <<'EOF'
#!/usr/bin/env bash
echo "sudo $*" >> "$FAKE/calls"
if [[ $1 == -v ]]; then echo "SUDO PASSWORD PROMPT"; exit 0; fi
[[ $1 == -n ]] && exit 0
exec "$@"
EOF
cat > "$stubs/curl" <<'EOF'
#!/usr/bin/env bash
echo "curl $*" >> "$FAKE/calls"
if [[ $* == *releases/latest* ]]; then printf '{"tag_name": "v9.9.9", "prerelease": false}\n'; exit 0; fi
exit 22
EOF
chmod +x "$stubs/sudo" "$stubs/curl"

fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE/root/etc/demiarch" "$FAKE/home"
  : > "$FAKE/calls"
  printf 'DEMIARCH_PROFILE=standard\nDEMIARCH_USER=alex\nDEMIARCH_REF=main\n' \
    > "$FAKE/root/etc/demiarch/state.conf"
  export FAKE
}


# pty ANSWER ARGS...: run "demiarch update ARGS" on a pseudo-terminal, typing ANSWER once the
# confirmation shows up (ANSWER may be empty to type nothing; ENTER presses Enter alone,
# EOF sends end of input). Output goes to $FAKE/out.
pty() {
  local answer=$1; shift
  python3 - "$answer" "$FAKE/out" "$stubs" "$repo" "$FAKE" "$@" <<'EOF'
import os, pty, select, sys, time
answer, out_path, stubs, repo, fake = sys.argv[1:6]
args = sys.argv[6:]
env = dict(os.environ, PATH=stubs + ":" + os.environ["PATH"], HOME=fake + "/home",
           DEMIARCH_DESTDIR=fake + "/root", DEMIARCH_TOOLBOX_DIR=repo, NO_COLOR="1",
           DEMIARCH_SUDO_KEEPALIVE_SECONDS="1", DEMIARCH_ALLOW_UNTRUSTED_ROOT="1")
env.pop("DEMIARCH_NO_SUDO", None)
pid, fd = pty.fork()
if pid == 0:
    os.execvpe(repo + "/bin/demiarch", ["demiarch", "update"] + args, env)
out = b""
sent = not answer
deadline = time.time() + 60
while time.time() < deadline:
    r, _, _ = select.select([fd], [], [], 0.2)
    if fd in r:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        out += data
    if not sent and b"Proceed with the update?" in out:
        time.sleep(0.2)
        if answer == "CTRL-C":
            os.write(fd, b"\x03")
        elif answer == "EOF":
            os.write(fd, b"\x04")  # end of input, as when the terminal is closed
        elif answer == "ENTER":
            os.write(fd, b"\n")
        else:
            os.write(fd, answer.encode() + b"\n")
        sent = True
_, status = os.waitpid(pid, 0)
open(out_path, "wb").write(out.replace(b"\r\n", b"\n"))
sys.exit(os.waitstatus_to_exitcode(status))
EOF
}

plain() {
  local rc=0
  local PLAIN_ARGS=(--no-sync --no-pacman --no-converge)
  env PATH="$stubs:$PATH" HOME="$FAKE/home" DEMIARCH_DESTDIR="$FAKE/root" \
    DEMIARCH_TOOLBOX_DIR="$repo" NO_COLOR=1 DEMIARCH_SUDO_KEEPALIVE_SECONDS=1 \
    DEMIARCH_ALLOW_UNTRUSTED_ROOT=1 "$@" \
    "$repo/bin/demiarch" update "${PLAIN_ARGS[@]}" > "$FAKE/out" 2>&1 < /dev/null || rc=$?
  return "$rc"
}

sudo_calls() { grep -c '^sudo' "$FAKE/calls" 2>/dev/null || true; }
out_has() { grep -q -- "$1" "$FAKE/out"; }
# before A B: A appears in the output before B.
before() {
  local a b
  a=$(grep -n -m1 -- "$1" "$FAKE/out" | cut -d: -f1)
  b=$(grep -n -m1 -- "$2" "$FAKE/out" | cut -d: -f1)
  [[ -n $a && -n $b && $a -lt $b ]]
}

decline_never_calls_sudo() {
  fresh_machine
  local rc=0
  pty n --no-sync --no-pacman --no-converge || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  out_has '^  Channel: ' || { cat "$FAKE/out"; return 1; }
  before '^  Channel: ' 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
  out_has 'stopped before asking for the sudo password' || { cat "$FAKE/out"; return 1; }
  [[ $(sudo_calls) == 0 ]] || { cat "$FAKE/calls" "$FAKE/out"; return 1; }
}

enter_defaults_to_yes() {
  fresh_machine
  pty ENTER --no-sync --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  out_has 'Proceed with the update? \[Y/n\]' || { cat "$FAKE/out"; return 1; }
  ! out_has 'stopped before asking for the sudo password' || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { cat "$FAKE/calls" "$FAKE/out"; return 1; }
}

upper_y_proceeds() {
  fresh_machine
  pty Y --no-sync --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { cat "$FAKE/calls" "$FAKE/out"; return 1; }
}

decline_variants_never_call_sudo() {
  local answer
  for answer in N no NO ' no '; do
    fresh_machine
    pty "$answer" --no-sync --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
    out_has 'stopped before asking for the sudo password' || { echo "$answer"; cat "$FAKE/out"; return 1; }
    [[ $(sudo_calls) == 0 ]] || { echo "$answer"; cat "$FAKE/calls"; return 1; }
  done
}

eof_aborts_cleanly() {
  fresh_machine
  local rc=0
  pty EOF --no-sync --no-pacman --no-converge || rc=$?
  (( rc == 0 )) || { cat "$FAKE/out"; return 1; }
  out_has 'stopped before asking for the sudo password' || { cat "$FAKE/out"; return 1; }
  [[ $(sudo_calls) == 0 ]] || { cat "$FAKE/calls" "$FAKE/out"; return 1; }
}

ctrl_c_never_calls_sudo() {
  fresh_machine
  local rc=0
  pty CTRL-C --no-sync --no-pacman --no-converge || rc=$?
  (( rc != 0 )) || { cat "$FAKE/out"; return 1; }
  out_has 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
  [[ $(sudo_calls) == 0 ]] || { cat "$FAKE/calls" "$FAKE/out"; return 1; }
}

confirm_then_sudo_after_info() {
  fresh_machine
  pty y --no-sync --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  before '^  Channel: ' 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
  before 'Proceed with the update?' 'SUDO PASSWORD PROMPT' || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { cat "$FAKE/calls"; return 1; }
  # The root half of the run does not ask again.
  [[ $(grep -c 'Proceed with the update?' "$FAKE/out") == 1 ]] || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^  Channel: ' "$FAKE/out") == 1 ]] || { cat "$FAKE/out"; return 1; }
}

yes_flag_skips_confirmation() {
  local flag
  for flag in --yes -y --noconfirm; do
    fresh_machine
    pty '' "$flag" --no-sync --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
    ! out_has 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
    [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { echo "$flag"; cat "$FAKE/calls"; return 1; }
  done
}

dry_run_never_asks_or_calls_sudo() {
  fresh_machine
  pty '' --dry-run --no-sync --no-pacman --no-converge || { cat "$FAKE/out"; return 1; }
  ! out_has 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
  [[ $(sudo_calls) == 0 ]] || { cat "$FAKE/calls"; return 1; }
}

noninteractive_goes_on_as_before() {
  fresh_machine
  plain || { cat "$FAKE/out"; return 1; }
  ! out_has 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
  [[ $(grep -c '^sudo -v$' "$FAKE/calls") == 1 ]] || { cat "$FAKE/calls" "$FAKE/out"; return 1; }
}

no_sudo_mode_never_asks() {
  fresh_machine
  plain DEMIARCH_NO_SUDO=1 || { cat "$FAKE/out"; return 1; }
  ! out_has 'Proceed with the update?' || { cat "$FAKE/out"; return 1; }
  [[ $(sudo_calls) == 0 ]]
}

check "declining the confirmation exits cleanly and never calls sudo (#207)" decline_never_calls_sudo
check "Enter alone defaults to yes and calls sudo once (#38)" enter_defaults_to_yes
check "Y proceeds and calls sudo once (#38)" upper_y_proceeds
check "N, no, NO and ' no ' decline and never call sudo (#38)" decline_variants_never_call_sudo
check "end of input at the confirmation aborts cleanly and never calls sudo (#38)" eof_aborts_cleanly
check "Ctrl+C at the confirmation never calls sudo (#207)" ctrl_c_never_calls_sudo
check "confirming shows the channel and build, asks, then calls sudo once (#207)" confirm_then_sudo_after_info
check "--yes, -y and --noconfirm skip the confirmation and still call sudo (#207)" yes_flag_skips_confirmation
check "--dry-run asks nothing and calls no sudo (#207)" dry_run_never_asks_or_calls_sudo
check "without a terminal the update goes on to sudo as before (#207)" noninteractive_goes_on_as_before
check "DEMIARCH_NO_SUDO runs ask nothing and call no sudo (#207)" no_sudo_mode_never_asks

echo "$passed passed, $failed failed"
(( failed == 0 ))
