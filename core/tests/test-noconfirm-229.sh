#!/usr/bin/env bash
# Hide the questions pacman prints when it runs with --noconfirm (#229).
# Fake pacman, pacstrap and sudo on a pseudo-terminal. No root, no network.
set -uo pipefail

tests_directory=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$tests_directory/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1
  shift
  if "$@"; then echo "ok   $name"; passed=$(( passed + 1 ))
  else echo "FAIL $name"; failed=$(( failed + 1 )); fi
}

# shellcheck source=core/lib/noconfirm.sh
source "$repo/lib/noconfirm.sh"

sample() {
  printf ':: \033[1mProceed with installation? [Y/n]\033[0m \n'
  printf ':: Proceed with download? [Y/n] \n'
  printf ':: Import PGP key ABC123, "Someone"? [Y/n] \n'
  printf ':: Replace foo with extra/bar? [Y/n] \n'
  printf ':: foo and bar are in conflict. Remove bar? [y/N] \n'
  printf 'Enter a number (default=1): \n'
  printf 'Enter a selection (default=all): \n'
  printf 'resolving dependencies...\n'
  printf 'downloading 1\rdownloading 2\r\n'
  printf 'error: failed to commit transaction\n'
  printf 'warning: something odd\n'
  printf '(1/3) installing foo\n'
  printf 'keep [Y/n] in the middle of a line\n'
}

filter_drops_questions() {
  local out
  out=$(sample | hide_noconfirm_lines)
  ! grep -q 'Proceed with installation?' <<< "$out" || return 1
  ! grep -q 'Proceed with download?' <<< "$out" || return 1
  ! grep -q 'Import PGP key' <<< "$out" || return 1
  ! grep -q 'Replace foo' <<< "$out" || return 1
  ! grep -q 'are in conflict' <<< "$out" || return 1
  ! grep -q 'Enter a number' <<< "$out" || return 1
  ! grep -q 'Enter a selection' <<< "$out" || return 1
  grep -q 'resolving dependencies' <<< "$out" || return 1
  grep -q 'error: failed to commit transaction' <<< "$out" || return 1
  grep -q 'warning: something odd' <<< "$out" || return 1
  grep -q '(1/3) installing foo' <<< "$out" || return 1
  grep -q 'keep \[Y/n\] in the middle' <<< "$out" || return 1
  grep -q $'downloading 1\rdownloading 2' <<< "$out"
}

mkdir -p "$work/bin"
cat > "$work/bin/pacman" <<'STUB'
#!/usr/bin/env bash
printf ':: Proceed with installation? [Y/n] \n'
printf ':: Import PGP key DEADBEEF, "Key"? [Y/n] \n'
printf 'looking for conflicts...\n'
printf 'progress 1\rprogress 2\r\n'
printf '(1/1) installing demo\n'
if [[ ${FAKE_PACMAN_FAIL:-} == 1 ]]; then
  printf 'error: failed to commit transaction (demo)\n' >&2
  exit 7
fi
exit 0
STUB
cat > "$work/bin/pacstrap" <<'STUB'
#!/usr/bin/env bash
printf ':: Proceed with installation? [Y/n] \n'
printf 'installing base...\n'
exit "${FAKE_PACSTRAP_RC:-0}"
STUB
chmod +x "$work/bin/pacman" "$work/bin/pacstrap"

# on_tty COMMAND...: run COMMAND with stdout on a pseudo-terminal; output in $work/tty.out.
on_tty() {
  local cmd
  printf -v cmd '%q ' "$@"
  script -qefc "$cmd" /dev/null > "$work/tty.out" 2>&1 < /dev/null
}

tty_hides_questions() {
  on_tty env PATH="$work/bin:$PATH" bash -c 'source "$1/lib/noconfirm.sh"; hide_noconfirm_prompts pacman -S --noconfirm demo' _ "$repo"
  local rc=$?
  (( rc == 0 )) || { cat "$work/tty.out"; return 1; }
  ! grep -q 'Proceed with installation?' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  ! grep -q 'Import PGP key' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q 'looking for conflicts' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q '(1/1) installing demo' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q $'progress 1\rprogress 2' "$work/tty.out" || { od -c "$work/tty.out" | head; return 1; }
}

