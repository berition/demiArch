#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Verifies Munitus integrity hardening (demiArch #381) offline, without root or network:
#   1. demiarch-live checks the bundled install.sh against install.sh.sha256 before running it,
#      rejects tampered or missing checksums, defaults to the immutable release bundled on the
#      ISO, and refuses unverified branch downloads without --allow-unverified.
#   2. install.sh, core/install.sh, and core/tools/update share one checksum verification path
#      (core/lib/integrity.sh, mirrored verbatim in install.sh): release tarballs verify
#      against their published .sha256 and fail closed on mismatch or missing checksum;
#      branches require --allow-unverified or DEMIARCH_ALLOW_UNVERIFIED=1 (including across
#      sudo in core/tools/update).
#   3. .github/workflows/build-iso.yml is valid YAML and attests the ISO via
#      actions/attest-build-provenance pinned to a full 40-char commit SHA with keyless
#      permissions (id-token: write, attestations: write) and no mandatory signing secret.
#
#   core/tests/test-munitus-integrity-381.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_ALLOW_UNVERIFIED DEMIARCH_CHANNEL DEMIARCH_VERSION DEMIARCH_RELEASE \
  DEMIARCH_REF DEMIARCH_REPO_URL DEMIARCH_TARBALL_URL DEMIARCH_TARBALL_SHA256 \
  DEMIARCH_DRY_RUN DEMIARCH_UPDATE_REEXEC DEMIARCH_UPDATE_TARBALL_URL \
  DEMIARCH_LIVE_BUNDLED_DIR DEMIARCH_LIVE_BASE_URL DEMIARCH_LIVE_RELEASES_URL \
  DEMIARCH_LIVE_LOG DEMIARCH_LIVE_LIB DEMIARCH_LIVE_SYSNET || true

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_dir/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 num_failed=0
check() {
  local name=$1; shift
  if "$@"; then
    echo "ok   $name"
    passed=$(( passed + 1 ))
  else
    echo "FAIL $name"
    num_failed=$(( num_failed + 1 ))
  fi
}

# ────────────────────────────────────────────────────────── 1. shared integrity helper sync ──
integrity_helper_in_sync() {
  local lib_block inst_block
  lib_block=$(awk '/^# integrity: begin$/,/^# integrity: end$/' "$repo/core/lib/integrity.sh")
  inst_block=$(awk '/^  # integrity: begin$/,/^  # integrity: end$/ { sub(/^  /, ""); print }' "$repo/install.sh")
  [[ -n $lib_block && $lib_block == "$inst_block" ]]
}

# ──────────────────────────────────────────────────────── 2. demiarch-live bundled checks ──
live=$repo/iso/overlay/airootfs/usr/local/bin/demiarch-live

setup_live_env() {
  rm -rf "$work/live"
  mkdir -p "$work/live/bundled" "$work/live/site/staging" "$work/live/net/eth0"
  cat > "$work/live/bundled/install.sh" <<EOF
#!/usr/bin/env bash
main() {
  local -r release_tag=v0.1.24
  echo "bundled:\$*" > "$work/live/ran"
  echo "All done. Remove the USB stick, then type  reboot" >> "$work/live/install.log"
}
main "\$@"
EOF
  chmod +x "$work/live/bundled/install.sh"
  ( cd "$work/live/bundled" && sha256sum install.sh > install.sh.sha256 )
  cat > "$work/live/site/staging/install.sh" <<EOF
#!/usr/bin/env bash
main() {
  local -r release_tag=v0.1.24
  echo "staging:\$*" > "$work/live/ran"
  echo "All done. Remove the USB stick, then type  reboot" >> "$work/live/install.log"
}
main "\$@"
EOF
  chmod +x "$work/live/site/staging/install.sh"
  printf '[]\n' > "$work/live/releases.json"
}

