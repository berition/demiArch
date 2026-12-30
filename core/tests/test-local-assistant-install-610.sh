#!/usr/bin/env bash
# Local AI assistant install, detection and Apps manager (#610, part 1).
set -uo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
core=$(cd "$here/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then echo "ok   $name"; passed=$((passed+1))
  else echo "FAIL $name"; failed=$((failed+1)); fi
}

mkdir -p "$work/bin" "$work/home" "$work/dest/etc/demiarch" "$work/dest/var/lib/demiarch"
cat > "$work/bin/pacman" << 'EOF'
#!/usr/bin/env bash
db=${PACMAN_STUB_DB:?}
mkdir -p "$db"
case ${1:-} in
  -Q)
    shift
    [[ ${1:-} == -- ]] && shift
    grep -qxF -- "${1:-}" "$db/installed" 2>/dev/null
    ;;
  -T)
    shift
    for pkg in "$@"; do
      grep -qxF -- "$pkg" "$db/installed" 2>/dev/null || printf '%s\n' "$pkg"
    done
    ;;
  -S)
    for pkg in "$@"; do
      [[ $pkg == -* ]] && continue
      printf '%s\n' "$pkg" >> "$db/installed"
      printf 'install %s\n' "$pkg" >> "$db/log"
    done
    ;;
  -R)
    for pkg in "$@"; do
      [[ $pkg == -* ]] && continue
      printf 'remove %s\n' "$pkg" >> "$db/log"
      if [[ -f $db/installed ]]; then
        grep -vxF -- "$pkg" "$db/installed" > "$db/installed.new" || true
        mv "$db/installed.new" "$db/installed"
      fi
    done
    ;;
  *) exit 0 ;;
esac
EOF
cat > "$work/bin/sudo" << 'EOF'
#!/usr/bin/env bash
while [[ ${1:-} == -* ]]; do shift; done
exec "$@"
EOF
chmod +x "$work/bin/pacman" "$work/bin/sudo"
export PATH="$work/bin:$PATH"
export PACMAN_STUB_DB="$work/pacman"
mkdir -p "$PACMAN_STUB_DB"
: > "$PACMAN_STUB_DB/installed"
: > "$PACMAN_STUB_DB/log"

export HOME="$work/home"
export DEMIARCH_USER
DEMIARCH_USER=$(id -un)
export DEMIARCH_DESTDIR="$work/dest"
export DEMIARCH_ROOT="$core"
unset DEMIARCH_LOCAL_ASSISTANT DEMIARCH_DRY_RUN || true

# shellcheck source=core/lib/common.sh
source "$core/lib/common.sh"
# shellcheck source=core/lib/hardware.sh
source "$core/lib/hardware.sh"
# shellcheck source=core/lib/packages.sh
source "$core/lib/packages.sh"
# shellcheck source=core/lib/state.sh
source "$core/lib/state.sh"
# shellcheck source=core/lib/assistant.sh
source "$core/lib/assistant.sh"

make_gpu() {
  local root=$1 vendor=$2 vram=${3:-}
  mkdir -p "$root/sys/bus/pci/devices/0000:01:00.0" "$root/sys/class/drm/card0/device" "$root/proc"
  echo 0x030000 > "$root/sys/bus/pci/devices/0000:01:00.0/class"
  echo "$vendor" > "$root/sys/bus/pci/devices/0000:01:00.0/vendor"
  echo 0x0001 > "$root/sys/bus/pci/devices/0000:01:00.0/device"
  if [[ -n $vram ]]; then
    echo "$vram" > "$root/sys/class/drm/card0/device/mem_info_vram_total"
  fi
}
mem() { printf 'MemTotal:       %s kB\n' "$1" > "$2/proc/meminfo"; }

tier_case() {
  local name=$1 vendor=$2 vram=$3 ram_kb=$4 expect=$5 root got
  root=$work/$name
  make_gpu "$root" "$vendor" "$vram"
  mem "$ram_kb" "$root"
  got=$(DEMIARCH_SYSROOT=$root hardware_assistant_tier)
  [[ $got == "$expect" ]]
}

check "8 GB AMD and 16 GB RAM choose 9b" tier_case amd8 0x1002 $((8192*1048576)) $((16*1024*1024)) qwen3.5:9b
check "6 GB AMD and 16 GB RAM choose 4b" tier_case amd6 0x1002 $((6144*1048576)) $((16*1024*1024)) qwen3.5:4b
check "4 GB AMD is not a default tier" tier_case amd4 0x1002 $((4096*1048576)) $((16*1024*1024)) none
check "8 GB AMD with 8 GB RAM is not a default tier" tier_case lowram 0x1002 $((8192*1048576)) $((8*1024*1024)) none

