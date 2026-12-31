#!/usr/bin/env bash
# Checks the unified test runner (run-all.sh) and the live smoke-test harness (live-smoke.sh).
# Fast and offline: run-all.sh is exercised on a small registry of stub scripts, never on the
# real suites, and live-smoke.sh only runs --dry-run, --help and --filter, so no compositor,
# Wayland display or grim is needed.
#
#   core/tests/test-test-runners.sh
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
run_all=$tests_directory/run-all.sh
live_smoke=$tests_directory/live-smoke.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

[[ -x $run_all ]] || echo "note: $run_all is not executable"
[[ -x $live_smoke ]] || echo "note: $live_smoke is not executable"

# Stub entries: two that pass, one that fails.
mkdir -p "$work/stubs"
printf '#!/usr/bin/env bash\necho stub ok\n' > "$work/stubs/pass-one.sh"
printf '#!/usr/bin/env bash\necho stub ok\n' > "$work/stubs/pass-two.sh"
printf '#!/usr/bin/env bash\necho "stub broke"\nexit 3\n' > "$work/stubs/fail-one.sh"
printf 'print("stub ok")\n' > "$work/stubs/pass-py.py"
chmod +x "$work/stubs/"*
registry=$work/registry
printf 'pass-one\t%s\npass-two\t%s\npass-py\t%s\n' \
  "$work/stubs/pass-one.sh" "$work/stubs/pass-two.sh" "$work/stubs/pass-py.py" > "$registry"
registry_fail=$work/registry-fail
cat "$registry" > "$registry_fail"
printf 'fail-one\t%s\n' "$work/stubs/fail-one.sh" >> "$registry_fail"

# ---- run-all.sh -------------------------------------------------------------------------
list_has_suites_and_standalone() {
  local out
  out=$("$run_all" --list) || return 1
  grep -qx 'run-desktop-tests' <<< "$out" &&
    grep -qx 'run-wizard-tests' <<< "$out" &&
    grep -qx 'test-app-launcher' <<< "$out" &&
    grep -qx 'test-advanced-disks-562' <<< "$out" &&
    grep -qx 'test-simple-install-regression-562' <<< "$out" &&
    grep -qx 'test-advanced-disk-ui-562' <<< "$out" &&
    grep -qx 'test-advanced-disk-exec-562' <<< "$out" &&
    grep -qx 'test-native-gtk-menus' <<< "$out" &&
    grep -qx 'test-test-runners' <<< "$out"
}

list_is_stable() {
  "$run_all" --list > "$work/list1" && "$run_all" --list > "$work/list2" &&
    cmp -s "$work/list1" "$work/list2" && [[ -s $work/list1 ]]
}

list_has_no_duplicates() {
  "$run_all" --list > "$work/list" || return 1
  [[ $(sort "$work/list" | uniq -d | wc -l) == 0 ]]
}

list_skips_live_and_manual_checks() {
  "$run_all" --list > "$work/list" || return 1
  ! grep -qE 'live-smoke|run-vm-install|check-hyprland-config|check-aur-live' "$work/list"
}

# Every listed entry exists, and every standalone test that no suite runs is listed.
list_matches_files_on_disk() {
  local name t suites_text=''
  "$run_all" --list > "$work/list" || return 1
  while read -r name; do
    [[ -f $tests_directory/$name.sh || -f $tests_directory/$name.py ]] || { echo "missing $name"; return 1; }
  done < "$work/list"
  for s in "$tests_directory"/run-*-tests.sh; do
    grep -qx "$(basename "$s" .sh)" "$work/list" || { echo "suite not listed: $s"; return 1; }
    suites_text+=$(cat "$s")
  done
  for t in "$tests_directory"/test-*.sh "$tests_directory"/test-*.py; do
    name=$(basename "$t"); name=${name%.*}
    # test-advanced-exec-loop-562.sh is a manual root-only loop-device test.
    [[ $name == test-advanced-exec-loop-562 ]] && continue
    # test-displays-app-289.py is run by test-display.sh inside run-desktop-tests.sh.
    [[ $name == test-displays-app-289 ]] && continue
    if grep -qF "$(basename "$t")" <<< "$suites_text"; then
      ! grep -qx "$name" "$work/list" || { echo "run twice: $name"; return 1; }
    else
      grep -qx "$name" "$work/list" || { echo "standalone not listed: $name"; return 1; }
    fi
  done
}