run_live() {
  local answers=$1; shift
  rm -f "$work/live/ran" "$work/live/install.log" "$work/live/live.log"
  (
    export DEMIARCH_LIVE_BASE_URL="file://$work/live/site"
    export DEMIARCH_LIVE_RELEASES_URL="file://$work/live/releases.json"
    export DEMIARCH_LIVE_LATEST_URL="file://$work/live/no-latest.json"
    export DEMIARCH_LIVE_LOG="$work/live/live.log"
    export DEMIARCH_LIVE_LIB="$repo/core/lib"
    export DEMIARCH_LIVE_SYSNET="$work/live/net"
    export DEMIARCH_LIVE_BUNDLED_DIR="$work/live/bundled"
    export DEMIARCH_INSTALL_LOG="$work/live/install.log"
    # shellcheck source=iso/overlay/airootfs/usr/local/bin/demiarch-live
    source "$live"
    # shellcheck disable=SC2329  # overrides called inside sourced live_main
    live_online() { return 0; }
    # shellcheck disable=SC2329
    live_clock_sync() { return 0; }
    # shellcheck disable=SC2329
    live_keyring_refresh() { return 0; }
    # shellcheck disable=SC2329
    live_reboot() { :; }
    # shellcheck disable=SC2329
    live_poweroff() { :; }
    printf '%b' "$answers" | live_main --plain "$@"
  ) > "$work/live/out.txt" 2>&1
}

live_runs_verified_bundled_installer() {
  setup_live_env
  run_live '1\n2\n'
  grep -q '^bundled:' "$work/live/ran" \
    && grep -q 'using the bundled installer' "$work/live/live.log" \
    && ! grep -q 'fetching ' "$work/live/live.log"
}

live_rejects_tampered_bundled_installer() {
  setup_live_env
  echo '# tampered' >> "$work/live/bundled/install.sh"
  run_live '1\n\n4\n'
  [[ ! -e $work/live/ran ]] \
    && grep -q 'does not match its checksum' "$work/live/live.log"
}

live_rejects_missing_bundled_checksum() {
  setup_live_env
  rm -f "$work/live/bundled/install.sh.sha256"
  run_live '1\n\n4\n'
  [[ ! -e $work/live/ran ]] \
    && grep -q 'has no checksum file' "$work/live/live.log"
}

live_refuses_staging_without_opt_in_and_allows_with_flag() {
  setup_live_env
  run_live '\n4\n' --channel staging
  [[ ! -e $work/live/ran ]] \
    && grep -q 'Branch builds are not verified' "$work/live/out.txt" || return 1
  setup_live_env
  run_live '2\n' --channel staging --allow-unverified
  grep -q '^staging:' "$work/live/ran"
}

# ──────────────────────────────────────── 3. install.sh & core/install.sh checksum checks ──
setup_fake_repo() {
  rm -rf "$work/repo"
  mkdir -p "$work/repo/archive/refs/tags" "$work/repo/archive/refs/heads" \
    "$work/repo/releases/download/v0.1.22"
  local stub=$work/stub-src
  rm -rf "$stub"; mkdir -p "$stub/Demiarch-test/core"
  cat > "$stub/Demiarch-test/core/install.sh" <<'STUB'
#!/usr/bin/env bash
echo "STUB_OK channel=${DEMIARCH_CHANNEL:-} release=${DEMIARCH_RELEASE:-}"
STUB
  chmod +x "$stub/Demiarch-test/core/install.sh"
  tar -C "$stub" -czf "$work/repo/archive/refs/tags/v0.1.22.tar.gz" Demiarch-test
  cp "$work/repo/archive/refs/tags/v0.1.22.tar.gz" "$work/repo/archive/refs/heads/staging.tar.gz"
  tar_sum=$(sha256sum "$work/repo/archive/refs/tags/v0.1.22.tar.gz" | cut -d' ' -f1)
  printf '%s  Demiarch-0.1.22.tar.gz\n' "$tar_sum" \
    > "$work/repo/releases/download/v0.1.22/Demiarch-0.1.22.tar.gz.sha256"
}