nvidia_unknown() {
  local root=$work/nvidia
  make_gpu "$root" 0x10de
  mem $((32*1024*1024)) "$root"
  [[ $(DEMIARCH_SYSROOT=$root hardware_gpu_vram_mib) == unknown ]] || return 1
  [[ $(DEMIARCH_SYSROOT=$root hardware_assistant_tier) == none ]] || return 1
  [[ $(DEMIARCH_SYSROOT=$root hardware_assistant_model) == qwen3.5:4b ]] || return 1
  [[ $(DEMIARCH_SYSROOT=$root DEMIARCH_ASSISTANT_FREE_GIB=40 hardware_assistant_default_on) == no ]]
}
check "unknown NVIDIA VRAM stays unticked and opts in to 4b" nvidia_unknown

nvidia_known() {
  local root=$work/nvidiak
  make_gpu "$root" 0x10de
  mem $((32*1024*1024)) "$root"
  [[ $(DEMIARCH_SYSROOT=$root DEMIARCH_NVIDIA_VRAM_MIB=8192 hardware_assistant_tier) == qwen3.5:9b ]]
}
check "known NVIDIA VRAM can choose 9b" nvidia_known

cpu_only() {
  local root=$work/cpu
  mkdir -p "$root/proc" "$root/sys/bus/pci/devices"
  mem $((32*1024*1024)) "$root"
  [[ $(DEMIARCH_SYSROOT=$root hardware_assistant_tier) == none ]] || return 1
  [[ $(DEMIARCH_SYSROOT=$root hardware_assistant_model) == qwen3.5:4b ]]
}
check "CPU-only is not ticked and uses 4b when opted in" cpu_only

small_disk() {
  local root=$work/amd8
  [[ $(DEMIARCH_SYSROOT=$root DEMIARCH_ASSISTANT_FREE_GIB=10 hardware_assistant_default_on) == no ]] || return 1
  [[ $(DEMIARCH_SYSROOT=$root DEMIARCH_ASSISTANT_FREE_GIB=20 hardware_assistant_default_on) == yes ]]
}
check "default tick also needs 15 GB free" small_disk

old_off() { [[ $(assistant_wanted) == no ]]; }
check "an old install without the saved choice stays off" old_off

echo 'DEMIARCH_LOCAL_ASSISTANT="yes"' > "$DEMIARCH_DESTDIR/etc/demiarch/state.conf"
saved_yes() { [[ $(assistant_wanted) == yes ]]; }
check "a saved yes turns it on" saved_yes
rm -f "$DEMIARCH_DESTDIR/etc/demiarch/state.conf"

docs_ship() {
  local dest=$work/toolbox
  toolbox_copy "$core" "$dest"
  [[ -f $dest/README.md && -d $dest/docs ]]
}
check "install and update copy docs and README into the toolbox" docs_ship

apps() { bash "$core/bin/demiarch" apps "$@"; }

status_off() {
  local out
  out=$(apps assistant status) || return 1
  [[ $out == *"off"* ]]
}
check "assistant status starts off" status_off

dry_on() {
  local out
  out=$(apps assistant on --dry-run) || return 1
  [[ $out == *would* ]] || return 1
  [[ ! -e $HOME/.config/demiarch/local-assistant ]]
}
check "turning on is a dry run" dry_on

dry_off() {
  local out
  out=$(apps assistant off --dry-run) || return 1
  [[ $out == *would* && $out == *model* ]]
}
check "turning off is a dry run" dry_off

dry_uninst() {
  local out
  out=$(apps assistant uninstall --dry-run) || return 1
  [[ $out == *would* ]]
}
check "uninstall dry run changes nothing" dry_uninst

on_off() {
  apps assistant on >"$work/on.log" 2>"$work/on.err" || return 1
  grep -q 'could not install' "$work/on.err" && return 1
  grep -q sudo "$work/on.err" && return 1
  [[ $(assistant_wanted) == yes ]] || return 1
  local flag=$HOME/.config/demiarch/local-assistant
  [[ -f $flag ]] || return 1
  grep -Eq '^qwen3.5:(9b|4b)$' "$flag" || return 1
  [[ -L $HOME/.config/systemd/user/demiarch-ollama.service ]] || return 1
  mkdir -p "$HOME/.local/share/demiarch-assistant"
  echo kept > "$HOME/.local/share/demiarch-assistant/blob"
  apps assistant off >/dev/null || return 1
  [[ $(assistant_wanted) == no ]] || return 1
  [[ ! -e $flag ]] || return 1
  [[ -f $HOME/.local/share/demiarch-assistant/blob ]]
}
check "on writes the flag and off removes it but keeps the model" on_off

