#!/usr/bin/env bash
# demiarch update asks for a restart for a kernel change only when the kernel that is running
# changed (demiArch #393). An update or a fresh install of another installed kernel, such as
# the linux-lts fallback, does not. Runs core/tools/update on a fake machine with stubbed
# pacman, uname, sudo and systemctl. No root, no network.
# The stub bodies are code, kept literal on purpose.
# shellcheck disable=SC2016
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
stub() { printf '#!/usr/bin/env bash\n%s\n' "$2" > "$stubs/$1"; chmod +x "$stubs/$1"; }

# pacman: installed packages and versions in $FAKE/versions; the upgrade swaps in
# $FAKE/versions.after. -Qoq answers from $FAKE/owners ("PATH PACKAGE" lines).
stub pacman '
echo "pacman $*" >> "$FAKE/calls"
case $1 in
  -T) shift; exit 0 ;;
  -Syu|-Syuu|-Su|-Suu)
      [[ -f $FAKE/versions.after ]] && cp "$FAKE/versions.after" "$FAKE/versions"
      if [[ -n ${FAKE_REMOVE_MODULES:-} ]]; then rm -rf "$FAKE/root/usr/lib/modules/$FAKE_REMOVE_MODULES"; fi
      exit 0 ;;
  -Q) cat "$FAKE/versions" 2>/dev/null ;;
  -Qoq) awk -v p="$2" '"'"'$1 == p { print $2 }'"'"' "$FAKE/owners" 2>/dev/null ;;
esac'
stub uname 'if [[ ${1:-} == -m ]]; then echo x86_64; else echo "${FAKE_KERNEL:-6.12.1-arch1-1}"; fi'
stub systemctl 'echo "systemctl $*" >> "$FAKE/calls"; exit 0'
stub snapper 'exit 0'
stub sudo '[[ $1 == -n ]] && shift; exec "$@"'
stub getent 'exit 2'

# fresh KERNEL RELEASE [PKGBASE]: a fake machine booted into RELEASE. PKGBASE, when given, is
# written to the modules folder's pkgbase file.
fresh() {
  FAKE=$work/machine.$RANDOM$RANDOM
  mkdir -p "$FAKE/root/usr/lib/modules/$2" "$FAKE/root/etc" "$FAKE/home"
  [[ -z ${3:-} ]] || echo "$3" > "$FAKE/root/usr/lib/modules/$2/pkgbase"
  : > "$FAKE/calls"; : > "$FAKE/owners"
  export FAKE
  export FAKE_KERNEL=$2
  unset FAKE_REMOVE_MODULES
}

# versions FILE LINES...
versions() { local f=$1; shift; printf '%s\n' "$@" > "$FAKE/$f"; }

update() {
  env PATH="$stubs:$PATH" HOME="$FAKE/home" DEMIARCH_ROOT="$repo" DEMIARCH_DESTDIR="$FAKE/root" \
    DEMIARCH_MODULES_DIR="$FAKE/root/usr/lib/modules" DEMIARCH_NO_SUDO=1 DEMIARCH_STATE_FILE="$FAKE/state.conf" \
    DEMIARCH_VIRT=none NO_COLOR=1 bash "$repo/tools/update" --no-sync --no-converge --yes \
    > "$FAKE/out" 2>&1 < /dev/null
}
out_has() { grep -q -- "$1" "$FAKE/out"; }
no_restart() { update; out_has 'no restart or log out needed' && ! out_has 'RESTART REQUIRED'; }
restart_for() { update; out_has 'RESTART REQUIRED' && out_has "$1"; }
show() { sed 's/^/    /' "$FAKE/out"; }

# ── booted into linux ──────────────────────────────────────────────────────────────────────
lts_updated_on_linux() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1' 'systemd 258-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1' 'systemd 258-1'
  no_restart || { show; return 1; }
}
check "booted into linux: linux-lts updated -> no restart" lts_updated_on_linux

lts_installed_on_linux() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'systemd 258-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1' 'systemd 258-1'
  no_restart || { show; return 1; }
}
check "booted into linux: linux-lts newly installed -> no restart" lts_installed_on_linux

linux_updated_on_linux() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-lts 6.6.60-1'
  export FAKE_REMOVE_MODULES=6.12.1-arch1-1
  restart_for 'the running kernel (6.12.1-arch1-1) is no longer installed' || { show; return 1; }
}
check "booted into linux: linux updated -> restart" linux_updated_on_linux

linux_updated_modules_kept() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1'
  versions versions.after 'linux 6.12.1.arch1-2'
  restart_for 'kernel linux 6.12.1.arch1-1 -> 6.12.1.arch1-2' || { show; return 1; }
}
check "booted into linux: linux package changed, modules folder kept -> restart" linux_updated_modules_kept