bootstrap_checks_release_and_branch_rules() {
  setup_fake_repo
  local out rc=0
  # Valid release checksum passes
  out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$repo/install.sh" --version v0.1.22 --dry-run 2>&1) || rc=$?
  (( rc == 0 )) && grep -q 'Checksum verified' <<< "$out" && grep -q 'STUB_OK' <<< "$out" || return 1
  # Mismatched release checksum fails closed
  printf '%064d  Demiarch-0.1.22.tar.gz\n' 0 \
    > "$work/repo/releases/download/v0.1.22/Demiarch-0.1.22.tar.gz.sha256"
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$repo/install.sh" --version v0.1.22 --dry-run 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'checksum mismatch' <<< "$out" || return 1
  # Missing release checksum fails closed
  rm -f "$work/repo/releases/download/v0.1.22/Demiarch-0.1.22.tar.gz.sha256"
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$repo/install.sh" --version v0.1.22 --dry-run 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'could not download the checksum published with v0.1.22' <<< "$out" || return 1
  # Unverified branch fails without opt-in
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$repo/install.sh" --channel staging --dry-run 2>&1) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1
  # Unverified branch succeeds with --allow-unverified and with DEMIARCH_ALLOW_UNVERIFIED=1
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$repo/install.sh" --channel staging --allow-unverified --dry-run 2>&1) || rc=$?
  (( rc == 0 )) && grep -q 'STUB_OK' <<< "$out" || return 1
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" DEMIARCH_ALLOW_UNVERIFIED=1 bash "$repo/install.sh" --channel staging --dry-run 2>&1) || rc=$?
  (( rc == 0 )) && grep -q 'STUB_OK' <<< "$out"
}

core_installer_fetch_source_rules() {
  setup_fake_repo
  local helper=$work/test-core-fetch.sh
  cat > "$helper" <<EOF
#!/usr/bin/env bash
set -euo pipefail
REPOSITORY_DIRECTORY="$repo"
DEMIARCH_ROOT="$repo/core"
source "$repo/core/lib/integrity.sh"
EOF
  awk '/^install_pinned_release\(\)/,/^install_switch_source\(\)/' "$repo/core/install.sh" \
    | sed '$d' >> "$helper"
  cat >> "$helper" <<'EOF'
install_fetch_source "$@"
EOF
  local dest out rc=0
  # Valid release checksum passes
  dest=$work/cf-ok; mkdir -p "$dest"
  out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$helper" tag:v0.1.22 "$dest" 2>&1) || rc=$?
  (( rc == 0 )) && [[ -x $dest/demiarch/core/install.sh ]] || return 1
  # Mismatched release checksum fails closed
  printf '%064d  Demiarch-0.1.22.tar.gz\n' 0 \
    > "$work/repo/releases/download/v0.1.22/Demiarch-0.1.22.tar.gz.sha256"
  dest=$work/cf-bad; mkdir -p "$dest"
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$helper" tag:v0.1.22 "$dest" 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'checksum mismatch' <<< "$out" || return 1
  # Missing release checksum fails closed
  rm -f "$work/repo/releases/download/v0.1.22/Demiarch-0.1.22.tar.gz.sha256"
  dest=$work/cf-miss; mkdir -p "$dest"
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$helper" tag:v0.1.22 "$dest" 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'could not download the checksum published with v0.1.22' <<< "$out" || return 1
  # Unverified branch fails closed without opt-in
  dest=$work/cf-branch-no; mkdir -p "$dest"
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$helper" branch:staging "$dest" 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'cannot be verified' <<< "$out" || return 1
  # Unverified branch succeeds with DEMIARCH_ALLOW_UNVERIFIED=1
  dest=$work/cf-branch-ok; mkdir -p "$dest"
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" DEMIARCH_ALLOW_UNVERIFIED=1 bash "$helper" branch:staging "$dest" 2>&1) || rc=$?
  (( rc == 0 )) && [[ -x $dest/demiarch/core/install.sh ]]
}

