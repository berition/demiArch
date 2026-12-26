#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the Hyprland session launcher, /usr/local/bin/demiarch-session (demiArch #233): its
# output goes to the journal, or to a log file when the journal cannot be reached, instead of
# the login terminal, and Hyprland's exit status is kept. Also checks that converge writes the
# launcher and its desktop entry, and updates an older launcher. No root, no real Hyprland:
# converge runs on a fake machine (DEMIARCH_DESTDIR), and the launcher runs on a pseudo
# terminal with stub Hyprland and systemd-cat programs.
#
#   core/tests/test-session-log-233.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DRY_RUN DEMIARCH_PROFILE \
  DEMIARCH_USER DEMIARCH_REF DEMIARCH_REPO_URL XDG_STATE_HOME

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
fixtures=$tests_directory/fixtures
work=$(mktemp -d)
trap 'chmod -R u+w "$work" 2>/dev/null; rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# shellcheck source=core/lib/common.sh
source "$repo/lib/common.sh"
# shellcheck source=core/lib/state.sh
source "$repo/lib/state.sh"

# ───────────────────────────────────────────────────────────────────────── converge on a fake ──
stubs=$work/stubs
mkdir -p "$stubs"
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }
stub pacman 'case $1 in
  -T) shift; for p in "$@"; do grep -qx -- "$p" "$FAKE/installed" || echo "$p"; done; exit 0 ;;
  -S) for p in "$@"; do [[ $p == -* ]] || echo "$p" >> "$FAKE/installed"; done ;;
esac'
stub systemctl 'case $1 in
  is-enabled) grep -qx -- "$2" "$FAKE/enabled" && echo enabled || echo disabled ;;
  enable) echo "$2" >> "$FAKE/enabled" ;;
esac'
stub uname 'echo 6.12.1-arch1-1'
stub getent '[[ $1 == passwd ]] || exit 2
if [[ -n ${2:-} ]]; then grep "^$2:" "$FAKE/passwd"; else cat "$FAKE/passwd"; fi'
stub curl 'exit 22'
stub sudo '[[ $1 == -n ]] && shift
exec "$@"'
stub id '[[ $1 == -gn ]] && { echo users; exit 0; }; exec /usr/bin/id "$@"'

fresh_machine() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE"/{root,home/alex,lib} "$FAKE/root/usr/lib/modules/6.12.1-arch1-1" "$FAKE/root/etc"
  : > "$FAKE/installed"; : > "$FAKE/enabled"
  cp "$fixtures/pacman-default.conf" "$FAKE/root/etc/pacman.conf"
  printf 'alex:x:1000:1000::%s:/bin/bash\n' "$FAKE/home/alex" > "$FAKE/passwd"
  TOOLBOX=$FAKE/lib/demiarch
  toolbox_copy "$repo" "$TOOLBOX"
  DEMIARCH_STATE_FILE=$FAKE/root/etc/demiarch/state.conf state_set \
    DEMIARCH_PROFILE=floating DEMIARCH_USER=alex DEMIARCH_REF=main
  export FAKE TOOLBOX
}

run_converge() {
  env PATH="$stubs:$PATH" HOME="$FAKE/home/alex" USER=alex \
    DEMIARCH_DESTDIR="$FAKE/root" DEMIARCH_TOOLBOX_DIR="$TOOLBOX" DEMIARCH_NO_SUDO=1 \
    DEMIARCH_AUR_RPC="file://$work/no-aur" DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" \
    DEMIARCH_SYSROOT="$fixtures/amd-laptop/root" DEMIARCH_VIRT=none NO_COLOR=1 \
    "$TOOLBOX/bin/demiarch" converge > "$FAKE/out" 2>&1 < /dev/null
}

launcher=$work/demiarch-session
desktop=$work/demiarch-hyprland.desktop