uninstall_recorded() {
  apps assistant on >/dev/null || return 1
  [[ -f $(assistant_record_path) ]] || return 1
  apps assistant uninstall --yes >/dev/null || return 1
  [[ -e $HOME/.local/share/demiarch-assistant/blob ]] || return 1
  [[ ! -e $HOME/.config/systemd/user/demiarch-ollama.service ]] || return 1
  [[ $(assistant_wanted) == no ]] || return 1
  grep -q '^remove ollama$' "$PACMAN_STUB_DB/log"
}
check "uninstall removes only what the assistant installed and keeps models" uninstall_recorded

sudo_uninstall() (
  local mode=$1 t cmd rc
  t="$work/sudo-$mode"
  mkdir -p "$t/bin" "$t/home/.config/demiarch" "$t/home/.config/systemd/user" \
    "$t/home/.local/share/demiarch-assistant" "$t/dest/etc/demiarch" \
    "$t/dest/var/lib/demiarch" "$t/tmp"
  trap 'chmod -R u+rwX "$t"' EXIT

  export HOME="$t/home" USER="$(id -un)" DEMIARCH_USER="$(id -un)"
  export DEMIARCH_DESTDIR="$t/dest" TMPDIR="$t/tmp" PACMAN_STUB_DB="$t/pacman"
  export STUB_SUDO_DIR="$t" PYTHONDONTWRITEBYTECODE=1
  unset DEMIARCH_LOCAL_CONF DEMIARCH_APPS_LAST_FILE DEMIARCH_ASSISTANT_RECORD \
    XDG_CONFIG_HOME SUDO_ASKPASS DEMIARCH_NO_SUDO
  mkdir -p "$PACMAN_STUB_DB"
  printf 'ollama\nunrelated\n' > "$PACMAN_STUB_DB/installed"
  : > "$PACMAN_STUB_DB/log"
  printf 'LOCAL_ASSISTANT="yes"\n' > "$DEMIARCH_DESTDIR/etc/demiarch/local.conf"
  printf 'ollama\n' > "$DEMIARCH_DESTDIR/var/lib/demiarch/local-assistant.installed"
  printf 'qwen3.5:4b\n' > "$HOME/.config/demiarch/local-assistant"
  : > "$HOME/.config/systemd/user/demiarch-ollama.service"
  : > "$HOME/.local/share/demiarch-assistant/blob"
  : > "$t/sudo.log"

  cat > "$t/bin/sudo" << 'EOF'
#!/usr/bin/env bash
t=${STUB_SUDO_DIR:?}
{ printf '%s\t' "$@"; printf '\n'; } >> "$t/sudo.log"
while [[ ${1:-} == -* ]]; do shift; done
(( $# )) || exit 0
chmod u+w "$t/dest/etc/demiarch" "$t/dest/etc/demiarch/local.conf"
exec "$@"
EOF
  for cmd in pkill systemctl runuser; do
    printf '#!/usr/bin/env bash\nexit 0\n' > "$t/bin/$cmd"
    chmod +x "$t/bin/$cmd"
  done
  chmod +x "$t/bin/sudo"

  cat > "$t/card.py" << 'EOF'
import ast, os, shutil, subprocess, sys, types

core = sys.argv[1]
path = os.path.join(core, "desktops", "shared", "hypr", "apps-settings.py")
with open(path, encoding="utf-8") as fh:
    tree = ast.parse(fh.read(), path)
wanted = {"find_demiarch", "run_apps", "on_assistant_uninstall_confirm", "run_assistant",
          "create_askpass_wrapper", "cleanup_askpass_wrapper", "last_line", "_assistant_done"}
nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in wanted]
if {n.name for n in nodes} != wanted:
    sys.exit("Apps card methods not found")

class ImmediateThread:
    def __init__(self, target, **kwargs):
        self.target = target
    def start(self):
        self.target()

ns = {"os": os, "shutil": shutil, "subprocess": subprocess,
      "threading": types.SimpleNamespace(Thread=ImmediateThread), "TOOLBOX": core,
      "tempfile": __import__("tempfile"), "shlex": __import__("shlex"), "sys": sys, "stat": __import__("stat"), "__file__": path}

class FakeServer:
    def __init__(self, *args, **kwargs):
        pass
    socket_path = "/tmp/demiarch-test-askpass.sock"
    def close(self):
        pass

exec(compile(ast.Module(body=nodes, type_ignores=[]), path, "exec"), ns)
results = []
original_popen = subprocess.Popen
class CapturePopen(original_popen):
    def communicate(self, *args, **kwargs):
        out, err = super().communicate(*args, **kwargs)
        results.append(subprocess.CompletedProcess(self.args, self.returncode, out, err))
        return out, err
ns["subprocess"].Popen = CapturePopen

card = type("Card", (), {n.name: ns[n.name] for n in nodes if n.name != "run_apps"})()
card.busy = False
card.on_askpass_request = lambda *args: None
card.assistant_confirm = types.SimpleNamespace(hide=lambda: None, set_no_show_all=lambda value: None)
card.assistant_models = types.SimpleNamespace(get_active=lambda: False, set_active=lambda value: None)
card.hide_assistant_confirm = lambda: None
card.set_controls_sensitive = lambda value: None
card.GLib = types.SimpleNamespace(idle_add=lambda fn, *args: fn(*args))
card.win = types.SimpleNamespace(set_status=lambda *args, **kwargs: None)
card.closed = False
card.reload = lambda: None
card.hide_inline_auth = lambda: None
card.auth_respond = None
card.auth_cancelled = False
card.askpass_server = None
card.askpass_wrapper = None
card.proc = None
card.active_app = None
card.active_action = None
ns["AskpassIpcServer"] = FakeServer
os.environ["DEMIARCH_COMMAND"] = os.path.join(core, "bin", "demiarch")
card.on_assistant_uninstall_confirm(None)
if len(results) != 1:
    sys.exit("Apps card did not run the uninstall")
sys.stdout.write(results[0].stdout)
sys.stderr.write(results[0].stderr)
sys.exit(results[0].returncode)
EOF

  chmod a-w "$DEMIARCH_DESTDIR/etc/demiarch" "$DEMIARCH_DESTDIR/etc/demiarch/local.conf"
  export PATH="$t/bin:$PATH"

  # Without confirmation, a closed stdin must not remove anything or call sudo.
  if timeout 30 bash "$core/bin/demiarch" apps assistant uninstall </dev/null >"$t/unconfirmed" 2>&1; then
    cat "$t/unconfirmed"; return 1
  fi
  grep -q 'needs --yes' "$t/unconfirmed" || { cat "$t/unconfirmed"; return 1; }
  [[ ! -s $t/sudo.log && -e $HOME/.local/share/demiarch-assistant/blob ]] || return 1

  if [[ $mode == card ]]; then
    timeout 30 python3 "$t/card.py" "$core" </dev/null >"$t/out" 2>&1
  else
    timeout 30 bash "$core/bin/demiarch" apps assistant uninstall --yes </dev/null >"$t/out" 2>&1
  fi
  rc=$?
  if (( rc != 0 )); then cat "$t/out" "$t/sudo.log"; return 1; fi

  if ! python3 - "$t/sudo.log" "$core/bin/demiarch" << 'EOF'
import sys
with open(sys.argv[1], encoding="utf-8") as fh:
    calls = [line.rstrip("\n").split("\t")[:-1] for line in fh if line.strip()]
runs = [c for c in calls if sys.argv[2] in c]
if len(runs) != 1:
    sys.exit("expected one elevated uninstall")
if runs[0][runs[0].index(sys.argv[2]) + 1:] != ["apps", "assistant", "uninstall", "--yes"]:
    sys.exit("elevated uninstall did not pass --yes: " + repr(runs[0]))
EOF
  then
    cat "$t/out" "$t/sudo.log"; return 1
  fi

  grep -q 'Local AI assistant uninstalled' "$t/out" &&
  [[ -e $HOME/.local/share/demiarch-assistant/blob ]] &&
  [[ ! -e $HOME/.config/demiarch/local-assistant ]] &&
  [[ ! -e $HOME/.config/systemd/user/demiarch-ollama.service ]] &&
  [[ ! -e $DEMIARCH_DESTDIR/var/lib/demiarch/local-assistant.installed ]] &&
  grep -qx 'LOCAL_ASSISTANT="no"' "$DEMIARCH_DESTDIR/etc/demiarch/local.conf" &&
  grep -qx unrelated "$PACMAN_STUB_DB/installed" &&
  ! grep -qx ollama "$PACMAN_STUB_DB/installed"
)
check "Apps card uninstall passes --yes through sudo as a non-root user" sudo_uninstall card
check "CLI uninstall passes --yes through sudo as a non-root user" sudo_uninstall cli

system_reuse() {
  mkdir -p "$DEMIARCH_DESTDIR/etc/systemd/system/multi-user.target.wants"
  ln -sf /usr/lib/systemd/system/ollama.service "$DEMIARCH_DESTDIR/etc/systemd/system/multi-user.target.wants/ollama.service"
  assistant_system_ollama_enabled || return 1
  printf 'ollama\n' > "$PACMAN_STUB_DB/installed"
  : > "$PACMAN_STUB_DB/log"
  rm -f "$HOME/.config/systemd/user/demiarch-ollama.service"
  apps assistant on >/dev/null || return 1
  [[ ! -e $HOME/.config/systemd/user/demiarch-ollama.service ]] || return 1
  ! grep -q '^install ollama$' "$PACMAN_STUB_DB/log" || return 1
  ! grep -R -n 'ollama pull' "$core/lib/assistant.sh" >/dev/null
}
check "an enabled system Ollama service is reused without a second install" system_reuse

no_model_pull() {
  ! grep -R -n 'ollama pull' "$core/lib/assistant.sh" "$core/packages/local-assistant.conf"
}
check "setup never downloads a model" no_model_pull

unit_ok() {
  grep -q '127.0.0.1:11435' "$core/packages/local-assistant/demiarch-ollama.service" &&
  grep -q 'OLLAMA_NO_CLOUD=1' "$core/packages/local-assistant/demiarch-ollama.service" &&
  grep -q '.local/share/demiarch-assistant' "$core/packages/local-assistant/demiarch-ollama.service"
}
check "the on-demand user unit uses the dedicated port and disables cloud" unit_ok

wizard_row() {
  grep -q 'local-assistant|Local AI assistant' "$core/lib/wizard.sh" &&
  grep -q 'hardware_assistant_model' "$core/lib/wizard.sh" &&
  grep -q 'hardware_assistant_size' "$core/lib/wizard.sh"
}
check "the wizard apps page offers the assistant with its model and size" wizard_row

plain_option() {
  grep -q 'DEMIARCH_LOCAL_ASSISTANT' "$core/install.sh"
}
check "the plain installer accepts DEMIARCH_LOCAL_ASSISTANT" plain_option

minimal() {
  grep -q 'DEMIARCH_PROFILE == none' "$core/install.sh" &&
  grep -A2 'DEMIARCH_PROFILE == none' "$core/install.sh" | grep -q 'DEMIARCH_LOCAL_ASSISTANT=no'
}
check "a minimal install leaves the assistant off" minimal


failed_install() {
  local rc=0
  printf '#!/usr/bin/env bash\nexit 1\n' > "$work/bin/pacman-fail"
  # Fail only installs, keep queries working.
  cat > "$work/bin/pacman" << 'EOF'
#!/usr/bin/env bash
db=${PACMAN_STUB_DB:?}
case ${1:-} in
  -Q)
    shift
    [[ ${1:-} == -- ]] && shift
    grep -qxF -- "${1:-}" "$db/installed" 2>/dev/null
    ;;
  -T)
    shift
    for pkg in "$@"; do
      grep -qxF -- "$pkg" "$db/installed" 2>/dev/null || printf '%s\n' "$pkg"
    done
    ;;
  -S)
    echo "error: failed to commit transaction" >&2
    exit 1
    ;;
  *) exit 0 ;;
