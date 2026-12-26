#!/usr/bin/env bash
# The piped cases feed the bootstrap to bash on standard input, as curl | bash does. Their
# bash -c scripts are in single quotes on purpose: $1 belongs to the inner shell.
# shellcheck disable=SC2016
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the install.sh bootstrap at the repo root without the network or a disk. It packs this
# copy of the repo into a tarball shaped like a GitHub tag archive, points the bootstrap at it
# with the test-only DEMIARCH_TARBALL_URL and DEMIARCH_TARBALL_SHA256, and checks that it
# verifies, unpacks and hands a dry run to core/install.sh, both run directly and through a
# pipe the way curl | bash runs it. It also checks the refusals: a bad checksum, no checksum,
# and a real install outside the Arch ISO.
#
#   core/tests/run-bootstrap-tests.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DRY_RUN DEMIARCH_ALLOW_UNVERIFIED \
  DEMIARCH_CHANNEL DEMIARCH_VERSION DEMIARCH_REPO_URL DEMIARCH_TARBALL_URL \
  DEMIARCH_TARBALL_SHA256 DEMIARCH_BOOTSTRAP_IN DEMIARCH_REF

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repository_directory=$(cd "$tests_directory/../.." && pwd)
bootstrap=$repository_directory/install.sh
fixture_root=$tests_directory/fixtures/kvm-virtual-machine/root
work_directory=$(mktemp -d)
trap 'rm -rf "$work_directory"' EXIT

# A GitHub tag archive unpacks to one top-level directory, so this one does too.
tarball_path=$work_directory/Demiarch-test.tar.gz
tar -C "$(dirname "$repository_directory")" -czf "$tarball_path" \
  --exclude .git --exclude hardware.conf --exclude local.conf \
  --transform "s,^$(basename "$repository_directory"),Demiarch-test," \
  "$(basename "$repository_directory")"
tarball_sha256=$(sha256sum "$tarball_path" | cut -d' ' -f1)
tarball_url=file://$tarball_path

passed=0 failed=0
# check NAME EXPECTED_STATUS(zero|nonzero) PATTERN COMMAND...: run COMMAND with the test
# machine's answers preset, and require the exit status and an extended regex in its output.
check() {
  local name=$1 expected_status=$2 pattern=$3; shift 3
  local output=$work_directory/output status=0
  env DEMIARCH_SYSROOT="$fixture_root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=test-machine DEMIARCH_USER=tester DEMIARCH_TIMEZONE=UTC \
    DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us \
    "$@" > "$output" 2>&1 < /dev/null || status=$?
  sed -i 's/\x1b\[[0-9;]*m//g' "$output"
  local problem=''
  if [[ $expected_status == zero ]] && (( status != 0 )); then problem="exited $status"; fi
  if [[ $expected_status == nonzero ]] && (( status == 0 )); then problem="exited 0"; fi
  grep -qE -- "$pattern" "$output" || problem="${problem:+$problem; }missing /$pattern/"
  if [[ -n $problem ]]; then
    echo "FAIL $name: $problem"; sed 's/^/    | /' "$output" | tail -n 15
    failed=$(( failed + 1 ))
  else
    echo "ok   $name"; passed=$(( passed + 1 ))
  fi
}

check "dry run, run directly" zero 'Dry run: nothing was changed' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  bash "$bootstrap" --dry-run
check "dry run, checksum verified before hand-off" zero 'Checksum verified' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  bash "$bootstrap" --dry-run
check "dry run through a pipe (curl | bash -s -- --dry-run)" zero \
  'Dry run: nothing was changed' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  bash -c 'bash -s -- --dry-run < "$1"' _ "$bootstrap"
