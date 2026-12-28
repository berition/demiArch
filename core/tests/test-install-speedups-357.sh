#!/usr/bin/env bash
# Fresh install speedups and their guardrails (#357): parallel pacman downloads, one
# initramfs build, faster local AUR builds within memory limits, and one pacman transaction
# for the desktop's official packages. Everything runs on temporary directories with
# stand-ins for makepkg and pacman. No root, no network, no disk changes.
set -uo pipefail
unset DEMIARCH_DRY_RUN DEMIARCH_SKIP_PACKAGES DEMIARCH_BUILD_MEM_MIB DEMIARCH_BUILD_CPUS
unset MAKEFLAGS PKGEXT XDG_CONFIG_HOME DEMIARCH_MAKEPKG_CONF

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEMIARCH_ROOT=$(cd "$tests_directory/.." && pwd)
export DEMIARCH_ROOT
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# shellcheck source=core/lib/common.sh
source "$DEMIARCH_ROOT/lib/common.sh"
# shellcheck source=core/lib/packages.sh
source "$DEMIARCH_ROOT/lib/packages.sh"

passed=0 failures=0
ok()  { echo "ok   $1"; passed=$(( passed + 1 )); }
bad() { echo "FAIL $1"; failures=$(( failures + 1 )); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# ─────────────────────────────────────────────── pacman_conf_parallel_downloads ──
conf=$work/pacman.conf
printf '[options]\nParallelDownloads = 5\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n' > "$conf"
pacman_conf_parallel_downloads "$conf"
check "parallel downloads: stock 5 becomes 10" grep -qx 'ParallelDownloads = 10' "$conf"

printf '[options]\n#ParallelDownloads = 5\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n' > "$conf"
pacman_conf_parallel_downloads "$conf"
check "parallel downloads: commented line becomes 10" grep -qx 'ParallelDownloads = 10' "$conf"
check "parallel downloads: commented line is not left behind" bash -c "! grep -q '^#ParallelDownloads' '$conf'"

printf '[options]\nHoldPkg = pacman glibc\n\n[core]\nInclude = x\n' > "$conf"
pacman_conf_parallel_downloads "$conf"
check "parallel downloads: missing line is added under [options]" \
  bash -c "awk '/^\\[options\\]/{o=1;next} /^\\[/{o=0} o && /^ParallelDownloads = 10$/{f=1} END{exit !f}' '$conf'"

printf '[options]\nParallelDownloads = 3\n' > "$conf"
pacman_conf_parallel_downloads "$conf"
check "parallel downloads: a chosen value of 3 is kept" grep -qx 'ParallelDownloads = 3' "$conf"
printf '[options]\nParallelDownloads = 20\n' > "$conf"
pacman_conf_parallel_downloads "$conf"
check "parallel downloads: a chosen value of 20 is kept" grep -qx 'ParallelDownloads = 20' "$conf"

printf '[options]\nParallelDownloads = 5\n' > "$conf"
pacman_conf_parallel_downloads "$conf"
cp "$conf" "$conf.first"
pacman_conf_parallel_downloads "$conf"
check "parallel downloads: running twice changes nothing" cmp -s "$conf" "$conf.first"

printf '[options]\nParallelDownloads = 5\n\n[core]\nInclude = x\n' > "$conf"
pacman_conf_add_hookdir "$conf" /tmp/demiarch-hooks/
check "hook dir: added inside [options], after the default hook directory" \
  bash -c "awk '/^\\[options\\]/{o=1;next} /^\\[/{o=0} o && /^HookDir = \\/etc\\/pacman.d\\/hooks\\/$/{d=1} o && d && /^HookDir = \\/tmp\\/demiarch-hooks\\/$/{f=1} END{exit !f}' '$conf'"

# ───────────────────────────────────────────────────── build_jobs guardrails ──
jobs() { DEMIARCH_BUILD_CPUS=$1 DEMIARCH_BUILD_MEM_MIB=$2 build_jobs; }
check "build jobs: 16 cores, 32 GiB available -> 16" test "$(jobs 16 32768)" = 16
check "build jobs: 8 cores, 4 GiB available -> 4" test "$(jobs 8 4096)" = 4
check "build jobs: 8 cores, 3 GiB available -> 3" test "$(jobs 8 3072)" = 3
check "build jobs: 4 cores, 1.5 GiB available -> 1" test "$(jobs 4 1536)" = 1
check "build jobs: 1 core, 32 GiB available -> 1" test "$(jobs 1 32768)" = 1
check "build jobs: 1 core, 512 MiB available -> 1" test "$(jobs 1 512)" = 1
printf 'MemTotal:        1048576 kB\nMemAvailable:    5242880 kB\n' > "$work/meminfo"
check "build jobs: reads MemAvailable from meminfo (5 GiB, 8 cores -> 5)" \
  test "$(DEMIARCH_MEMINFO=$work/meminfo DEMIARCH_BUILD_CPUS=8 build_jobs)" = 5

mk=$work/mkinitcpio.conf
stock_mkinitcpio() {
  printf 'MODULES=()\nHOOKS=(base udev autodetect microcode modconf kms keyboard keymap consolefont block filesystems fsck)\n#COMPRESSION="zstd"\n#COMPRESSION_OPTIONS=()\n' > "$mk"
}
stock_mkinitcpio
DEMIARCH_BUILD_MEM_MIB=16384 mkinitcpio_conf_speedup "$mk"
check "mkinitcpio speedup: plenty of memory -> zstd with -T0" \
  bash -c "grep -qx 'COMPRESSION=\"zstd\"' '$mk' && grep -qx 'COMPRESSION_OPTIONS=(-T0)' '$mk'"
cp "$mk" "$mk.first"
DEMIARCH_BUILD_MEM_MIB=16384 mkinitcpio_conf_speedup "$mk"
check "mkinitcpio speedup: running twice changes nothing" cmp -s "$mk" "$mk.first"

stock_mkinitcpio
DEMIARCH_BUILD_MEM_MIB=3072 mkinitcpio_conf_speedup "$mk"
check "mkinitcpio speedup: modest memory (3 GiB) -> -T0" grep -qx 'COMPRESSION_OPTIONS=(-T0)' "$mk"

stock_mkinitcpio
DEMIARCH_BUILD_MEM_MIB=1536 mkinitcpio_conf_speedup "$mk"
check "mkinitcpio speedup: under 2 GiB -> one thread (-T1)" grep -qx 'COMPRESSION_OPTIONS=(-T1)' "$mk"

printf 'COMPRESSION="xz"\n' > "$mk"
DEMIARCH_BUILD_MEM_MIB=16384 mkinitcpio_conf_speedup "$mk"
check "mkinitcpio speedup: a chosen compressor other than zstd is kept" \
  bash -c "grep -qx 'COMPRESSION=\"xz\"' '$mk' && ! grep -q '^COMPRESSION_OPTIONS' '$mk'"

printf 'COMPRESSION="zstd"\nCOMPRESSION_OPTIONS=(-T2)\n' > "$mk"
DEMIARCH_BUILD_MEM_MIB=16384 mkinitcpio_conf_speedup "$mk"
check "mkinitcpio speedup: chosen compression options are kept" grep -qx 'COMPRESSION_OPTIONS=(-T2)' "$mk"

# ───────────────────────────────────────────────────────────────── makepkg_fast ──
mkdir -p "$work/bin" "$work/home/.config/pacman" "$work/rootcfg/pacman"
cat > "$work/bin/makepkg" <<'STUB'
#!/usr/bin/env bash
printf 'MAKEFLAGS=%s PKGEXT=%s ARGS=%s\n' "${MAKEFLAGS-<unset>}" "${PKGEXT-<unset>}" "$*"
STUB
chmod +x "$work/bin/makepkg"
printf '#MAKEFLAGS="-j2"\nPKGEXT='"'"'.pkg.tar.zst'"'"'\n' > "$work/etc-makepkg.conf"
fast() {  # fast HOME-dir [VAR=value ...]
  local h=$1; shift
  env -u MAKEFLAGS -u PKGEXT -u XDG_CONFIG_HOME PATH="$work/bin:$PATH" HOME="$h" \
    DEMIARCH_MAKEPKG_CONF="$work/etc-makepkg.conf" DEMIARCH_BUILD_CPUS=8 DEMIARCH_BUILD_MEM_MIB=16384 \
    "$@" bash -c 'source "$DEMIARCH_ROOT/lib/packages.sh"; makepkg_fast --needed'
}
out=$(fast "$work/home")
check "makepkg_fast: sets MAKEFLAGS=-j8 and PKGEXT=.pkg.tar" \
  test "$out" = "MAKEFLAGS=-j8 PKGEXT=.pkg.tar ARGS=--needed"
out=$(fast "$work/home" DEMIARCH_BUILD_MEM_MIB=1536)
check "makepkg_fast: under 2 GiB available -> MAKEFLAGS=-j1" \
  test "$out" = "MAKEFLAGS=-j1 PKGEXT=.pkg.tar ARGS=--needed"
out=$(fast "$work/home" MAKEFLAGS=-j3)
check "makepkg_fast: MAKEFLAGS from the environment is kept" \
  test "$out" = "MAKEFLAGS=-j3 PKGEXT=.pkg.tar ARGS=--needed"
out=$(fast "$work/home" PKGEXT=.pkg.tar.xz)
check "makepkg_fast: PKGEXT from the environment is kept" \
  test "$out" = "MAKEFLAGS=-j8 PKGEXT=.pkg.tar.xz ARGS=--needed"

echo 'MAKEFLAGS="-j4"' > "$work/home/.makepkg.conf"
out=$(fast "$work/home")
check "makepkg_fast: MAKEFLAGS in ~/.makepkg.conf is kept" \
  test "$out" = "MAKEFLAGS=<unset> PKGEXT=.pkg.tar ARGS=--needed"
rm "$work/home/.makepkg.conf"

echo "PKGEXT='.pkg.tar.xz'" > "$work/home/.config/pacman/makepkg.conf"
out=$(fast "$work/home")
check "makepkg_fast: PKGEXT in ~/.config/pacman/makepkg.conf is kept" \
  test "$out" = "MAKEFLAGS=-j8 PKGEXT=<unset> ARGS=--needed"
# As root, as_config_user runs "runuser ... env HOME=<account home>", which keeps root's
# XDG_CONFIG_HOME. The account's own ~/.config must still be read.
out=$(fast "$work/home" XDG_CONFIG_HOME="$work/rootcfg")
check "makepkg_fast: account override still seen when XDG_CONFIG_HOME points elsewhere" \
  test "$out" = "MAKEFLAGS=-j8 PKGEXT=<unset> ARGS=--needed"
rm "$work/home/.config/pacman/makepkg.conf"

mkdir -p "$work/home/xdg/pacman"
echo 'MAKEFLAGS="-j6"' > "$work/home/xdg/pacman/makepkg.conf"
out=$(fast "$work/home" XDG_CONFIG_HOME="$work/home/xdg")
check "makepkg_fast: MAKEFLAGS in the account's XDG_CONFIG_HOME is kept" \
  test "$out" = "MAKEFLAGS=<unset> PKGEXT=.pkg.tar ARGS=--needed"

echo "PKGEXT='.pkg.tar.xz'" > "$work/etc-makepkg.conf"
out=$(fast "$work/home")
check "makepkg_fast: PKGEXT chosen in /etc/makepkg.conf is kept" \
  test "$out" = "MAKEFLAGS=-j8 PKGEXT=<unset> ARGS=--needed"
printf 'PKGEXT='"'"'.pkg.tar.zst'"'"'\n' > "$work/etc-makepkg.conf"

check "AUR builds call makepkg_fast" bash -c \
  "! grep -nE 'makepkg (--needed|-si --needed|--packagelist)' '$DEMIARCH_ROOT/lib/packages.sh'"

# ─────────────────────────────────────────────────────────── kernel presets ──
root=$work/root
mkdir -p "$root/usr/lib/modules/6.12-linux" "$root/usr/lib/modules/6.6-lts" \
  "$root/usr/share/mkinitcpio" "$root/boot" "$root/etc/mkinitcpio.d"
echo linux > "$root/usr/lib/modules/6.12-linux/pkgbase"
echo kernel > "$root/usr/lib/modules/6.12-linux/vmlinuz"
echo linux-lts > "$root/usr/lib/modules/6.6-lts/pkgbase"
echo lts > "$root/usr/lib/modules/6.6-lts/vmlinuz"
cat > "$root/usr/share/mkinitcpio/hook.preset" <<'PRESET'
ALL_kver="/boot/vmlinuz-%PKGBASE%"
PRESETS=('default' 'fallback')
default_image="/boot/initramfs-%PKGBASE%.img"
fallback_image="/boot/initramfs-%PKGBASE%-fallback.img"
PRESET
mkinitcpio_prepare_kernels "$root"
check "prepare kernels: presets created for linux and linux-lts" \
  bash -c "grep -q 'vmlinuz-linux\"' '$root/etc/mkinitcpio.d/linux.preset' && grep -q 'vmlinuz-linux-lts\"' '$root/etc/mkinitcpio.d/linux-lts.preset'"
check "prepare kernels: /boot/vmlinuz-linux and /boot/vmlinuz-linux-lts copied" \
  bash -c "grep -qx kernel '$root/boot/vmlinuz-linux' && grep -qx lts '$root/boot/vmlinuz-linux-lts'"
echo custom > "$root/etc/mkinitcpio.d/linux.preset.keep"
printf 'ALL_kver="/boot/vmlinuz-linux"\nPRESETS=(default)\ndefault_image="/boot/initramfs-linux.img"\n' > "$root/etc/mkinitcpio.d/linux.preset"
mkinitcpio_prepare_kernels "$root"
check "prepare kernels: an existing preset is left alone" grep -qx 'PRESETS=(default)' "$root/etc/mkinitcpio.d/linux.preset"
printf "ALL_kver=\"/boot/vmlinuz-linux-lts\"\nPRESETS=('default' 'fallback')\ndefault_image=\"/boot/initramfs-linux-lts.img\"\n" > "$root/etc/mkinitcpio.d/linux-lts.preset"

check "images present: false before any image is built" bash -c "! ( source '$DEMIARCH_ROOT/lib/common.sh'; source '$DEMIARCH_ROOT/lib/packages.sh'; mkinitcpio_images_present '$root' )"
mkinitcpio_skip_fallback_presets "$root"
check "skip fallback: fallback dropped from the lts preset" \
  bash -c "! grep -E '^PRESETS=' '$root/etc/mkinitcpio.d/linux-lts.preset' | grep -q fallback"
check "skip fallback: default stays in every preset" \
  bash -c "grep -E '^PRESETS=' '$root/etc/mkinitcpio.d/linux-lts.preset' | grep -q default && grep -E '^PRESETS=' '$root/etc/mkinitcpio.d/linux.preset' | grep -q default"
cp "$root/etc/mkinitcpio.d/linux-lts.preset" "$work/lts.first"
mkinitcpio_skip_fallback_presets "$root"
check "skip fallback: running twice changes nothing" cmp -s "$root/etc/mkinitcpio.d/linux-lts.preset" "$work/lts.first"

echo img > "$root/boot/initramfs-linux.img"
check "images present: false when one kernel has no image" bash -c "! ( source '$DEMIARCH_ROOT/lib/common.sh'; source '$DEMIARCH_ROOT/lib/packages.sh'; mkinitcpio_images_present '$root' )"
: > "$root/boot/initramfs-linux-lts.img"
check "images present: false when an image is empty" bash -c "! ( source '$DEMIARCH_ROOT/lib/common.sh'; source '$DEMIARCH_ROOT/lib/packages.sh'; mkinitcpio_images_present '$root' )"
echo img > "$root/boot/initramfs-linux-lts.img"
check "images present: true when every default image exists" mkinitcpio_images_present "$root"
check "images present: false when there is no preset" bash -c "! ( source '$DEMIARCH_ROOT/lib/common.sh'; source '$DEMIARCH_ROOT/lib/packages.sh'; mkdir -p '$work/empty'; mkinitcpio_images_present '$work/empty' )"

# ──────────────────────────────────────────────────── profile_batch_repo_install ──
mkdir -p "$work/pkgs" "$work/cache"
cat > "$work/pkgs/alpha.conf" <<'EOF'
repo="alpha-one alpha-two shared-pkg"
EOF
cat > "$work/pkgs/beta.conf" <<'EOF'
repo="beta-one shared-pkg installed-pkg"
depends="alpha"
EOF
cat > "$work/pkgs/gamma.conf" <<'EOF'
repo="gamma-one"
aur="something"
EOF
DEMIARCH_PACKAGES_DIR=$work/pkgs
desktop_wanted_modules() { printf 'beta\ngamma\n'; }
missing() { local p; for p in "$@"; do [[ $p == installed-pkg ]] || printf '%s\n' "$p"; done; }
repo_install() { echo "$*" >> "$work/repo.calls"; [[ -z ${FAKE_REPO_FAIL:-} ]] || { echo partial > "$work/cache/beta-one.pkg.tar.zst.part"; return 1; }; }
ensure_multilib() { echo multilib >> "$work/repo.calls"; }
export DEMIARCH_PACMAN_CACHE_DIR=$work/cache

: > "$work/repo.calls"
profile_batch_repo_install test > /dev/null
check "batch install: one pacman transaction with profile and dependency packages, no duplicates" \
  test "$(cat "$work/repo.calls")" = "beta-one shared-pkg gamma-one alpha-one alpha-two"

: > "$work/repo.calls"
FAKE_REPO_FAIL=1 profile_batch_repo_install test > /dev/null; rc=$?
check "batch install: a failed transaction is not reported as a failure" test "$rc" = 0
check "batch install: a failed transaction clears partial downloads" test ! -e "$work/cache/beta-one.pkg.tar.zst.part"
check "batch install: still one transaction attempt before the module-by-module fallback" \
  test "$(grep -c . "$work/repo.calls")" = 1

: > "$work/repo.calls"
DEMIARCH_DRY_RUN=1 profile_batch_repo_install test
check "batch install: does nothing in a dry run" test ! -s "$work/repo.calls"
unset FAKE_REPO_FAIL

# ───────────────────────────────────────────────────────────────── core/install.sh ──
inst=$DEMIARCH_ROOT/install.sh
check "installer: both pacstrap -C lines kept" \
  test "$(grep -cE '^[[:space:]]*hide_noconfirm_prompts pacstrap -C ' "$inst")" = 2
check "installer: pacstrap always uses the temporary pacman.conf" \
  bash -c "grep -q 'PACMAN_CONF=\$PACSTRAP_TMP/pacman.conf' '$inst' && grep -q 'pacman_conf_parallel_downloads \"\$PACMAN_CONF\"' '$inst'"
check "installer: temporary hook override of 90-mkinitcpio-install.hook" \
  bash -c "grep -q 'hooks/90-mkinitcpio-install.hook' '$inst' && grep -q 'pacman_conf_add_hookdir \"\$PACMAN_CONF\" \"\$PACSTRAP_TMP/hooks/\"' '$inst' && ! grep -q 'mkinitcpio install' '$inst'"
check "installer: ParallelDownloads raised in the new system's pacman.conf" \
  grep -q 'pacman_conf_parallel_downloads /mnt/etc/pacman.conf' "$inst"
check "installer: exactly one mkinitcpio -P" test "$(grep -cE '(^|[[:space:]])mkinitcpio -P' "$inst")" = 1
check "installer: kernels prepared, fallbacks skipped, speedup, then one build, then verified" \
  bash -c "awk '/^mkinitcpio_prepare_kernels \/mnt$/{a=NR} /^mkinitcpio_skip_fallback_presets \/mnt$/{b=NR} /^mkinitcpio_conf_speedup \/mnt\/etc\/mkinitcpio.conf$/{c=NR} /^arch-chroot \/mnt mkinitcpio -P$/{d=NR} /^mkinitcpio_images_present \/mnt /{e=NR} /^CHROOT$/{h=NR} END{exit !(h && a>h && b>a && c>b && d>c && e>d)}' '$inst'"
check "installer: temporary files removed after pacstrap and in on_exit" \
  bash -c "awk '/^on_exit\\(\\) \\{/{o=1} o && /install_speedup_cleanup/{f=1; exit} o && /^}/{exit} END{exit !f}' '$inst' && awk '/^\\(\\( pacstrap_rc == 0 \\)\\) \\|\\| die/{d=NR} /^install_speedup_cleanup$/{c=NR} END{exit !(d && c>d)}' '$inst'"

# The dry run stops before anything changes, so it must not create the temporary files.
fixture=$tests_directory/fixtures/amd-desktop
if [[ -d $fixture/root ]]; then
  first=$(find "$fixture/root/sys/block" -mindepth 1 -maxdepth 1 | sort | head -n1)
  tmpdir=$work/tmp; mkdir -p "$tmpdir"
  env TMPDIR=$tmpdir DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=none \
    DEMIARCH_DISKS="/dev/${first##*/}" DEMIARCH_HOSTNAME=test-machine DEMIARCH_USER=tester \
    DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us \
    bash "$inst" --dry-run < /dev/null > "$work/dry.out" 2>&1
  rc=$?
  check "installer: dry run still succeeds" test "$rc" = 0
  check "installer: dry run creates no temporary pacstrap files" \
    bash -c "! ls -d '$tmpdir'/demiarch-pacstrap.* >/dev/null 2>&1 && ! grep -q 'mkinitcpio -P' '$work/dry.out'"
fi

echo
echo "$passed passed, $failures failures"
(( failures == 0 ))