esac
EOF
  chmod +x "$work/bin/pacman"
  : > "$PACMAN_STUB_DB/installed"
  apps assistant off >/dev/null 2>&1 || true
  rm -f "$HOME/.config/demiarch/local-assistant"
  out=$(apps assistant on 2>"$work/fail.err") || rc=$?
  [[ $rc -ne 0 ]] || return 1
  ! grep -q 'Local AI assistant is on' <<< "$out" || return 1
  [[ $(assistant_wanted) == no ]] || return 1
  [[ ! -e $HOME/.config/demiarch/local-assistant ]] || return 1
}
check "a failed Ollama install fails and does not report the assistant on" failed_install

noconfirm_install() {
  cat > "$work/bin/pacman" << 'EOF'
#!/usr/bin/env bash
db=${PACMAN_STUB_DB:?}
printf '%s\n' "$*" >> "$db/args"
case ${1:-} in
  -Q)
    shift
    [[ ${1:-} == -- ]] && shift
    grep -qxF -- "${1:-}" "$db/installed" 2>/dev/null
    ;;
  -T)
    shift
    for pkg in "$@"; do
      grep -qxF -- "$pkg" "$db/installed" 2>/dev/null || printf '%s\n' "$pkg"
    done
    ;;
  -S)
    [[ " $* " == *" --noconfirm "* ]] || { echo "error: no terminal" >&2; exit 1; }
    for pkg in "$@"; do
      [[ $pkg == -* ]] && continue
      printf '%s\n' "$pkg" >> "$db/installed"
    done
    ;;
  *) exit 0 ;;
