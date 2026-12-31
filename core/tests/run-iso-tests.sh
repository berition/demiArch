#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the netinstall ISO's pieces without root, a network, archiso or a terminal:
#   * iso/overlay/airootfs/usr/local/bin/demiarch-live: the Wi-Fi flow, the clock and keyring
#     helpers, fetching the newest or a tagged install.sh, retries, and the exit menu. Wi-Fi,
#     pacman, systemctl and the clock are stand-ins. "Downloads" are file:// URLs.
#   * iso/build.sh: --check-only, --help, and layering onto a stand-in releng profile.
#
#   core/tests/run-iso-tests.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# shellcheck disable=SC1090,SC2034,SC2016,SC2329,SC2317
# (the script under test is sourced by variable, stand-ins are called indirectly, and the
# single-quoted strings are text for other programs)
set -euo pipefail
unset DEMIARCH_INSTALL_LOG DEMIARCH_LIVE_LOG DEMIARCH_LIVE_BASE_URL DEMIARCH_LIVE_LIB \
  DEMIARCH_LIVE_RELEASES_URL DEMIARCH_LIVE_SYSNET DEMIARCH_ISO_RELENG DEMIARCH_TUI_IN \
  DEMIARCH_TUI_OUT

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/../.." && pwd)
overlay=$repo/iso/overlay/airootfs
live=$overlay/usr/local/bin/demiarch-live
fixtures=$tests_directory/fixtures
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

ESC=$'\x1d' ENTER=$'\n'
export DEMIARCH_INSTALL_LOG=$work/install.log TERM=xterm

# ───────────────────────────────────────────────────────────────────────────── stand-ins ──
# prepare: run inside a subshell after sourcing demiarch-live.
prepare() {
  LIVE_PLAIN=${LIVE_PLAIN:-1}
  LIVE_LOG=$work/live.log LIVE_INSTALL_LOG=$work/install.log
  LIVE_BASE_URL=file://$work/site LIVE_RELEASES_URL=file://$work/releases.json
  LIVE_LATEST_URL=file://$work/no-latest.json
  export DEMIARCH_LIVE_BUNDLED_DIR=$work/bundled
  LIVE_SYSNET=$work/net
  DEMIARCH_IWD_STATE_DIR=$work/iwd
  mkdir -p "$DEMIARCH_IWD_STATE_DIR"
  : > "$LIVE_LOG"
  sleep() { :; }
  rfkill() { :; }
  dmesg() { :; }
  live_online() { [[ -f $work/online ]]; }
  iwctl() {
    case $* in
      *get-networks*) cat "$fixtures/iwctl-get-networks.txt" ;;
      *scan*) ;;
      *connect*)
        printf '%s\n' "$*" >> "$work/iwctl.calls"
        local ssid=${*: -1} prof
        prof=$DEMIARCH_IWD_STATE_DIR/$(wiz_iwd_profile_name "$ssid").psk
        if [[ ! -f $prof ]] || grep -qxF "Passphrase=${WIFI_PASS:-secret}" "$prof"; then
          : > "$work/online"
        fi ;;
    esac
  }
  timedatectl() {
    case $* in
      *show*) echo "${NTP_SYNCED:-yes}" ;;
      *) printf 'timedatectl %s\n' "$*" >> "$work/system.calls" ;;
    esac
  }
  pacman() {
    printf 'pacman %s\n' "$*" >> "$work/system.calls"
    case $* in
      -Sy*) [[ ${PACMAN_SYNC_FAILS:-0} == 1 ]] && return 1 ;;
      -Qu*) [[ ${KEYRING_PENDING:-0} == 1 ]] && echo 'archlinux-keyring 1-1 -> 2-1' ;;
    esac
    return 0
  }
  pacman-key() { printf 'pacman-key %s\n' "$*" >> "$work/system.calls"; }
  systemctl() { printf 'systemctl %s\n' "$*" >> "$work/system.calls"; }
}

# fake_installer FILE [EXIT] [DONE]: an install.sh that records how it was run.
fake_installer() {
  mkdir -p "$(dirname "$1")"
  cat > "$1" <<EOF
#!/usr/bin/env bash
main() {
  local -r release_tag=${3:-v9.9.9}
  echo "\$0 from $1: \$*" > "$work/installer.ran"
  [[ "${4:-yes}" == yes ]] && echo "All done. Remove the USB stick, then type  reboot" \
    >> "$DEMIARCH_INSTALL_LOG"
  exit ${2:-0}
}
main "\$@"
EOF
}

# flow ANSWERS ARGS...: demiarch-live --plain with these answers, one line each. Output in
# $work/out.txt, the exit status in $status.
# refresh_bundled: record the checksum of the bundled fake installer again, after a test
# changed it (unless KEEP_BUNDLED_SUM=1, for the tamper tests).
refresh_bundled() {
  [[ ${KEEP_BUNDLED_SUM:-0} == 1 ]] && return 0
  [[ -f $work/bundled/install.sh ]] || return 0
  ( cd "$work/bundled" && sha256sum install.sh > install.sh.sha256 )
}

flow() {
  local answers=$1; shift
  status=0
  refresh_bundled
  rm -f "$work/system.calls" "$work/installer.ran" "$DEMIARCH_INSTALL_LOG"
  ( source "$live"; prepare; printf '%b' "$answers" | live_main --plain "$@" ) \
    > "$work/out.txt" 2>&1 || status=$?
}
out_has()  { grep -qF -- "$1" "$work/out.txt"; }
called()   { grep -qF -- "$1" "$work/system.calls" 2>/dev/null; }
log_has()  { grep -qF -- "$1" "$work/live.log"; }

reset_site() {
  rm -rf "$work/site" "$work/online" "$work/iwctl.calls" "$work/net" "$work/seen" "$work/iwd"
  mkdir -p "$work/net/wlan0/wireless"
  : > "$work/online"
  fake_installer "$work/site/staging/install.sh" 0 v0.1.4
  # The installer bundled on the stick, with the checksum iso/build.sh records.
  fake_installer "$work/bundled/install.sh" 0 v0.1.4
  ( cd "$work/bundled" && sha256sum install.sh > install.sh.sha256 )
  cat > "$work/releases.json" <<'JSON'
[
  {
    "tag_name": "iso-latest",
    "name": "demiArch netinstall ISO (latest)"
  },
  {
    "tag_name": "v0.1.4",
    "name": "v0.1.4"
  },
  {
    "tag_name": "v0.1.3",
    "name": "v0.1.3"
  }
]
JSON
}