tty_keeps_exit_status_and_errors() {
  local rc=0
  on_tty env PATH="$work/bin:$PATH" FAKE_PACMAN_FAIL=1 bash -c 'source "$1/lib/noconfirm.sh"; hide_noconfirm_prompts pacman -S --noconfirm demo' _ "$repo" || rc=$?
  (( rc == 7 )) || { echo "exit $rc"; cat "$work/tty.out"; return 1; }
  grep -q 'error: failed to commit transaction' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  ! grep -q 'Proceed with installation?' "$work/tty.out"
}

tty_hides_pacstrap_questions() {
  local rc=0
  on_tty env PATH="$work/bin:$PATH" FAKE_PACSTRAP_RC=3 bash -c 'source "$1/lib/noconfirm.sh"; hide_noconfirm_prompts pacstrap -K /mnt base' _ "$repo" || rc=$?
  (( rc == 3 )) || { echo "exit $rc"; return 1; }
  ! grep -q 'Proceed with installation?' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q 'installing base' "$work/tty.out"
}

not_a_terminal_keeps_log_lines() {
  local out
  out=$(env PATH="$work/bin:$PATH" bash -c 'source "$1/lib/noconfirm.sh"; hide_noconfirm_prompts pacman -S --noconfirm demo' _ "$repo" 2>&1)
  grep -q 'Proceed with installation?' <<< "$out" || { printf '%s\n' "$out"; return 1; }
  grep -q 'Import PGP key' <<< "$out"
}

interactive_pacman_is_not_wrapped() {
  # run_noconfirm_pacman leaves a command without --noconfirm alone, even on a terminal.
  on_tty env PATH="$work/bin:$PATH" bash -c 'source "$1/lib/noconfirm.sh"; run_noconfirm_pacman pacman -Syu' _ "$repo"
  grep -q 'Proceed with installation?' "$work/tty.out"
}

as_root_function_runs_under_the_wrapper() {
  # Real as_root from packages.sh, as root, so it runs pacman directly.
  on_tty unshare -r env DEMIARCH_ROOT="$repo" PATH="$work/bin:$PATH" bash -c 'source "$1/lib/packages.sh"; hide_noconfirm_prompts as_root pacman -S --noconfirm demo' _ "$repo"
  local rc=$?
  (( rc == 0 )) || { cat "$work/tty.out"; return 1; }
  ! grep -q 'command not found' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  ! grep -q 'Proceed with installation?' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q '(1/1) installing demo' "$work/tty.out"
}

as_config_user_real_helpers_are_loaded() {
  # Real as_config_user as root calls config_user, config_home and die. With DEMIARCH_USER=root
  # it stops in die, which only works when those helpers were loaded in the script shell.
  local rc=0
  on_tty unshare -r env DEMIARCH_ROOT="$repo" PATH="$work/bin:$PATH" DEMIARCH_USER=root bash -c 'source "$1/lib/packages.sh"; hide_noconfirm_prompts as_config_user pacman -S --noconfirm demo' _ "$repo" || rc=$?
  (( rc != 0 )) || { cat "$work/tty.out"; return 1; }
  ! grep -q 'command not found' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q 'AUR packages are built as a normal user' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  # As a normal user, the real as_config_user runs the command itself.
  on_tty env DEMIARCH_ROOT="$repo" PATH="$work/bin:$PATH" bash -c 'source "$1/lib/packages.sh"; hide_noconfirm_prompts as_config_user pacman -S --noconfirm demo' _ "$repo"
  rc=$?
  (( rc == 0 )) || { cat "$work/tty.out"; return 1; }
  ! grep -q 'Proceed with installation?' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -q '(1/1) installing demo' "$work/tty.out"
}

