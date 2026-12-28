#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Builds the demiArch netinstall ISO: Arch's own releng archiso profile plus the small overlay
# in iso/overlay, with demiArch branding. Nothing is hand-listed here: the kernel, firmware,
# boot modes and package list all come from the releng profile on the machine that builds, so
# every rebuild is as new as Arch is.
#
#   sudo iso/build.sh                     build into ./out, working in ./work
#   sudo iso/build.sh --out DIR --work DIR
#   iso/build.sh --check-only             check the overlay and scripts; no root, no archiso
#   iso/build.sh --stage-only DIR         put the finished profile in DIR and stop (no root)
#
# Options:
#   --out DIR       where the ISO and its .sha256 go (default: ./out)
#   --work DIR      scratch space for mkarchiso, several GB (default: ./work)
#   --releng DIR    the profile to start from (default: /usr/share/archiso/configs/releng)
#   --no-sandbox    turn pacman's download sandbox off in the build (Docker builds, where
#                   Landlock is not available)
#   --check-only    validate and exit
#   --stage-only D  stage the profile in D and exit
#   -h, --help      this text
#
# Needs for a build: root, archiso, squashfs-tools, libisoburn, mtools, dosfstools, and the
# network. Output: demiarch-netinstall-<date>-x86_64.iso and the same name plus .sha256. The
# date follows SOURCE_DATE_EPOCH when it is set. DEMIARCH_ISO_RELENG is another way to name
# the releng profile.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/.." && pwd)
overlay=$here/overlay/airootfs
releng=${DEMIARCH_ISO_RELENG:-/usr/share/archiso/configs/releng}
out=$PWD/out work=$PWD/work
check_only=0 stage_only='' no_sandbox=0

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

usage() { sed -n '2,/^# ─/p' "${BASH_SOURCE[0]}" | sed '1d;$d; s/^# \{0,1\}//'; }

while (( $# )); do
  case $1 in
    --out)        [[ -n ${2:-} ]] || die "--out needs a directory"; out=$2; shift ;;
    --work)       [[ -n ${2:-} ]] || die "--work needs a directory"; work=$2; shift ;;
    --releng)     [[ -n ${2:-} ]] || die "--releng needs a directory"; releng=$2; shift ;;
    --stage-only) [[ -n ${2:-} ]] || die "--stage-only needs a directory"; stage_only=$2; shift ;;
    --check-only) check_only=1 ;;
    --no-sandbox) no_sandbox=1 ;;
    -h|--help)    usage; exit 0 ;;
    *)            die "unknown option $1 (try --help)" ;;
  esac
  shift
done

# ──────────────────────────────────────────────────────────────────────────────────── checks ──
problems=0
bad() { printf '  problem: %s\n' "$*" >&2; problems=$(( problems + 1 )); }

