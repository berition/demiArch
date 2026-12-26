#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the channel and version page of the guided installer (demiArch #200): the page itself,
# switching to the chosen branch or release tag, the guard against asking twice, the bootstrap
# flags --channel, --version and --choose, and the channel written for state.conf.
#
#   core/tests/test-installer-channel-200.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -euo pipefail
unset DEMIARCH_CHANNEL DEMIARCH_VERSION DEMIARCH_RELEASE DEMIARCH_REF DEMIARCH_CHANNEL_CHOSEN \
  DEMIARCH_REPO_URL DEMIARCH_TARBALL_URL DEMIARCH_TARBALL_SHA256 DEMIARCH_DRY_RUN \
  DEMIARCH_DISKS DEMIARCH_HOSTNAME DEMIARCH_USER DEMIARCH_PLAIN DEMIARCH_YES || true

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repository_directory=$(cd "$tests_directory/../.." && pwd)
installer=$repository_directory/core/install.sh
bootstrap=$repository_directory/install.sh
fixture=$tests_directory/fixtures/kvm-virtual-machine
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
pinned=$(sed -n 's/^[[:space:]]*local -r release_tag=\([^[:space:]]*\).*/\1/p' "$bootstrap" | head -n1)

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

ENTER=$'\n'
DOWN=j

# Fake GitHub archives. staging and the older tag carry a stub core/install.sh that records
# how it was started, so a hand-off to an older release (which knows nothing about the page)
# can be checked. The pinned tag carries this working tree.
fake=$work/repo
mkdir -p "$fake/archive/refs/heads" "$fake/archive/refs/tags"
pack_tree() { # DEST
  tar -C "$(dirname "$repository_directory")" -czf "$1" \
    --exclude .git --exclude hardware.conf --exclude local.conf \
    --transform "s,^$(basename "$repository_directory"),Demiarch-test," \
    "$(basename "$repository_directory")"
}
pack_stub() { # DEST LABEL
  local dir=$work/stub-$2
  rm -rf "$dir"; mkdir -p "$dir/Demiarch-test/core"
  cat > "$dir/Demiarch-test/core/install.sh" <<'STUB'
#!/usr/bin/env bash
echo "STUB started"
echo "STUB args: $*"
echo "STUB channel: ${DEMIARCH_CHANNEL:-}"
echo "STUB release: ${DEMIARCH_RELEASE:-}"
echo "STUB chosen: ${DEMIARCH_CHANNEL_CHOSEN:-}"
echo "STUB ref: ${DEMIARCH_REF:-}"
STUB
  tar -C "$dir" -czf "$1" Demiarch-test
}
pack_tree "$fake/archive/refs/tags/$pinned.tar.gz"
pack_stub "$fake/archive/refs/heads/staging.tar.gz" staging
pack_stub "$fake/archive/refs/tags/v0.1.20.tar.gz" old
pinned_sha256=$(sha256sum "$fake/archive/refs/tags/$pinned.tar.gz" | cut -d' ' -f1)
old_sha256=$(sha256sum "$fake/archive/refs/tags/v0.1.20.tar.gz" | cut -d' ' -f1)
mkdir -p "$fake/releases/download/v0.1.20"
printf '%s  Demiarch-0.1.20.tar.gz\n' "$old_sha256" \
  > "$fake/releases/download/v0.1.20/Demiarch-0.1.20.tar.gz.sha256"
fake_url=file://$fake

preset=(DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda
  DEMIARCH_HOSTNAME=test-machine DEMIARCH_USER=tester DEMIARCH_TIMEZONE=UTC
  DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_PROFILE=floating)

# run_tui KEYS [ENV...]: guided dry run with keys from a file.
run_tui() {
  local keys=$1; shift
  printf '%s' "$keys" > "$work/keys"
  : > "$work/raw"
  status=0
  env "${preset[@]}" DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" TERM=xterm \
    DEMIARCH_REPO_URL="$fake_url" "$@" bash "$installer" --dry-run < /dev/null \
    > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  sed -i 's/\x1b\[[0-9;]*m//g' "$work/stdout.txt"
}
screen_has() { grep -qF -- "$1" "$work/screens.txt"; }
out_has() { grep -qF -- "$1" "$work/stdout.txt"; }
screen_lacks() { ! grep -qF -- "$1" "$work/screens.txt"; }

# After the channel page the preset answers skip the other pages only when all are preset.
# preset includes profile, so the guided pages are skipped when every answer is preset!
# Check all_answers_preset: disks, hostname, user, timezone, locale, keymap, profile, password or dry run.
# Yes, presets skip TUI. So do not preset answers for TUI runs.
preset=(DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm)

# Keys after the channel choice: drive, time zone, keyboard, language, hostname, user, desktop,
# apps, review, confirm.
REST="$ENTER$ENTER$ENTER$ENTER${ENTER}alex$ENTER$ENTER$ENTER$ENTER${DOWN}$ENTER"