# ── booted into linux-lts ──────────────────────────────────────────────────────────────────
linux_updated_on_lts() {
  fresh linux-lts 6.6.60-1-lts linux-lts
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-lts 6.6.60-1'
  no_restart || { show; return 1; }
}
check "booted into linux-lts: linux updated -> no restart" linux_updated_on_lts

lts_updated_on_lts() {
  fresh linux-lts 6.6.60-1-lts linux-lts
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1'
  export FAKE_REMOVE_MODULES=6.6.60-1-lts
  mkdir -p "$FAKE/root/usr/lib/modules/6.6.61-1-lts"
  restart_for 'RESTART REQUIRED' || { show; return 1; }
  out_has 'kernel linux-lts' || out_has 'the running kernel (6.6.60-1-lts) is no longer installed'
}
check "booted into linux-lts: linux-lts updated -> restart" lts_updated_on_lts

# ── booted into linux-zen ──────────────────────────────────────────────────────────────────
others_updated_on_zen() {
  fresh linux-zen 6.12.1-zen1-1-zen linux-zen
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1' 'linux-zen 6.12.1.zen1-1'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-lts 6.6.61-1' 'linux-zen 6.12.1.zen1-1'
  no_restart || { show; return 1; }
}
check "booted into linux-zen: linux and linux-lts updated -> no restart" others_updated_on_zen

zen_updated_on_zen() {
  fresh linux-zen 6.12.1-zen1-1-zen linux-zen
  versions versions 'linux 6.12.1.arch1-1' 'linux-zen 6.12.1.zen1-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-zen 6.12.2.zen1-1'
  restart_for 'kernel linux-zen' || { show; return 1; }
}
check "booted into linux-zen: linux-zen updated -> restart" zen_updated_on_zen

# ── custom kernel named by pkgbase ─────────────────────────────────────────────────────────
linux_updated_on_cachyos() {
  fresh linux-cachyos 6.12.1-2-cachyos linux-cachyos
  versions versions 'linux 6.12.1.arch1-1' 'linux-cachyos 6.12.1-2'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-cachyos 6.12.1-2'
  no_restart || { show; return 1; }
}
check "booted into linux-cachyos (pkgbase): linux updated -> no restart" linux_updated_on_cachyos

cachyos_updated() {
  fresh linux-cachyos 6.12.1-2-cachyos linux-cachyos
  versions versions 'linux 6.12.1.arch1-1' 'linux-cachyos 6.12.1-2'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-cachyos 6.12.2-1'
  restart_for 'kernel linux-cachyos 6.12.1-2 -> 6.12.2-1' || { show; return 1; }
}
check "booted into linux-cachyos (pkgbase): linux-cachyos updated -> restart" cachyos_updated

# ── the running kernel's modules folder is gone after the upgrade ───────────────────────────
modules_removed() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-lts 6.6.60-1'
  export FAKE_REMOVE_MODULES=6.12.1-arch1-1
  restart_for 'the running kernel (6.12.1-arch1-1) is no longer installed' || { show; return 1; }
}
check "running kernel modules folder removed after the upgrade -> restart" modules_removed

# The running kernel is known from pkgbase before the upgrade removes the folder, so another
# kernel installed in the same upgrade is still ignored... and the removal still asks.
modules_removed_custom() {
  fresh linux-cachyos 6.12.1-2-cachyos linux-cachyos
  versions versions 'linux-lts 6.6.60-1' 'linux-cachyos 6.12.1-2'
  versions versions.after 'linux-lts 6.6.61-1' 'linux-cachyos 6.12.2-1'
  export FAKE_REMOVE_MODULES=6.12.1-2-cachyos
  restart_for 'the running kernel (6.12.1-2-cachyos) is no longer installed' || { show; return 1; }
  ! out_has 'kernel linux-lts'
}
check "custom running kernel removed, linux-lts also updated -> restart, no linux-lts reason" \
  modules_removed_custom

# ── other restart triggers still apply ─────────────────────────────────────────────────────
other_trigger() {
  local pkg=$1 old=$2 new=$3
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1' "$pkg $old"
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1' "$pkg $new"
  restart_for "$pkg $old -> $new" || { show; return 1; }
  ! out_has 'kernel linux-lts'
}
check "systemd updated (linux-lts too) -> restart" other_trigger systemd 258-1 258-2
check "glibc updated -> restart" other_trigger glibc 2.40-1 2.41-1
check "amd-ucode updated -> restart" other_trigger amd-ucode 2024-1 2025-1
check "intel-ucode updated -> restart" other_trigger intel-ucode 2024-1 2025-1
check "mesa updated -> restart" other_trigger mesa 24.2-1 24.3-1
check "nvidia-utils updated -> restart" other_trigger nvidia-utils 565.1-1 565.2-1
check "nvidia updated on linux -> restart" other_trigger nvidia 565.1-1 565.2-1
check "nvidia-open updated on linux -> restart" other_trigger nvidia-open 565.1-1 565.2-1
check "nvidia-dkms updated on linux -> restart" other_trigger nvidia-dkms 565.1-1 565.2-1
check "nvidia-open-dkms updated on linux -> restart" other_trigger nvidia-open-dkms 565.1-1 565.2-1