# ─────────────────────────────────────────────────────────────────────────── Wi-Fi flow ──
offline_picker_joins_a_network_with_a_password() {
  reset_site; rm -f "$work/online"
  ( source "$live"; prepare; printf '1\nsecret\n' | live_connect ) > "$work/out.txt" 2>&1 || return 1
  out_has 'Pick your Wi-Fi network' && out_has 'Home Wi-Fi 5G' \
    && out_has 'Password needed, strong signal' && out_has 'No password, good signal' \
    && grep -qxF 'station wlan0 connect Home Wi-Fi 5G' "$work/iwctl.calls" \
    && ! grep -qF -- '--passphrase' "$work/iwctl.calls" \
    && [[ $(stat -c '%a' "$work/iwd/Home Wi-Fi 5G.psk") == 600 ]] \
    && grep -qxF 'Passphrase=secret' "$work/iwd/Home Wi-Fi 5G.psk"
}
open_network_asks_for_no_password() {
  reset_site; rm -f "$work/online"
  ( source "$live"; prepare; printf '2\n' | live_connect ) > "$work/out.txt" 2>&1 || return 1
  grep -qxF 'station wlan0 connect CoffeeShop' "$work/iwctl.calls" && ! out_has 'Password for'
}
hidden_network_uses_connect_hidden() {
  reset_site; rm -f "$work/online"
  ( source "$live"; prepare; printf '5\nSecret Net\n1\nsecret\n' | live_connect ) \
    > "$work/out.txt" 2>&1 || return 1
  grep -qF 'station wlan0 connect-hidden Secret Net' "$work/iwctl.calls" \
    && out_has 'Hidden network'
}
wrong_password_is_explained_then_retried() {
  reset_site; rm -f "$work/online"
  ( source "$live"; prepare; WIFI_PASS=right
    printf '1\nwrong\n\n1\nright\n' | live_connect ) > "$work/out.txt" 2>&1 || return 1
  out_has "Couldn't get online with \"Home Wi-Fi 5G\"" && [[ $(wc -l < "$work/iwctl.calls") == 2 ]] \
    && ! grep -qF -- '--passphrase' "$work/iwctl.calls" \
    && grep -qxF 'Passphrase=right' "$work/iwd/Home Wi-Fi 5G.psk"
}
no_adapter_waits_for_a_cable() {
  reset_site; rm -rf "$work/net"; mkdir -p "$work/net/eth0"; rm -f "$work/online"
  ( source "$live"; prepare
    live_wait_online() { : > "$work/online"; }
    printf '1\n' | live_connect ) > "$work/out.txt" 2>&1 || return 1
  out_has 'No Wi-Fi adapter was found' && out_has 'I plugged in a cable'
}
cable_option_in_the_picker_rechecks() {
  reset_site; rm -f "$work/online"
  ( source "$live"; prepare
    live_wait_online() { : > "$work/online"; }
    printf '6\n' | live_connect ) > "$work/out.txt" 2>&1 || return 1
  [[ ! -e $work/iwctl.calls ]]
}
more_options_leaves_the_picker_without_a_shell() {
  reset_site; rm -f "$work/online"
  local rc=0
  ( source "$live"; prepare; printf '7\n' | live_connect ) > "$work/out.txt" 2>&1 || rc=$?
  (( rc == 3 ))
}
online_check_ignores_a_wrong_clock() {
  # The probe must not fail on certificate dates: a stick with a dead clock battery is online.
  grep -qE '^live_online\(\) \{ curl -fsS -k ' "$live"
}
picker_works_full_screen() {
  reset_site; rm -f "$work/online"
  printf '%s' "${ENTER}secret${ENTER}" > "$work/keys"; : > "$work/raw"
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_ui_init; live_connect; rc=$?; live_ui_leave; exit "$rc" ) > "$work/out.txt" 2>&1 \
    || return 1
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  grep -qF 'Pick your Wi-Fi network' "$work/screens.txt" \
    && grep -qF 'Password for Home Wi-Fi 5G' "$work/screens.txt" \
    && grep -qF '● Connect' "$work/screens.txt" && grep -qF 'Enter Select' "$work/screens.txt" \
    && grep -qxF 'station wlan0 connect Home Wi-Fi 5G' "$work/iwctl.calls" \
    && ! grep -qF -- '--passphrase' "$work/iwctl.calls" \
    && grep -qxF 'Passphrase=secret' "$work/iwd/Home Wi-Fi 5G.psk"
}

# ─────────────────────────────────────────────────────────────── clock and signing keys ──
clock_uses_ntp_when_it_works() {
  reset_site; rm -f "$work/system.calls"
  ( source "$live"; prepare; live_clock_sync ) || return 1
  called 'timedatectl set-ntp true'
}
clock_falls_back_to_the_http_date() {
  reset_site; rm -f "$work/system.calls" "$work/date.call"
  local recent_date
  recent_date=$(LC_ALL=C date -u '+%a, %d %b %Y %H:%M:%S GMT')
  ( source "$live"; prepare; NTP_SYNCED=no
    curl() { printf 'HTTP/2 200\r\nDate: %s\r\n\r\n' "$recent_date"; }
    date() { if [[ $1 == -u && ${2:-} == -s ]]; then echo "$*" > "$work/date.call"; else command date "$@"; fi; }
    live_clock_sync ) || return 1
  grep -qxF -- "-u -s $recent_date" "$work/date.call"
}
clock_failure_is_reported() {
  reset_site
  ( source "$live"; prepare; NTP_SYNCED=no; curl() { return 7; }; live_clock_sync ) && return 1
  return 0
}
keyring_is_refreshed_when_newer() {
  reset_site; rm -f "$work/system.calls"
  ( source "$live"; prepare; KEYRING_PENDING=1; live_keyring_refresh ) || return 1
  called 'pacman -Sy --noconfirm' && called 'pacman -S --noconfirm --needed archlinux-keyring' \
    && called 'pacman-key --populate archlinux'
}
keyring_is_left_alone_when_current() {
  reset_site; rm -f "$work/system.calls"
  ( source "$live"; prepare; KEYRING_PENDING=0; live_keyring_refresh ) || return 1
  called 'pacman -Sy --noconfirm' && ! called 'pacman -S --noconfirm' \
    && ! called 'pacman-key --init' && called 'pacman-key --list-keys'
}
keyring_failure_returns_an_error() {
  reset_site
  ( source "$live"; prepare; PACMAN_SYNC_FAILS=1; live_keyring_refresh ) && return 1
  return 0
}
keyring_waits_for_the_boot_time_key_setup() {
  reset_site; rm -f "$work/system.calls" "$work/waits"
  ( source "$live"; prepare
    systemctl() { echo x >> "$work/waits"; [[ $(wc -l < "$work/waits") -lt 3 ]] && echo activating || echo active; }
    live_wait_pacman_init ) || return 1
  [[ $(wc -l < "$work/waits") == 3 ]]
}
keyring_waits_through_reloading() {
  reset_site; rm -f "$work/waits"
  ( source "$live"; prepare
    systemctl() { echo x >> "$work/waits"; [[ $(wc -l < "$work/waits") -lt 2 ]] && echo reloading || echo active; }
    live_wait_pacman_init ) || return 1
  [[ $(wc -l < "$work/waits") == 2 ]]
}
keyring_init_when_pacman_init_has_not_started() {
  # pacman-init is After=time-sync.target, so it can still be inactive after the clock
  # was set from an HTTP header. The empty gnupg tmpfs is then initialised here.
  reset_site; rm -f "$work/system.calls" "$work/keyring.ready"
  ( source "$live"; prepare; LIVE_PACMAN_INIT_GRACE=2
    systemctl() { echo inactive; }
    pacman-key() {
      printf 'pacman-key %s\n' "$*" >> "$work/system.calls"
      case $* in
        --list-keys) [[ -f $work/keyring.ready ]] || return 1 ;;
        --init) : > "$work/keyring.ready" ;;
      esac
    }
    live_keyring_refresh ) || return 1
  called 'pacman-key --init' && called 'pacman-key --populate archlinux' \
    && called 'pacman -Sy --noconfirm' && [[ -f $work/keyring.ready ]] \
    && grep -qF 'pacman-init is inactive, not waiting any longer' "$work/live.log"
}
keyring_init_when_pacman_init_failed() {
  reset_site; rm -f "$work/system.calls" "$work/keyring.ready"
  ( source "$live"; prepare
    systemctl() { echo failed; }
    pacman-key() {
      printf 'pacman-key %s\n' "$*" >> "$work/system.calls"
      case $* in
        --list-keys) [[ -f $work/keyring.ready ]] || return 1 ;;
        --init) : > "$work/keyring.ready" ;;
      esac
    }
    live_keyring_refresh ) || return 1
  called 'pacman-key --init' && called 'pacman-key --populate archlinux' \
    && grep -qF 'pacman-init failed' "$work/live.log"
}
keyring_init_when_wait_times_out_still_activating() {
  reset_site; rm -f "$work/system.calls" "$work/keyring.ready"
  ( source "$live"; prepare; LIVE_PACMAN_INIT_WAIT=2
    systemctl() { echo activating; }
    pacman-key() {
      printf 'pacman-key %s\n' "$*" >> "$work/system.calls"
      case $* in
        --list-keys) [[ -f $work/keyring.ready ]] || return 1 ;;
        --init) : > "$work/keyring.ready" ;;
      esac
    }
    live_keyring_refresh ) || return 1
  called 'pacman-key --init' && called 'pacman-key --populate archlinux' \
    && grep -qF 'timed out waiting for pacman-init' "$work/live.log"
}
keyring_skips_init_when_already_usable() {
  reset_site; rm -f "$work/system.calls"
  ( source "$live"; prepare
    systemctl() { echo inactive; }
    live_keyring_refresh ) || return 1
  ! called 'pacman-key --init' && called 'pacman -Sy --noconfirm'
}
getting_ready_offers_a_choice_when_a_step_fails() {
  reset_site
  flow '1\n' --version v0.1.5
  # Failing keyring, answer 2 = carry on anyway; then the installer runs, then Power off.
  rm -f "$work/system.calls"
  status=0
  ( source "$live"; prepare; PACMAN_SYNC_FAILS=1
    printf '2\n' | live_get_ready ) > "$work/out.txt" 2>&1 || return 1
  out_has "Couldn't finish getting ready" && out_has 'Updating the install keys' \
    && out_has "$work/live.log"
}
getting_ready_can_leave_for_the_menu() {
  reset_site
  local rc=0
  ( source "$live"; prepare; PACMAN_SYNC_FAILS=1
    printf '3\n' | live_get_ready ) > "$work/out.txt" 2>&1 || rc=$?
  (( rc == 3 ))
}

