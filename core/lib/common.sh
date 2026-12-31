# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch shared helpers. Every tool sources this file first:
#   source "$DEMIARCH_ROOT/lib/common.sh"
# ──────────────────────────────────────────────────────────────────────────────────────────────

# Where the toolbox lives. The demiarch command sets this before it runs a tool.
: "${DEMIARCH_ROOT:=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)}"
export DEMIARCH_ROOT

# HOME can be unset, as when the automatic update service runs as root (#619). Later scripts
# read $HOME (core/lib/packages.sh when it is loaded), so it is filled in here, once, with the
# home folder of the account running this, from the account database.
if [[ -z ${HOME:-} ]]; then
  HOME=$(getent passwd "$(id -u)" 2>/dev/null | cut -d: -f6) || HOME=''
  if [[ -n $HOME ]]; then export HOME; else unset HOME; fi
fi

demiarch_version() { tr -d '\n' < "$DEMIARCH_ROOT/VERSION" 2>/dev/null || echo unknown; }

# The release codename (core/CODENAME), trimmed; empty when the file is missing or empty.
demiarch_codename() {
  local name=''
  [[ -r $DEMIARCH_ROOT/CODENAME ]] && name=$(tr -d '\r' < "$DEMIARCH_ROOT/CODENAME" | tr '\n' ' ')
  name=${name#"${name%%[![:space:]]*}"}
  name=${name%"${name##*[![:space:]]}"}
  printf '%s' "$name"
}

# The pinned Arch Linux Archive snapshot date (core/SNAPSHOT), trimmed; empty when missing.
demiarch_snapshot() {
  local snap=''
  [[ -r $DEMIARCH_ROOT/SNAPSHOT ]] && snap=$(tr -d '\r' < "$DEMIARCH_ROOT/SNAPSHOT" | head -n 1)
  snap=${snap#"${snap%%[![:space:]]*}"}
  snap=${snap%"${snap##*[![:space:]]}"}
  printf '%s' "$snap"
}

# Colors only when talking to a real terminal, and never when NO_COLOR is set.
if [[ -t 1 && -z ${NO_COLOR:-} ]]; then
  C_BOLD=$'\033[1m'  C_DIM=$'\033[2m'   C_RESET=$'\033[0m'
  C_BLUE=$'\033[34m' C_YELLOW=$'\033[33m' C_RED=$'\033[31m' C_GREEN=$'\033[32m'
else
  # shellcheck disable=SC2034
  C_BOLD='' C_DIM='' C_RESET='' C_BLUE='' C_YELLOW='' C_RED='' C_GREEN=''
fi

log()  { printf '\n%s==>%s %s%s%s\n' "$C_BLUE$C_BOLD" "$C_RESET" "$C_BOLD" "$*" "$C_RESET"; }
ok()   { printf '%s✓%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '%swarning:%s %s\n' "$C_YELLOW$C_BOLD" "$C_RESET" "$*" >&2; }
die()  { printf '\n%serror:%s %s\n' "$C_RED$C_BOLD" "$C_RESET" "$*" >&2; exit 1; }

need_root() { [[ $EUID -eq 0 ]] || die "this needs root. Run it with: sudo demiarch ${DEMIARCH_TOOL:-<tool>}"; }

# Say plainly that a tool is planned but not written yet.
not_built_yet() {
  printf '%s%s%s is planned but not built yet.\n' "$C_BOLD" "$1" "$C_RESET"
  [[ -n ${2:-} ]] && printf '%s\n' "$2"
  return 2
}

# ask_yes_no "Question?": always ask yes or no on the terminal, default no. Without a terminal
# (an unattended run) the answer is no.
ask_yes_no() {
  local reply
  read -r -p "$1 [y/N] " reply </dev/tty || return 1
  [[ $reply == [yY] || $reply == [yY][eE][sS] ]]
}

# confirm "Question?": like ask_yes_no, but DEMIARCH_ASSUME_YES=1 answers yes. Never use this for
# AUR builds; those need their own explicit yes, see aur_warning in packages.sh.
confirm() {
  [[ -n ${DEMIARCH_ASSUME_YES:-} ]] && return 0
  ask_yes_no "$1"
}

# on_iso: true on the Arch live ISO, false on an installed system.
# arch-chroot into the new system still sees the ISO's /run, because arch-chroot bind-mounts
# it. That chroot is the new system, not the live ISO: its / is not the running init's root.
# demiarch install has to work there, and setup still has to refuse there.
on_iso() {
  [[ -d /run/archiso ]] || return 1
  [[ -r /proc/1/root/. ]] || return 0
  local live here
  live=$(stat -c '%d:%i' /proc/1/root/. 2>/dev/null) || return 0
  here=$(stat -c '%d:%i' / 2>/dev/null) || return 0
  [[ $here == "$live" ]]
}

# ─────────────────────────────────────────────────────────────────────────── one sudo prompt ──
# Everything root does in a run (pacman, systemctl, /etc, mkinitcpio, the toolbox) happens in ONE sudo
# call made after ONE password prompt. Nothing in the run asks sudo again: the Hyprland plugins are built
# as the account with no sudo at all (desktops/shared/hypr/plugins.sh), and AUR packages are built as the
# account and installed by root with pacman -U. Nothing is stored and no sudo rule is added: it is only
# sudo's own timestamp.
SUDO_KEEPALIVE_PID=''
sudo_session_stop() {
  [[ -n $SUDO_KEEPALIVE_PID ]] || return 0
  kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
  wait "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
  SUDO_KEEPALIVE_PID=''
}

# sudo_session_start TOOL: ask for the sudo password once and keep the timestamp fresh until this
# process ends (EXIT, INT, TERM, HUP) or, if it is killed hard, until the loop sees it is gone.
# sudo's timestamp belongs to one terminal AND one session (timestamp_type=tty), so the loop must run
# in this session with this controlling terminal: no setsid, no new pty, no subshell without a tty.
# (The first version used setsid; there sudo -n -v had no terminal, found no timestamp, failed
# once and ended the loop after the first minute.)
# Returns without doing anything when already root, on a dry run, or with DEMIARCH_NO_SUDO=1.
# Use sudo's askpass helper (-A) when there is no controlling terminal and SUDO_ASKPASS is set
# (for example when launched from the native GTK3 updater). Terminal/TTY/SSH runs keep bare sudo.
_sudo_use_askpass() {
  [[ ! -t 0 && -n ${SUDO_ASKPASS:-} ]]
}

# _sudo_preprompt SUDO_ARGS...: get the password from the graphical helper before starting
# sudo. Cancel or an empty answer never starts an authentication attempt, which PAM could
# count as a failed login. The password is held only in memory and passed through a FIFO.
_sudo_preprompt() {
  local _pre_pw='' _pre_dir='' _pre_holder='' _pre_rc=0 _pre_parent=$BASHPID
  if ! _pre_pw=$("$SUDO_ASKPASS" "[sudo] password for $(id -un):"); then
    printf 'error: authentication cancelled; nothing was changed\n' >&2
    return 1
  fi
  if [[ -z $_pre_pw ]]; then
    printf 'error: no password was provided; nothing was changed\n' >&2
    return 1
  fi
  _pre_dir=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-preauth.XXXXXX") || return 1
  if ! mkfifo -m 600 "$_pre_dir/password" || ! mkdir "$_pre_dir/first"; then
    rm -rf -- "$_pre_dir"
    return 1
  fi
  {
    printf '#!/usr/bin/env bash\nset -u\n'
    printf 'dir=%q\noriginal=%q\n' "$_pre_dir" "$SUDO_ASKPASS"
    cat <<'ASKPASS'
if rmdir -- "$dir/first" 2>/dev/null; then
  password=''
  IFS= read -r password < "$dir/password" || true
else
  password=$("$original" "$@") || exit 1
fi
[[ -n $password ]] || exit 1
printf '%s\n' "$password"
ASKPASS
  } > "$_pre_dir/askpass"
  chmod 700 "$_pre_dir/askpass"

  # The holder stops if its parent goes away, and does not keep the caller's pipes open.
  python3 -c '
import os, sys, time
path, parent = sys.argv[1], int(sys.argv[2])
data = sys.stdin.buffer.read()
while os.getppid() == parent:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        if not os.path.exists(path):
            sys.exit(0)
        time.sleep(0.05)
        continue
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    sys.exit(0)
' "$_pre_dir/password" "$_pre_parent" < <(printf '%s\n' "$_pre_pw") >/dev/null 2>&1 &
  _pre_holder=$!
  _pre_pw=''

  SUDO_ASKPASS="$_pre_dir/askpass" sudo -A "$@" || _pre_rc=$?
  kill "$_pre_holder" 2>/dev/null || true
  wait "$_pre_holder" 2>/dev/null || true
  rm -rf -- "$_pre_dir"
  return "$_pre_rc"
}

# _sudo_askpass_tool CMD...: preserve cached credentials and NOPASSWD by trying the command
# non-interactively first. bin/demiarch announces on stderr that it started, so a tool that
# already ran is never repeated. Only if it did not start, ask for the password.
_sudo_askpass_tool() {
  local _cache_dir _cache_rc=0
  _cache_dir=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-sudo.XXXXXX") || return 1
  python3 -c '
import os, secrets, signal, subprocess, sys

marker = sys.argv[1]
command = sys.argv[2:]  # env VAR=... /path/to/demiarch tool args...
token = ("demiarch-started-" + secrets.token_hex(16)).encode()
needle = b"\n" + token + b"\n"
command.insert(1, "DEMIARCH_SUDO_START_TOKEN=" + token.decode())
p = subprocess.Popen(["sudo", "-n", *command], stderr=subprocess.PIPE)

def forward(signum, _frame):
    try:
        p.send_signal(signum)
    except OSError:
        pass

for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, forward)

def output(data):
    view = memoryview(data)
    while view:
        view = view[os.write(2, view):]

started = False
buf = b""
while True:
    chunk = os.read(p.stderr.fileno(), 65536)
    if not chunk:
        break
    if started:
        output(chunk)
        continue
    buf += chunk
    index = buf.find(needle)
    if index >= 0:
        output(buf[:index])
        output(buf[index + len(needle):])
        buf = b""
        started = True

rc = p.wait()
if rc < 0:
    rc = 128 - rc
if started or rc <= 0 or rc >= 128:
    output(buf)
else:
    # Authentication was not available. Ask before trying sudo again.
    open(marker, "w").close()
sys.exit(rc)
' "$_cache_dir/required" "$@" || _cache_rc=$?
  if [[ -e $_cache_dir/required ]]; then
    rm -rf -- "$_cache_dir"
    _cache_rc=0
    _sudo_preprompt "$@" || _cache_rc=$?
  else
    rm -rf -- "$_cache_dir"
  fi
  return "$_cache_rc"
}

sudo_session_start() {
  [[ $EUID -ne 0 && -z ${DEMIARCH_DRY_RUN:-} && -z ${DEMIARCH_NO_SUDO:-} ]] || return 0
  command -v sudo >/dev/null || die "this needs root. Run it as root: demiarch $1"
  if _sudo_use_askpass; then
    sudo -n -v >/dev/null 2>&1 || _sudo_preprompt -v || die "sudo did not accept the password (authentication failed or was cancelled)"
  else
    sudo -v || die "sudo did not accept the password (demiarch $1 asks for it in a terminal; open one and run it there)"
  fi
  bash -c '
    secs=$1 parent=$2
    trap "kill \$nap 2>/dev/null; exit 0" TERM INT HUP
    while kill -0 "$parent" 2>/dev/null; do
      sleep "$secs" & nap=$!
      wait "$nap" 2>/dev/null
      sudo -n -v >/dev/null 2>&1 || exit 0
    done' demiarch-sudo-keepalive "${DEMIARCH_SUDO_KEEPALIVE_SECONDS:-60}" "$$" </dev/null >/dev/null 2>&1 &
  SUDO_KEEPALIVE_PID=$!
  trap 'sudo_session_stop' EXIT
  trap 'sudo_session_stop; exit 130' INT
  trap 'sudo_session_stop; exit 143' TERM
  trap 'sudo_session_stop; exit 129' HUP
}

# sudo_run_tool TOOL ARGS...: run demiarch TOOL ARGS... as root: one password prompt (sudo_session_start),
# one sudo call for the whole run, the timestamp kept fresh until it ends. Returns the tool's exit code.
sudo_run_tool() {
  local tool=$1 rc=0
  shift
  # sudo drops the environment. An update that already holds the shared update lock (the
  # automatic update, #390) passes that on, so the root run does not wait for its caller.
  local -a keep=()
  [[ ${DEMIARCH_UPDATE_LOCKED:-} != 1 ]] || keep=(DEMIARCH_UPDATE_LOCKED=1)
  if _sudo_use_askpass; then
    command -v sudo >/dev/null || die "this needs root. Run it as root: demiarch $tool"
    # Single sudo -A invocation guarantees at most one askpass prompt even without a TTY
    # when sudoers uses timestamp_type=tty.
    _sudo_askpass_tool env DEMIARCH_SUDO_SESSION=1 "${keep[@]}" "$DEMIARCH_ROOT/bin/demiarch" "$tool" "$@" || rc=$?
    return "$rc"
  fi
  sudo_session_start "$tool"
  sudo env DEMIARCH_SUDO_SESSION=1 "${keep[@]}" "$DEMIARCH_ROOT/bin/demiarch" "$tool" "$@" || rc=$?
  sudo_session_stop
  return "$rc"
}