dkms_on_lts() {
  fresh linux-lts 6.6.60-1-lts linux-lts
  versions versions 'linux-lts 6.6.60-1' 'nvidia-dkms 565.1-1'
  versions versions.after 'linux-lts 6.6.60-1' 'nvidia-dkms 565.2-1'
  restart_for 'graphics driver nvidia-dkms' || { show; return 1; }
}
check "nvidia-dkms updated on linux-lts -> restart" dkms_on_lts

# ── headers and NVIDIA modules of another kernel ───────────────────────────────────────────
headers_on_linux() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts-headers 6.6.60-1' 'linux-headers 6.12.1.arch1-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts-headers 6.6.61-1' 'linux-headers 6.12.1.arch1-1'
  no_restart || { show; return 1; }
}
check "booted into linux: linux-lts-headers updated -> no restart" headers_on_linux

nvidia_lts_on_linux() {
  fresh linux 6.12.1-arch1-1 linux
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1' 'nvidia-lts 565.1-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1' 'nvidia-lts 565.2-1'
  no_restart || { show; return 1; }
}
check "booted into linux: nvidia-lts updated -> no restart" nvidia_lts_on_linux

nvidia_on_lts() {
  fresh linux-lts 6.6.60-1-lts linux-lts
  versions versions 'linux-lts 6.6.60-1' 'nvidia-open 565.1-1' 'nvidia 565.1-1'
  versions versions.after 'linux-lts 6.6.60-1' 'nvidia-open 565.2-1' 'nvidia 565.2-1'
  no_restart || { show; return 1; }
}
check "booted into linux-lts: nvidia and nvidia-open (built for linux) updated -> no restart" nvidia_on_lts

nvidia_lts_on_lts() {
  fresh linux-lts 6.6.60-1-lts linux-lts
  versions versions 'linux-lts 6.6.60-1' 'nvidia-lts 565.1-1'
  versions versions.after 'linux-lts 6.6.60-1' 'nvidia-lts 565.2-1'
  restart_for 'graphics driver nvidia-lts' || { show; return 1; }
}
check "booted into linux-lts: nvidia-lts updated -> restart" nvidia_lts_on_lts

# ── finding the running kernel without pkgbase ─────────────────────────────────────────────
owner_lookup() {
  fresh linux-cachyos 6.12.1-2-cachyos
  echo "$FAKE/root/usr/lib/modules/6.12.1-2-cachyos linux-cachyos" > "$FAKE/owners"
  versions versions 'linux 6.12.1.arch1-1' 'linux-cachyos 6.12.1-2'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-cachyos 6.12.1-2'
  no_restart || { show; return 1; }
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-cachyos 6.12.2-1'
  restart_for 'kernel linux-cachyos' || { show; return 1; }
}
check "no pkgbase: pacman -Qoq names linux-cachyos -> only its update restarts" owner_lookup

suffix_lts() {
  fresh linux-lts 6.6.60-1-lts
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.2.arch1-1' 'linux-lts 6.6.60-1'
  no_restart || { show; return 1; }
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1'
  restart_for 'kernel linux-lts' || { show; return 1; }
}
check "no pkgbase or owner: -lts release suffix -> only linux-lts update restarts" suffix_lts

suffix_arch() {
  fresh linux 6.12.1-arch1-1
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1'
  no_restart || { show; return 1; }
}
check "no pkgbase or owner: -arch1 release -> linux-lts update does not restart" suffix_arch

# ── running kernel cannot be determined: ask for a restart to be safe ───────────────────────
unknown_kernel() {
  fresh unknown 6.12.1-custom
  versions versions 'linux 6.12.1.arch1-1' 'linux-lts 6.6.60-1'
  versions versions.after 'linux 6.12.1.arch1-1' 'linux-lts 6.6.61-1'
  restart_for 'kernel linux-lts' || { show; return 1; }
}
check "running kernel unknown: linux-lts updated -> restart (conservative)" unknown_kernel

unknown_nvidia_lts() {
  fresh unknown 6.12.1-custom
  versions versions 'nvidia-lts 565.1-1'
  versions versions.after 'nvidia-lts 565.2-1'
  restart_for 'graphics driver nvidia-lts' || { show; return 1; }
}
check "running kernel unknown: nvidia-lts updated -> restart (conservative)" unknown_nvidia_lts

echo "Passed: $passed, Failed: $failed"
(( failed == 0 ))