# check_overlay: everything that can be checked without archiso. Also run by the quick tests.
# shellcheck disable=SC2154  # iso_name, iso_label and the rest come from profiledef.sh
check_overlay() {
  local live=$overlay/usr/local/bin/demiarch-live status=0
  [[ -f $live && -x $live ]] || bad "demiarch-live is missing or not executable"
  bash -n "$live" 2>/dev/null || bad "demiarch-live has a syntax error"
  [[ -L $overlay/usr/local/bin/demiarch-install \
    && $(readlink "$overlay/usr/local/bin/demiarch-install") == demiarch-live ]] \
    || bad "demiarch-install is not a symlink to demiarch-live"
  [[ -f $repo/core/lib/wizard.sh ]] || bad "core/lib/wizard.sh is missing (the pages come from it)"
  [[ -f $repo/install.sh ]] || bad "install.sh is missing (it is bundled on the stick)"
  bash -n "$repo/install.sh" 2>/dev/null || bad "install.sh has a syntax error"
  bash -n "$repo/core/lib/wizard.sh" 2>/dev/null || bad "core/lib/wizard.sh has a syntax error"
  [[ $(cat "$overlay/etc/hostname" 2>/dev/null) == demiarch ]] || bad "etc/hostname is not demiarch"
  { grep -q 'demiarch-live' "$overlay/root/.zprofile" \
    && grep -q '/dev/tty1' "$overlay/root/.zprofile"; } 2>/dev/null \
    || bad "root/.zprofile does not start demiarch-live on tty1"
  grep -q 'demiarch.shell' "$overlay/root/.zprofile" 2>/dev/null \
    || bad "root/.zprofile has no demiarch.shell escape hatch"

  # The profile definition is sourced the way mkarchiso does, after releng's own.
  (
    declare -A file_permissions=()
    # shellcheck disable=SC1091
    source "$here/profiledef.sh"
    [[ $iso_name == demiarch-netinstall ]] || exit 11
    [[ $iso_label =~ ^DEMIARCH_[0-9]{6}$ && ${#iso_label} -le 32 ]] || exit 12
    [[ -n $iso_publisher && -n $iso_application ]] || exit 13
    for path in "${!file_permissions[@]}"; do
      [[ -e $overlay$path ]] || { echo "permission for a missing file: $path" >&2; exit 14; }
      [[ ${file_permissions[$path]} =~ ^[0-9]+:[0-9]+:[0-7]{3,4}$ ]] \
        || { echo "bad mode for $path" >&2; exit 15; }
    done
  ) || status=$?
  (( status == 0 )) || bad "profiledef.sh is not valid (status $status)"
}

# ─────────────────────────────────────────────────────────────────────────────────── staging ──
# stage_profile DIR: releng, then the overlay, then the branding, in DIR.
stage_profile() {
  local dest=$1 file
  [[ -r $releng/profiledef.sh && -d $releng/airootfs ]] \
    || die "no archiso releng profile at $releng (install archiso, or use --releng)"
  rm -rf "$dest"
  mkdir -p "$dest"
  cp -a "$releng/." "$dest/"
  cp -a "$overlay/." "$dest/airootfs/"
  install -d "$dest/airootfs/usr/local/lib/demiarch"
  install -m 644 "$repo/core/lib/wizard.sh" "$dest/airootfs/usr/local/lib/demiarch/wizard.sh"
  # The installer itself travels on the stick, with its SHA-256, so demiarch-live runs a
  # checked copy instead of downloading install.sh from a mutable branch (#381).
  install -d "$dest/airootfs/usr/local/share/demiarch"
  install -m 755 "$repo/install.sh" "$dest/airootfs/usr/local/share/demiarch/install.sh"
  ( cd "$dest/airootfs/usr/local/share/demiarch" && sha256sum install.sh > install.sh.sha256 )
  chmod 644 "$dest/airootfs/usr/local/share/demiarch/install.sh.sha256"
  # demiarch-live uses this as the floor for a plausible clock when NTP is blocked.
  printf '%s\n' "${SOURCE_DATE_EPOCH:-$(date +%s)}" > "$dest/airootfs/etc/demiarch-iso-build"
  chmod 644 "$dest/airootfs/etc/demiarch-iso-build"
  {
    printf '\n# ── demiArch branding (iso/profiledef.sh) ──\n'
    cat "$here/profiledef.sh"
  } >> "$dest/profiledef.sh"

  # The boot menus say demiArch. Every entry keeps releng's own options and %PLACEHOLDERS%.
  for file in "$dest"/syslinux/*.cfg "$dest"/efiboot/loader/entries/*.conf "$dest"/grub/*.cfg; do
    [[ -f $file ]] || continue
    sed -i \
      -e 's/Arch Linux install medium with speakup screen reader/demiArch Installer with speech (screen reader)/' \
      -e 's/Arch Linux install medium/demiArch Installer/' \
      -e 's/^MENU TITLE Arch Linux$/MENU TITLE demiArch/' \
      "$file"
  done
  grep -rqs 'demiArch Installer' "$dest/syslinux" "$dest/efiboot" "$dest/grub" \
    || die "the boot menus no longer match releng's wording; update iso/build.sh"
  if (( no_sandbox )); then
    sed -i 's/^#DisableSandbox$/DisableSandbox/' "$dest/pacman.conf"
  fi
}

# ────────────────────────────────────────────────────────────────────────────────────── main ──
check_overlay
(( problems == 0 )) || die "$problems problem(s) in iso/; nothing was built"
say "iso/ overlay and scripts look right"

if [[ -n $stage_only ]]; then
  stage_profile "$stage_only"
  say "Profile staged in $stage_only"
  exit 0
fi

if (( check_only )); then
  if [[ -r $releng/profiledef.sh ]]; then
    scratch=$(mktemp -d)
    trap 'rm -rf "$scratch"' EXIT
    stage_profile "$scratch/profile"
    say "Layered onto $releng without problems"
  else
    say "No archiso releng profile here ($releng): skipped the layering check"
  fi
  exit 0
fi

(( EUID == 0 )) || die "building an ISO needs root: run  sudo iso/build.sh"
command -v mkarchiso >/dev/null || die "mkarchiso is missing: install the archiso package"
for tool in mksquashfs xorriso mcopy mkfs.fat sha256sum; do
  command -v "$tool" >/dev/null \
    || die "$tool is missing (squashfs-tools, libisoburn, mtools, dosfstools)"
done

mkdir -p "$out" "$work"
profile=$work/profile
say "Staging the profile in $profile"
stage_profile "$profile"

say "Building the ISO with mkarchiso (this takes a while and downloads packages)"
rm -rf "$work/mkarchiso"
mkarchiso -v -w "$work/mkarchiso" -o "$out" "$profile"

iso=$(find "$out" -maxdepth 1 -name 'demiarch-netinstall-*-x86_64.iso' -printf '%T@ %p\n' \
  | sort -n | tail -n 1 | cut -d' ' -f2-)
[[ -n $iso ]] || die "mkarchiso finished but no demiarch-netinstall-*-x86_64.iso is in $out"
( cd "$out" && sha256sum "$(basename "$iso")" > "$(basename "$iso").sha256" )
rm -rf "$work/mkarchiso"
say "Built $iso"
say "Checksum: $(cut -d' ' -f1 "$iso.sha256")"