# ────────────────────────────────────────────────────────────────────────────── fetching ──
default_run_fetches_the_newest_install_sh() {
  reset_site
  flow '1\n2\n'
  (( status == 0 )) && grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && log_has "using the bundled installer $work/bundled/install.sh" \
    && log_has 'bundled installer installs v0.1.4' \
    && called 'systemctl poweroff' && out_has 'Welcome to demiArch' \
    && out_has 'demiArch is installed' && called 'timedatectl set-ntp true' \
    && called 'pacman -Sy --noconfirm'
}
version_flag_fetches_the_tagged_install_sh() {
  reset_site
  flow '2\n' --version v0.1.5
  (( status == 0 )) && grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && log_has "using the bundled installer $work/bundled/install.sh" \
    && ! out_has 'Welcome to demiArch'
}
version_without_the_v_is_accepted() {
  reset_site
  flow '2\n' --version 0.1.5
  grep -q 'bundled/install.sh:' "$work/installer.ran"
}
bad_versions_are_refused() {
  reset_site
  local v
  for v in foo 'v1.0.0/../../x' 'v1.2' '1.2.3;rm'; do
    flow '' --version "$v"
    (( status == 2 )) && out_has 'is not a release like v0.1.4' || return 1
    [[ ! -e $work/installer.ran ]] || return 1
  done
  flow '' --version
  (( status == 2 )) && out_has '--version needs a release'
}
extra_options_go_to_the_installer() {
  reset_site
  flow '1\n2\n' -- --dry-run --plain
  grep -qF ': --dry-run --plain' "$work/installer.ran"
}
list_versions_prints_release_tags_only() {
  reset_site
  ( source "$live"; prepare; live_main --list-versions ) > "$work/out.txt" 2>&1 || return 1
  [[ $(cat "$work/out.txt") == $'v0.1.4\nv0.1.3' ]]
}
advanced_page_lists_recent_releases() {
  reset_site
  # Welcome: 3 = Advanced: choose a version. Version page: 1 Stable, 2 Staging, 3 v0.1.4, 4 v0.1.3.
  flow '3\n4\n2\n'
  (( status == 0 )) && out_has 'Which version?' && out_has 'Stable (main)' && out_has 'Staging' \
    && out_has 'v0.1.4' && out_has 'v0.1.3' \
    && ! out_has 'iso-latest' && grep -q 'bundled/install.sh:' "$work/installer.ran"
}
older_pin_is_explained_before_it_runs() {
  reset_site
  fake_installer "$work/bundled/install.sh" 0 v0.1.2
  # --version v0.1.3 runs the bundled installer (no mutable download).
  flow '2\n' --version v0.1.3
  (( status == 0 )) && grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && log_has "using the bundled installer $work/bundled/install.sh"
}
newest_run_shows_no_release_notice() {
  reset_site
  flow '1\n2\n'
  ! out_has 'Which release will be installed'
}
advanced_can_type_a_version() {
  reset_site
  # Advanced, "Type a version" is item 5 (Stable, Staging, v0.1.4, v0.1.3, type).
  flow '3\n5\nv0.1.5\n2\n'
  grep -q 'bundled/install.sh:' "$work/installer.ran"
}
download_failure_asks_and_retries() {
  reset_site
  ( source "$live"; prepare
    curl() {
      if [[ $* == *install.sh* && ! -f $work/seen ]]; then : > "$work/seen"; return 22; fi
      command curl "$@"
    }
    printf '1\n2\n' | live_main --plain --channel staging --allow-unverified ) > "$work/out.txt" 2>&1 || return 1
  out_has "Couldn't download the installer" && [[ -f $work/installer.ran ]] \
    && [[ $(grep -c '^.* fetching ' "$work/live.log") == 2 ]]
}
download_that_is_not_a_script_is_refused() {
  reset_site
  printf '<html>404</html>\n' > "$work/bundled/install.sh"
  # Welcome 1; Back (Enter); the closed menu: 4 = power off.
  flow '1\n\n4\n'
  out_has "The installer on this stick can't be used" && out_has 'The installer closed' \
    && called 'systemctl poweroff' && [[ ! -e $work/installer.ran ]]
}


# channel_aware FILE: make a fake install.sh look like one that accepts --channel/--version.
channel_aware() {
  printf '%s\n' '      --channel)' '      --version)' >> "$1"
}

advanced_can_pick_staging() {
  reset_site
  channel_aware "$work/site/staging/install.sh"
  # Welcome 3 = Advanced: choose a version, version page 2 = Staging, then Power off (2).
  flow '3\n2\n2\n' --allow-unverified
  (( status == 0 )) && out_has 'Staging' \
    && grep -q 'site/staging/install.sh:' "$work/installer.ran" \
    && log_has "fetching file://$work/site/staging/install.sh" \
    && grep -qF ': --channel staging' "$work/installer.ran" \
    && ! out_has 'Which release will be installed'
}

advanced_stable_is_main() {
  reset_site
  # Welcome 3 = Advanced: choose a version, version page 1 = Stable (main), then Power off.
  flow '3\n1\n2\n'
  (( status == 0 )) && grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && log_has "using the bundled installer $work/bundled/install.sh" \
    && ! grep -qF -- '--channel' "$work/installer.ran"
}

advanced_stable_forwards_channel_when_supported() {
  reset_site
  channel_aware "$work/bundled/install.sh"
  flow '3\n1\n2\n'
  grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && grep -qF ': --channel main' "$work/installer.ran"
}

channel_flag_fetches_staging() {
  reset_site
  channel_aware "$work/site/staging/install.sh"
  flow '2\n' --channel staging --allow-unverified
  (( status == 0 )) && ! out_has 'Welcome to demiArch' \
    && grep -q 'site/staging/install.sh:' "$work/installer.ran" \
    && log_has "fetching file://$work/site/staging/install.sh" \
    && grep -qF ': --channel staging' "$work/installer.ran"
}

channel_equals_form_and_stable_alias() {
  reset_site
  channel_aware "$work/site/staging/install.sh"
  flow '2\n' --channel=staging --allow-unverified
  grep -q 'site/staging/install.sh:' "$work/installer.ran" \
    && grep -qF ': --channel staging' "$work/installer.ran" || return 1
  reset_site
  flow '2\n' --channel stable
  grep -q 'bundled/install.sh:' "$work/installer.ran" && ! out_has 'Welcome to demiArch'
}