converge_installs_launcher() {
  fresh_machine
  run_converge || { cat "$FAKE/out"; return 1; }
  [[ -x $FAKE/root/usr/local/bin/demiarch-session ]] || return 1
  grep -q 'systemd-cat -t demiarch-hyprland' "$FAKE/root/usr/local/bin/demiarch-session" || return 1
  grep -qx 'Exec=/usr/local/bin/demiarch-session' \
    "$FAKE/root/usr/share/wayland-sessions/demiarch-hyprland.desktop" || return 1
  cp "$FAKE/root/usr/local/bin/demiarch-session" "$launcher"
  cp "$FAKE/root/usr/share/wayland-sessions/demiarch-hyprland.desktop" "$desktop"
}

converge_updates_old_launcher() {
  fresh_machine
  mkdir -p "$FAKE/root/usr/local/bin" "$FAKE/root/usr/share/wayland-sessions"
  printf '#!/bin/bash\n# old launcher\nexec /usr/bin/Hyprland\n' \
    > "$FAKE/root/usr/local/bin/demiarch-session"
  chmod 755 "$FAKE/root/usr/local/bin/demiarch-session"
  run_converge || { cat "$FAKE/out"; return 1; }
  cmp -s "$FAKE/root/usr/local/bin/demiarch-session" "$launcher" || return 1
  [[ -x $FAKE/root/usr/local/bin/demiarch-session ]] || return 1
  # The replaced launcher is kept as a backup.
  grep -rqs '# old launcher' "$FAKE/root/var/lib/demiarch/backups" || return 1
  # A second run leaves it alone.
  run_converge || return 1
  cmp -s "$FAKE/root/usr/local/bin/demiarch-session" "$launcher"
}

check "converge writes the session launcher and the desktop entry that starts it" \
  converge_installs_launcher
check "converge replaces an older session launcher and backs it up" converge_updates_old_launcher

# ─────────────────────────────────────────────────────────────────────────── running a session ──
# Stub programs stand in for Hyprland: they print the logout noise on both streams, report
# their process id and whether standard input is still a terminal, then exit with $FAKE_RC.
bin=$work/bin
mkdir -p "$bin"
cat > "$bin/Hyprland" <<'EOF'
#!/bin/bash
echo "hyprland stdout pid $$"
echo "stdin tty: $(tty || true)"
echo "arg: ${1:-none}"
echo "XKBCOMP: Could not resolve keysym" >&2
echo "(EE) could not connect to wayland server" >&2
exit "${FAKE_RC:-0}"
EOF
cp "$bin/Hyprland" "$bin/start-hyprland"
chmod +x "$bin/Hyprland" "$bin/start-hyprland"

# systemd-cat stub: records its tag and copies standard input to $JOURNAL.
jstubs=$work/jstubs
mkdir -p "$jstubs"
cat > "$jstubs/systemd-cat" <<'EOF'
#!/bin/bash
if [[ ${FAKE_JOURNAL_DOWN:-} ]]; then echo "Failed to create stream fd: No such file or directory" >&2; exit 1; fi
echo "tag: $*" >> "$JOURNAL"
cat >> "$JOURNAL"
EOF
chmod +x "$jstubs/systemd-cat"

# session NAME MODE: run the launcher on a pseudo terminal. MODE is journal, down (systemd-cat
# installed but no journal) or none (no systemd-cat). The terminal output goes to $work/NAME.tty.
session() {
  local name=$1 mode=$2 rc=0 path="$bin:/usr/bin:/bin" home=$work/home-$1
  mkdir -p "$home"
  case $mode in
    journal|down) path="$jstubs:$path" ;;
    none) path="$bin:$work/noj" ;;
  esac
  JOURNAL=$work/$name.journal
  export JOURNAL
  rm -f "$JOURNAL"
  local launcher_copy=$work/$name-session
  sed -e "s|/usr/bin/start-hyprland|$bin/start-hyprland|g" -e "s|/usr/bin/Hyprland|$bin/Hyprland|g" \
    "$launcher" > "$launcher_copy"
  chmod +x "$launcher_copy"
  env PATH="$path" HOME="$home" FAKE_RC="${FAKE_RC:-0}" \
    FAKE_JOURNAL_DOWN="$([[ $mode == down ]] && echo 1)" \
    script -qefc "$launcher_copy ${SESSION_ARG:-}" /dev/null > "$work/$name.tty" < /dev/null || rc=$?
  return "$rc"
}

