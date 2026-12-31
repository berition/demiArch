#!/usr/bin/env bash
# Unified offline test runner: runs every core/tests/run-*-tests.sh suite and every standalone
# core/tests/test-*.sh / test-*.py that no suite runs, one after another, with one line per entry.
#
#   core/tests/run-all.sh                    run every registered entry
#   core/tests/run-all.sh --list             print the registered entry names, one per line
#   core/tests/run-all.sh --filter PATTERN   run only entries whose name matches PATTERN
#   core/tests/run-all.sh --help
#
# PATTERN is a substring of the entry name, or a glob when it contains *, ? or [.
#
# Not registered, on purpose:
#   live-smoke.sh              needs a live Hyprland session or VM
#   run-vm-install.sh          slow QEMU install, needs qemu and the network
#   check-hyprland-config.sh   needs Hyprland installed
#   test-advanced-exec-loop-562.sh   manual root-only test on a temporary loop device
#   check-aur-live.sh          needs the internet
#   test-displays-app-289.py   run by test-display.sh inside run-desktop-tests.sh
#
# Output: "PASS name 1.2s" or "FAIL name 1.2s (exit N, log PATH)" plus the last lines of that
# log, then "Passed: X, Failed: Y, Total: Z". Exit 0 when every entry passed, 1 otherwise
# (also when --filter matches nothing).
#
# DEMIARCH_RUN_ALL_LOG_DIR  where entry logs are kept (default: a new temporary directory)
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/../.." && pwd)

# The run-*-tests.sh suites.
suites=(
  run-aur-tests
  run-bootstrap-tests
  run-desktop-tests
  run-hardware-tests
  run-install-plan-tests
  run-iso-tests
  run-plugin-tests
  run-update-tests
  run-wizard-tests
)

# Standalone tests that no run-*-tests.sh runs.
standalone=(
  test-agent-discoverability-705
  test-app-launcher
  test-app-choices-596
  test-app-choice-keybinds-596
  test-launcher-settings-604
  test-config-errors
  test-demiarch-bar-278
  test-bar-settings-550
  test-bar-hover-preview-472
  test-bar-border-size-479
  test-bar-active-pill-anim-494
  test-borderangle-499
  test-desktop-context-menu-502
  test-tooltip-borders-493
  test-displays-popup-426
  test-corner-popups-floating-536
  test-bar-panel-atomic-claim
  test-popup-open-animation
  test-popup-backdrop-dim
  test-unified-panels
  test-popup-borders-unified
  test-close-issues-on-staging
  test-auto-hdr-602
  test-demiarch-bar-startup
  test-gtk-updater
  test-hyprland-default-wallpaper-391
  test-hyprland-settings-420
  test-tiling-layout-precedence
  test-surface-common-settings-501
  test-wallpaper-415
  test-wallpaper-dir-457
  test-wallpaper-458
  test-wallpaper-461
  test-wallpaper-462
  test-wallpaper-485
  test-vesktop-theme-422
  test-updater-click-410
  test-updater-channel-401
  test-updater-auto-auth-477
  test-updater-restart-banner-389
  test-installer-channel-200
  test-limine-labels-recovery-395
  test-floating-games-601
  test-lua55-for-loop-const
  test-ly-sessions-236
  test-ly-settings-140
  test-ly-preview-688
  test-ly-apply-749
  test-magic-lamp-279
  test-magic-lamp-514
  test-magic-lamp-558
  test-magic-lamp-occlusion-701
  test-magic-lamp-steam-598
  test-native-gtk-menus
  test-numlock-589
  test-panel-sort-603
  test-noconfirm-229
  test-notification-warning-error-417
  test-session-daemons
  test-session-log-233
  test-swaync-bar-gap-414
  test-swaync-offset-seed
  test-swaync-shutdown
  test-titlebar-float-button-392
  test-tray-context-menu-397
  test-apps-manager-407
  test-apps-manager-478
  test-apps-config-sync-594
  test-apps-assistant-live-fixes
  test-updater-running-kernel-393
  test-welcome-notification-398
  test-cursor-theme-507
  test-cursor-settings-516
  test-xcursor-theme-517
  test-cursor-packs-519
  test-cursor-trails-568
  test-cursor-trails-settings-568
  test-cursor-trails-overlay-568
  test-cursor-trails-modes-568
  test-test-runners
  test-update-confirm-207
  test-auto-update-no-home-619
  test-auto-update-schedule-588
  test-brave-origin-defaults-593
  test-bar-restart-signal-race
  test-converge-lts-351
  test-converge-select-352
  test-defer-notifications-358
  test-ghostty-titlebar-591
  test-home-symlink-update-boundary-382
  test-install-speedups-357
  test-magic-lamp-workspace-564
  test-munitus-hardening-383
  test-munitus-integrity-381
  test-vm-3d-accel-374
  test-bar-snapshot-race-564
  test-bar-tooltip-border-582
  test-bar-tooltip-stuck-592
  test-bluetooth-no-adapter-682
  test-bluetooth-pair-618
  test-bluetoothctl-timeout-orphans
  test-local-assistant-610
  test-local-assistant-install-610
  test-local-assistant-tools-610
  test-local-assistant-bugreport-610
  test-local-assistant-mcp-610
  test-local-assistant-write-610
  test-local-assistant-entries-610
  test-assistant-panel-610
  test-local-assistant-helper-610
  test-updater-status-wording
  test-displays-width-609
  test-displays-placement-609
  test-gtk-scroll-preserve-549
  test-gtk-sigterm-shutdown-561
  test-magic-lamp-315
  test-matugen-md3-roles-576
  test-pointer-cursor-533
  test-python-undefined-names-575
  test-reduced-effects-vaapi-531
  test-settings-windows-326
  test-settings-window-661
  test-settings-rows-743
  test-settings-mcp-700
  test-settings-mcp-write-700
  test-settings-mcp-system-700
  test-demiarch-mcp-bugreport-700
  test-demiarch-mcp-diagnostics-700
  test-mcp-desktop-mode-700
  test-mcp-docs-705
  test-date-time-663
  test-brave-newtab
  test-wallpaper-574
  test-wallpaper-611
  test-live-latest-release-646
  test-advanced-disks-562
  test-simple-install-regression-562
  test-advanced-disk-ui-562
  test-advanced-disk-exec-562
  test-shared-esp-562
  test-vm-advanced-password-scrub
  test-vm-advanced-commands
)