help_works() {
  "$run_all" --help > "$work/help" && grep -q -- '--filter' "$work/help" &&
    "$run_all" -h > /dev/null &&
    "$live_smoke" --help > "$work/lhelp" && grep -q -- '--dry-run' "$work/lhelp" &&
    grep -q -- '--screenshots-dir' "$work/lhelp"
}

unknown_option_fails() {
  ! "$run_all" --bogus > /dev/null 2>&1 && ! "$live_smoke" --bogus > /dev/null 2>&1
}

filter_substring_lists_matches() {
  local out
  out=$("$run_all" --list --filter bar) || return 1
  [[ -n $out ]] && ! grep -qv 'bar' <<< "$out"
}

filter_glob_lists_matches() {
  local out
  out=$("$run_all" --list --filter 'run-*-tests') || return 1
  [[ -n $out ]] && ! grep -qv '^run-.*-tests$' <<< "$out" &&
    grep -qx run-iso-tests <<< "$out"
}

stub_run_passes() {
  local out rc=0
  out=$(DEMIARCH_RUN_ALL_REGISTRY=$registry DEMIARCH_RUN_ALL_LOG_DIR=$work/logs1 "$run_all" 2>&1) || rc=$?
  (( rc == 0 )) && grep -q '^PASS pass-one ' <<< "$out" && grep -q '^PASS pass-py ' <<< "$out" &&
    grep -qx 'Passed: 3, Failed: 0, Total: 3' <<< "$out"
}

stub_run_reports_failure() {
  local out rc=0
  out=$(DEMIARCH_RUN_ALL_REGISTRY=$registry_fail DEMIARCH_RUN_ALL_LOG_DIR=$work/logs2 "$run_all" 2>&1) || rc=$?
  (( rc == 1 )) && grep -q '^FAIL fail-one .*exit 3' <<< "$out" && grep -q 'stub broke' <<< "$out" &&
    grep -qx 'Passed: 3, Failed: 1, Total: 4' <<< "$out"
}

stub_filter_runs_only_matches() {
  local out rc=0
  out=$(DEMIARCH_RUN_ALL_REGISTRY=$registry_fail DEMIARCH_RUN_ALL_LOG_DIR=$work/logs3 \
    "$run_all" --filter pass-one 2>&1) || rc=$?
  (( rc == 0 )) && grep -q '^PASS pass-one ' <<< "$out" && ! grep -q 'fail-one' <<< "$out" &&
    grep -qx 'Passed: 1, Failed: 0, Total: 1' <<< "$out"
}

filter_matching_nothing_fails() {
  local rc=0
  DEMIARCH_RUN_ALL_REGISTRY=$registry "$run_all" --filter no-such-entry > /dev/null 2>&1 || rc=$?
  (( rc == 1 )) || return 1
  rc=0
  "$live_smoke" --dry-run --filter no-such-check > /dev/null 2>&1 || rc=$?
  (( rc == 1 ))
}

# ---- live-smoke.sh ----------------------------------------------------------------------
smoke_dry_run_passes_without_session() {
  local out rc=0
  out=$(env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE "$live_smoke" --dry-run 2>&1) || rc=$?
  (( rc == 0 )) && grep -q '^PASS scripts:' <<< "$out" &&
    grep -qE '^Passed: [0-9]+, Failed: 0, Skipped: [0-9]+, Total: [0-9]+$' <<< "$out"
}

smoke_dry_run_lists_every_check() {
  local out c
  out=$("$live_smoke" --dry-run) || return 1
  for c in session scripts bar-status bar-geometry launcher settings-menu power-menu \
      windows notifications startup updater loading screenshot; do
    grep -qE "^(PASS|FAIL|SKIP) $c:" <<< "$out" || { echo "missing check $c"; return 1; }
  done
}