channel_main_fetches_main() {
  reset_site
  channel_aware "$work/bundled/install.sh"
  flow '2\n' --channel main
  (( status == 0 )) && grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && grep -qF ': --channel main' "$work/installer.ran" && ! out_has 'Welcome to demiArch'
}

bad_channels_are_refused() {
  reset_site
  local c
  for c in beta 'staging/../main' 'main;rm'; do
    flow '' --channel "$c"
    (( status == 2 )) && out_has 'is not a channel (use main or staging)' || return 1
    [[ ! -e $work/installer.ran ]] || return 1
  done
  flow '' --channel
  (( status == 2 )) && out_has '--channel needs a name' || return 1
  flow '' --channel=
  (( status == 2 )) && out_has '--channel needs a name'
}

channel_and_version_conflict() {
  reset_site
  flow '' --channel staging --version v0.1.5
  (( status == 2 )) && out_has 'conflicts' && [[ ! -e $work/installer.ran ]] || return 1
  flow '' --version v0.1.5 --channel staging
  (( status == 2 )) && out_has 'conflicts' && [[ ! -e $work/installer.ran ]] || return 1
  flow '' --channel staging --channel main
  (( status == 2 )) && out_has 'conflicts'
}

version_flag_forwards_version_when_supported() {
  reset_site
  channel_aware "$work/bundled/install.sh"
  flow '2\n' --version v0.1.5
  grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && grep -qF ': --version v0.1.5' "$work/installer.ran"
}

older_installer_is_not_given_channel_flags() {
  reset_site
  # The released install.sh passes unknown options to core/install.sh, which rejects them.
  flow '2\n' --channel staging --allow-unverified
  grep -q 'site/staging/install.sh:' "$work/installer.ran" \
    && ! grep -qF -- '--channel' "$work/installer.ran" || return 1
  flow '2\n' --version v0.1.5
  grep -q 'bundled/install.sh:' "$work/installer.ran" \
    && ! grep -qF -- '--version' "$work/installer.ran"
}

caller_channel_after_dashdash_is_kept() {
  reset_site
  channel_aware "$work/site/staging/install.sh"
  flow '2\n' --channel staging --allow-unverified -- --dry-run
  grep -qF ': --channel staging --dry-run' "$work/installer.ran" \
    && [[ $(grep -o -- '--channel' "$work/installer.ran" | wc -l) == 1 ]]
}

staging_is_not_a_release_version() {
  reset_site
  ( source "$live"; prepare; live_valid_version staging ) && return 1
  ( source "$live"; prepare; live_valid_version v0.1.4 ) || return 1
  flow '' --version staging
  (( status == 2 )) && out_has 'is not a release like v0.1.4'
}

# ───────────────────────────────────────────────────────────────────────────── exit menu ──
installer_that_fails_ends_in_the_exit_menu() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  flow '1\n4\n'
  out_has 'The installer closed' && ! out_has 'demiArch is installed' \
    && called 'systemctl poweroff' && ! called 'systemctl reboot'
}
installer_quit_without_finishing_is_not_a_success() {
  reset_site
  fake_installer "$work/bundled/install.sh" 0 v0.1.4 no
  flow '1\n3\n'
  out_has 'The installer closed' && called 'systemctl reboot'
}
exit_menu_start_again_runs_the_installer_again() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  # Welcome 1, installer fails, menu 1 = start again: welcome 1 again, then power off (4).
  flow '1\n1\n1\n4\n'
  [[ $(grep -c 'Welcome to demiArch' "$work/out.txt") == 2 ]] && called 'systemctl poweroff'
}
exit_menu_rescue_shell_returns_to_the_prompt() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  flow '1\n2\n'
  (( status == 0 )) && out_has 'demiarch-install' && ! called 'systemctl reboot' \
    && ! called 'systemctl poweroff'
}
exit_menu_after_success_puts_restart_first() {
  reset_site
  flow '1\n1\n'
  out_has 'demiArch is installed' && called 'systemctl reboot'
}
exit_menu_in_the_closed_list_names_all_four_ways_out() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  flow '1\n4\n'
  out_has 'Start demiArch installer again' && out_has 'Open rescue shell' \
    && out_has 'Reboot' && out_has 'Power off'
}
esc_does_not_trap_the_exit_menu() {
  reset_site
  printf '%s' "${ESC}${ENTER}" > "$work/keys"; : > "$work/raw"
  local rc=0
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_exit_menu closed ) > "$work/out.txt" 2>&1 || rc=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  # Esc shows the same menu again; Enter then starts the installer again (status 0).
  (( rc == 0 )) && [[ $(grep -c 'The installer closed' "$work/screens.txt") -ge 2 ]]
}
full_screen_welcome_page() {
  reset_site
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_ui_init; live_welcome; rc=$?; live_ui_leave; exit "$rc" ) > "$work/out.txt" 2>&1 \
    || return 1
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  grep -qF 'Welcome to demiArch' "$work/screens.txt" && grep -qF 'Install demiArch' "$work/screens.txt" \
    && grep -qF 'Advanced: choose a version' "$work/screens.txt" \
    && grep -qF '● Connect' "$work/screens.txt" && grep -qF '○ Get ready' "$work/screens.txt" \
    && grep -qF 'Nothing on this computer is changed' "$work/screens.txt"
}
full_screen_run_ends_on_the_done_page() {
  reset_site
  # A file replays from its start for every page set (a real keyboard does not), so one Enter
  # is both "Install demiArch" and, on the last page, "Reboot".
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"
  status=0; rm -f "$work/system.calls"
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_main ) > "$work/out.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 )) && grep -qF 'demiArch is installed' "$work/screens.txt" \
    && grep -qF 'Power off' "$work/screens.txt" && called 'systemctl reboot'
}

# ───────────────────────────────────────────────────────────── tarball download handoff ──
# handoff_installer EXIT: an install.sh that records the screen and where its output goes
# while it "downloads" the tarball, the way the real bootstrap prints in plain text.
handoff_installer() {
  mkdir -p "$work/site/main"
  cat > "$work/bundled/install.sh" <<SCRIPT
#!/usr/bin/env bash
main() {
  local -r release_tag=v9.9.9
  cp "$work/raw" "$work/raw.at-start" 2>/dev/null || : > "$work/raw.at-start"
  echo "BOOTSTRAP-PLAIN-OUTPUT downloading tarball"
  echo "BOOTSTRAP-STDERR unpacking" >&2
  printf '%s\n' "\$*" > "$work/installer.ran"
  [[ -z \${HANDOFF_SLEEP:-} ]] || sleep "\$HANDOFF_SLEEP"
  [[ "${1:-0}" != 0 ]] || echo "All done. Remove the USB stick, then type  reboot" \
    >> "$DEMIARCH_INSTALL_LOG"
  exit ${1:-0}
}
main "\$@"
SCRIPT
  refresh_bundled
}

# handoff_screen FILE: the drawn pages of a captured TUI output, escape codes removed.
handoff_screen() {
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$1"
}