page_is_shown_without_flags() {
  run_tui "$ENTER"
  screen_has 'Which demiArch do you want to install?' && screen_has 'Stable' \
    && screen_has 'Staging' && screen_has 'A specific release'
}

stable_keeps_this_installer() {
  run_tui "$ENTER$ENTER$REST" DEMIARCH_RELEASE="$pinned" DEMIARCH_CHANNEL=main
  (( status == 0 )) && out_has 'Dry run: nothing was changed' \
    && out_has 'channel main, updates follow main' && ! out_has 'Switching the installer' \
    && ! out_has 'STUB started'
}

staging_switches_to_staging() {
  run_tui "$ENTER$DOWN$ENTER$REST" DEMIARCH_RELEASE="$pinned" DEMIARCH_CHANNEL=main DEMIARCH_ALLOW_UNVERIFIED=1
  out_has "Switching the installer to staging" && out_has 'STUB started' \
    && out_has 'STUB channel: staging' && out_has 'STUB chosen: 1' \
    && out_has 'STUB release:' && ! out_has 'STUB release: v' \
    && out_has 'STUB args: --dry-run'
}

release_tag_switches_to_that_tag() {
  # Specific release, type 0.1.20 (normalized to v0.1.20).
  run_tui "$ENTER${DOWN}${DOWN}$ENTER"$'0.1.20'"$ENTER$REST" DEMIARCH_RELEASE="$pinned" DEMIARCH_CHANNEL=main
  out_has 'Switching the installer to v0.1.20' && out_has 'STUB started' \
    && out_has 'STUB channel: main' && out_has 'STUB release: v0.1.20' && out_has 'STUB chosen: 1'
}

same_release_does_not_switch() {
  run_tui "$ENTER${DOWN}${DOWN}$ENTER$pinned$ENTER$REST" DEMIARCH_RELEASE="$pinned" DEMIARCH_CHANNEL=main
  (( status == 0 )) && ! out_has 'Switching the installer' && out_has 'channel main, updates follow main'
}

running_staging_choosing_staging_does_not_switch() {
  run_tui "$ENTER$ENTER$REST" DEMIARCH_CHANNEL=staging
  (( status == 0 )) && ! out_has 'Switching the installer' \
    && out_has 'channel staging, updates follow staging'
}

running_staging_choosing_stable_switches_to_pinned() {
  # Staging highlights Staging, so move up to Stable.
  run_tui "$ENTER"$'k'"$ENTER$REST" DEMIARCH_CHANNEL=staging DEMIARCH_TARBALL_SHA256="$pinned_sha256"
  out_has "Switching the installer to $pinned" && (( status == 0 )) \
    && out_has 'channel main, updates follow main' && ! out_has 'STUB started'
}

handoff_does_not_ask_again() {
  # Choose staging, land in this tree packed as staging? The staging archive is a stub.
  # Pack this tree as staging instead for the no-loop check.
  pack_tree "$fake/archive/refs/heads/staging.tar.gz"
  run_tui "$ENTER$DOWN$ENTER$ENTER$REST" DEMIARCH_RELEASE="$pinned" DEMIARCH_CHANNEL=main DEMIARCH_ALLOW_UNVERIFIED=1
  # The second installer draws into the same file from the start, so only its pages remain.
  # It must not show the channel page again.
  local ok=1
  out_has 'Switching the installer to staging' || ok=0
  screen_lacks 'Which demiArch do you want to install?' || ok=0
  screen_has 'Which drive should demiArch use?' || ok=0
  out_has 'channel staging, updates follow staging' || ok=0
  (( status == 0 )) || ok=0
  pack_stub "$fake/archive/refs/heads/staging.tar.gz" staging
  (( ok ))
}

explicit_marker_skips_the_page() {
  run_tui "$ENTER$REST" DEMIARCH_CHANNEL=staging DEMIARCH_CHANNEL_CHOSEN=1
  (( status == 0 )) && screen_lacks 'Which demiArch do you want to install?' \
    && out_has 'channel staging, updates follow staging'
}

core_channel_flag_skips_the_page() {
  printf '%s' "$ENTER$REST" > "$work/keys"
  : > "$work/raw"
  status=0
  env "${preset[@]}" DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" TERM=xterm \
    bash "$installer" --dry-run --channel staging < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 )) && screen_lacks 'Which demiArch do you want to install?' \
    && grep -qF 'channel staging, updates follow staging' "$work/stdout.txt"
}