# ──────────────────────────────────────── 4. core/tools/update checksum & sudo forwarding ──
update_checksum_and_sudo_forwarding() {
  local remote=$work/upd-remote tb=$work/upd-tb fake=$work/upd-fake stubs=$work/upd-stubs
  rm -rf "$remote" "$tb" "$fake" "$stubs"
  mkdir -p "$remote" "$fake/etc/demiarch" "$fake/home" "$stubs"
  cp -a "$repo/core" "$remote/core"
  echo "9.9.9" > "$remote/core/VERSION"
  git -C "$remote" init -q -b main
  git -C "$remote" -c user.name=t -c user.email=t@t add -A
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qm "release 9.9.9"
  git -C "$remote" -c user.name=t -c user.email=t@t tag -a v9.9.9 -m v9.9.9
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q -b staging
  echo "9.9.10-staging" > "$remote/core/VERSION"
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qam "staging"
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q main
  mkdir -p "$remote/archive/refs/tags" "$remote/archive" "$remote/releases/download/v9.9.9"
  git -C "$remote" archive --prefix=Demiarch-9.9.9/ -o "$remote/archive/refs/tags/v9.9.9.tar.gz" v9.9.9
  local stag_commit
  stag_commit=$(git -C "$remote" rev-parse staging)
  git -C "$remote" archive --prefix=Demiarch-staging/ -o "$remote/archive/$stag_commit.tar.gz" staging
  local rel_sum
  rel_sum=$(sha256sum "$remote/archive/refs/tags/v9.9.9.tar.gz" | cut -d' ' -f1)
  printf '%s  Demiarch-9.9.9.tar.gz\n' "$rel_sum" \
    > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"

  reset_tb() {
    rm -rf "$tb" "$tb.previous"
    cp -a "$repo/core" "$tb"
    printf 'DEMIARCH_PROFILE=none\nDEMIARCH_USER=alex\nDEMIARCH_REPO_URL="%s"\nDEMIARCH_REF=main\n' \
      "$remote" > "$fake/etc/demiarch/state.conf"
  }

  local out rc=0
  # Valid release checksum passes using local-path repo URL (no DEMIARCH_UPDATE_TARBALL_URL)
  reset_tb
  out=$(env HOME="$fake/home" DEMIARCH_DESTDIR="$fake" DEMIARCH_TOOLBOX_DIR="$tb" \
    DEMIARCH_NO_SUDO=1 NO_COLOR=1 "$tb/bin/demiarch" update --ref v9.9.9 --no-pacman --no-converge 2>&1) || rc=$?
  (( rc == 0 )) && grep -q 'checksum verified' <<< "$out" && [[ $(cat "$tb/VERSION") == 9.9.9 ]] || return 1

  # Mismatched release checksum fails closed
  reset_tb
  printf '%064d  Demiarch-9.9.9.tar.gz\n' 0 \
    > "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
  rc=0; out=$(env HOME="$fake/home" DEMIARCH_DESTDIR="$fake" DEMIARCH_TOOLBOX_DIR="$tb" \
    DEMIARCH_NO_SUDO=1 NO_COLOR=1 "$tb/bin/demiarch" update --ref v9.9.9 --no-pacman --no-converge 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'checksum mismatch' <<< "$out" || return 1

  # Missing release checksum fails closed
  rm -f "$remote/releases/download/v9.9.9/Demiarch-9.9.9.tar.gz.sha256"
  rc=0; out=$(env HOME="$fake/home" DEMIARCH_DESTDIR="$fake" DEMIARCH_TOOLBOX_DIR="$tb" \
    DEMIARCH_NO_SUDO=1 NO_COLOR=1 "$tb/bin/demiarch" update --ref v9.9.9 --no-pacman --no-converge 2>&1) || rc=$?
  (( rc != 0 )) && grep -q 'could not download the checksum published with v9.9.9' <<< "$out" || return 1

  # Unverified branch without opt-in fails closed
  reset_tb
  rc=0; out=$(env HOME="$fake/home" DEMIARCH_DESTDIR="$fake" DEMIARCH_TOOLBOX_DIR="$tb" \
    DEMIARCH_NO_SUDO=1 NO_COLOR=1 "$tb/bin/demiarch" update --ref staging --no-pacman --no-converge 2>&1) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1

  # Unverified branch succeeds with --allow-unverified
  reset_tb
  rc=0; out=$(env HOME="$fake/home" DEMIARCH_DESTDIR="$fake" DEMIARCH_TOOLBOX_DIR="$tb" \
    DEMIARCH_NO_SUDO=1 NO_COLOR=1 "$tb/bin/demiarch" update --ref staging --allow-unverified --no-pacman --no-converge 2>&1) || rc=$?
  (( rc == 0 )) && [[ $(cat "$tb/VERSION") == 9.9.10-staging ]] || return 1

  # DEMIARCH_ALLOW_UNVERIFIED=1 forwards --allow-unverified across sudo (which strips env vars)
  cat > "$stubs/sudo" <<'SUDO'
#!/usr/bin/env bash
case ${1:-} in
  -v|-n|-k) exit 0 ;;
esac
printf '%s\n' "$@" > "$SUDO_ARGS_FILE"
exit 0
SUDO
  chmod +x "$stubs/sudo"
  reset_tb
  rm -f "$work/sudo-args"
  rc=0
  out=$(env PATH="$stubs:$PATH" HOME="$fake/home" DEMIARCH_DESTDIR="$fake" \
    DEMIARCH_TOOLBOX_DIR="$tb" DEMIARCH_ALLOW_UNVERIFIED=1 DEMIARCH_ASSUME_YES=1 \
    DEMIARCH_ALLOW_UNTRUSTED_ROOT=1 SUDO_ARGS_FILE="$work/sudo-args" NO_COLOR=1 \
    "$tb/bin/demiarch" update --ref staging --no-pacman --no-converge 2>&1) || rc=$?
  (( rc == 0 )) && grep -qx -- '--allow-unverified' "$work/sudo-args"
}

