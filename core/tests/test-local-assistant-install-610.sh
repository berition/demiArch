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
  [[ ! -e $HOME/.local/share/demiarch-assistant ]] || return 1
  [[ ! -e $HOME/.config/systemd/user/demiarch-ollama.service ]] || return 1
  [[ $(assistant_wanted) == no ]] || return 1
  grep -q '^remove ollama$' "$PACMAN_STUB_DB/log"
}
check "uninstall removes only what the assistant installed" uninstall_recorded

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

echo "$passed passed, $failed failed"
(( failed == 0 ))
