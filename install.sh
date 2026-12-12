#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch bootstrap. On the official Arch ISO:
#
#   curl -fsSL https://raw.githubusercontent.com/PSYberition/demiArch/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/PSYberition/demiArch/main/install.sh \
#     | bash -s -- --dry-run
#
# This file is only a downloader. It fetches one pinned release of the demiArch repo as a
# tarball, checks its SHA-256 against the value written below, unpacks it into a temporary
# directory and runs core/install.sh from it with the same options. Every question, check and
# warning comes from core/install.sh, which also asks before any disk is erased.
#
# Like the real installer, it refuses to run anywhere but the Arch ISO, except for a dry run
# (--dry-run, -n or DEMIARCH_DRY_RUN=1), which prints the plan and changes nothing.
#
# Test-only overrides (never needed for a normal install):
#   DEMIARCH_TARBALL_URL     another tarball, for example file:///tmp/demiarch.tar.gz
#   DEMIARCH_TARBALL_SHA256  the SHA-256 that tarball must have
#   DEMIARCH_ALLOW_UNVERIFIED=1
#                            skip the SHA-256 check (only honoured for a dry run)
# ──────────────────────────────────────────────────────────────────────────────────────────────

# Everything is inside main, which runs on the last line. With curl | bash, bash reads the
# script from the pipe as it goes, so this makes sure a cut-off download runs nothing.
main() {
  set -euo pipefail

  local -r release_tag=v0.1.17
  local -r repository_url=https://github.com/PSYberition/demiArch
  # SHA-256 of the v0.1.17 GitHub tag archive (see RELEASING.md).
  local -r pinned_tarball_sha256=\
'1340353dae9bced7bf0f5066294acc16c37f3340619f4ba7b05be173ab0eae4a'

  local -r release_tarball_url=$repository_url/archive/refs/tags/$release_tag.tar.gz
  local tarball_url=${DEMIARCH_TARBALL_URL:-$release_tarball_url}
  local expected_sha256=${DEMIARCH_TARBALL_SHA256:-}
  if [[ -z $expected_sha256 && -z ${DEMIARCH_TARBALL_URL:-} ]]; then
    expected_sha256=$pinned_tarball_sha256
  fi

  say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
  warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
  die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

  # Only look for the dry-run flag here; every option is passed on to core/install.sh as is.
  local dry_run=${DEMIARCH_DRY_RUN:-}
  [[ $dry_run == 0 ]] && dry_run=''
  local argument help_only=''
  for argument in "$@"; do
    case $argument in
      -n|--dry-run) dry_run=1 ;;
      -h|--help)    help_only=1 ;;
    esac
  done

  # Same guard as core/install.sh: a real install wipes disks, so only the ISO may start one.
  if [[ ! -d /run/archiso && -z $help_only ]]; then
    [[ -n $dry_run ]] \
      || die "this only runs from the Arch ISO. This is an installed system, so nothing was \
touched. (A dry run works anywhere: add --dry-run.)"
    warn "dry run outside the Arch ISO: a real install would refuse to start here"
  fi

  local tool
  for tool in curl tar sha256sum mktemp; do
    command -v "$tool" >/dev/null || die "$tool is missing"
  done

  local work_directory
  work_directory=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-bootstrap.XXXXXX")
  # shellcheck disable=SC2064  # expand now: the local variable is gone when the trap runs
  trap "rm -rf '$work_directory'" EXIT
  local tarball_path=$work_directory/demiarch.tar.gz
  local source_directory=$work_directory/demiarch

  say "Downloading demiArch $release_tag from $tarball_url"
  curl -fsSL --proto '=https,file' --retry 3 -o "$tarball_path" "$tarball_url" \
    || die "could not download $tarball_url"

  local actual_sha256
  actual_sha256=$(sha256sum "$tarball_path" | cut -d' ' -f1)
  if [[ -n $expected_sha256 ]]; then
    [[ ${expected_sha256,,} == "$actual_sha256" ]] \
      || die "checksum mismatch for $tarball_url: expected $expected_sha256, got \
$actual_sha256. Nothing was changed."
    say "Checksum verified ($actual_sha256)"
  elif [[ -n $dry_run && ${DEMIARCH_ALLOW_UNVERIFIED:-} == 1 ]]; then
    warn "checksum not verified (DEMIARCH_ALLOW_UNVERIFIED=1); sha256 is $actual_sha256"
  else
    die "no SHA-256 is pinned for this download, so it can't be verified. Nothing was changed."
  fi

  mkdir -p "$source_directory"
  tar -xzf "$tarball_path" -C "$source_directory" --strip-components=1 \
    || die "could not unpack $tarball_url"
  [[ -r $source_directory/core/install.sh ]] \
    || die "the download does not contain core/install.sh"

  # With curl | bash, standard input is the pipe that carried this script. Give the installer
  # the terminal instead, so nothing it runs reads from the empty pipe.
  # The installer records which release it came from, for demiarch update later.
  if [[ -z ${DEMIARCH_TARBALL_URL:-} ]]; then export DEMIARCH_RELEASE=$release_tag; fi

  local exit_code=0
  say "Starting the demiArch installer"
  if { : < /dev/tty; } 2>/dev/null; then
    bash "$source_directory/core/install.sh" "$@" < /dev/tty || exit_code=$?
  else
    bash "$source_directory/core/install.sh" "$@" < /dev/null || exit_code=$?
  fi
  return "$exit_code"
}

main "$@"