smoke_dry_run_takes_no_screenshots() {
  local out
  out=$(XDG_STATE_HOME=$work/state "$live_smoke" --dry-run --screenshots-dir "$work/shots") || return 1
  grep -q '^SKIP screenshot: dry-run' <<< "$out" && [[ ! -e $work/shots ]] &&
    [[ ! -e $work/state/demiarch/live-smoke ]]
}

smoke_filter() {
  local out
  out=$("$live_smoke" --dry-run --filter 'bar-*') || return 1
  grep -q '^PASS bar-status:' <<< "$out" && grep -q '^PASS bar-geometry:' <<< "$out" &&
    ! grep -qE '^(PASS|FAIL|SKIP) (session|updater):' <<< "$out" &&
    grep -q 'Total: 2$' <<< "$out"
}

smoke_json_is_structured() {
  local out
  out=$("$live_smoke" --dry-run --json) || return 1
  jq -e '.dry_run == true and .failed == 0 and (.results | length) == .total
         and ([.results[].status] | all(. == "PASS" or . == "FAIL" or . == "SKIP"))' <<< "$out" > /dev/null
}

# Outside a session, without Wayland or grim: structured lines, a summary, exit 1 for the
# missing session, and the screenshot skipped rather than failed.
smoke_without_wayland_is_graceful() {
  local out rc=0
  out=$(env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE PATH="$work/nogrim:$PATH" \
    "$live_smoke" --screenshots-dir "$work/shots2" 2>&1) || rc=$?
  (( rc == 1 )) && grep -q '^FAIL session:' <<< "$out" &&
    grep -qE '^(PASS|FAIL|SKIP) screenshot:' <<< "$out" &&
    ! grep -q '^FAIL screenshot:' <<< "$out" &&
    grep -qE '^Passed: [0-9]+, Failed: [0-9]+, Skipped: [0-9]+, Total: [0-9]+$' <<< "$out" &&
    [[ ! -e $work/shots2 ]]
}
mkdir -p "$work/nogrim"

smoke_no_screenshots_flag() {
  local out
  out=$(env -u WAYLAND_DISPLAY "$live_smoke" --no-screenshots --filter screenshot 2>&1) || true
  grep -q '^SKIP screenshot: --no-screenshots' <<< "$out"
}

check "run-all.sh and live-smoke.sh are executable" test -x "$run_all"
check "live-smoke.sh is executable" test -x "$live_smoke"
check "run-all.sh --list names the suites, the standalone tests and this test" list_has_suites_and_standalone
check "run-all.sh --list output is stable" list_is_stable
check "run-all.sh --list has no duplicate entries" list_has_no_duplicates
check "run-all.sh --list leaves out live-smoke and the manual checks" list_skips_live_and_manual_checks
check "run-all.sh lists every suite and every standalone test no suite runs, once" list_matches_files_on_disk
check "--help works for both scripts" help_works
check "an unknown option fails" unknown_option_fails
check "run-all.sh --filter matches a substring" filter_substring_lists_matches
check "run-all.sh --filter matches a glob" filter_glob_lists_matches
check "run-all.sh passes and exits 0 when every entry passes" stub_run_passes
check "run-all.sh reports a failing entry and exits 1" stub_run_reports_failure
check "run-all.sh --filter runs only matching entries" stub_filter_runs_only_matches
check "a --filter that matches nothing exits 1" filter_matching_nothing_fails
check "live-smoke.sh --dry-run passes without a session" smoke_dry_run_passes_without_session
check "live-smoke.sh --dry-run lists every check" smoke_dry_run_lists_every_check
check "live-smoke.sh --dry-run takes no screenshots" smoke_dry_run_takes_no_screenshots
check "live-smoke.sh --filter selects checks by glob" smoke_filter
check "live-smoke.sh --json prints structured results" smoke_json_is_structured
check "live-smoke.sh handles no Wayland display and no grim" smoke_without_wayland_is_graceful
check "live-smoke.sh --no-screenshots skips the screenshot" smoke_no_screenshots_flag

echo "$passed passed, $failed failed"
(( failed == 0 ))