bash_runs_the_command_and_keeps_arguments() {
  # script -c uses /bin/sh. The wrapper must run bash, and keep arguments with spaces,
  # quotes and $ intact.
  on_tty bash -c 'source "$1/lib/noconfirm.sh"; hide_noconfirm_prompts bash -c '\''[[ -n ${BASH_VERSION:-} ]] && printf "bash:%s|%s|%s\\n" "$1" "$2" "$3"'\'' bash "a b" "it'\''s" '\''$HOME'\''' _ "$repo"
  grep -q 'bash:' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
  grep -qF 'bash:a b|it'\''s|$HOME' "$work/tty.out" || { cat "$work/tty.out"; return 1; }
}

wizard_feed_and_error_tail_hide_questions() {
  local log=$work/install.log
  {
    printf '==> Installing the base system\n'
    printf ':: Proceed with installation? [Y/n] \n'
    printf ':: Proceed with download? [Y/n] \n'
    printf '(1/2) installing linux\n'
    printf ':: Import PGP key ABC, "x"? [Y/n] \n'
    printf '(2/2) installing base\n'
    printf 'error: failed to commit transaction\n'
  } > "$log"
  DEMIARCH_ROOT=$repo bash -c '
    source "$1/lib/wizard.sh"
    wiz_parse_progress_log "$2" packages 6
    printf "%s\n" "${WIZ_FEED_LINES[@]}"
  ' _ "$repo" "$log" > "$work/feed.out"
  ! grep -q 'Proceed with' "$work/feed.out" || { cat "$work/feed.out"; return 1; }
  ! grep -q 'Import PGP key' "$work/feed.out" || { cat "$work/feed.out"; return 1; }
  grep -q '(1/2) installing linux' "$work/feed.out" || { cat "$work/feed.out"; return 1; }
  grep -q 'error: failed to commit transaction' "$work/feed.out" || { cat "$work/feed.out"; return 1; }
  grep -q 'Proceed with installation?' "$log" || return 1
  # The error page tail uses the same filter; check the source does, and that the log is untouched.
  grep -q 'hide_noconfirm_lines' "$repo/lib/wizard.sh" || return 1
  local tail_out
  tail_out=$(tail -n 80 "$log" | sed -E 's/\x1b\[[0-9;]*[A-Za-z]//g' | grep -v '^[[:space:]]*$' | hide_noconfirm_lines | tail -n 5)
  ! grep -q 'Proceed with\|Import PGP' <<< "$tail_out" || { printf '%s\n' "$tail_out"; return 1; }
  grep -q 'error: failed to commit transaction' <<< "$tail_out"
}

update_confirmation_still_shown() {
  # The interactive "Proceed with the update? [Y/n]" is printed by demiarch update itself,
  # not by a wrapped pacman, so it must still be in the source and not run through the filter.
  grep -q 'read -r -p "Proceed with the update? \[Y/n\] "' "$repo/tools/update" || return 1
  ! grep -n 'hide_noconfirm' "$repo/tools/update" | grep -q 'Proceed with the update'
}

check "filter drops pacman --noconfirm question lines and keeps progress and errors" filter_drops_questions
check "on a terminal, wrapped pacman output hides the questions" tty_hides_questions
check "on a terminal, a failed wrapped pacman keeps its exit status and errors" tty_keeps_exit_status_and_errors
check "on a terminal, wrapped pacstrap hides the question and keeps its exit status" tty_hides_pacstrap_questions
check "when output is not a terminal, the question lines stay (logs keep everything)" not_a_terminal_keeps_log_lines
check "pacman without --noconfirm is not filtered" interactive_pacman_is_not_wrapped
check "real as_root still runs when passed through the wrapper" as_root_function_runs_under_the_wrapper
check "real as_config_user and the helpers it calls are loaded in the wrapper" as_config_user_real_helpers_are_loaded
check "the wrapper runs bash and keeps arguments with spaces, quotes and $ intact" bash_runs_the_command_and_keeps_arguments
check "guided installer feed hides the questions and the log keeps them" wizard_feed_and_error_tail_hide_questions
check "demiarch update still asks Proceed with the update? [Y/n]" update_confirmation_still_shown

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