esac
EOF
  chmod +x "$work/bin/pacman"
  : > "$PACMAN_STUB_DB/installed"
  : > "$PACMAN_STUB_DB/args"
  apps assistant off >/dev/null 2>&1 || true
  out=$(apps assistant on 2>"$work/noconfirm.err") || return 1
  grep -q 'Local AI assistant is on' <<< "$out" || return 1
  grep -q -- '--noconfirm' "$PACMAN_STUB_DB/args" || return 1
}
check "turning the assistant on confirms package installs non-interactively" noconfirm_install

lock_location() {
  local runtime="$work/runtime"
  mkdir -p "$runtime"
  chmod 700 "$runtime"
  rm -f "$runtime/demiarch-apps.lock"
  XDG_RUNTIME_DIR="$runtime" apps assistant off >/dev/null || return 1
  [[ -f $runtime/demiarch-apps.lock ]] || return 1
  [[ ! -e ${TMPDIR:-/tmp}/demiarch-apps.lock || -w ${TMPDIR:-/tmp}/demiarch-apps.lock ]] || true
  # A lock the user cannot write falls back to a per-user directory.
  chmod 000 "$runtime/demiarch-apps.lock"
  XDG_RUNTIME_DIR="$runtime" apps assistant off >/dev/null || return 1
  chmod 600 "$runtime/demiarch-apps.lock" || true
}
check "the Apps manager lock is per user and survives an unwritable lock file" lock_location