bootstrap_without_flags_leaves_choice_open() {
  local tree=$work/boot-open
  rm -rf "$tree"; mkdir -p "$tree/Demiarch-test/core"
  cat > "$tree/Demiarch-test/core/install.sh" <<'STUB'
#!/usr/bin/env bash
echo "STUB channel: ${DEMIARCH_CHANNEL:-}"
echo "STUB chosen: ${DEMIARCH_CHANNEL_CHOSEN:-unset}"
echo "STUB release: ${DEMIARCH_RELEASE:-}"
STUB
  tar -C "$tree" -czf "$work/boot-open.tar.gz" Demiarch-test
  local out
  out=$(env DEMIARCH_TARBALL_URL="file://$work/boot-open.tar.gz" DEMIARCH_ALLOW_UNVERIFIED=1 \
    bash "$bootstrap" --dry-run < /dev/null 2>&1 || true)
  grep -q 'STUB chosen: unset' <<< "$out" && grep -q 'STUB channel: main' <<< "$out"
}

bootstrap_channel_flag_marks_choice() {
  # The fake repo, not DEMIARCH_TARBALL_URL: with a tarball URL the bootstrap does not record
  # which release it installed.
  local out
  out=$(env DEMIARCH_REPO_URL="$fake_url" \
    bash "$bootstrap" --dry-run --channel staging --allow-unverified < /dev/null 2>&1 || true)
  grep -q 'STUB chosen: 1' <<< "$out" && grep -q 'STUB channel: staging' <<< "$out"
}

bootstrap_version_flag_marks_choice() {
  # The fake repo, not DEMIARCH_TARBALL_URL: with a tarball URL the bootstrap does not record
  # which release it installed.
  local out
  out=$(env DEMIARCH_REPO_URL="$fake_url" \
    bash "$bootstrap" --dry-run --version v0.1.20 < /dev/null 2>&1 || true)
  grep -q 'STUB chosen: 1' <<< "$out" && grep -q 'STUB release: v0.1.20' <<< "$out"
}

bootstrap_choose_marks_choice() {
  printf '2\n' > "$work/choose"
  local out
  out=$(env DEMIARCH_REPO_URL="$fake_url" DEMIARCH_BOOTSTRAP_IN="$work/choose" \
    DEMIARCH_TARBALL_URL="file://$work/boot-open.tar.gz" DEMIARCH_ALLOW_UNVERIFIED=1 \
    bash "$bootstrap" --dry-run --choose < /dev/null 2>&1 || true)
  grep -q 'STUB chosen: 1' <<< "$out" && grep -q 'STUB channel: staging' <<< "$out"
}

bootstrap_channel_flag_skips_wizard_page() {
  # Real tree, explicit staging: the page is not shown, and staging is kept.
  local tarball=$work/tree.tar.gz
  pack_tree "$tarball"
  printf '%s' "$ENTER$REST" > "$work/keys"
  : > "$work/raw"
  status=0
  env "${preset[@]}" DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" TERM=xterm \
    DEMIARCH_REPO_URL="$fake_url" DEMIARCH_CHANNEL=staging DEMIARCH_CHANNEL_CHOSEN=1 \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 )) && screen_lacks 'Which demiArch do you want to install?' \
    && grep -qF 'channel staging, updates follow staging' "$work/stdout.txt"
}

missing_target_fails_cleanly() {
  run_tui "$ENTER${DOWN}${DOWN}$ENTER"$'v9.9.9'"$ENTER" DEMIARCH_RELEASE="$pinned" DEMIARCH_CHANNEL=main
  (( status != 0 )) && out_has 'could not download' && out_has 'Nothing on your drives was changed'
}

check "wizard shows channel and version page without flags" page_is_shown_without_flags
check "stable keeps the running pinned release" stable_keeps_this_installer
check "staging downloads staging and hands off with the choice marked" staging_switches_to_staging
check "a release tag downloads that tag and records it" release_tag_switches_to_that_tag
check "choosing the running release does not switch" same_release_does_not_switch
check "running staging and choosing staging does not switch" running_staging_choosing_staging_does_not_switch
check "running staging and choosing stable switches to the pinned release" running_staging_choosing_stable_switches_to_pinned
check "hand-off does not ask for the channel again" handoff_does_not_ask_again
check "DEMIARCH_CHANNEL_CHOSEN skips the page" explicit_marker_skips_the_page
check "core/install.sh --channel skips the page" core_channel_flag_skips_the_page
check "bootstrap without flags leaves the wizard choice open" bootstrap_without_flags_leaves_choice_open
check "bootstrap --channel marks the choice" bootstrap_channel_flag_marks_choice
check "bootstrap --version marks the choice" bootstrap_version_flag_marks_choice
check "bootstrap --choose marks the choice" bootstrap_choose_marks_choice
check "an explicit channel skips the wizard page" bootstrap_channel_flag_skips_wizard_page
check "a missing release fails without changing drives" missing_target_fails_cleanly

echo; echo "$passed passed, $failed failed"
(( failed == 0 ))