tty_clean() { ! grep -q 'xkbcomp\|could not connect to wayland server\|hyprland stdout\|Failed to create stream' "$work/$1.tty"; }

journal_gets_output() {
  local rc=0
  session journal journal || rc=$?
  (( rc == 0 )) || return 1
  tty_clean journal || { cat -A "$work/journal.tty"; return 1; }
  grep -qx 'tag: -t demiarch-hyprland' "$work/journal.journal" || return 1
  grep -q 'hyprland stdout' "$work/journal.journal" || return 1
  grep -q 'XKBCOMP' "$work/journal.journal" || return 1
  grep -q '(EE) could not connect to wayland server' "$work/journal.journal"
}

journal_keeps_exit_status() {
  local rc=0
  FAKE_RC=7 session journal-rc journal || rc=$?
  (( rc == 7 )) || return 1
  tty_clean journal-rc
}

journal_keeps_pid_stdin_and_args() {
  SESSION_ARG=--flag session journal-pid journal || return 1
  local pid
  pid=$(sed -n 's/.*hyprland stdout pid \([0-9]*\).*/\1/p' "$work/journal-pid.journal" | head -n 1)
  [[ -n $pid ]] || return 1
  grep -q 'stdin tty: /dev/pts/' "$work/journal-pid.journal" || return 1
  grep -q 'arg: --flag' "$work/journal-pid.journal"
}

fallback_when_journal_is_down() {
  local rc=0 log=$work/home-down/.local/state/demiarch/session.log
  FAKE_RC=3 session down down || rc=$?
  (( rc == 3 )) || return 1
  tty_clean down || { cat -A "$work/down.tty"; return 1; }
  grep -q 'XKBCOMP' "$log" || return 1
  grep -q '(EE) could not connect to wayland server' "$log" || return 1
  grep -q 'hyprland stdout' "$log"
}

fallback_without_systemd_cat() {
  # PATH without systemd-cat: only the stub folder and a folder of the basic tools.
  mkdir -p "$work/noj"
  local tool
  for tool in bash env mkdir cat tty sed grep script; do ln -sf "$(command -v "$tool")" "$work/noj/$tool"; done
  local rc=0 state=$work/xdg-state
  XDG_STATE_HOME=$state session nojournal none || rc=$?
  (( rc == 0 )) || return 1
  tty_clean nojournal || { cat -A "$work/nojournal.tty"; return 1; }
  grep -q 'could not connect to wayland server' "$state/demiarch/session.log"
}

fallback_appends() {
  local log=$work/home-down/.local/state/demiarch/session.log before
  before=$(grep -c 'hyprland stdout' "$log")
  session down down || return 1
  (( $(grep -c 'hyprland stdout' "$log") == before + 1 ))
}

check "journal: logout noise goes to systemd-cat, not the terminal" journal_gets_output
check "journal: Hyprland's exit status is kept" journal_keeps_exit_status
check "journal: standard input stays on the terminal and arguments are passed on" \
  journal_keeps_pid_stdin_and_args
check "fallback: no journal, output goes to ~/.local/state/demiarch/session.log, status kept" \
  fallback_when_journal_is_down
check "fallback: without systemd-cat, output goes to XDG_STATE_HOME/demiarch/session.log" \
  fallback_without_systemd_cat
check "fallback: the log file is appended to, not replaced" fallback_appends

echo "$passed passed, $failed failed"
(( failed == 0 ))