usage() {
  cat <<'EOF'
Usage: core/tests/run-all.sh [--list] [--filter PATTERN] [--help]

Runs the core/tests/run-*-tests.sh suites and the standalone core/tests/test-* scripts
that no suite runs. live-smoke.sh is not part of this offline run.

  --list             print the registered entry names, one per line, and exit 0
  --filter PATTERN   run only entries whose name matches PATTERN: a substring, or a
                     glob when PATTERN contains *, ? or [
  -h, --help         show this help

Each entry prints "PASS name SECONDS" or "FAIL name SECONDS" with the tail of its log.
The last line is "Passed: X, Failed: Y, Total: Z". Exit 0 when all passed, 1 otherwise
(also when --filter matches nothing).
EOF
}

die() { echo "run-all.sh: $*" >&2; exit 1; }

list_only=0
filter=''
filter_given=0
while (( $# )); do
  case $1 in
    --list) list_only=1 ;;
    --filter)
      (( $# >= 2 )) || die "--filter needs a pattern"
      filter=$2; filter_given=1; shift ;;
    --filter=*) filter=${1#--filter=}; filter_given=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option $1" ;;
  esac
  shift
done

# matches NAME: NAME matches the filter (everything matches when no filter was given).
matches() {
  local name=$1
  (( filter_given )) || return 0
  # The unquoted right-hand side is the glob match.
  # shellcheck disable=SC2053
  case $filter in
    *'*'*|*'?'*|*'['*) [[ $name == $filter ]] ;;
    *) [[ $name == *"$filter"* ]] ;;
  esac
}

# entry_path NAME: the script for an entry, .sh first, then .py. With
# DEMIARCH_RUN_ALL_REGISTRY (used by test-test-runners.sh) the path comes from that file.
entry_path() {
  if [[ -n ${DEMIARCH_RUN_ALL_REGISTRY:-} ]]; then
    awk -F '\t' -v n="$1" '$1 == n { print $2; exit }' "$DEMIARCH_RUN_ALL_REGISTRY"
    return
  fi
  if [[ -f $tests_directory/$1.sh ]]; then printf '%s' "$tests_directory/$1.sh"
  elif [[ -f $tests_directory/$1.py ]]; then printf '%s' "$tests_directory/$1.py"
  fi
}

entries=()
if [[ -n ${DEMIARCH_RUN_ALL_REGISTRY:-} ]]; then
  [[ -r $DEMIARCH_RUN_ALL_REGISTRY ]] || die "cannot read $DEMIARCH_RUN_ALL_REGISTRY"
  while IFS=$'\t' read -r name _; do
    [[ -n $name && $name != \#* ]] || continue
    matches "$name" && entries+=("$name")
  done < "$DEMIARCH_RUN_ALL_REGISTRY"
else
  for name in "${suites[@]}" "${standalone[@]}"; do
    matches "$name" && entries+=("$name")
  done
fi

if (( list_only )); then
  (( ${#entries[@]} )) && printf '%s\n' "${entries[@]}"
  exit 0
fi

if (( ${#entries[@]} == 0 )); then
  echo "run-all.sh: --filter '$filter' matched no entries" >&2
  echo "Passed: 0, Failed: 0, Total: 0"
  exit 1
fi

log_dir=${DEMIARCH_RUN_ALL_LOG_DIR:-}
if [[ -z $log_dir ]]; then
  log_dir=$(mktemp -d "${TMPDIR:-/tmp}/demiarch-run-all.XXXXXX") || die "cannot create a log directory"
fi
mkdir -p "$log_dir" || die "cannot create $log_dir"

now() { printf '%s' "${EPOCHREALTIME/,/.}"; }

passed=0 failed=0
for name in "${entries[@]}"; do
  path=$(entry_path "$name")
  log=$log_dir/$name.log
  start=$(now)
  rc=0
  if [[ -z $path ]]; then
    echo "missing: $tests_directory/$name.sh or .py" > "$log"
    rc=127
  elif [[ $path == *.py ]]; then
    (cd "$repo" && python3 "$path") > "$log" 2>&1 || rc=$?
  else
    (cd "$repo" && bash "$path") > "$log" 2>&1 || rc=$?
  fi
  elapsed=$(awk -v a="$start" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }')
  if (( rc == 0 )); then
    printf 'PASS %s %ss\n' "$name" "$elapsed"
    passed=$(( passed + 1 ))
  else
    printf 'FAIL %s %ss (exit %s, log %s)\n' "$name" "$elapsed" "$rc" "$log"
    tail -n 15 "$log" | sed 's/^/    /'
    failed=$(( failed + 1 ))
  fi
done

echo "Passed: $passed, Failed: $failed, Total: $(( passed + failed ))"
(( failed == 0 ))