welcome_offers_advanced_disks_and_defaults_to_guided() {
  reset_site
  # Enter on the welcome page takes the default, then Power off.
  flow '\n2\n'
  (( status == 0 )) && out_has 'Choose 1-4, or q to go back [1]:' \
    && out_has '  1) Install demiArch' \
    && out_has '  2) Advanced (manual partitions, dual boot)' \
    && out_has 'Keeps your existing partitions.' && out_has '(dual boot).' \
    && [[ $(cat "$work/installer.ran") == *"/bundled/install.sh: " ]] || return 1
  flow '1\n2\n'
  (( status == 0 )) && [[ $(cat "$work/installer.ran") == *"/bundled/install.sh: " ]]
}
welcome_advanced_disks_starts_advanced_mode() {
  reset_site
  flow '2\n2\n'
  (( status == 0 )) && grep -qE '/bundled/install.sh: --advanced$' "$work/installer.ran" || return 1
  flow '2\n2\n' -- --dry-run --plain
  (( status == 0 )) && grep -qF 'bundled/install.sh: --advanced --dry-run --plain' "$work/installer.ran"
}
welcome_advanced_disks_failure_does_not_start_guided() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  flow '2\n4\n'
  (( status == 0 )) && out_has 'The installer closed' && called 'systemctl poweroff' \
    && grep -qF 'bundled/install.sh: --advanced' "$work/installer.ran" \
    && [[ $(grep -c 'starting the installer' "$work/live.log") == 1 ]]
}
welcome_advanced_disks_restarts_on_the_default() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  # Advanced fails, start again, Enter takes the guided default, then Power off.
  flow '2\n1\n\n4\n'
  (( status == 0 )) && [[ $(cat "$work/installer.ran") == *"/bundled/install.sh: " ]] \
    && grep -q 'starting the installer --advanced$' "$work/live.log"
}
full_screen_welcome_selects_advanced_disks() {
  reset_site
  local keys rc
  for keys in "$ENTER" "j$ENTER"; do
    printf '%s' "$keys" > "$work/keys"; : > "$work/raw"
    rc=0
    ( source "$live"; prepare; LIVE_PLAIN=0
      DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
      live_ui_init; live_welcome || exit 1; live_ui_leave
      printf 'advanced=%s\n' "$LIVE_ADVANCED" ) > "$work/out.txt" 2>&1 || rc=$?
    (( rc == 0 )) || return 1
    handoff_screen "$work/raw" > "$work/screens.txt"
    if [[ $keys == "$ENTER" ]]; then
      out_has 'advanced=0' \
        && grep -qF '❯ Install demiArch' "$work/screens.txt" \
        && grep -qF 'Advanced (manual partitions, dual boot)' "$work/screens.txt" || return 1
    else
      out_has 'advanced=1' \
        && grep -qF '❯ Advanced (manual partitions, dual boot)' "$work/screens.txt" \
        && grep -qF 'Keeps your existing partitions.' "$work/screens.txt" || return 1
    fi
  done
}

full_screen_keeps_the_tui_during_the_tarball_download() {
  reset_site; handoff_installer 0
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"; rm -f "$work/raw.at-start"
  status=0
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_main ) > "$work/out.txt" 2>&1 || status=$?
  handoff_screen "$work/raw.at-start" > "$work/at-start.txt"
  # While install.sh ran, the pages were still up: entered, not left, showing the handoff page.
  (( status == 0 )) && [[ -f $work/installer.ran ]] \
    && grep -qF -- $'\033[?1049h' "$work/raw.at-start" \
    && ! grep -qF -- $'\033[?1049l' "$work/raw.at-start" \
    && grep -qF 'Getting demiArch' "$work/at-start.txt" \
    && grep -qF 'Downloading demiArch' "$work/at-start.txt" \
    && grep -qF 'Starting the installer' "$work/at-start.txt" \
    && ! grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' "$work/at-start.txt" \
    && ! grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' "$work/out.txt" \
    && grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' "$DEMIARCH_INSTALL_LOG" \
    && grep -qF 'BOOTSTRAP-STDERR' "$DEMIARCH_INSTALL_LOG" \
    && grep -qF 'demiArch is installed' <(handoff_screen "$work/raw")
}

full_screen_restores_the_terminal_when_the_installer_fails() {
  reset_site; handoff_installer 1
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"; rm -f "$work/raw.at-start"
  status=0
  # live_session, not live_main: the exit menu's first item is "start again", and a key file
  # replays its Enter for every page, which would start the failing installer forever.
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_session ) > "$work/out.txt" 2>&1 || status=$?
  handoff_screen "$work/raw.at-start" > "$work/at-start.txt"
  (( status == 10 )) && ! grep -qF -- $'\033[?1049l' "$work/raw.at-start" \
    && grep -qF 'Getting demiArch' "$work/at-start.txt" \
    && grep -qF 'BOOTSTRAP-STDERR' "$DEMIARCH_INSTALL_LOG" \
    && grep -qF -- $'\033[?1049l' "$work/raw" \
    && [[ $(tail -c 20 "$work/raw") == *$'\033[?1049l'* ]]
}

full_screen_restores_the_terminal_on_sigterm() {
  reset_site; handoff_installer 0
  # Earlier handoff tests leave installer.ran behind; remove it so the wait below sees this
  # run's install.sh start, not a stale file, and SIGTERM lands during the download.
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"; rm -f "$work/installer.ran"
  local pid waited=0
  ( source "$live"; prepare; LIVE_PLAIN=0; export HANDOFF_SLEEP=20
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_session ) > "$work/out.txt" 2>&1 &
  pid=$!
  while (( waited < 100 )) && [[ ! -f $work/installer.ran ]]; do sleep 0.1; waited=$(( waited + 1 )); done
  [[ -f $work/installer.ran ]] || { kill -KILL "$pid" 2>/dev/null; return 1; }
  ! grep -qF -- $'\033[?1049l' "$work/raw" || return 1
  kill -TERM "$pid"
  wait "$pid" 2>/dev/null || true
  grep -qF -- $'\033[?1049l' "$work/raw"
}

full_screen_gives_the_screen_back_for_a_plain_installer() {
  reset_site; handoff_installer 0
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"; rm -f "$work/raw.at-start"
  status=0
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_main -- --plain ) > "$work/out.txt" 2>&1 || status=$?
  grep -qF -- '--plain' "$work/installer.ran" \
    && grep -qF -- $'\033[?1049l' "$work/raw.at-start" \
    && ! grep -qF 'Getting demiArch' <(handoff_screen "$work/raw.at-start") \
    && grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' "$work/out.txt"
}

plain_run_keeps_the_bootstrap_output_visible() {
  reset_site; handoff_installer 0
  flow $'1\n2\n'
  [[ -f $work/installer.ran ]] && out_has 'BOOTSTRAP-PLAIN-OUTPUT' \
    && out_has 'BOOTSTRAP-STDERR' && ! out_has 'Getting demiArch' \
    && ! grep -qF -- $'\033[?1049h' "$work/out.txt"
}

