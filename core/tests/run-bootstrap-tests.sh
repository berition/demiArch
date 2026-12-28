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

# Interactive confirmation for an unverified target (#444). A pseudo-terminal stands in for
# the terminal, so /dev/tty can be opened and the prompt is shown. The answer is typed once
# the prompt appears; the special value EOF sends end-of-input instead.
pty_bootstrap() {
  local answer=$1; shift
  python3 - "$answer" "$bootstrap" "$@" <<'PY'
import os, pty, select, sys, time
answer, bootstrap, *args = sys.argv[1:]
pid, fd = pty.fork()
if pid == 0:
    os.execvp("bash", ["bash", bootstrap, *args])
out = b""
sent = False
deadline = time.time() + 60
status = None
while time.time() < deadline:
    ready, _, _ = select.select([fd], [], [], 0.5)
    if ready:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            chunk = b""
        if not chunk:
            break
        out += chunk
        if not sent and b"[y/N]" in out:
            sent = True
            os.write(fd, b"\x04" if answer == "EOF" else answer.encode() + b"\n")
    done, waited = os.waitpid(pid, os.WNOHANG)
    if done:
        status = waited
        break
else:
    os.kill(pid, 9)
    sys.stdout.write(out.decode(errors="replace"))
    sys.exit(124)
while True:
    ready, _, _ = select.select([fd], [], [], 0.2)
    if not ready:
        break
    try:
        chunk = os.read(fd, 4096)
    except OSError:
        break
    if not chunk:
        break
    out += chunk
if status is None:
    _, status = os.waitpid(pid, 0)
sys.stdout.write(out.decode(errors="replace"))
sys.exit(os.waitstatus_to_exitcode(status))
PY
}

# pty_check NAME EXPECTED(zero|nonzero) PATTERN ANSWER [ENV=VALUE...]: run the bootstrap on a
# pseudo-terminal with --channel staging --dry-run plus any extra options, typing ANSWER.
pty_check() {
  local name=$1 expected_status=$2 pattern=$3 answer=$4; shift 4
  local output=$work_directory/pty-output status=0
  local -a extra=()
  local arg
  for arg in "$@"; do
    [[ $arg == --* ]] && extra+=("$arg")
  done
  local -a envs=()
  for arg in "$@"; do
    [[ $arg == --* ]] || envs+=("$arg")
  done
  env DEMIARCH_SYSROOT="$fixture_root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=test-machine DEMIARCH_USER=tester DEMIARCH_TIMEZONE=UTC \
    DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_REPO_URL="$fake_repo_url" \
    "${envs[@]}" bash -c 'pty_bootstrap "$@"' _ "$answer" --channel staging --dry-run "${extra[@]}" \
    > "$output" 2>&1 < /dev/null || status=$?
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

if command -v python3 > /dev/null; then
  export -f pty_bootstrap
  export bootstrap
  pty_check "terminal: --channel staging prompts and y continues" zero \
    'unverified download confirmed' y
  pty_check "terminal: --channel staging prompts and yes continues" zero \
    'unverified download confirmed' YES
  pty_check "terminal: --channel staging n refuses" nonzero \
    "can't be verified" n
  pty_check "terminal: --channel staging empty answer defaults to No" nonzero \
    "can't be verified" ''
  pty_check "terminal: --channel staging end of input defaults to No" nonzero \
    "can't be verified" EOF
  pty_check "terminal: --allow-unverified skips the prompt" zero \
    'allowed on purpose' '' --allow-unverified
  pty_check "terminal: DEMIARCH_ALLOW_UNVERIFIED=1 skips the prompt" zero \
    'allowed on purpose' '' DEMIARCH_ALLOW_UNVERIFIED=1
  # The allowed cases must not have asked.
  for allowed_case in --allow-unverified DEMIARCH_ALLOW_UNVERIFIED=1; do
    output=$work_directory/pty-output status=0
    if [[ $allowed_case == --* ]]; then
      env DEMIARCH_SYSROOT="$fixture_root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
        DEMIARCH_HOSTNAME=test-machine DEMIARCH_USER=tester DEMIARCH_TIMEZONE=UTC \
        DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_REPO_URL="$fake_repo_url" \
        bash -c 'pty_bootstrap "$@"' _ '' --channel staging --dry-run \
        "$allowed_case" > "$output" 2>&1 < /dev/null || status=$?
    else
      env DEMIARCH_SYSROOT="$fixture_root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
        DEMIARCH_HOSTNAME=test-machine DEMIARCH_USER=tester DEMIARCH_TIMEZONE=UTC \
        DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_REPO_URL="$fake_repo_url" \
        "$allowed_case" bash -c 'pty_bootstrap "$@"' _ '' \
        --channel staging --dry-run > "$output" 2>&1 < /dev/null || status=$?
    fi
    if (( status == 0 )) && ! grep -qF '[y/N]' "$output"; then
      echo "ok   terminal: $allowed_case does not show the prompt"; passed=$(( passed + 1 ))
    else
      echo "FAIL terminal: $allowed_case does not show the prompt (exit $status)"
      sed 's/^/    | /' "$output" | tail -n 15
      failed=$(( failed + 1 ))
    fi
  done
else
  echo "skip interactive unverified prompt tests (python3 is missing)"
fi

# Not a terminal (standard output and error redirected, as above): still refuses, no prompt.
check "non-interactive --channel staging refuses without prompting" nonzero \
  "can't be verified" \
  env DEMIARCH_REPO_URL="$fake_repo_url" bash "$bootstrap" --channel staging --dry-run
output=$work_directory/output
env DEMIARCH_REPO_URL="$fake_repo_url" bash "$bootstrap" --channel staging --dry-run \
  > "$output" 2>&1 < /dev/null || true
if grep -qF '[y/N]' "$output"; then
  echo "FAIL non-interactive --channel staging showed the prompt"; failed=$(( failed + 1 ))
else
  echo "ok   non-interactive --channel staging showed no prompt"; passed=$(( passed + 1 ))
fi

echo; echo "$passed passed, $failed failed"
(( failed == 0 ))
