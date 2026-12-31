#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Checks the guided installer pages (core/lib/wizard.sh) without a terminal. Keys come from a
# file (DEMIARCH_TUI_IN, where the byte 0x1d is Esc) and the pages are drawn into another
# (DEMIARCH_TUI_OUT), then read back as text. The installer runs as a dry run on the saved
# kvm-virtual-machine fixture, so no disk is touched.
#
#   core/tests/run-wizard-tests.sh
# ──────────────────────────────────────────────────────────────────────────────────────────────
# shellcheck disable=SC2329
set -euo pipefail
unset DEMIARCH_EXTRA_APPS
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DISKS DEMIARCH_HOSTNAME DEMIARCH_USER \
  DEMIARCH_PASSWORD DEMIARCH_TIMEZONE DEMIARCH_LOCALE DEMIARCH_KEYMAP DEMIARCH_PROFILE \
  DEMIARCH_LAYOUT DEMIARCH_YES DEMIARCH_PLAIN DEMIARCH_DRY_RUN DEMIARCH_FULLNAME

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
installer=$tests_directory/../install.sh
fixture=$tests_directory/fixtures/kvm-virtual-machine
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

ESC=$'\x1d' ENTER=$'\n'

# run_wizard KEYS: run the dry run with these keys. Pages go to $work/screens.txt (plain text,
# one page after the other), everything else the installer printed to $work/stdout.txt.
run_wizard() {
  # The channel page (#200) comes right after Welcome. A flow that starts with Enter (Start)
  # presses Enter once more there, which keeps what is running (stable).
  local keys=$1
  [[ $keys == "$ENTER"* ]] && keys=${keys:0:1}$ENTER${keys:1}
  printf '%s' "$keys" > "$work/keys"
  : > "$work/raw"
  status=0
  env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" \
    DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM=xterm \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  return 0
}
# Welcome, drive, time zone (best guess), keyboard, language, computer name (default), user.
HAPPY="$ENTER$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}"
# Desktop (floating), apps (all on), review (looks good), then "Show me the plan".
HAPPY+="$ENTER$ENTER$ENTER"'j'"$ENTER"
# The apps page is taller than one screen: move down through every app, then back to the first.
apps_down=$(printf '%31s' ''); apps_down=${apps_down// /j}
apps_up=$(printf '%31s' ''); apps_up=${apps_up// /k}
APPS_SCROLL="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}$ENTER$apps_down$apps_up$ENTER$ENTER"'j'"$ENTER"
screen_has() { grep -qF -- "$1" "$work/screens.txt"; }
out_has()    { grep -qF -- "$1" "$work/stdout.txt"; }

happy_path_reaches_the_plan() {
  run_wizard "$HAPPY"
  (( status == 0 )) && out_has 'Dry run: nothing was changed' && out_has 'Your account:   alex' \
    && out_has 'Computer name:  demiarch'
}
pages_are_plain_english() {
  screen_has 'Welcome to demiArch' && screen_has 'Nothing is erased or changed until the very last step' \
    && screen_has 'Which drive should demiArch use?' && screen_has 'What is your time zone?' \
    && screen_has 'Which keyboard do you use?' && screen_has 'Create your account' \
    && screen_has 'Does this look right?' && screen_has 'Practice run: nothing will be erased'
}
key_hints_and_steps_are_shown() {
  screen_has 'up/down move ── Enter Select ── Esc Back' && screen_has '╭─ demiArch' \
    && screen_has 'installer ─╮' && screen_has 'Welcome  ›' && screen_has '● Drive' \
    && screen_has '✔ Welcome' && screen_has '○ Review' \
    && grep -qF $'\033[38;2;79;216;255m' "$work/raw"
}
drive_page_is_human_readable() {
  screen_has '43GB  Unnamed drive  (virtual disk)' && screen_has '/dev/vda'
}
nothing_is_erased_before_the_end() {
  # The erase warning only appears on the confirmation page, after the review page.
  [[ $(grep -n 'Practice run' "$work/screens.txt" | head -1 | cut -d: -f1) -gt \
     $(grep -n 'Does this look right' "$work/screens.txt" | head -1 | cut -d: -f1) ]]
}
no_screen_codes_leak_into_the_output() { ! grep -qP '\x1b\[(\?|H|J|2J)' "$work/stdout.txt"; }

esc_goes_back() {
  # Start, drive, then Esc at the time zone page returns to the drive page.
  run_wizard "$ENTER$ENTER$ESC$ESC$ESC"
  [[ $(grep -c 'Which drive should demiArch use?' "$work/screens.txt") -ge 2 ]]
}
bad_username_is_explained() {
  run_wizard "$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}Alex${ENTER}"
  screen_has 'use only lowercase letters, numbers and dashes, starting with a letter'
}
root_is_refused() {
  run_wizard "$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}root${ENTER}"
  screen_has 'pick a name for yourself, not root'
}
review_can_change_an_answer() {
  # At the review page choose "Change the computer name or account", type new names, and
  # land back on the review page, which shows them.
  local keys="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}$ENTER$ENTER"   # ... desktop, apps
  keys+="jjjj$ENTER"                                       # review: change the computer name
  keys+="my-pc${ENTER}jan${ENTER}"                         # new name, new user
  keys+="$ENTER"'j'"$ENTER"                                 # review ok, show the plan
  run_wizard "$keys"
  (( status == 0 )) && out_has 'Computer name:  my-pc' && out_has 'Your account:   jan'
}
quitting_changes_nothing() {
  # Welcome: Quit. It asks first; "Yes, quit" ends cleanly.
  run_wizard "j${ENTER}j${ENTER}"
  (( status == 0 )) && out_has 'Nothing on your drives was changed'
}
input_ending_stops_cleanly() {
  run_wizard "$ENTER"
  (( status == 1 )) && out_has 'the keyboard input ended'
}

desktop_page_offers_hyprland_and_minimal() {
  # Each choice's description is shown in the hint space while it is highlighted (#138),
  # so visit Minimal and then Hyprland before picking Hyprland.
  local keys="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}"
  keys+="jk$ENTER"                                        # desktop: Minimal, then Hyprland
  keys+="$ENTER$ENTER"'j'"$ENTER"                         # apps (all on), review ok, show the plan
  run_wizard "$keys"
  screen_has 'Hyprland' && screen_has 'The demiArch desktop, starting in Floating' \
    && screen_has 'Minimal' && screen_has 'The base system only, with a text login' \
    && ! screen_has 'Floating starting mode' && ! screen_has 'Tiling starting mode' \
    && ! screen_has 'No desktop' \
    && out_has 'Desktop:        Hyprland (the demiArch desktop, starting in Floating)' \
    && out_has 'demiarch install --profile floating --yes'
}
preset_profile() {  # preset_profile NAME [extra installer args]: every answer preset, dry run
  status=0
  env DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 \
    DEMIARCH_KEYMAP=us DEMIARCH_PROFILE="$1" \
    bash "$installer" --dry-run "${@:2}" < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
}
tiling_preset_still_starts_in_tiling() {
  preset_profile tiling
  (( status == 0 )) && out_has 'demiarch install --profile tiling --yes' \
    && out_has 'Desktop:        Hyprland (the demiArch desktop, starting in Tiling)'
}
hyprland_preset_installs_the_desktop() {
  preset_profile hyprland
  (( status == 0 )) && out_has 'demiarch install --profile floating --yes' \
    && out_has 'Desktop:        Hyprland (the demiArch desktop, starting in Floating)'
}
minimal_preset_is_the_base_system() {
  preset_profile minimal
  (( status == 0 )) && out_has 'Desktop:        Minimal, the base system only, with a text login' \
    && ! out_has 'demiarch install --profile'
}
unknown_preset_is_refused() {
  preset_profile bogus --plain
  (( status != 0 )) && out_has 'DEMIARCH_PROFILE must be hyprland, minimal, floating, tiling or none'
}
minimal_can_be_chosen() {
  local keys="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}"
  keys+="j$ENTER"                                         # desktop: Minimal
  keys+="$ENTER"'j'"$ENTER"
  run_wizard "$keys"
  (( status == 0 )) && out_has 'Desktop:        Minimal, the base system only, with a text login' \
    && out_has 'Desktop: Minimal. The new system boots to a text login.'
}
apps_page_untick_leaves_the_app_out() {
  # On the apps page move to Files and untick it with Space.
  local keys="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}$ENTER"   # ... desktop: floating
  keys+="jjjjjjjj ${ENTER}"
  keys+="j${ENTER}"                                       # warning: continue with Files empty
  keys+="$ENTER"'j'"$ENTER"                                # review ok, show the plan
  run_wizard "$keys"
  (( status == 0 )) && screen_has 'Which apps should come with the desktop?' \
    && out_has 'default apps turned off: grok-bot nautilus spotify vesktop steam' \
    && ! grep -A3 'modules:' "$work/stdout.txt" | sed '/default apps turned off/,$d' | grep -qw nautilus
}

native_preset_means_tiling() {
  status=0
  env DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 \
    DEMIARCH_KEYMAP=us DEMIARCH_PROFILE=native \
    bash "$installer" --dry-run --plain < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  (( status == 0 )) && out_has 'demiarch install --profile tiling --yes' && ! out_has 'yes-aur'
}

# ── plain installer still works ──
plain_flag_skips_the_pages() {
  status=0
  env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw2" DEMIARCH_SYSROOT="$fixture/root" \
    DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda DEMIARCH_HOSTNAME=h DEMIARCH_USER=u \
    DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us \
    bash "$installer" --dry-run --plain < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  (( status == 0 )) && out_has 'Welcome to demiArch.' && [[ ! -s $work/raw2 ]]
}
no_terminal_uses_the_plain_questions() {
  status=0
  env DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 \
    DEMIARCH_KEYMAP=us bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  (( status == 0 )) && out_has 'Welcome to demiArch.' && out_has 'Dry run: nothing was changed'
}
presets_skip_the_pages() {
  status=0
  : > "$work/raw3"
  env DEMIARCH_TUI_IN=/dev/null DEMIARCH_TUI_OUT="$work/raw3" DEMIARCH_SYSROOT="$fixture/root" \
    DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda DEMIARCH_HOSTNAME=h DEMIARCH_USER=u \
    DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us DEMIARCH_PROFILE=none \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  (( status == 0 )) && [[ ! -s $work/raw3 ]] && out_has 'Desktop: Minimal'
}
yes_flag_is_accepted() {
  status=0
  env DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 \
    DEMIARCH_KEYMAP=us bash "$installer" --dry-run --yes < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  (( status == 0 ))
}
help_lists_the_options() {
  bash "$installer" --help > "$work/stdout.txt" 2>&1
  out_has '--plain' && out_has '--no-tui' && out_has '--yes' && out_has '--dry-run' \
    && out_has '/tmp/demiarch-install.log'
}
unknown_option_still_fails() {
  status=0; bash "$installer" --nonsense > "$work/stdout.txt" 2>&1 || status=$?
  (( status != 0 )) && out_has 'unknown option'
}

# ── pieces of the library ──
(
  # shellcheck disable=SC2329  # the checks below call these
  DEMIARCH_ROOT=$tests_directory/..
  # shellcheck source=core/lib/wizard.sh
  source "$DEMIARCH_ROOT/lib/wizard.sh"

  parses_iwctl_networks() {
    local rows
    rows=$(wiz_parse_networks < "$tests_directory/fixtures/iwctl-get-networks.txt")
    [[ $(wc -l <<< "$rows") -eq 3 ]] \
      && grep -qP '^Home Wi-Fi 5G\tpsk\t\*\*\*\*$' <<< "$rows" \
      && grep -qP '^CoffeeShop\topen\t\*\*__$' <<< "$rows" \
      && grep -qP "^Neighbour's net\tpsk\t\*___$" <<< "$rows"
  }
  signal_words() {
    [[ $(wiz_signal_words '****') == 'strong signal' && $(wiz_signal_words '**__') == 'good signal' \
      && $(wiz_signal_words '*___') == 'weak signal' ]]
  }
  stages_follow_the_installer_log() {
    [[ $(wiz_stage_of 'Erasing and partitioning') == drive && $(wiz_stage_of Formatting) == drive \
      && $(wiz_stage_of 'Installing the base system') == base \
      && $(wiz_stage_of 'Installing the Limine bootloader') == boot \
      && $(wiz_stage_of 'Setting your password') == account \
      && $(wiz_stage_of 'Installing the desktop') == desktop \
      && $(wiz_stage_of Unmounting) == finish && -z $(wiz_stage_of 'Here is what will happen') ]]
  }

  # The Wi-Fi picker, with a stand-in iwctl and a network that works once the password is in.
  wifi_picker_joins_a_network() {
    local out=$work/wifi.raw
    : > "$out"
    rm -rf "$work/iwd" "$work/online" "$work/iwctl.call"
    mkdir -p "$work/iwd"
    printf '%s' "${ENTER}secret${ENTER}" > "$work/wifi.keys"
    (
      DEMIARCH_TUI_IN=$work/wifi.keys DEMIARCH_TUI_OUT=$out TERM=xterm
      DEMIARCH_IWD_STATE_DIR=$work/iwd
      HW_WIFI_INTERFACES=wlan0
      sleep() { :; }
      iwctl() {
        case $* in
          *get-networks*) cat "$tests_directory/fixtures/iwctl-get-networks.txt" ;;
          *connect*) printf '%s\n' "$*" > "$work/iwctl.call"; : > "$work/online" ;;
        esac
      }
      have_internet() { [[ -f $work/online ]]; }
      wiz_init
      wiz_wifi
      wiz_leave
    ) >/dev/null 2>&1 || return 1
    local text; text=$(sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g' "$out")
    grep -qxF 'station wlan0 connect Home Wi-Fi 5G' "$work/iwctl.call" \
      && ! grep -qF -- '--passphrase' "$work/iwctl.call" \
      && [[ $(stat -c '%a' "$work/iwd/Home Wi-Fi 5G.psk") == 600 ]] \
      && grep -qxF 'Passphrase=secret' "$work/iwd/Home Wi-Fi 5G.psk" \
      && grep -qF 'Pick your Wi-Fi network' <<< "$text" \
      && grep -qF 'Password needed, strong signal' <<< "$text"
  }

  # The progress page, driven by the installer's own log lines.
  progress_page_follows_log_lines() {
    local out=$work/progress.raw
    : > "$out"
    (
      DEMIARCH_TUI_IN=/dev/null DEMIARCH_TUI_OUT=$out TERM=xterm
      DEMIARCH_INSTALL_LOG=$work/install.log
      WIZ_LOG=$work/install.log DEMIARCH_PROFILE=standard
      wiz_init
      wiz_install_begin
      wiz_stage_set 'Erasing and partitioning'
      echo "pacstrap output goes to the log"
      wiz_stage_set 'Installing the base system'
      printf '%s\n' ':: Retrieving packages...' 'downloading linux-6.12.1-arch1-1-x86_64.pkg.tar.zst...' \
        '( 50/100) installing linux-firmware' ':: Running post-transaction hooks...' \
        '( 4/8) Updating linux initcpios...'
      wiz_draw_progress
      wiz_stage_set 'Installing the desktop'
      wiz_leave
    ) >/dev/null 2>&1 || return 1
    local text
    text=$(sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$out")
    grep -qF 'Installing demiArch' <<< "$text" && grep -qF 'Preparing your drive' <<< "$text" \
      && grep -qF 'Installing your desktop' <<< "$text" \
      && grep -qF 'Live activity' <<< "$text" \
      && grep -qF 'Hook (4/8): Updating linux initcpios...' <<< "$text" \
      && grep -qF 'Full details are saved in' <<< "$text" \
      && grep -qF 'pacstrap output goes to the log' "$work/install.log"
  }

  # The scrubber strips passwords, passphrase flags, tokens, and in-memory secrets.
  scrubber_strips_secrets() {
    local in=$work/raw.log out=$work/scrubbed.log
    DEMIARCH_PASSWORD='s3cretPASS'
    WIZ_PASSWORD='s3cretPASS'
    WIZ_WIFI_PASSPHRASE='wifi-secret-99'
    printf '%s\n' \
      'DEMIARCH_PASSWORD=s3cretPASS' \
      'iwctl --passphrase wifi-secret-99 station wlan0 connect Home' \
      'iwctl --passphrase "wifi-secret-99" station wlan0 connect Home' \
      'passphrase=wifi-secret-99' \
      'token=abc123xyz' \
      'Authorization: Bearer abc123xyz' \
      'echo alex:s3cretPASS' \
      'normal log line about packages' \
      'the account password is s3cretPASS' \
      > "$in"
    wiz_scrub_log "$in" "$out" 1 0 || return 1
    unset DEMIARCH_PASSWORD WIZ_PASSWORD WIZ_WIFI_PASSPHRASE
    grep -q 'Version:' "$out" && grep -q 'Exit code: 1' "$out" \
      && grep -q 'Drives changed: no' "$out" \
      && grep -q 'DEMIARCH_PASSWORD=\*\*\*' "$out" \
      && grep -q -- '--passphrase \*\*\*' "$out" \
      && grep -q 'passphrase=\*\*\*' "$out" \
      && grep -q 'Authorization: \*\*\*' "$out" \
      && grep -q 'echo alex:\*\*\*' "$out" \
      && grep -q 'normal log line about packages' "$out" \
      && grep -q 'the account password is \*\*\*' "$out" \
      && ! grep -q 's3cretPASS' "$out" \
      && ! grep -q 'wifi-secret-99' "$out" \
      && ! grep -q 'abc123xyz' "$out"
  }

  # A failure: a friendly page, both send/don't-send choices, and what was (not) changed.
  # "Don't send" leaves without uploading and keeps the local log.
  failure_page_is_friendly() {
    local out=$work/fail.raw
    printf 'log stays here\n' > "$work/install.log"
    : > "$out"; printf 'j\n' > "$work/fail.keys"
    ( DEMIARCH_TUI_IN=$work/fail.keys DEMIARCH_TUI_OUT=$out TERM=xterm WIZ_LOG=$work/install.log
      wiz_init
      wiz_failed 1 0 'libastal is not in the AUR'
    ) > /dev/null 2> "$work/fail.err" || return 1
    local text; text=$(sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g' "$out")
    grep -qF 'Something went wrong' <<< "$text" && grep -qF 'libastal is not in the AUR' <<< "$text" \
      && grep -qF 'Nothing on your drives was changed.' <<< "$text" \
      && grep -qF 'Send scrubbed error log' <<< "$text" \
      && grep -qF "Don't send, leave the installer" <<< "$text" \
      && grep -qF 'Passwords and Wi-Fi passphrases are stripped first.' <<< "$text" \
      && grep -qF 'Full details: ' "$work/fail.err" \
      && ! grep -qF 'Uploaded error log:' "$work/fail.err" \
      && [[ $(cat "$work/install.log") == 'log stays here' ]]
  }

  # "Send" uses the (mocked) uploader and prints the short link after leaving.
  failure_send_prints_the_url() {
    local out=$work/send.raw
    printf 'pacstrap failed\n' > "$work/install.log"
    : > "$out"; printf '\n\n' > "$work/send.keys"
    ( DEMIARCH_TUI_IN=$work/send.keys DEMIARCH_TUI_OUT=$out TERM=xterm WIZ_LOG=$work/install.log
      wiz_test_upload() { printf '"https://dpaste.org/TestLog"\n'; }
      wiz_init
      wiz_failed 1 0 'pacstrap failed'
    ) > /dev/null 2> "$work/send.err" || return 1
    local text; text=$(sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g' "$out")
    grep -qF 'Send scrubbed error log' <<< "$text" \
      && grep -qF 'Error log sent' <<< "$text" \
      && grep -qF 'https://dpaste.org/TestLog' <<< "$text" \
      && grep -qF 'Uploaded error log: https://dpaste.org/TestLog' "$work/send.err"
  }

  # If the upload fails (offline, or the host is down) the log stays local.
  failure_send_offline_keeps_the_log() {
    local out=$work/off.raw
    printf 'log stays here\n' > "$work/install.log"
    : > "$out"; printf '\n\n' > "$work/off.keys"
    ( DEMIARCH_TUI_IN=$work/off.keys DEMIARCH_TUI_OUT=$out TERM=xterm WIZ_LOG=$work/install.log
      wiz_test_upload() { return 1; }
      wiz_init
      wiz_failed 1 1 'the download was interrupted'
    ) > /dev/null 2> "$work/off.err" || return 1
    local text; text=$(sed -E 's/\x1b\[[0-9;?]*[A-Za-z]//g' "$out")
    grep -qF "Couldn't reach the upload server" <<< "$text" \
      && grep -qF "$work/install.log" <<< "$text" \
      && grep -qF 'The install stopped partway' <<< "$text" \
      && ! grep -qF 'Uploaded error log:' "$work/off.err" \
      && [[ $(cat "$work/install.log") == 'log stays here' ]]
  }

  check "the iwctl network list is turned into names, security and signal" parses_iwctl_networks
  check "signal stars become plain words" signal_words
  check "the installer's log lines map to friendly stages" stages_follow_the_installer_log
  check "the Wi-Fi picker lists networks and joins one with its password" wifi_picker_joins_a_network
  # Progress parsing stays inside the current phase and ignores unrelated "==> " lines.
  progress_parser_limits_scan_to_current_phase() {
    local log=$work/phase.log
    printf '%s\n'       '==> Erasing and partitioning'       '==> Mounting'       '==> Installing the base system'       ':: Processing package changes...'       '( 50/50) installing linux'       ':: Running post-transaction hooks...'       '( 8/8) Updating linux initcpios...'       '==> Generating fstab'       '==> Configuring the new system'       '==> Generating locales'       '==> Some unrelated helper line'       > "$log"

    wiz_parse_progress_log "$log" setup 6
    [[ $WIZ_STAGE_FRAC == 40 ]] && [[ $WIZ_SUBSTEP == 'Generating system locales' ]] || return 1

    # Before boot logs anything, it must not keep setup's fraction or sub-step.
    wiz_parse_progress_log "$log" boot 6
    [[ $WIZ_STAGE_FRAC == 0 ]] && [[ $WIZ_SUBSTEP == 'Installing the boot loader' ]] || return 1

    # Once boot logs its header, a trailing unrelated "==> " line must not clobber it.
    printf '%s\n' '==> Installing the Limine bootloader' '==> Random extra line' >> "$log"
    wiz_parse_progress_log "$log" boot 6
    [[ $WIZ_STAGE_FRAC == 35 ]] && [[ $WIZ_SUBSTEP == 'Installing Limine UEFI bootloader' ]]
  }

  check "the progress page follows the log and keeps full details in the log" progress_page_follows_log_lines
  check "progress parsing is limited to the current phase" progress_parser_limits_scan_to_current_phase
  check "the log scrubber strips passwords and in-memory secrets" scrubber_strips_secrets
  check "a failure shows a friendly page and says whether drives changed" failure_page_is_friendly
  check "sending the error log prints the short link on the way out" failure_send_prints_the_url
  check "a failed upload keeps the log and explains it stayed local" failure_send_offline_keeps_the_log
  # Direct calls under set -euo pipefail must not stop at _wiz_layout (#203). These run in a
  # fresh bash with set -e, and the calls are not guarded by if or ||, as in install.sh.
  layout_returns_zero_under_set_e() {
    bash -c '
      set -euo pipefail
      export DEMIARCH_TUI_IN=$1/e.keys DEMIARCH_TUI_OUT=$1/e.raw TERM=xterm
      : > "$1/e.keys"
      source "$2"
      wiz_init
      _wiz_layout "up/down move • Enter Select • Esc Back"
      (( WIZ_CONTENT_H >= 1 ))
      echo layout-returned
    ' _ "$work" "$DEMIARCH_ROOT/lib/wizard.sh" > "$work/e-layout.out" 2>&1 \
      && grep -q layout-returned "$work/e-layout.out"
  }
  draw_progress_survives_set_e() {
    printf '==> Mounting\n' > "$work/e-progress.log"
    bash -c '
      set -euo pipefail
      export DEMIARCH_TUI_IN=$1/e.keys DEMIARCH_TUI_OUT=$1/e-progress.raw TERM=xterm
      : > "$1/e.keys"
      source "$2"
      WIZ_LOG=$1/e-progress.log
      wiz_init
      WIZ_STAGE_KEYS=(drive base setup boot account desktop finish)
      WIZ_START_TIME=$SECONDS
      WIZ_STATE_FILE=$1/e.state
      printf "0 0 0 1\n" > "$WIZ_STATE_FILE"
      wiz_draw_progress
      echo progress-returned
      wiz_leave
    ' _ "$work" "$DEMIARCH_ROOT/lib/wizard.sh" > "$work/e-progress.out" 2>&1 \
      && grep -q progress-returned "$work/e-progress.out" \
      && grep -q 'Installing demiArch' "$work/e-progress.raw"
  }
  # wiz_install_begin sends stdout to the log, so "begin-returned" lands in the log.
  install_begin_survives_set_e() {
    bash -c '
      set -euo pipefail
      export DEMIARCH_TUI_IN=$1/e.keys DEMIARCH_TUI_OUT=$1/e-begin.raw TERM=xterm
      : > "$1/e.keys"
      source "$2"
      WIZ_LOG=$1/e-begin.log
      wiz_init
      wiz_install_begin
      echo begin-returned
      wiz_leave
    ' _ "$work" "$DEMIARCH_ROOT/lib/wizard.sh" > "$work/e-begin.out" 2>&1 \
      && grep -q begin-returned "$work/e-begin.log" \
      && grep -q 'Installing demiArch' "$work/e-begin.raw"
  }
  offer_upload_survives_set_e() {
    printf 'pacstrap failed\n' > "$work/e-offer.log"
    printf '\n' > "$work/e.keys"
    bash -c '
      set -euo pipefail
      export DEMIARCH_TUI_IN=$1/e.keys DEMIARCH_TUI_OUT=$1/e-offer.raw TERM=xterm
      source "$2"
      WIZ_LOG=$1/e-offer.log
      wiz_upload_log() { WIZ_UPLOAD_URL=https://dpaste.org/TestLog; }
      wiz_init
      wiz_offer_upload 1 0
      echo offer-returned
      wiz_leave
    ' _ "$work" "$DEMIARCH_ROOT/lib/wizard.sh" > "$work/e-offer.out" 2>&1 \
      && grep -q offer-returned "$work/e-offer.out" \
      && grep -q 'Sending the error log' "$work/e-offer.raw"
  }
  failed_send_choice_survives_set_e() {
    printf 'pacstrap failed\n' > "$work/e-failed.log"
    printf '\n\n' > "$work/e.keys"
    bash -c '
      set -euo pipefail
      export DEMIARCH_TUI_IN=$1/e.keys DEMIARCH_TUI_OUT=$1/e-failed.raw TERM=linux
      source "$2"
      WIZ_LOG=$1/e-failed.log
      wiz_upload_log() { WIZ_UPLOAD_URL=https://dpaste.org/TestLog; }
      wiz_init
      wiz_failed 1 0 "pacstrap failed"
      echo failed-returned
    ' _ "$work" "$DEMIARCH_ROOT/lib/wizard.sh" > "$work/e-failed.out" 2> "$work/e-failed.err" \
      && grep -q failed-returned "$work/e-failed.out" \
      && grep -q 'Error log sent' "$work/e-failed.raw"
  }
  # The error page says once that passwords and passphrases are stripped, and on the Linux
  # console the selected row is plain black on cyan (bold would turn the black into gray).
  failed_page_hint_and_linux_highlight() {
    local text
    # Only the error page itself (the first page drawn), not the later "Sending" page.
    text=$(sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/e-failed.raw" \
      | awk '/=====PAGE=====/ { n++; if (n == 2) exit } { print }')
    grep -qF 'Something went wrong' <<< "$text" || return 1
    [[ $(grep -oF 'Passwords and Wi-Fi passphrases are stripped first.' <<< "$text" | wc -l) -eq 1 ]] \
      && grep -qF $'\033[30;46m' "$work/e-failed.raw" \
      && ! grep -qF $'\033[1;30;46m' "$work/e-failed.raw"
  }
  check "_wiz_layout returns 0 under set -euo pipefail" layout_returns_zero_under_set_e
  check "wiz_draw_progress draws the progress page under set -euo pipefail" draw_progress_survives_set_e
  check "wiz_install_begin starts the progress page under set -euo pipefail" install_begin_survives_set_e
  check "wiz_offer_upload shows the sending page under set -euo pipefail" offer_upload_survives_set_e
  check "choosing Send on the error page reaches the upload under set -euo pipefail" failed_send_choice_survives_set_e
  check "the error page shows the passphrase note once and a readable Linux highlight" failed_page_hint_and_linux_highlight
  # Live activity and the sub-step under "Phase" must stay inside the panel when log lines hold
  # tabs, wide characters, or emoji with U+FE0F (#139). The right border of every panel row is
  # located in screen columns, as a terminal draws them: tabs advance to the next tab stop,
  # wide and fullwidth characters and emoji take two columns, combining marks take none, and
  # U+FE0F makes the character before it two columns wide.
  progress_lines_stay_inside_the_panel() {
    command -v python3 > /dev/null || { echo "python3 is needed for this check"; return 1; }
    # Column counting in bash needs a UTF-8 locale, so draw in one when it is installed.
    local utf8=''
    utf8=$(locale -a 2> /dev/null | grep -iE '^(C|en_US)\.utf-?8$' | head -n 1 || true)
    local cols rows name ok=0
    local tab=$'\t' cjk wide_emoji hearts i
    cjk=''; wide_emoji=''; hearts=''
    for (( i = 0; i < 40; i++ )); do
      cjk+='日本語'
      wide_emoji+='😀'
      hearts+='❤️ '
    done
    printf '%s\n' '==> Installing the base system' \
      "tabs: installing${tab}linux-firmware${tab}base${tab}linux${tab}btrfs-progs${tab}networkmanager${tab}limine" \
      "wide: ${cjk}" \
      "emoji: ${wide_emoji}" \
      "hearts: ${hearts}" \
      'ascii ascii ascii ascii ascii ascii ascii ascii ascii ascii ascii ascii ascii ascii ascii' \
      > "$work/bounds-feed.log"
    printf '%s\n' '==> Installing the base system' \
      "( 12/40) installing${tab}pkg-aaaaaaaaaa${tab}pkg-bbbbbbbbbb${tab}pkg-cccccccccc${tab}pkg-dddddddddd${tab}pkg-eeeeeeeeee" \
      > "$work/bounds-sub-tabs.log"
    printf '%s\n' '==> Installing the base system' "( 12/40) installing ${cjk}" > "$work/bounds-sub-wide.log"
    printf '%s\n' '==> Installing the base system' "( 12/40) installing ${wide_emoji}" > "$work/bounds-sub-emoji.log"
    printf '%s\n' '==> Installing the base system' "( 12/40) installing ${hearts}" > "$work/bounds-sub-hearts.log"

    for name in feed sub-tabs sub-wide sub-emoji sub-hearts; do
      for cols in 100 80 64; do
        case $cols in
          100) rows=30 ;;
          80)  rows=24 ;;
          *)   rows=20 ;;
        esac
        : > "$work/bounds.raw"
        (
          export DEMIARCH_TUI_IN=/dev/null DEMIARCH_TUI_OUT=$work/bounds.raw TERM=xterm
          export DEMIARCH_TUI_COLS=$cols DEMIARCH_TUI_ROWS=$rows
          [[ -n $utf8 ]] && export LC_ALL=$utf8
          # shellcheck source=core/lib/wizard.sh
          source "$DEMIARCH_ROOT/lib/wizard.sh"
          # shellcheck disable=SC2034  # read by the sourced wizard
          WIZ_LOG=$work/bounds-$name.log
          wiz_init
          # shellcheck disable=SC2034  # read by the sourced wizard
          WIZ_STAGE_KEYS=(drive base setup boot account desktop finish)
          # shellcheck disable=SC2034  # read by the sourced wizard
          WIZ_START_TIME=$SECONDS
          WIZ_STATE_FILE=$work/bounds.state
          printf '1 0 0 1\n' > "$WIZ_STATE_FILE"
          wiz_draw_progress
          wiz_leave
        ) > /dev/null 2>&1 || return 1
        python3 - "$work/bounds.raw" "$name ${cols}x${rows}" <<'PY' || ok=1
import re, sys, unicodedata

path, label = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8", errors="replace").read()
pages = [p for p in text.split("\x1b[H") if "\u256d" in p or "\u256e" in p]
if not pages:
    print(f"  {label}: no panel drawn")
    sys.exit(1)

def columns(line):
    col, prev, borders = 0, 0, []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\x1b":
            m = re.match(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[ -/]*[0-~])", line[i:])
            i += m.end() if m else 1
            continue
        if ch == "\t":
            col = (col // 8 + 1) * 8
            prev = 0
            i += 1
            continue
        o = ord(ch)
        if o < 0x20 or o == 0x7F:
            i += 1
            continue
        if o == 0xFE0F:
            if prev == 1:
                col += 1
                prev = 2
            i += 1
            continue
        if unicodedata.combining(ch) or o in (0x200D, 0xFE0E, 0xFEFF) or 0xFE00 <= o <= 0xFE0F:
            i += 1
            continue
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if ch in "\u2502\u256d\u256e\u2570\u256f":
            borders.append(col)
        col += w
        prev = w
        i += 1
    return col, borders

lines = pages[-1].split("\n")
top = next(l for l in lines if "\u256e" in l)
want = columns(top)[1][-1]
bad = 0
for line in lines:
    if "\u2502" not in line:
        continue
    right = columns(line)[1][-1]
    if right != want:
        bad += 1
        plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", line).replace("\t", "\\t")
        print(f"  {label}: right border at column {right}, expected {want}: {plain.strip()[:60]}")
sys.exit(1 if bad else 0)
PY
      done
    done
    return "$ok"
  }

  check "live activity and sub-step lines stay inside the panel with tabs, wide characters and emoji" progress_lines_stay_inside_the_panel

  # The desktop stage keeps moving across the desktop parts, and names the part being
  # installed and any AUR or package build running in it (#22). Before, the first part's
  # post-transaction hooks took the bar to the end of the desktop stage, and the sub-step
  # stayed on that hook while the other parts and the AUR builds ran.
  desktop_progress_follows_desktop_parts() {
    local log=$work/desktop-parts.log after_fonts browser_hooks aur_build later steam n k
    # shellcheck source=core/lib/packages.sh
    source "$DEMIARCH_ROOT/lib/packages.sh"
    DEMIARCH_PROFILE=floating
    n=$(wiz_desktop_parts | sort -u | wc -l)
    (( n >= 20 )) || { echo "  expected the floating desktop parts, got $n"; return 1; }

    printf '%s\n' '==> Installing the desktop' '' '==> Desktop: Floating starting mode' > "$log"
    wiz_parse_progress_log "$log" desktop 6 1
    [[ $WIZ_STAGE_FRAC == 5 && $WIZ_SUBSTEP == 'Starting desktop and app setup' ]] || return 1

    printf '%s\n' '' '==> Fonts' ':: Retrieving packages...' \
      ' downloading noto-fonts-1-1-any.pkg.tar.zst...' ':: Processing package changes...' \
      '(1/4) installing noto-fonts' '(4/4) installing ttf-dejavu' \
      ':: Running post-transaction hooks...' '(2/2) Updating fontconfig cache...' >> "$log"
    wiz_parse_progress_log "$log" desktop 6 1
    after_fonts=$WIZ_STAGE_FRAC
    [[ $WIZ_SUBSTEP == 'Fonts: Hook (2/2): Updating fontconfig cache...' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    # The first part's hooks finish the first part, not the whole desktop stage.
    (( after_fonts > 5 && after_fonts < 15 )) || { echo "  after Fonts: frac $after_fonts"; return 1; }

    printf '%s\n' '' '==> Browser' ':: Retrieving packages...' '(1/2) installing base-devel' \
      ':: Running post-transaction hooks...' '(1/1) Arming ConditionNeedsUpdate...' >> "$log"
    wiz_parse_progress_log "$log" desktop 6 1
    browser_hooks=$WIZ_STAGE_FRAC
    (( browser_hooks > after_fonts + 20 )) || { echo "  after Browser hooks: frac $browser_hooks"; return 1; }
    [[ $WIZ_SUBSTEP == 'Browser: Hook (1/1): Arming ConditionNeedsUpdate...' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }

    printf '%s\n' '' '==> Building from the AUR (vetted, see packages/aur-vetted.list): brave-origin-bin' \
      '' '==> Building brave-origin-bin' '==> Making package: brave-origin-bin 1.2.3-1 (Thu Dec 24 12:00:00 2026)' \
      '==> Starting build()...' >> "$log"
    wiz_parse_progress_log "$log" desktop 6 1
    aur_build=$WIZ_STAGE_FRAC
    [[ $WIZ_SUBSTEP == 'Browser: Building brave-origin-bin from the AUR: Starting build()' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    (( aur_build >= browser_hooks )) || return 1

    # Later parts keep moving the bar, and a long build log does not hide the current part.
    printf '%s\n' '' '==> Files' ':: Retrieving packages...' '(1/3) installing nautilus' >> "$log"
    for (( k = 0; k < 150; k++ )); do printf 'build output line %d\n' "$k" >> "$log"; done
    wiz_parse_progress_log "$log" desktop 6 1
    later=$WIZ_STAGE_FRAC
    [[ $WIZ_SUBSTEP == 'Files: Package (1/3): installing nautilus' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    (( later > aur_build )) || { echo "  files: frac $later, before $aur_build"; return 1; }

    # Wallpaper colors and the terminal are installed early for fastfetch. Their headers
    # appear again later and must not send the progress back to them.
    printf '%s\n' '(3/3) installing gvfs-mtp' ':: Running post-transaction hooks...' \
      '' '==> Terminal' 'already installed' '' '==> Steam' '(1/1) installing steam' >> "$log"
    wiz_parse_progress_log "$log" desktop 6 1
    steam=$WIZ_STAGE_FRAC
    [[ $WIZ_SUBSTEP == 'Steam: Package (1/1): installing steam' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    (( steam > later && steam <= 95 )) || { echo "  steam: frac $steam"; return 1; }

    # The live activity feed still shows the latest log lines.
    [[ ${WIZ_FEED_LINES[*]-} == *'(1/1) installing steam' ]]
  }

  # Without the desktop profiles (wizard.sh sourced on its own) the desktop stage keeps the
  # plain package progress.
  desktop_progress_without_profiles_keeps_package_progress() {
    bash -c '
      set -euo pipefail
      source "$1/lib/wizard.sh"
      printf "%s\n" "==> Installing the desktop" "==> Fonts" ":: Running post-transaction hooks..." \
        "(2/2) Updating fontconfig cache..." > "$2"
      wiz_parse_progress_log "$2" desktop 6 1
      [[ $WIZ_STAGE_FRAC == 99 && $WIZ_SUBSTEP == "Hook (2/2): Updating fontconfig cache..." ]]
    ' _ "$DEMIARCH_ROOT" "$work/desktop-plain.log"
  }

  check "desktop progress follows the desktop parts and names AUR builds" desktop_progress_follows_desktop_parts
  check "desktop progress without the profiles keeps plain package progress" desktop_progress_without_profiles_keeps_package_progress
  # pacman writing to the log file (not a terminal) prints " <pkg> downloading..." and
  # "installing <pkg>..." instead of progress bars and "(N/M)" counters (#600).
  progress_reads_non_terminal_pacman_output() {
    local log=$work/nonterminal.log before
    printf '%s\n' '==> Installing the base system' 'Packages (4) a b c d' \
      'Total Download Size:   100.00 MiB' ':: Retrieving packages...' \
      ' a-1-1-x86_64 downloading...' ' b-1-1-x86_64 downloading...' > "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_SUBSTEP == 'Downloading b-1-1-x86_64' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    (( WIZ_DL_ACTIVE == 1 && WIZ_DL_TOTAL == 104857600 && WIZ_DL_FILES == 2 && WIZ_DL_PKGS == 4 )) \
      || { echo "  dl active=$WIZ_DL_ACTIVE total=$WIZ_DL_TOTAL files=$WIZ_DL_FILES pkgs=$WIZ_DL_PKGS"; return 1; }
    before=$WIZ_STAGE_FRAC
    printf '%s\n' ':: Processing package changes...' 'installing a...' 'upgrading b...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_SUBSTEP == 'Package (2/4): upgrading b' && $WIZ_DL_ACTIVE == 0 ]] \
      || { echo "  sub [$WIZ_SUBSTEP] active=$WIZ_DL_ACTIVE"; return 1; }
    (( WIZ_STAGE_FRAC == 68 && WIZ_STAGE_FRAC > before )) || { echo "  frac $WIZ_STAGE_FRAC"; return 1; }
    printf '%s\n' 'installing c...' 'installing d...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_SUBSTEP == 'Package (4/4): installing d' && $WIZ_STAGE_FRAC == 88 ]] \
      || { echo "  sub [$WIZ_SUBSTEP] frac $WIZ_STAGE_FRAC"; return 1; }
  }

  # Downloads are measured from the package cache once a second, and a sub-step that stays
  # the same shows how long it has been running.
  progress_follows_download_bytes_in_the_cache() {
    local cache=$work/dl-cache log=$work/dl.log first second
    mkdir -p "$cache"
    DEMIARCH_PACMAN_CACHE_DIR=$cache
    WIZ_STATE_FILE=$work/dl.state
    printf '1 0 0 1\n' > "$WIZ_STATE_FILE"
    head -c 3000000 /dev/zero > "$cache/old.pkg.tar.zst"
    printf '%s\n' '==> Installing the base system' 'Packages (4) a b c d' \
      'Total Download Size:   100.00 MiB' ':: Retrieving packages...' > "$log"
    WIZ_LOG=$log
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    first=$WIZ_STAGE_FRAC
    sleep 1
    head -c 50000000 /dev/zero > "$cache/a.pkg.tar.zst.part"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    second=$WIZ_STAGE_FRAC
    [[ $WIZ_SUBSTEP == 'Downloading packages: '*' of 100.0 MiB, '*'MiB/s'* ]] \
      || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    (( second > first && second <= 42 )) || { echo "  frac $first -> $second"; return 1; }
    # The install that follows is not reported as a download.
    printf '%s\n' ':: Processing package changes...' 'installing a...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    [[ $WIZ_SUBSTEP == 'Package (1/4): installing a' ]] || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
    # Same sub-step for a while: say it is still working.
    awk -v t="$(( $(date +%s) - 30 ))" 'NR == 1 { $6 = t } { print }' "$WIZ_STATE_FILE.live" > "$WIZ_STATE_FILE.live.new"
    mv "$WIZ_STATE_FILE.live.new" "$WIZ_STATE_FILE.live"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    unset DEMIARCH_PACMAN_CACHE_DIR
    [[ $WIZ_SUBSTEP == 'Package (1/4): installing a (still working, 30s)' ]] \
      || { echo "  sub [$WIZ_SUBSTEP]"; return 1; }
  }

  # A long pacstrap log keeps the totals, download id and counts of its whole stage. The
  # stage starts where the installer records it, after the previous stage's log lines.
  progress_keeps_long_base_transaction() (
    local log=$work/base-long.log stage_line idx pct tick id n
    WIZ_LOG=$log
    WIZ_STATE_FILE=$work/base-long.state
    WIZ_STAGE_KEYS=(drive base setup boot account desktop finish)
    printf '0 0 0 1\n' > "$WIZ_STATE_FILE"
    printf '%s\n' '==> Erasing and partitioning' 'Packages (2) olda oldb' \
      'Total Download Size: 999.00 MiB' 'installing olda...' > "$log"
    wiz_draw_progress() { :; }
    wiz_stage_set 'Installing the base system'
    read -r idx pct tick stage_line < "$WIZ_STATE_FILE"
    (( stage_line > 1 )) || { echo "  start line $stage_line"; return 1; }
    printf '\n==> Installing the base system\n==> Creating install root at /mnt\n' >> "$log"
    printf '\033[1;32mPackages (200)\033[0m pkg1 pkg2\n' >> "$log"
    printf '%s\n' 'Total Download Size:   100.00 MiB' 'Total Installed Size:   400.00 MiB' \
      ':: Retrieving packages...' >> "$log"
    wiz_parse_progress_log "$log" base 6 "$stage_line"
    id=$WIZ_DL_ID
    [[ $id == base-1 && $WIZ_DL_TOTAL == 104857600 ]] \
      || { echo "  initial id=$id total=$WIZ_DL_TOTAL"; return 1; }
    {
      for (( n = 1; n <= 200; n++ )); do printf ' pkg%s-1-1-x86_64 downloading...\n' "$n"; done
    } >> "$log"
    wiz_parse_progress_log "$log" base 6 "$stage_line"
    [[ $WIZ_DL_ACTIVE == 1 && $WIZ_DL_ID == "$id" && $WIZ_DL_TOTAL == 104857600 \
      && $WIZ_DL_FILES == 200 && $WIZ_DL_PKGS == 200 \
      && $WIZ_SUBSTEP == 'Downloading pkg200-1-1-x86_64' ]] \
      || { echo "  id=$WIZ_DL_ID total=$WIZ_DL_TOTAL files=$WIZ_DL_FILES pkgs=$WIZ_DL_PKGS sub [$WIZ_SUBSTEP]"; return 1; }
    {
      printf '%s\n' ':: Processing package changes...'
      for (( n = 1; n <= 150; n++ )); do printf 'installing pkg%s...\n' "$n"; done
    } >> "$log"
    wiz_parse_progress_log "$log" base 6 "$stage_line"
    [[ $WIZ_SUBSTEP == 'Package (150/200): installing pkg150' && $WIZ_DL_ACTIVE == 0 && $WIZ_STAGE_FRAC == 78 ]] \
      || { echo "  sub [$WIZ_SUBSTEP] frac $WIZ_STAGE_FRAC"; return 1; }

    # A later transaction gets its own id, which also stays the same after many downloads.
    {
      printf '%s\n' 'Packages (150) more' 'Total Download Size: 20.00 MiB' ':: Retrieving packages...'
      for (( n = 1; n <= 130; n++ )); do printf ' more%s downloading...\n' "$n"; done
    } >> "$log"
    wiz_parse_progress_log "$log" base 6 "$stage_line"
    [[ $WIZ_DL_ID == base-2 && $WIZ_DL_TOTAL == 20971520 && $WIZ_DL_FILES == 130 && $WIZ_DL_PKGS == 150 ]] \
      || { echo "  second id=$WIZ_DL_ID total=$WIZ_DL_TOTAL files=$WIZ_DL_FILES pkgs=$WIZ_DL_PKGS"; return 1; }
    printf '%s\n' '==> Generating fstab' 'installing ignored...' >> "$log"
    wiz_parse_progress_log "$log" base 6 "$stage_line"
    [[ $WIZ_DL_ID == base-2 && $WIZ_DL_FILES == 130 ]]
  )

  # With a known download size the bar follows bytes, however many downloads have started.
  # Without one, the number of started downloads still moves it.
  progress_known_download_size_skips_count_ramp() (
    local cache=$work/known-size-cache log=$work/known-size.log n first second third
    mkdir -p "$cache"
    DEMIARCH_PACMAN_CACHE_DIR=$cache
    WIZ_STATE_FILE=$work/known-size.state
    printf '1 0 0 1\n' > "$WIZ_STATE_FILE"
    printf '%s\n' '==> Installing the base system' 'Packages (40) a b' \
      'Total Download Size:   100.00 MiB' ':: Retrieving packages...' > "$log"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    for (( n = 1; n <= 20; n++ )); do printf ' pkg%s downloading...\n' "$n" >> "$log"; done
    printf '%s\n' 'downloading another-1-1-any.pkg.tar.zst...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    first=$WIZ_STAGE_FRAC
    head -c 26214400 /dev/zero > "$cache/a.pkg.tar.zst.part"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    second=$WIZ_STAGE_FRAC
    head -c 78643200 /dev/zero > "$cache/a.pkg.tar.zst.part"
    wiz_parse_progress_log "$log" base 6 1
    wiz_live_progress
    third=$WIZ_STAGE_FRAC
    (( first == 12 && second == 19 && third == 34 )) \
      || { echo "  frac $first -> $second -> $third"; return 1; }

    printf '%s\n' '==> Installing the base system' ':: Retrieving packages...' > "$log"
    for (( n = 1; n <= 20; n++ )); do printf ' pkg%s downloading...\n' "$n" >> "$log"; done
    wiz_parse_progress_log "$log" base 6 1
    (( WIZ_STAGE_FRAC == 42 )) || { echo "  unknown size frac $WIZ_STAGE_FRAC"; return 1; }
  )

  # Each new transaction, including a cached one, starts its own package and download counts.
  progress_resets_counts_for_each_transaction() (
    local log=$work/transactions.log
    printf '%s\n' '==> Installing the base system' 'Packages (3) a b c' \
      'Total Download Size:   100.00 MiB' 'Total Installed Size:   300.00 MiB' \
      ':: Retrieving packages...' ' a downloading...' ':: Processing package changes...' \
      'installing a...' 'installing b...' 'installing c...' \
      ':: Running post-transaction hooks...' > "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_SUBSTEP == 'Running post-transaction hooks' ]] || return 1

    printf '%s\n' 'Packages (2) d e' 'Total Installed Size:   5.00 MiB' \
      ':: Processing package changes...' 'installing d...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_SUBSTEP == 'Package (1/2): installing d' && $WIZ_DL_ACTIVE == 0 ]] \
      || { echo "  cached sub [$WIZ_SUBSTEP]"; return 1; }

    # A download in a cached-header transaction must not use the previous download size.
    printf '%s\n' 'Packages (2) f g' 'Total Installed Size:   5.00 MiB' \
      ':: Retrieving packages...' ' f downloading...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_DL_ACTIVE == 1 && $WIZ_DL_TOTAL == 0 && $WIZ_DL_FILES == 1 && $WIZ_DL_ID == base-3 ]] \
      || { echo "  no-size transaction total=$WIZ_DL_TOTAL files=$WIZ_DL_FILES id=$WIZ_DL_ID"; return 1; }

    printf '%s\n' 'Packages (2) h i' 'Total Download Size:   10.00 MiB' \
      ':: Retrieving packages...' ' h downloading...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_DL_TOTAL == 10485760 && $WIZ_DL_FILES == 1 && $WIZ_DL_ID == base-4 ]] \
      || { echo "  next download total=$WIZ_DL_TOTAL files=$WIZ_DL_FILES id=$WIZ_DL_ID"; return 1; }

    # Also reset when only the installed-size header is present.
    printf '%s\n' ':: Processing package changes...' 'installing h...' 'installing i...' \
      'Total Installed Size:   2.00 MiB' ':: Processing package changes...' 'installing j...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    [[ $WIZ_SUBSTEP == 'Package (1/2): installing j' ]] \
      || { echo "  installed-size sub [$WIZ_SUBSTEP]"; return 1; }
    printf '%s\n' ':: Retrieving packages...' ' j downloading...' >> "$log"
    wiz_parse_progress_log "$log" base 6 1
    (( WIZ_DL_TOTAL == 0 )) || { echo "  stale total $WIZ_DL_TOTAL"; return 1; }
  )

  # Progress reporting never fails its caller, even under set -e, when its files cannot be
  # written or the cache cannot be read.
  progress_reporting_never_fails_the_install() {
    bash -c '
      set -euo pipefail
      export DEMIARCH_TUI_IN=$1/e.keys DEMIARCH_TUI_OUT=$1/live-progress.raw TERM=xterm
      : > "$1/e.keys"
      source "$2"
      wiz_init
      WIZ_LOG=$1/live.log
      printf "%s\n" "==> Installing the base system" "Total Download Size:   10.00 MiB" ":: Retrieving packages..." > "$WIZ_LOG"
      WIZ_STAGE_KEYS=(drive base setup boot account desktop finish)
      WIZ_START_TIME=$SECONDS
      # A state file in a folder that does not exist, and a cache path that is a file.
      WIZ_STATE_FILE=$1/missing-dir/state
      : > "$1/not-a-dir"
      DEMIARCH_PACMAN_CACHE_DIR=$1/not-a-dir/cache
      wiz_draw_progress
      wiz_stage_set "Installing the desktop"
      WIZ_STATE_FILE=$1/ro.state
      printf "1 0 0 1\n" > "$WIZ_STATE_FILE"
      chmod 444 "$WIZ_STATE_FILE"
      mkdir "$WIZ_STATE_FILE.live"
      wiz_stage_set "Generating fstab"
      echo live-progress-returned
    ' _ "$work" "$DEMIARCH_ROOT/lib/wizard.sh" > "$work/live-progress.out" 2>&1 \
      && grep -q live-progress-returned "$work/live-progress.out"
  }

  # The phases are weighted by how long they take: the package stages get most of the bar.
  progress_phases_are_weighted_by_duration() {
    [[ $(wiz_stage_bounds base 1) == '3 36' && $(wiz_stage_bounds desktop 1) == '49 98' \
      && $(wiz_stage_bounds base 0) == '5 80' ]]
  }

  check "progress reads pacman output written to the log (no terminal)" progress_reads_non_terminal_pacman_output
  check "download progress follows the bytes added to the package cache" progress_follows_download_bytes_in_the_cache
  check "progress keeps the whole of a long base system transaction" progress_keeps_long_base_transaction
  check "known download size skips the download count ramp" progress_known_download_size_skips_count_ramp
  check "progress resets counts and download size for each transaction" progress_resets_counts_for_each_transaction
  check "progress reporting never fails the install" progress_reporting_never_fails_the_install
  check "progress phases are weighted by how long they take" progress_phases_are_weighted_by_duration
  printf '%s %s\n' "$passed" "$failed" > "$work/library-counts"
)
read -r passed failed < "$work/library-counts"

term_linux_falls_back_to_ascii_border() {
  printf '%s' "$ENTER$APPS_SCROLL" > "$work/keys"
  : > "$work/raw"
  status=0
  env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" \
    DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM=linux \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 )) && screen_has '+- demiArch' && screen_has 'installer -+' \
    && ! screen_has '╭' && grep -qF $'\033[36m' "$work/raw" \
    && ! grep -qF $'\033[38;2;' "$work/raw"
}

searchable_locale_filters_full_list() {
  printf '%s\n' '#en_US.UTF-8 UTF-8' '#de_DE.UTF-8 UTF-8' '#ja_JP.UTF-8 UTF-8' '#fr_CA.UTF-8 UTF-8' > "$work/locale.gen"
  # Welcome, drive, timezone(guess), keymap(default), language(type "Japanese"+Enter), hostname, user, desktop, apps, review, confirm
  local seq="$ENTER$ENTER$ENTER$ENTER$ENTER"   # Welcome, channel (stable), drive, time zone
  seq+="Japanese$ENTER"
  seq+="${ENTER}alex${ENTER}$ENTER$ENTER$ENTER"'j'"$ENTER"
  printf '%s' "$seq" > "$work/keys"
  : > "$work/raw"
  status=0
  env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" \
    DEMIARCH_LOCALE_GEN="$work/locale.gen" \
    DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM=xterm \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 )) && out_has 'Language:       ja_JP.UTF-8'
}

searchable_locale_no_matches_keeps_previous_choice() {
  local clear seq back page
  printf '%s\n' '#aa_DJ.UTF-8 UTF-8' '#de_DE.UTF-8 UTF-8' '#en_US.UTF-8 UTF-8' '#ja_JP.UTF-8 UTF-8' > "$work/locale.gen"
  back=$'\177\177\177\177\177\177\177\177'
  # "a" first matches aa_DJ; the rest of the search then matches nothing.
  for clear in "$ESC" $'\025' "$back"; do
    seq="$ENTER$ENTER$ENTER$ENTER$ENTER"
    seq+="aqqqqqqq$ENTER$clear$ENTER"
    seq+="${ENTER}alex${ENTER}$ENTER$ENTER$ENTER"'j'"$ENTER"
    printf '%s' "$seq" > "$work/keys"
    : > "$work/raw"
    status=0
    env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" \
      DEMIARCH_LOCALE_GEN="$work/locale.gen" \
      DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM=xterm \
      bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
    sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
    (( status == 0 )) || return 1
    screen_has 'No matches for "aqqqqqqq"' || return 1
    screen_has 'No matching item to select' || return 1
    out_has 'Language:       en_US.UTF-8' || { grep 'Language:' "$work/stdout.txt"; return 1; }
    page=$(awk '/^=====PAGE=====$/ { p = ""; next } { p = p $0 "\n" }
                /Search: aqqqqqqq_/ { found = p }
                END { printf "%s", found }' "$work/screens.txt")
    [[ $page == *'No matches for "aqqqqqqq"'* ]] || return 1
    [[ $page != *'❯'* && $page != *'aa_DJ.UTF-8'* ]] || return 1
  done
}
searchable_keymap_filters_list() {
  # Welcome, drive, timezone(guess), keymap(type "dvorak"+Enter), language(default), hostname, user, desktop, apps, review, confirm
  local seq="$ENTER$ENTER$ENTER"
  seq+="dvorak$ENTER"
  seq+="$ENTER${ENTER}alex${ENTER}$ENTER$ENTER$ENTER"'j'"$ENTER"
  run_wizard "$seq"
  (( status == 0 )) && out_has 'keyboard dvorak'
}

searchable_timezone_all_and_region_city() {
  # Test direct search across all time zones: pick "Search all time zones", type "Tokyo", Enter.
  local seq="$ENTER$ENTER"
  seq+="j$ENTER"
  seq+="Tokyo$ENTER"
  seq+="$ENTER$ENTER${ENTER}alex${ENTER}$ENTER$ENTER$ENTER"'j'"$ENTER"
  run_wizard "$seq"
  (( status == 0 )) && out_has 'Time zone:      Asia/Tokyo' || return 1

  # Test region -> city searchable lists: pick "Browse by region and city", type "Europe", Enter, type "Berlin", Enter.
  seq="$ENTER$ENTER"
  seq+="jj$ENTER"
  seq+="Europe$ENTER"
  seq+="Berlin$ENTER"
  seq+="$ENTER$ENTER${ENTER}alex${ENTER}$ENTER$ENTER$ENTER"'j'"$ENTER"
  run_wizard "$seq"
  (( status == 0 )) && out_has 'Time zone:      Europe/Berlin'
}

system_options_toggle_lib32_and_fullname() {
  # Reach review, open "Change system options" (index 6), set display name and toggle 32-bit drivers off.
  local seq="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}$ENTER$ENTER"
  seq+="jjjjjj$ENTER"            # Review -> Change system options
  seq+="j$ENTER"                 # Account display name
  seq+="Alex Smith$ENTER"        # Type display name
  seq+="jj$ENTER"                # Toggle 32-bit graphics & multilib -> Off
  seq+="$ENTER"                  # Done, back to Review
  seq+="$ENTER"'j'"$ENTER"       # Looks good -> Show me the plan
  run_wizard "$seq"
  (( status == 0 )) && out_has 'Your account:   alex (Alex Smith)' \
    && out_has '32-bit graphics: none (turned off with LIB32_DRIVERS=no)'
}

check "the whole guided flow reaches the dry-run plan" happy_path_reaches_the_plan
check "the pages use plain English and explain nothing is erased yet" pages_are_plain_english
check "key hints and the step bar are on screen" key_hints_and_steps_are_shown
check "the drive page shows size, model and device in words" drive_page_is_human_readable
check "the erase confirmation comes after the review page" nothing_is_erased_before_the_end
check "no screen codes leak into the installer's own output" no_screen_codes_leak_into_the_output
check "Esc goes back a page" esc_goes_back
check "a bad username is explained in plain words" bad_username_is_explained
check "the root account name is refused" root_is_refused
check "the desktop page offers Hyprland and Minimal in plain words" desktop_page_offers_hyprland_and_minimal
check "a tiling preset still starts the desktop in Tiling" tiling_preset_still_starts_in_tiling
check "a hyprland preset installs the desktop" hyprland_preset_installs_the_desktop
check "a minimal preset is the base system only" minimal_preset_is_the_base_system
check "an unknown desktop preset is refused" unknown_preset_is_refused
check "Minimal can be chosen" minimal_can_be_chosen
check "unticking an app on the apps page leaves it out" apps_page_untick_leaves_the_app_out

# The apps page lists each app on one line, by name, with no description line under it (#137).
apps_page_lists_names_without_descriptions() {
  local page
  run_wizard "$APPS_SCROLL"
  (( status == 0 )) || return 1
  page=$(awk '/^=====PAGE=====$/ { p = 0 } /Which apps should come with the desktop\?/ { p = 1 } p' "$work/screens.txt")
  [[ -n $page ]] || return 1
  local name
  for name in 'Brave Origin [AUR]' 'Grok Bot [Direct]' 'Files [Official]' 'btop [Official]' \
    'Neovim [Official]' 'Spotify [Official]' 'Vesktop [AUR]' 'Steam [Official]'; do
    grep -qF -- "$name" <<< "$page" || return 1
  done
  # Descriptions are not listed under the apps. The highlighted app's description may
  # appear in the hint space (#138); other apps' descriptions stay off the page.
  ! grep -Eq 'The assistant app|Opens with Super\+D|Themed by Spicetify|midnight theme|With Millennium|In the wallpaper colors' <<< "$page" || return 1
  awk '
    /❯ \[✔\] Brave Origin \[AUR\]/ { brave = 1; next }
    brave { exit ($0 ~ /Chrome \[AUR\]/) ? 0 : 1 }
    END { if (!brave) exit 1 }
  ' <<< "$page" || return 1
  # The descriptions are still in the source, for the hint space (#138).
  grep -qF 'Your AI assistant in the tray. Needs an account.' "$tests_directory/../lib/app-choices.sh" \
    && ! awk '/^=====PAGE=====$/ { p = 0 } /Which apps should come with the desktop\?/ { p = 1 } p { print } p && /╰.*╯/ { exit }' "$work/screens.txt" | grep -qF "Mozilla's open-source browser"
}
check "the apps page lists each app by name with no description line" apps_page_lists_names_without_descriptions
check "the old name native still means tiling" native_preset_means_tiling
standard_preset_means_floating() {
  preset_profile standard
  (( status == 0 )) && out_has 'demiarch install --profile floating --yes' \
    && out_has 'Desktop:        Hyprland (the demiArch desktop, starting in Floating)'
}
check "the old name standard still means floating" standard_preset_means_floating
check "the review page can change an answer and come back" review_can_change_an_answer
check "quitting changes nothing" quitting_changes_nothing
check "a closed keyboard input stops the installer cleanly" input_ending_stops_cleanly
check "--plain skips the pages" plain_flag_skips_the_pages
check "without a terminal the plain questions are used" no_terminal_uses_the_plain_questions
check "presets skip the pages" presets_skip_the_pages
check "--yes is accepted" yes_flag_is_accepted
check "--help lists the options and the log file" help_lists_the_options
check "an unknown option still fails" unknown_option_still_fails
check "TERM=linux falls back to ASCII border and 16-color cyan" term_linux_falls_back_to_ascii_border
check "language screen searches the full locale list by typing" searchable_locale_filters_full_list
check "language screen keeps the previous choice when a search has no matches" searchable_locale_no_matches_keeps_previous_choice
check "keyboard screen filters layouts by typing" searchable_keymap_filters_list
check "time zone screen supports searchable all-zones and region/city lists" searchable_timezone_all_and_region_city
welcome_block_does_not_leak_to_later_screens() {
  run_wizard "$HAPPY"
  (( status == 0 )) || return 1
  awk '
    /^=====PAGE=====$/ { page++; next }
    /What this setup covers/ {
      if (page == 1) saw_welcome = 1
      else leaked = 1
    }
    END { exit (saw_welcome && !leaked) ? 0 : 1 }
  ' "$work/screens.txt"
}

# Bottom rows of each page in $work/screens.txt: for every page, the bottom border plus the
# interior rows just above it that hold shortcut keys (when they did not fit the border).
# Prints one record per page: the page title, then the bottom rows joined with " / ".
bottom_rows_by_page() {
  awk '
    function flush(   i, b, keys, title, line) {
      b = 0
      for (i = n; i >= 1; i--) if (page[i] ~ /^ *[╰+]/) { b = i; break }
      if (!b) return
      keys = page[b]
      for (i = b - 1; i >= 1; i--) {
        line = page[i]
        if (line ~ /^ *[│|]/ && line ~ /(Enter|Esc|up\/down|Space tick|Type to|Ctrl\+U|Tab show|Please wait|Full details)/) keys = line " / " keys
        else break
      }
      title = ""
      for (i = 1; i <= n; i++) if (page[i] ~ /^ *│  [A-Z]/) { title = page[i]; gsub(/^ *│  |  *[│|] *$/, "", title); break }
      print title "\t" keys
    }
    /^=====PAGE=====$/ { if (n) flush(); n = 0; next }
    { page[++n] = $0 }
    END { if (n) flush() }
  ' "$work/screens.txt"
}

run_at_size() { # COLS ROWS
  printf '%s' "$HAPPY" > "$work/keys"
  : > "$work/raw"
  status=0
  env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" DEMIARCH_TUI_COLS=$1 DEMIARCH_TUI_ROWS=$2 \
    DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM=xterm \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 ))
}

bottom_border_hints_fit_at_80x24_and_64x20() {
  # The shortcut keys stay visible, in the bottom border or on rows just above it (#138).
  local rows
  run_at_size 80 24 || return 1
  rows=$(bottom_rows_by_page)
  awk -F '\t' '$1 ~ /Which apps/ && $2 ~ /Enter Continue/ && $2 ~ /Esc Back/ { ok = 1 }
    END { exit ok ? 0 : 1 }' <<< "$rows" || return 1

  run_at_size 64 20 || return 1
  rows=$(bottom_rows_by_page)
  awk -F '\t' '
    $1 ~ /Which keyboard/ && $2 ~ /Esc Back/ { search = 1 }
    $1 ~ /Name your computer/ && $2 ~ /Esc Back/ { input = 1 }
    $1 ~ /Which apps/ && $2 ~ /Enter Continue/ && $2 ~ /Esc Back/ { apps = 1 }
    END { exit (search && input && apps) ? 0 : 1 }
  ' <<< "$rows"
}

# Every page: the shortcut keys are separated by double dashes only, never by a single dash
# or a space. The page tip sits under the title, and the hint space above the shortcut
# keys holds only the highlighted item's description (#138, #201).
hint_space_and_double_dash_separators() {
  local cols rows size bad
  for size in 100x30 80x24 64x20 60x20; do
    cols=${size%x*} rows=${size#*x}
    run_at_size "$cols" "$rows" || return 1
    bottom_rows_by_page > "$work/bottom.txt"
    [[ -s $work/bottom.txt ]] || return 1
    # Single-dash separator " ─ " (not part of " ── ").
    if cut -f2 "$work/bottom.txt" | grep -qE ' ─([^─]|$)'; then
      echo "  single-dash separator at $size" >&2; return 1
    fi
    # Two shortcut labels with only spaces between them.
    if cut -f2 "$work/bottom.txt" | grep -qE '(move|tick|edit|search|answer|clear|hide|Select|Continue|Back|none|all) {2,}[A-Za-z^]'; then
      echo "  space separator at $size" >&2; cut -f2 "$work/bottom.txt" >&2; return 1
    fi
    grep -q '──' "$work/bottom.txt" || return 1
    # A wrapped shortcut row ends on a key; the separator goes at the start of the next row.
    if cut -f2 "$work/bottom.txt" | tr '/' '\n' | grep -v '╰' | sed -E 's/[[:space:]│|]+$//' \
        | grep -qE '(──| ─)$'; then
      echo "  shortcut row ends with a dangling separator at $size" >&2
      cut -f2 "$work/bottom.txt" >&2; return 1
    fi
  done

  # The apps page: the intro tip is right under the title, and the highlighted app's
  # description is alone in the hint space, below the list and directly above the
  # shortcut rows. No description is under an app.
  run_wizard "$HAPPY"
  (( status == 0 )) || return 1
  awk '
    /^=====PAGE=====$/ { n = 0; in_apps = 0; delete page; next }
    { page[n++] = $0 }
    /Which apps should come with the desktop\?/ { in_apps = 1; title = n - 1 }
    /╰.*╯/ {
      if (!in_apps || done) next
      done = 1
      border = n - 1
      for (i = 0; i < n; i++) {
        if (page[i] ~ /\[.?\] / && page[i] !~ /They are/) last_app = i
        if (page[i] ~ /Showing [0-9]/) last_app = i
        if (page[i] ~ /Pick as many apps as you like/) tip = i
        if (page[i] ~ /A fast, private browser/) desc = i
        if (page[i] ~ /up\/down move/ && keys == "") keys = i
      }
      if (keys == "") keys = border
      # The tip follows the title directly.
      ok = (tip == title + 1)
      # The item description is below the list and above the shortcut rows.
      ok = ok && (desc > last_app && keys > desc && keys <= border)
      # A blank line follows the item hint, then nothing but shortcut rows down to the
      # bottom border (#227).
      if (page[desc + 1] !~ /^ *│ +│ *$/) ok = 0
      for (i = desc + 2; i < keys; i++) if (page[i] !~ /up\/down move|Esc Back/) ok = 0
      # The page tip is not repeated in the hint space.
      for (i = last_app + 1; i < border; i++) if (page[i] ~ /Pick as many apps as you like/) ok = 0
      # Apps are one line each: the row after the highlighted app is the next app.
      for (i = 0; i < n; i++) if (page[i] ~ /❯ \[✔\] Brave Origin \[AUR\]/) ok = ok && (page[i + 1] ~ /Chrome \[AUR\]/)
      if (!ok) {
        printf "  apps page: title=%d tip=%d last_app=%d desc=%d keys=%d border=%d\n", title, tip, last_app, desc, keys, border > "/dev/stderr"
        for (i = 0; i < n; i++) print "  " page[i] > "/dev/stderr"
      }
    }
    END { exit (done && ok) ? 0 : 1 }
  ' "$work/screens.txt"
}

display_name_validation_and_clearing() {
  # Interactive wizard: reject colon, accept valid name, then clear it with Ctrl+U + Enter.
  local seq="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex${ENTER}$ENTER$ENTER"
  seq+="jjjjjj$ENTER"             # Review -> Change system options
  seq+="j$ENTER"                  # Account display name
  seq+="Alex:Smith$ENTER"         # Rejected because of colon
  seq+=$'\x15'"Alex Smith$ENTER" # Ctrl+U, then valid name
  seq+="j$ENTER"                  # Re-open Account display name
  seq+=$'\x15'"$ENTER"           # Ctrl+U + Enter clears it
  seq+="$ENTER"                   # Done, back to Review
  seq+="$ENTER"'j'"$ENTER"        # Looks good -> Show me the plan
  run_wizard "$seq"
  (( status == 0 )) || return 1
  screen_has 'cannot contain colons or control characters'     && out_has 'Your account:   alex'     && ! out_has 'Alex Smith'     && ! out_has 'Alex:Smith' || return 1

  # Non-interactive preset: reject colon and newline in DEMIARCH_FULLNAME before install starts.
  local bad_status=0
  env DEMIARCH_DISKS=/dev/vda DEMIARCH_HOSTNAME=testbox DEMIARCH_USER=alex     DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us     DEMIARCH_FULLNAME='Alex:Smith'     DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm     bash "$installer" --dry-run --plain --yes < /dev/null > "$work/badfn1.txt" 2>&1 || bad_status=$?
  (( bad_status != 0 )) && grep -qF 'DEMIARCH_FULLNAME:' "$work/badfn1.txt"     && ! grep -qF 'Dry run: the full plan' "$work/badfn1.txt" || return 1

  bad_status=0
  env DEMIARCH_DISKS=/dev/vda DEMIARCH_HOSTNAME=testbox DEMIARCH_USER=alex     DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 DEMIARCH_KEYMAP=us     DEMIARCH_FULLNAME=$'Alex\nSmith'     DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm     bash "$installer" --dry-run --plain --yes < /dev/null > "$work/badfn2.txt" 2>&1 || bad_status=$?
  (( bad_status != 0 )) && grep -qF 'DEMIARCH_FULLNAME:' "$work/badfn2.txt"     && ! grep -qF 'Dry run: the full plan' "$work/badfn2.txt"
}

check "system options can set display name and toggle 32-bit drivers" system_options_toggle_lib32_and_fullname
check "the welcome block does not leak onto later screens" welcome_block_does_not_leak_to_later_screens
check "shortcut key hints stay visible at 80x24 and 64x20" bottom_border_hints_fit_at_80x24_and_64x20
check "hint space sits above shortcut keys, which always use double dashes" hint_space_and_double_dash_separators

# When the shortcut keys wrap onto two rows, a blank line follows the item hint, the rows
# are filled bottom-up (the bottom border holds the leading keys, starting with
# "up/down move", and the remaining keys sit on the line right above it), and no wrapped
# row starts with a separator (#227). Every panel row keeps one width.
wrapped_footer_embedded_in_bottom_border() {
  local size term cols rows
  for term in xterm linux; do
    for size in 100x30 80x24 64x20 60x20; do
      cols=${size%x*} rows=${size#*x}
      printf '%s' "$HAPPY" > "$work/keys"
      : > "$work/raw"
      env DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" DEMIARCH_TUI_COLS="$cols" DEMIARCH_TUI_ROWS="$rows" \
        DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM="$term" \
        bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || return 1
      sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
      awk -v size="$size" -v term="$term" -v rows="$rows" '
        function border_line(l) { return l ~ /^ *(╰|\+)/ }
        function trim(s) { sub(/^ +/, "", s); sub(/ +$/, "", s); return s }
        /^=====PAGE=====$/ { n = 0; delete page; next }
        { page[n++] = $0 }
        border_line($0) {
          if (done) next
          apps = 0
          for (i = 0; i < n; i++) if (page[i] ~ /Which apps should come with the desktop\?/) apps = 1
          if (!apps) next
          done = 1
          border = n - 1
          for (i = 0; i < n; i++) if (page[i] ~ /A fast, private browser/) desc = i
          over = border - 1
          ok = (desc > 0)
          # Blank line right after the item hint.
          # The item hint may wrap (60x20); the blank line follows its last line.
          ok = ok && (page[over - 1] ~ /^ *[│|] +[│|] *$/) && (over - 1 > desc)
          # Overflow row right above the bottom border: the remaining (trailing) keys,
          # starting on a key with no leading separator, and ending with "Esc Back".
          inner = page[over]
          sub(/^ *[│|] ?/, "", inner); sub(/ ?[│|] *$/, "", inner); inner = trim(inner)
          ok = ok && (inner ~ /^(Esc Back|Enter Continue (──|--) Esc Back)$/)
          # Bottom border filled first with the leading keys, starting with "up/down move".
          bin = page[border]
          sub(/^ *(╰|\+)[─-]+ /, "", bin); sub(/ [─-]+(╯|\+) *$/, "", bin)
          ok = ok && (bin ~ /^up\/down move (──|--) Space tick (──|--) a all/)
          ok = ok && (bin !~ /Esc Back/)
          if (size == "100x30" || size == "80x24")
            ok = ok && (bin ~ /n none (──|--) Enter Continue$/) && (inner == "Esc Back")
          else
            ok = ok && (bin ~ /a all (──|--) n none$/) && (inner ~ /^Enter Continue (──|--) Esc Back$/)
          # Every panel row has the same width.
          width = length(page[border]) - length(substr(page[border], 1, match(page[border], /[^ ]/) - 1))
          for (i = 0; i < n; i++) {
            line = page[i]
            if (line ~ /^ *$/) continue   # vertical margin above the panel
            sub(/^ +/, "", line)
            if (length(line) != width) ok = 0
          }
          if (n > rows) ok = 0
          if (!ok) {
            printf "  wrapped footer %s %s: desc=%d over=%d border=%d\n", term, size, desc, over, border > "/dev/stderr"
            for (i = 0; i < n; i++) print "  " page[i] > "/dev/stderr"
          }
        }
        END { exit (done && ok) ? 0 : 1 }
      ' "$work/screens.txt" || { echo "  wrapped footer check failed at $term $size" >&2; return 1; }
    done
  done
}
check "wrapped shortcut footer fills the bottom border first, with a blank line after the hint" wrapped_footer_embedded_in_bottom_border

# Page-level text sits under the title on every kind of page, and the bottom hint space
# holds only the highlighted item's description (#201).
page_hints_sit_under_the_title() {
  local size cols rows
  for size in 100x30 80x24 64x20; do
    cols=${size%x*} rows=${size#*x}
    run_at_size "$cols" "$rows" || return 1
    awk -v size="$size" '
      function count_with(text,   i, c) {
        c = 0
        for (i = 0; i < n; i++) if (index(page[i], text)) c++
        return c
      }
      function row_with(text,   i) {
        for (i = 0; i < n; i++) if (index(page[i], text)) return i
        return -1
      }
      # The page tip is on the row right under the title, and appears only once.
      function tip_under_title(title, tip,   t) {
        t = row_with(title)
        return (t >= 0 && index(page[t + 1], tip) && count_with(tip) == 1)
      }
      /^=====PAGE=====$/ { n = 0; delete page; next }
      { page[n++] = $0 }
      /╰.*╯/ {
        if (row_with("Welcome to demiArch") >= 0 && row_with("❯ Start") >= 0) {
          welcome = tip_under_title("Welcome to demiArch", "Installs Arch Linux with a ready-to-use desktop.")
        }
        if (row_with("Which keyboard do you use?") >= 0) {
          keyboard = tip_under_title("Which keyboard do you use?", "Type to search. This sets what the keys type")
        }
        if (row_with("Name your computer") >= 0) {
          input = tip_under_title("Name your computer", "This is the name your computer shows on your network.")
        }
      }
      END {
        if (welcome && keyboard && input) exit 0
        printf "  page hints at %s: welcome=%d keyboard=%d input=%d\n", size, welcome, keyboard, input > "/dev/stderr"
        exit 1
      }
    ' "$work/screens.txt" || return 1
  done

  # On the welcome page the bottom hint space holds only the highlighted choice.
  awk '
    /^=====PAGE=====$/ { n = 0; delete page; next }
    { page[n++] = $0 }
    /╰.*╯/ {
      if (done) next
      for (i = 0; i < n; i++) {
        if (page[i] ~ /❯ Start/) start = i
        if (page[i] ~ /Begin the guided setup/) item = i
      }
      if (!start) next
      done = 1
      ok = (item > start)
      if (!ok) for (i = 0; i < n; i++) print "  " page[i] > "/dev/stderr"
    }
    END { exit (done && ok) ? 0 : 1 }
  ' "$work/screens.txt" || return 1

  # The error page: its explanation is under the title, and the highlighted choice's
  # description is the only text in the bottom hint space.
  local out=$work/hint201.raw
  printf 'pacstrap failed\n' > "$work/hint201.log"
  : > "$out"; printf 'j\n' > "$work/hint201.keys"
  (
    export DEMIARCH_TUI_IN=$work/hint201.keys DEMIARCH_TUI_OUT=$out TERM=xterm
    # shellcheck source=core/lib/wizard.sh
    source "$tests_directory/../lib/wizard.sh"
    # shellcheck disable=SC2034  # read by the sourced wizard
    WIZ_LOG=$work/hint201.log
    wiz_init
    wiz_failed 1 0 'pacstrap failed'
  ) > /dev/null 2>&1 || return 1
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$out" > "$work/hint201.txt"
  awk '
    /^=====PAGE=====$/ { n = 0; delete page; next }
    { page[n++] = $0 }
    /╰.*╯/ {
      if (done) next
      moved = 0
      for (i = 0; i < n; i++) if (page[i] ~ /❯ Don.t send, leave the installer/) moved = 1
      if (!moved) next
      for (i = 0; i < n; i++) {
        if (page[i] ~ /Something went wrong/) title = i
        if (page[i] ~ /pacstrap failed/ && msg == "") msg = i
        if (page[i] ~ /Don.t send, leave the installer/) dont = i
        if (page[i] ~ /Nothing is uploaded/) item = i
        if (page[i] ~ /Passwords and Wi-Fi passphrases/) note = i
      }
      done = 1
      ok = (msg == title + 1 && note > msg && note < dont && item > dont)
      if (!ok) {
        printf "  error page: title=%d msg=%d note=%d dont=%d item=%d\n", title, msg, note, dont, item > "/dev/stderr"
        for (i = 0; i < n; i++) print "  " page[i] > "/dev/stderr"
      }
    }
    END { exit (done && ok) ? 0 : 1 }
  ' "$work/hint201.txt"
}
# The apps page starts with Brave Origin, Files, btop and Neovim ticked, and Grok Bot,
# Spotify, Vesktop and Steam unticked (#183). The same defaults apply without the pages.
apps_first_page() {
  awk '/^=====PAGE=====$/ { p = 0 } /Which apps should come with the desktop\?/ { p = 1 } p { print } p && /╰.*╯/ { exit }' "$work/screens.txt"
}
apps_page_rows() {  # the rows of the apps page, from its title to the bottom border
  awk '/^=====PAGE=====$/ { p = 0 } /Which apps should come with the desktop\?/ { p = 1 } p { print } p && /╰.*╯/ { p = 0 }' "$work/screens.txt"
}
row_marked() {  # row_marked ON|OFF NAME: the apps page row for NAME has that mark
  local mark='[ ]' page
  [[ $1 == ON ]] && mark='[✔]'
  page=$(apps_page_rows)
  grep -qF -- "$mark $2" <<< "$page"
}
apps_page_default_ticks() {
  run_wizard "$APPS_SCROLL"
  (( status == 0 )) || return 1
  local name app modules
  for name in 'Brave Origin [AUR]' 'Files [Official]' 'btop [Official]' 'Neovim [Official]' 'Ghostty [Official]'; do
    row_marked ON "$name" || { echo "  not ticked by default: $name"; apps_page_rows >&2; return 1; }
  done
  for name in 'Grok Bot [Direct]' 'Spotify [Official]' 'Vesktop [AUR]' 'Steam [Official]'; do
    row_marked OFF "$name" || { echo "  ticked by default: $name"; apps_page_rows >&2; return 1; }
  done
  screen_has 'Pick as many apps as you like.' \
    && ! screen_has 'They are all on by default' \
    && out_has 'default apps turned off: grok-bot spotify vesktop steam' || return 1
  modules=$(grep -A3 'modules:' "$work/stdout.txt" | sed '/default apps turned off/,$d' | tr '\n' ' ')
  for app in brave-origin nautilus btop nvim; do [[ " $modules " == *" $app "* ]] || { echo "  missing module $app: $modules"; return 1; }; done
  for app in grok-bot spotify vesktop steam; do [[ " $modules " != *" $app "* ]] || { echo "  module installed by default: $app"; return 1; }; done
}
# Ticking Steam on the apps page installs it; the other apps left unticked stay out.
apps_page_tick_steam_installs_it() {
  local keys="$ENTER$ENTER$ENTER$ENTER$ENTER${ENTER}alex$ENTER$ENTER"   # ... desktop: floating
  keys+="jjjjjjjjjjjjjjjj $ENTER"                                # apps: down to Steam, tick it, continue
  keys+="$ENTER"'j'"$ENTER"                                # review ok, show the plan
  run_wizard "$keys"
  (( status == 0 )) && out_has 'default apps turned off: grok-bot spotify vesktop' \
    && ! out_has 'default apps turned off: grok-bot spotify vesktop steam'
}
preset_skip_env() {  # preset_skip_env [VAR=value...]: every answer preset, dry run, plain output
  status=0
  env DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 \
    DEMIARCH_KEYMAP=us DEMIARCH_PROFILE=floating \
    "$@" bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
}
unattended_uses_the_same_defaults() {
  preset_skip_env
  (( status == 0 )) && out_has 'default apps turned off: grok-bot spotify vesktop steam' || return 1
  # An empty DEMIARCH_SKIP_APPS installs every app.
  preset_skip_env DEMIARCH_SKIP_APPS=
  (( status == 0 )) && ! out_has 'default apps turned off' || return 1
  # A named list leaves out exactly those apps.
  preset_skip_env DEMIARCH_SKIP_APPS=spotify
  (( status == 0 )) && out_has 'default apps turned off: spotify' || return 1
  # --plain without the pages uses the defaults too.
  status=0
  env DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm DEMIARCH_DISKS=/dev/vda \
    DEMIARCH_HOSTNAME=h DEMIARCH_USER=u DEMIARCH_TIMEZONE=UTC DEMIARCH_LOCALE=en_US.UTF-8 \
    DEMIARCH_KEYMAP=us DEMIARCH_PROFILE=floating \
    bash "$installer" --dry-run --plain < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  (( status == 0 )) && out_has 'default apps turned off: grok-bot spotify vesktop steam'
}
# With DEMIARCH_SKIP_APPS empty, the apps page starts with every app ticked.
apps_page_empty_skip_ticks_all() {
  printf '%s' "$ENTER$APPS_SCROLL" > "$work/keys"
  : > "$work/raw"
  status=0
  env DEMIARCH_SKIP_APPS= DEMIARCH_TUI_IN="$work/keys" DEMIARCH_TUI_OUT="$work/raw" \
    DEMIARCH_SYSROOT="$fixture/root" DEMIARCH_VIRT=kvm TERM=xterm \
    bash "$installer" --dry-run < /dev/null > "$work/stdout.txt" 2>&1 || status=$?
  sed -E 's/\x1b\[H/\n=====PAGE=====\n/g; s/\x1b\[[0-9;?]*[A-Za-z]//g' "$work/raw" > "$work/screens.txt"
  (( status == 0 )) || return 1
  local name
  for name in 'Brave Origin [AUR]' 'Grok Bot [Direct]' 'Files [Official]' 'btop [Official]' \
    'Neovim [Official]' 'Spotify [Official]' 'Vesktop [AUR]' 'Steam [Official]'; do
    row_marked ON "$name" || { echo "  not ticked with an empty skip list: $name"; return 1; }
  done
  ! out_has 'default apps turned off'
}
check "the apps page ticks Brave, Files, btop and Neovim by default and leaves the rest unticked" apps_page_default_ticks
check "ticking Steam on the apps page installs it" apps_page_tick_steam_installs_it
check "unattended, --plain and preset runs use the same app defaults" unattended_uses_the_same_defaults
check "an empty DEMIARCH_SKIP_APPS ticks every app on the apps page" apps_page_empty_skip_ticks_all

check "page hints sit under the title and the bottom hint space shows item descriptions" page_hints_sit_under_the_title
check "display name rejects colons and newlines and can be cleared" display_name_validation_and_clearing

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