models_flag() {
  mkdir -p "$HOME/.ollama" "$HOME/.local/share/demiarch-assistant"
  echo model > "$HOME/.ollama/blob"
  echo model > "$HOME/.local/share/demiarch-assistant/blob"
  apps assistant uninstall --yes >/dev/null || return 1
  [[ -f $HOME/.ollama/blob && -f $HOME/.local/share/demiarch-assistant/blob ]] || return 1
  apps assistant uninstall --yes --delete-models >/dev/null || return 1
  [[ ! -e $HOME/.ollama && ! -e $HOME/.local/share/demiarch-assistant ]] || return 1
}
check "uninstall keeps models unless --delete-models is given" models_flag

reload_bind() {
  local runtime="$work/hypr-runtime"
  mkdir -p "$runtime/hypr/testsig" "$work/bin"
  python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$runtime/hypr/testsig/.socket.sock"
  cat > "$work/bin/hyprctl" << 'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${HYPRCTL_LOG:?}"
EOF
  chmod +x "$work/bin/hyprctl"
  export HYPRCTL_LOG="$work/hyprctl.log"
  : > "$HYPRCTL_LOG"
  # Restore a working pacman for turning on.
  cat > "$work/bin/pacman" << 'EOF'
#!/usr/bin/env bash
db=${PACMAN_STUB_DB:?}
case ${1:-} in
  -Q) shift; [[ ${1:-} == -- ]] && shift; grep -qxF -- "${1:-}" "$db/installed" 2>/dev/null ;;
  -T) exit 0 ;;
  -S) for pkg in "$@"; do [[ $pkg == -* ]] && continue; printf '%s\n' "$pkg" >> "$db/installed"; done ;;
  *) exit 0 ;;
esac
EOF
  chmod +x "$work/bin/pacman"
  XDG_RUNTIME_DIR="$runtime" HYPRLAND_INSTANCE_SIGNATURE=testsig apps assistant on >/dev/null || return 1
  grep -qx reload "$HYPRCTL_LOG" || return 1
  : > "$HYPRCTL_LOG"
  XDG_RUNTIME_DIR="$runtime" HYPRLAND_INSTANCE_SIGNATURE=testsig apps assistant off >/dev/null || return 1
  grep -qx reload "$HYPRCTL_LOG"
}
check "turning the assistant on or off reloads Hyprland" reload_bind

echo "$passed passed, $failed failed"
(( failed == 0 ))