check "DEMIARCH_DRY_RUN=1 through a pipe" zero 'Dry run: nothing was changed' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  DEMIARCH_DRY_RUN=1 bash -c 'bash < "$1"' _ "$bootstrap"
check "options reach core/install.sh" nonzero 'unknown option --bogus' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  bash "$bootstrap" --dry-run --bogus
check "refuses a checksum mismatch" nonzero 'checksum mismatch' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="${tarball_sha256//?/0}" \
  bash "$bootstrap" --dry-run
check "refuses an unverified download" nonzero "can't be verified" \
  env DEMIARCH_TARBALL_URL="$tarball_url" bash "$bootstrap" --dry-run
check "unverified dry run only with DEMIARCH_ALLOW_UNVERIFIED=1" zero \
  'checksum not verified' \
  env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_ALLOW_UNVERIFIED=1 \
  bash "$bootstrap" --dry-run
if [[ -d /run/archiso ]]; then
  echo "skip refuses a real install outside the ISO (this is the ISO)"
else
  check "refuses a real install outside the Arch ISO" nonzero 'only runs from the Arch ISO' \
    env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
    bash "$bootstrap"
  check "refuses a real install outside the ISO, through a pipe" nonzero \
    'only runs from the Arch ISO' \
    env DEMIARCH_TARBALL_URL="$tarball_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
    bash -c 'bash < "$1"' _ "$bootstrap"
fi


# Channel and version selection (demiArch #147): mirror the GitHub archive layout locally
# under DEMIARCH_REPO_URL=file://... so URL construction, channel/version resolution, and
# forwarding DEMIARCH_CHANNEL to core/install.sh are tested offline.
fake_repo=$work_directory/repo
pinned_release=$(sed -n 's/^[[:space:]]*local -r release_tag=\([^[:space:]]*\).*/\1/p' "$bootstrap" | head -n1)
mkdir -p "$fake_repo/archive/refs/heads" "$fake_repo/archive/refs/tags" \
  "$fake_repo/releases/download/v0.1.22" "$fake_repo/releases/download/$pinned_release"
cp "$tarball_path" "$fake_repo/archive/refs/heads/staging.tar.gz"
cp "$tarball_path" "$fake_repo/archive/refs/tags/v0.1.22.tar.gz"
cp "$tarball_path" "$fake_repo/archive/refs/tags/$pinned_release.tar.gz"
printf '%s  Demiarch-0.1.22.tar.gz\n' "$tarball_sha256" \
  > "$fake_repo/releases/download/v0.1.22/Demiarch-0.1.22.tar.gz.sha256"
printf '%s  Demiarch-%s.tar.gz\n' "$tarball_sha256" "${pinned_release#v}" \
  > "$fake_repo/releases/download/$pinned_release/Demiarch-${pinned_release#v}.tar.gz.sha256"
fake_repo_url=file://$fake_repo

check "--help prints bootstrap options without downloading" zero '--channel NAME' \
  bash "$bootstrap" --help
check "--help works through a pipe" zero '--version TAG' \
  bash -c 'bash -s -- --help < "$1"' _ "$bootstrap"
check "--channel staging without --allow-unverified refuses" nonzero \
  "can't be verified" \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash "$bootstrap" --channel staging --dry-run
check "--channel staging fetches staging branch and sets channel" zero \
  'archive/refs/heads/staging\.tar\.gz.*channel staging, updates follow staging' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash -c 'bash "$1" --channel staging --allow-unverified --dry-run | tr "\n" " "' _ "$bootstrap"
check "--channel=staging through a pipe" zero \
  'channel staging, updates follow staging' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash -c 'bash -s -- --channel=staging --allow-unverified --dry-run < "$1"' _ "$bootstrap"
check "DEMIARCH_CHANNEL=staging through a pipe" zero \
  'channel staging, updates follow staging' \
  env DEMIARCH_REPO_URL="$fake_repo_url" DEMIARCH_CHANNEL=staging DEMIARCH_ALLOW_UNVERIFIED=1 \
  bash -c 'bash -s -- --dry-run < "$1"' _ "$bootstrap"