# ───────────────────── 4b. saved staging channel keeps updating; --dry-run uses the same gate ──
saved_staging_channel_updates_and_dry_run_gates() {
  local remote=$work/upd-remote tb=$work/upd-tb fake=$work/upd-fake
  [[ -d $remote/archive ]] || return 1
  local stag_commit
  stag_commit=$(git -C "$remote" rev-parse staging)

  reset_saved() {
    rm -rf "$tb" "$tb.previous"
    cp -a "$repo/core" "$tb"
    printf 'DEMIARCH_PROFILE=none\nDEMIARCH_USER=alex\nDEMIARCH_REPO_URL="%s"\nDEMIARCH_REF=main\nDEMIARCH_CHANNEL=%s\n' \
      "$remote" "$1" > "$fake/etc/demiarch/state.conf"
  }
  upd() {
    env HOME="$fake/home" DEMIARCH_DESTDIR="$fake" DEMIARCH_TOOLBOX_DIR="$tb" \
      DEMIARCH_NO_SUDO=1 NO_COLOR=1 "$tb/bin/demiarch" update --no-pacman --no-converge "$@" 2>&1
  }

  local out rc
  # Already-saved staging channel: plain update succeeds without --allow-unverified, with a warning
  reset_saved staging
  rc=0; out=$(upd) || rc=$?
  (( rc == 0 )) && grep -q 'saved staging update channel' <<< "$out" \
    && grep -q 'not verified' <<< "$out" && [[ $(cat "$tb/VERSION") == 9.9.10-staging ]] || return 1
  # The same with --yes, as the GTK Update runs it, once staging has moved on
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q staging
  echo "9.9.11-staging" > "$remote/core/VERSION"
  git -C "$remote" -c user.name=t -c user.email=t@t commit -qam "staging moves"
  git -C "$remote" -c user.name=t -c user.email=t@t checkout -q main
  stag_commit=$(git -C "$remote" rev-parse staging)
  git -C "$remote" archive --prefix=Demiarch-staging/ -o "$remote/archive/$stag_commit.tar.gz" staging
  rc=0; out=$(upd --yes) || rc=$?
  (( rc == 0 )) && grep -q 'saved staging update channel' <<< "$out" \
    && [[ $(cat "$tb/VERSION") == 9.9.11-staging ]] || return 1
  # A dry run on the saved staging channel reports the same warning and succeeds
  reset_saved staging
  rc=0; out=$(upd --dry-run) || rc=$?
  (( rc == 0 )) && grep -q 'saved staging update channel' <<< "$out" || return 1

  # The root side of a sudo run: the resolved ref arrives as --ref, and the first process
  # passes --from-saved-channel only when the run follows the saved staging channel.
  reset_saved staging
  rc=0; out=$(DEMIARCH_SUDO_SESSION=1 upd --ref staging --from-saved-channel) || rc=$?
  (( rc == 0 )) && [[ $(cat "$tb/VERSION") == 9.9.11-staging ]] || return 1
  reset_saved staging
  rc=0; out=$(DEMIARCH_SUDO_SESSION=1 upd --ref staging) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1

  # Saved staging, but --ref staging given explicitly for this run: still needs the opt-in
  reset_saved staging
  rc=0; out=$(upd --ref staging) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1
  # Saved staging, but DEMIARCH_REF=staging in the environment: still needs the opt-in
  reset_saved staging
  rc=0; out=$(DEMIARCH_REF=staging upd) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1

  # Saved channel main, following staging only through an explicit --ref: fails closed
  reset_saved main
  rc=0; out=$(upd --ref staging) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1
  # Switching from main to staging (--channel staging on a fresh install) fails closed
  rc=0; out=$(DEMIARCH_REPO_URL="file://$work/repo" bash "$repo/install.sh" --channel staging --dry-run 2>&1) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" || return 1

  # --dry-run on an unverified ref without opt-in fails closed instead of succeeding
  reset_saved main
  rc=0; out=$(upd --ref staging --dry-run) || rc=$?
  (( rc != 0 )) && grep -q "can't be verified" <<< "$out" && ! grep -q 'would download' <<< "$out" || return 1
  # ...and succeeds with the opt-in
  rc=0; out=$(upd --ref staging --dry-run --allow-unverified) || rc=$?
  (( rc == 0 )) && grep -q 'would download' <<< "$out" || return 1
  # A dry run of a release tag is not affected by the branch gate
  rc=0; out=$(upd --ref v9.9.9 --dry-run) || rc=$?
  (( rc == 0 )) && grep -q 'would download' <<< "$out"
}