# ──────────────────────────────────────────────────────────────────── overlay and build ──
installer_wrapper_and_help() {
  local wrapper=$overlay/usr/local/bin/demiarch-install
  [[ -L $wrapper && $(readlink "$wrapper") == demiarch-live ]] || return 1
  "$wrapper" --help > "$work/out.txt" 2>&1 || return 1
  out_has 'demiarch-live --version v0.1.4' && out_has 'demiarch-install' \
    && out_has '--list-versions'
  local rc=0
  "$wrapper" --nonsense > "$work/out.txt" 2>&1 || rc=$?
  (( rc == 2 )) && out_has 'unknown option --nonsense'
}
tty1_starts_the_installer_and_the_others_do_not() {
  local bin=$work/zbin script=$overlay/root/.zprofile
  rm -rf "$bin"; mkdir -p "$bin"
  printf '#!/bin/sh\necho "${FAKE_TTY:-/dev/tty1}"\n' > "$bin/tty"
  printf '#!/bin/sh\necho started >> "%s/started"\n' "$work" > "$bin/demiarch-live"
  printf '#!/bin/sh\n[ "${FAKE_SHELL:-no}" = yes ]\n' > "$bin/grep"
  chmod +x "$bin"/*
  rm -f "$work/started"
  PATH=$bin:$PATH bash "$script"
  [[ $(wc -l < "$work/started") == 1 ]] || return 1
  rm -f "$work/started"; FAKE_TTY=/dev/tty2 PATH=$bin:$PATH bash "$script"
  [[ ! -e $work/started ]] || return 1
  FAKE_TTY=/dev/tty3 PATH=$bin:$PATH bash "$script"
  [[ ! -e $work/started ]] || return 1
  FAKE_SHELL=yes PATH=$bin:$PATH bash "$script"
  [[ ! -e $work/started ]] || return 1
  # Not started twice from nested shells.
  DEMIARCH_LIVE_STARTED=1 PATH=$bin:$PATH bash "$script"
  [[ ! -e $work/started ]]
}
tty1_autologin_is_not_replaced() {
  # releng already logs root in on tty1; the overlay must not ship its own getty override,
  # which would hide upstream changes. The launcher lives in root/.zprofile alone.
  [[ ! -e $overlay/etc/systemd/system/getty@tty1.service.d ]] \
    && [[ ! -e $overlay/root/.zlogin ]] && [[ -f $overlay/root/.zprofile ]]
}
branding_is_complete() {
  ( declare -A file_permissions=(); source "$repo/iso/profiledef.sh"
    [[ $iso_name == demiarch-netinstall && $iso_label =~ ^DEMIARCH_[0-9]{6}$ ]] \
      && [[ $iso_publisher == demiArch* && $iso_application == *netinstall* ]] \
      && [[ ${file_permissions[/usr/local/bin/demiarch-live]} == 0:0:755 ]] )
}
build_check_only_passes() {
  bash "$repo/iso/build.sh" --check-only > "$work/out.txt" 2>&1 && out_has 'look right'
}
build_help_lists_the_options() {
  bash "$repo/iso/build.sh" --help > "$work/out.txt" 2>&1 \
    && out_has '--out DIR' && out_has '--work DIR' && out_has '--check-only' \
    && out_has 'demiarch-netinstall-<date>-x86_64.iso'
}
build_refuses_unknown_options_and_non_root() {
  local rc=0
  bash "$repo/iso/build.sh" --bogus > "$work/out.txt" 2>&1 || rc=$?
  (( rc != 0 )) && out_has 'unknown option' || return 1
  (( EUID != 0 )) || return 0
  rc=0
  DEMIARCH_ISO_RELENG=$work/none bash "$repo/iso/build.sh" > "$work/out.txt" 2>&1 || rc=$?
  (( rc != 0 )) && out_has 'needs root'
}
build_layers_the_overlay_onto_releng() {
  local releng=$work/releng stage=$work/stage
  rm -rf "$releng" "$stage"
  mkdir -p "$releng"/{airootfs/etc,syslinux,efiboot/loader/entries,grub}
  cat > "$releng/profiledef.sh" <<'EOF'
iso_name="archlinux"
iso_label="ARCH_202601"
file_permissions=(["/etc/shadow"]="0:0:400")
EOF
  printf 'root:x\n' > "$releng/airootfs/etc/shadow"
  printf 'MENU TITLE Arch Linux\nMENU BACKGROUND splash.png\n' > "$releng/syslinux/archiso_head.cfg"
  printf 'MENU LABEL Arch Linux install medium (%%ARCH%%, BIOS)\nAPPEND archisobasedir=%%INSTALL_DIR%% %%KERNEL_PARAMS%%\nMENU LABEL Arch Linux install medium with speakup screen reader (%%ARCH%%, BIOS)\n' \
    > "$releng/syslinux/archiso_sys-linux.cfg"
  printf 'title    Arch Linux install medium (%%ARCH%%, UEFI)\noptions  archisobasedir=%%INSTALL_DIR%% %%KERNEL_PARAMS%%\n' \
    > "$releng/efiboot/loader/entries/01-archiso-linux.conf"
  printf 'menuentry "Arch Linux install medium (%%ARCH%%, ${archiso_platform})" {\n}\n' > "$releng/grub/grub.cfg"
  printf '[options]\n#DisableSandbox\n' > "$releng/pacman.conf"
  bash "$repo/iso/build.sh" --releng "$releng" --stage-only "$stage" --no-sandbox \
    > "$work/out.txt" 2>&1 || return 1
  grep -qxF 'MENU TITLE demiArch' "$stage/syslinux/archiso_head.cfg" \
    && grep -qF 'MENU LABEL demiArch Installer (%ARCH%, BIOS)' "$stage/syslinux/archiso_sys-linux.cfg" \
    && grep -qF 'demiArch Installer with speech (screen reader) (%ARCH%, BIOS)' \
      "$stage/syslinux/archiso_sys-linux.cfg" \
    && grep -qF 'APPEND archisobasedir=%INSTALL_DIR% %KERNEL_PARAMS%' \
      "$stage/syslinux/archiso_sys-linux.cfg" \
    && grep -qF 'title    demiArch Installer (%ARCH%, UEFI)' \
      "$stage/efiboot/loader/entries/01-archiso-linux.conf" \
    && grep -qF 'menuentry "demiArch Installer (%ARCH%, ${archiso_platform})"' "$stage/grub/grub.cfg" \
    && ! grep -rqF 'Arch Linux install medium' "$stage" \
    && grep -qxF 'DisableSandbox' "$stage/pacman.conf" \
    && grep -qF 'iso_name="demiarch-netinstall"' "$stage/profiledef.sh" \
    && [[ $(grep -c 'iso_name=' "$stage/profiledef.sh") == 2 ]] \
    && grep -qF '["/etc/shadow"]' "$stage/profiledef.sh" \
    && [[ -x $stage/airootfs/usr/local/bin/demiarch-live ]] \
    && [[ -L $stage/airootfs/usr/local/bin/demiarch-install ]] \
    && [[ -f $stage/airootfs/root/.zprofile && -f $stage/airootfs/etc/hostname ]] \
    && cmp -s "$repo/core/lib/wizard.sh" "$stage/airootfs/usr/local/lib/demiarch/wizard.sh" \
    && [[ -f $stage/airootfs/etc/shadow ]] \
    && [[ $(cat "$stage/airootfs/etc/demiarch-iso-build") =~ ^[0-9]+$ ]]
}
build_notices_a_releng_it_no_longer_understands() {
  local releng=$work/releng2 rc=0
  rm -rf "$releng"; mkdir -p "$releng"/{airootfs,syslinux}
  printf 'iso_name="archlinux"\n' > "$releng/profiledef.sh"
  printf 'MENU TITLE Something else\n' > "$releng/syslinux/archiso_head.cfg"
  bash "$repo/iso/build.sh" --releng "$releng" --stage-only "$work/stage2" \
    > "$work/out.txt" 2>&1 || rc=$?
  (( rc != 0 )) && out_has 'no longer match'
}
workflow_builds_the_iso_the_free_way() {
  local wf=$repo/.github/workflows/build-iso.yml
  grep -q '^  workflow_dispatch:' "$wf" && grep -q 'publish_release:' "$wf" \
    && grep -q 'type: boolean' "$wf" && grep -q 'cron:' "$wf" \
    && grep -qE 'image: archlinux@sha256:[0-9a-f]{64}' "$wf" && grep -q 'options: --privileged' "$wf" \
    && grep -q 'archiso squashfs-tools libisoburn mtools dosfstools edk2-ovmf' "$wf" \
    && grep -q 'iso/build.sh' "$wf" && grep -q 'upload-artifact' "$wf" \
    && grep -q 'iso-latest' "$wf" && grep -q 'contents: write' "$wf" \
    && grep -q 'demiarch-netinstall-x86_64.iso' "$wf"
}

reset_site
check "offline: the Wi-Fi picker joins a network with a password" offline_picker_joins_a_network_with_a_password
check "offline: an open network asks for no password" open_network_asks_for_no_password
check "offline: a hidden network uses connect-hidden" hidden_network_uses_connect_hidden
check "offline: a wrong password is explained, then retried" wrong_password_is_explained_then_retried
check "offline: no Wi-Fi adapter waits for a cable" no_adapter_waits_for_a_cable
check "offline: 'I plugged in a cable' checks again" cable_option_in_the_picker_rechecks
check "offline: More options leaves without a shell" more_options_leaves_the_picker_without_a_shell
check "offline: the online probe ignores certificate dates" online_check_ignores_a_wrong_clock
check "offline: the picker works full screen" picker_works_full_screen
check "clock: network time is asked for" clock_uses_ntp_when_it_works
check "clock: blocked NTP falls back to the HTTP date" clock_falls_back_to_the_http_date
check "clock: a failure is reported" clock_failure_is_reported
check "keyring: a newer archlinux-keyring is installed" keyring_is_refreshed_when_newer
check "keyring: a current one is left alone" keyring_is_left_alone_when_current
check "keyring: a failed refresh returns an error" keyring_failure_returns_an_error
check "keyring: waits for the boot-time key setup" keyring_waits_for_the_boot_time_key_setup
check "keyring: waits through reloading as well as activating" keyring_waits_through_reloading
check "keyring: initialises itself when pacman-init has not started" keyring_init_when_pacman_init_has_not_started
check "keyring: initialises itself when pacman-init failed" keyring_init_when_pacman_init_failed
check "keyring: initialises itself after an activating timeout" keyring_init_when_wait_times_out_still_activating
check "keyring: skips --init when the keyring is already usable" keyring_skips_init_when_already_usable
check "ready: a failed step offers try again or carry on" getting_ready_offers_a_choice_when_a_step_fails
check "ready: a failed step can go to the menu" getting_ready_can_leave_for_the_menu
check "fetch: the default run downloads the newest install.sh" default_run_fetches_the_newest_install_sh
check "fetch: --version uses the tagged install.sh" version_flag_fetches_the_tagged_install_sh
check "fetch: --version 0.1.5 means v0.1.5" version_without_the_v_is_accepted
check "fetch: odd version strings are refused" bad_versions_are_refused
check "fetch: options after -- go to the installer" extra_options_go_to_the_installer
check "fetch: --list-versions prints release tags only" list_versions_prints_release_tags_only
check "fetch: Advanced lists recent releases" advanced_page_lists_recent_releases
check "fetch: Advanced can take a typed version" advanced_can_type_a_version
check "fetch: a version whose script pins an older release says so" older_pin_is_explained_before_it_runs
check "fetch: the newest run shows no release notice" newest_run_shows_no_release_notice
check "fetch: a failed download asks, then retries" download_failure_asks_and_retries
check "fetch: Advanced can pick Staging" advanced_can_pick_staging
check "fetch: Advanced Stable (main) downloads main" advanced_stable_is_main
check "fetch: Stable forwards --channel main when install.sh supports it" advanced_stable_forwards_channel_when_supported
check "fetch: --channel staging downloads staging/install.sh" channel_flag_fetches_staging
check "fetch: --channel=staging and stable alias work" channel_equals_form_and_stable_alias
check "fetch: --channel main downloads main" channel_main_fetches_main
check "fetch: invalid channels are refused" bad_channels_are_refused
check "fetch: --channel and --version conflict" channel_and_version_conflict
check "fetch: --version forwards --version when supported" version_flag_forwards_version_when_supported
check "fetch: older install.sh is not given unknown channel flags" older_installer_is_not_given_channel_flags
check "fetch: options after -- are kept beside the channel" caller_channel_after_dashdash_is_kept
check "fetch: staging is not accepted as a release version" staging_is_not_a_release_version
check "fetch: a download that isn't a script is refused" download_that_is_not_a_script_is_refused
check "exit: a failing installer ends in the menu" installer_that_fails_ends_in_the_exit_menu
check "exit: leaving the installer early is not a success" installer_quit_without_finishing_is_not_a_success
check "exit: Start again runs the guided flow again" exit_menu_start_again_runs_the_installer_again
check "exit: the rescue shell option returns to the prompt" exit_menu_rescue_shell_returns_to_the_prompt
check "exit: after an install, Reboot comes first" exit_menu_after_success_puts_restart_first
check "exit: all four ways out are offered" exit_menu_in_the_closed_list_names_all_four_ways_out
check "exit: Esc never traps the menu" esc_does_not_trap_the_exit_menu
check "full screen: the welcome page" full_screen_welcome_page
check "welcome: Advanced disks entry, guided install remains the default" welcome_offers_advanced_disks_and_defaults_to_guided
check "welcome: Advanced disks starts Advanced mode" welcome_advanced_disks_starts_advanced_mode
check "welcome: failed Advanced install does not start the guided install" welcome_advanced_disks_failure_does_not_start_guided
check "welcome: starting again after Advanced offers the guided default" welcome_advanced_disks_restarts_on_the_default
check "full screen: the welcome page selects Advanced disks" full_screen_welcome_selects_advanced_disks
check "full screen: a finished install ends on the done page" full_screen_run_ends_on_the_done_page
check "handoff: full screen stays up while install.sh downloads the tarball" full_screen_keeps_the_tui_during_the_tarball_download
check "handoff: a failing installer gives the terminal back before the exit menu" full_screen_restores_the_terminal_when_the_installer_fails
check "handoff: SIGTERM during the download gives the terminal back" full_screen_restores_the_terminal_on_sigterm
check "handoff: --plain for the installer gives the screen back first" full_screen_gives_the_screen_back_for_a_plain_installer
check "handoff: a plain run still shows the bootstrap output" plain_run_keeps_the_bootstrap_output_visible
check "overlay: demiarch-install is a wrapper with help" installer_wrapper_and_help
check "overlay: only tty1 starts the installer" tty1_starts_the_installer_and_the_others_do_not
check "overlay: releng's own tty1 login is left alone" tty1_autologin_is_not_replaced
check "overlay: the ISO is branded" branding_is_complete
check "build: --check-only passes" build_check_only_passes
check "build: --help lists the options" build_help_lists_the_options
check "build: unknown options and non-root builds are refused" build_refuses_unknown_options_and_non_root
check "build: the overlay layers onto a releng profile" build_layers_the_overlay_onto_releng
check "build: a changed releng is noticed" build_notices_a_releng_it_no_longer_understands
check "workflow: the free Actions build is wired up" workflow_builds_the_iso_the_free_way

# ───────────────────────────────────────────────────────────── failure output (#444) ──
full_screen_failure_shows_the_captured_output() {
  reset_site; handoff_installer 1
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"; rm -f "$work/raw.at-start"
  status=0
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_session ) > "$work/out.txt" 2>&1 || status=$?
  (( status == 10 )) && grep -qF 'The installer stopped (exit status 1).' "$work/out.txt" \
    && grep -qF 'BOOTSTRAP-STDERR' "$work/out.txt" \
    && grep -qF 'Press Enter to continue.' "$work/out.txt" \
    && grep -qF -- $'\033[?1049l' "$work/raw"
}

full_screen_failure_keeps_visible_output_until_enter() {
  reset_site; handoff_installer 1
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"
  status=0
  # --plain makes the installer print on the terminal, so the screen is given back first.
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_session -- --plain ) > "$work/out.txt" 2>&1 || status=$?
  (( status == 10 )) && grep -qF 'BOOTSTRAP-STDERR' "$work/out.txt" \
    && grep -qF 'The installer stopped (exit status 1).' "$work/out.txt" \
    && grep -qF 'Press Enter to continue.' "$work/out.txt"
}

full_screen_success_does_not_pause_for_a_failure() {
  reset_site; handoff_installer 0
  printf '%s' "$ENTER" > "$work/keys"; : > "$work/raw"
  status=0
  ( source "$live"; prepare; LIVE_PLAIN=0
    DEMIARCH_TUI_IN=$work/keys DEMIARCH_TUI_OUT=$work/raw
    live_session ) > "$work/out.txt" 2>&1 || status=$?
  (( status == 0 )) && ! grep -qF 'The installer stopped' "$work/out.txt" \
    && ! grep -qF 'Press Enter to continue.' "$work/out.txt"
}

plain_failure_does_not_add_a_pause() {
  reset_site
  fake_installer "$work/bundled/install.sh" 1 v0.1.4 no
  flow '1\n4\n'
  out_has 'The installer closed' && ! out_has 'Press Enter to continue.' \
    && called 'systemctl poweroff'
}

check "failure: full-screen run shows captured installer output" full_screen_failure_shows_the_captured_output
check "failure: full-screen run keeps visible output until Enter" full_screen_failure_keeps_visible_output_until_enter
check "failure: full-screen success does not pause" full_screen_success_does_not_pause_for_a_failure
check "failure: plain run does not add a pause" plain_failure_does_not_add_a_pause

# ───────────────────────────────────────────── guided installer terminal after the handoff ──
# Since the "Getting demiArch" handoff page, install.sh runs with its output sent to the
# install log, so its standard output is a file. The guided installer must still use the
# full-screen pages on the real terminal (it used to fall back to plain questions, whose
# prompt went only to the log, and tty1 stayed on "Getting demiArch").
# The fake bootstrap behaves like the real one: it prints plain download text, then starts
# core/install.sh with standard input from /dev/tty. The stub core/install.sh records what
# it sees and, like the real guided installer, draws through wizard.sh and writes the
# "All done" line to the install log once the install runs.
tty_bootstrap() {
  mkdir -p "$work/bundled/core/lib" "$work/core"
  cp "$repo/core/lib/wizard.sh" "$work/core/wizard.sh"
  cat > "$work/core/install.sh" <<SCRIPT
#!/usr/bin/env bash
# Stub core/install.sh: record the terminal it was given, draw one guided page, finish.
{
  printf 'stdin_tty='; [[ -t 0 ]] && echo yes || echo no
  printf 'stdout_tty='; [[ -t 1 ]] && echo yes || echo no
  printf 'tui_in=%s\n' "\${DEMIARCH_TUI_IN:-}"
  printf 'args=%s\n' "\$*"
} > "$work/core.seen"
echo "CORE-PLAIN-OUTPUT should not be drawn over the pages"
# shellcheck source=/dev/null
source "$work/core/wizard.sh"
if [[ -z \${NO_TUI_STUB:-} ]] && wiz_available; then
  echo guided > "$work/core.mode"
  wiz_init
  WIZ_STEPS=(Welcome Drive Review Install Done)
  wiz_message Welcome "CORE-GUIDED-PAGE" "The guided installer is on the terminal." "Continue" || true
  # The install itself: output goes to the install log, as wiz_install_begin does.
  printf '\n==> All done. Remove the USB stick, then type  reboot  to start your new system.\n' \
    >> "${DEMIARCH_INSTALL_LOG:-/tmp/demiarch-install.log}"
  wiz_leave
else
  echo plain > "$work/core.mode"
  # Plain mode prints its progress on standard output, which is the install log here.
  printf '\n==> All done. Remove the USB stick, then type  reboot  to start your new system.\n'
  printf 'Install onto this drive? Everything on it will be erased. [y/N]: ' >&2
  read -r -t 5 _ < /dev/tty || true
fi
exit 0
SCRIPT
  cat > "$work/bundled/install.sh" <<SCRIPT
#!/usr/bin/env bash
main() {
  local -r release_tag=v9.9.9
  cp "$work/typescript" "$work/typescript.at-start" 2>/dev/null || : > "$work/typescript.at-start"
  echo "BOOTSTRAP-PLAIN-OUTPUT downloading tarball"
  echo "BOOTSTRAP-STDERR unpacking" >&2
  printf '%s\n' "\$*" > "$work/installer.ran"
  local plain=''
  for a in "\$@"; do case \$a in --plain|--yes|--dry-run) plain=1 ;; esac; done
  if { : < /dev/tty; } 2>/dev/null; then
    NO_TUI_STUB=\$plain bash "$work/core/install.sh" "\$@" < /dev/tty
  else
    NO_TUI_STUB=\$plain bash "$work/core/install.sh" "\$@" < /dev/null
  fi
}
main "\$@"
SCRIPT
  refresh_bundled
}

# tty_live_run OUTFILE [ARGS...]: demiarch-live on a real pseudo-terminal, full-screen pages,
# no DEMIARCH_TUI_IN/OUT hooks, with Enter pressed a few times (welcome, the stub's page,
# the exit menu's Reboot).
tty_live_run() {
  local typescript=$1; shift
  local driver=$work/tty-driver.sh
  cat > "$driver" <<DRIVER
source "$live"
$(declare -f prepare)
work=$(printf '%q' "$work") fixtures=$(printf '%q' "$fixtures")
prepare
LIVE_PLAIN=0
live_main $( (( $# )) && printf "%q " "$@")
DRIVER
  rm -f "$work/core.seen" "$work/core.mode" "$work/installer.ran" "$DEMIARCH_INSTALL_LOG"
  : > "$typescript"
  ( sleep 1; printf '\r'; sleep 1.5; printf '\r'; sleep 1.5; printf '\r'; sleep 3 ) \
    | timeout 30 script -qefc "stty rows 30 cols 100; bash $(printf '%q' "$driver")" "$typescript" \
    > /dev/null 2>&1 || true
}

tty_screen() {
  sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g' "$1" | tr '\r' '\n'
}

keep_tui_gives_the_guided_installer_the_terminal() {
  reset_site; tty_bootstrap
  tty_live_run "$work/typescript"
  [[ -f $work/core.mode ]] || return 1
  [[ $(cat "$work/core.mode") == guided ]] \
    && grep -qF 'CORE-GUIDED-PAGE' <(tty_screen "$work/typescript") \
    && ! grep -qF 'Install onto this drive?' "$DEMIARCH_INSTALL_LOG"
}

keep_tui_still_detects_a_finished_install() {
  reset_site; tty_bootstrap
  tty_live_run "$work/typescript"
  grep -qF 'All done. Remove the USB stick' "$DEMIARCH_INSTALL_LOG" \
    && grep -qF 'demiArch is installed' <(tty_screen "$work/typescript")
}

keep_tui_keeps_the_bootstrap_download_in_the_log() {
  reset_site; tty_bootstrap
  tty_live_run "$work/typescript"
  tty_screen "$work/typescript.at-start" > "$work/at-start.txt"
  grep -qF 'Getting demiArch' "$work/at-start.txt" \
    && grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' "$DEMIARCH_INSTALL_LOG" \
    && grep -qF 'BOOTSTRAP-STDERR' "$DEMIARCH_INSTALL_LOG" \
    && ! grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' <(tty_screen "$work/typescript") \
    && ! grep -qF 'CORE-PLAIN-OUTPUT' <(tty_screen "$work/typescript")
}

keep_tui_leaves_a_plain_installer_plain() {
  reset_site; tty_bootstrap
  tty_live_run "$work/typescript" -- --plain
  [[ -f $work/core.mode ]] && [[ $(cat "$work/core.mode") == plain ]] \
    && grep -qF -- '--plain' "$work/core.seen" \
    && ! grep -q '^tui_in=.' "$work/core.seen" \
    && grep -qF 'BOOTSTRAP-PLAIN-OUTPUT' <(tty_screen "$work/typescript")
}

check "tty: guided installer after the handoff uses the full-screen pages" \
  keep_tui_gives_the_guided_installer_the_terminal
check "tty: a finished guided install is still reported as installed" \
  keep_tui_still_detects_a_finished_install
check "tty: the bootstrap download still goes to the log behind the handoff page" \
  keep_tui_keeps_the_bootstrap_download_in_the_log
check "tty: --plain after the live pages still runs the plain installer" \
  keep_tui_leaves_a_plain_installer_plain

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