check "--channel stable normalizes to main and verifies checksum" zero \
  'Checksum verified.*channel main, updates follow main' \
  env DEMIARCH_REPO_URL="$fake_repo_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  bash -c 'bash "$1" --channel stable --dry-run | tr "\n" " "' _ "$bootstrap"
check "--version v0.1.22 fetches tag archive on main channel" zero \
  'archive/refs/tags/v0\.1\.22\.tar\.gz.*channel main, updates follow main' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash -c 'bash "$1" --version v0.1.22 --dry-run | tr "\n" " "' _ "$bootstrap"
check "--version 0.1.22 normalizes to v0.1.22" zero \
  'archive/refs/tags/v0\.1\.22\.tar\.gz' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash "$bootstrap" --version 0.1.22 --dry-run
check "--channel staging --version v0.1.22 fetches tag and follows staging" zero \
  'archive/refs/tags/v0\.1\.22\.tar\.gz.*channel staging, updates follow staging' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash -c 'bash "$1" --channel staging --version v0.1.22 --dry-run | tr "\n" " "' _ "$bootstrap"
check "--channel staging still verifies explicit DEMIARCH_TARBALL_SHA256" nonzero \
  'checksum mismatch' \
  env DEMIARCH_REPO_URL="$fake_repo_url" DEMIARCH_TARBALL_SHA256="${tarball_sha256//?/0}" \
  bash "$bootstrap" --channel staging --dry-run
check "refuses invalid channel name" nonzero 'invalid channel' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash "$bootstrap" --channel 'bad/name' --dry-run
check "refuses empty --channel" nonzero '--channel needs a name' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash "$bootstrap" --channel= --dry-run
check "refuses invalid version tag" nonzero 'invalid version' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash "$bootstrap" --version '../evil' --dry-run
check "refuses empty --version" nonzero '--version needs a release tag' \
  env DEMIARCH_REPO_URL="$fake_repo_url" \
  bash "$bootstrap" --version= --dry-run

printf '2\n' > "$work_directory/choose-staging"
check "--choose option 2 selects staging" zero \
  'archive/refs/heads/staging\.tar\.gz.*channel staging, updates follow staging' \
  env DEMIARCH_REPO_URL="$fake_repo_url" DEMIARCH_ALLOW_UNVERIFIED=1 DEMIARCH_BOOTSTRAP_IN="$work_directory/choose-staging" \
  bash -c 'bash "$1" --choose --dry-run | tr "\n" " "' _ "$bootstrap"

printf '3\nv0.1.22\n' > "$work_directory/choose-version"
check "--choose option 3 selects specific version" zero \
  'archive/refs/tags/v0\.1\.22\.tar\.gz.*channel main, updates follow main' \
  env DEMIARCH_REPO_URL="$fake_repo_url" DEMIARCH_BOOTSTRAP_IN="$work_directory/choose-version" \
  bash -c 'bash "$1" --choose --dry-run | tr "\n" " "' _ "$bootstrap"

printf '\n' > "$work_directory/choose-default"
check "--choose empty input defaults to main" zero \
  'Checksum verified.*channel main, updates follow main' \
  env DEMIARCH_REPO_URL="$fake_repo_url" DEMIARCH_TARBALL_SHA256="$tarball_sha256" \
  DEMIARCH_BOOTSTRAP_IN="$work_directory/choose-default" \
  bash -c 'bash "$1" --choose --dry-run | tr "\n" " "' _ "$bootstrap"

check "core/install.sh accepts --channel staging directly" zero \
  'channel staging, updates follow staging' \
  bash "$repository_directory/core/install.sh" --channel staging --dry-run
check "core/install.sh refuses invalid --channel" nonzero \
  'is not a valid channel name' \
  bash "$repository_directory/core/install.sh" --channel 'bad/name' --dry-run

echo; echo "$passed passed, $failed failed"
(( failed == 0 ))