# ──────────────────────────────────────── 5. build-iso.yml attestation workflow check ──
workflow_attestation_is_valid_and_pinned() {
  python3 - "$repo/.github/workflows/build-iso.yml" <<'PY'
import re, sys, yaml

with open(sys.argv[1], "r", encoding="utf-8") as f:
    raw = f.read()
doc = yaml.safe_load(raw)
jobs = doc.get("jobs") or {}
attest = jobs.get("attest")
assert isinstance(attest, dict), "missing attest job"
assert attest.get("needs") == "build" or "build" in (attest.get("needs") or []), "attest must need build"
perms = attest.get("permissions") or {}
assert perms.get("id-token") == "write", "attest missing id-token: write"
assert perms.get("attestations") == "write", "attest missing attestations: write"

steps = attest.get("steps") or []
found_attest = False
for s in steps:
    uses = s.get("uses", "")
    if uses.startswith("actions/attest-build-provenance@"):
        sha = uses.split("@", 1)[1].strip()
        assert re.fullmatch(r"[0-9a-f]{40}", sha), f"not pinned to 40-char SHA: {uses}"
        subj = (s.get("with") or {}).get("subject-path", "")
        subjects = subj.split() if isinstance(subj, str) else list(subj or [])
        assert subjects and all(x.endswith("*.iso") for x in subjects), f"subject-path must be only the ISO: {subj}"
        found_attest = True
assert found_attest, "actions/attest-build-provenance step not found"

publish = jobs.get("publish") or {}
pub_needs = publish.get("needs") or []
if isinstance(pub_needs, str):
    pub_needs = [pub_needs]
assert "attest" in pub_needs, "publish job must wait for attest"

# No mandatory signing secret required for CI to pass
assert "secrets.GPG" not in raw and "secrets.SIGNING" not in raw, "mandatory signing secret found"
PY
}

check "install.sh embeds the exact integrity.sh helper block" integrity_helper_in_sync
check "demiarch-live verifies and runs the bundled install.sh without network fetch" live_runs_verified_bundled_installer
check "demiarch-live rejects a tampered bundled install.sh" live_rejects_tampered_bundled_installer
check "demiarch-live rejects a missing bundled install.sh.sha256" live_rejects_missing_bundled_checksum
check "demiarch-live refuses staging without --allow-unverified and allows it with the flag" live_refuses_staging_without_opt_in_and_allows_with_flag
check "install.sh enforces release checksums and branch opt-in" bootstrap_checks_release_and_branch_rules
check "core/install.sh enforces release checksums and branch opt-in" core_installer_fetch_source_rules
check "core/tools/update enforces release checksums, branch opt-in, and sudo forwarding" update_checksum_and_sudo_forwarding
check "saved staging channel keeps updating without --allow-unverified; --dry-run applies the same gate" saved_staging_channel_updates_and_dry_run_gates
check "build-iso.yml has valid YAML, pinned keyless attestation, and no mandatory secret" workflow_attestation_is_valid_and_pinned

echo
echo "$passed passed, $num_failed failed"
(( num_failed == 0 ))
