# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Hide the questions pacman prints when it runs with --noconfirm (#229).
#
# With --noconfirm pacman does not wait for an answer, but it still prints each question, such as
# ":: Proceed with installation? [Y/n]", which can look as if the install or update is waiting
# for someone to type. Those lines are dropped from what is shown on a terminal.
#
# Only commands that run with --noconfirm are passed through here. Without --noconfirm pacman
# writes its questions to standard error and waits for the answer, and those are left alone, as
# is demiarch update's own "Proceed with the update? [y/N]".
#
# When standard output is not a terminal (the guided installer's log file, a redirect, a pipe),
# the command runs unchanged, so log files keep every line. The guided installer leaves these
# lines out when it shows the log (wizard.sh).
# ──────────────────────────────────────────────────────────────────────────────────────────────

# hide_noconfirm_lines: copy standard input to standard output without pacman's --noconfirm
# question lines: yes/no questions ending in [Y/n] or [y/N], and the "Enter a number" and
# "Enter a selection" questions. Records end at a newline, a carriage return or both, so
# progress bars that redraw with carriage returns pass straight through. Needs gawk for RT;
# without gawk nothing is dropped.
hide_noconfirm_lines() {
  if ! command -v gawk > /dev/null 2>&1; then
    cat
    return 0
  fi
  LC_ALL=C gawk '
    function plain(s) {
      gsub(/\033\[[0-9;?]*[ -\/]*[@-~]/, "", s)
      return s
    }
    {
      p = plain($0)
      if (p ~ /\[[Yy]\/[Nn]\][[:space:]]*$/ ||
          p ~ /Enter a (number \(default=[0-9]+\)|selection \(default=all\)):[[:space:]]*$/) {
        next
      }
      printf "%s%s", $0, RT
      fflush()
    }
  ' RS='\r\n|\n|\r'
}

# hide_noconfirm_prompts COMMAND...: run a --noconfirm pacman, pacstrap or makepkg command.
# On a terminal the command runs on a pseudo-terminal, so it still draws colors and progress
# bars, and its output is shown without the question lines. Otherwise it runs unchanged.
# Returns the command's exit status.
hide_noconfirm_prompts() {
  if [[ ! -t 1 ]] || ! command -v script > /dev/null 2>&1 || ! command -v gawk > /dev/null 2>&1; then
    "$@"
    return
  fi
  local command rc=0 defs='' fn
  local had_pipefail=''
  [[ -o pipefail ]] && had_pipefail=1
  set -o pipefail
  # script starts a new shell, which does not know this shell's functions. When the command
  # starts with as_root or as_config_user, hand that function over, with the helpers it calls.
  case $1 in
    as_root|as_config_user)
      for fn in "$1" config_user config_home die; do
        if declare -F "$fn" > /dev/null; then
          defs+="$(declare -f "$fn")"$'\n'
        fi
      done ;;
  esac
  local quoted
  printf -v quoted '%q ' "$@"
  command=$defs$quoted
  # script copies the terminal size from its standard input; keep that on the terminal.
  if [[ -t 0 ]]; then
    script -qefc "$command" /dev/null | hide_noconfirm_lines || rc=${PIPESTATUS[0]}
  elif { : < /dev/tty; } 2> /dev/null; then
    script -qefc "$command" /dev/null < /dev/tty | hide_noconfirm_lines || rc=${PIPESTATUS[0]}
  else
    script -qefc "$command" /dev/null | hide_noconfirm_lines || rc=${PIPESTATUS[0]}
  fi
  [[ -n $had_pipefail ]] || set +o pipefail
  return "$rc"
}

# run_noconfirm_pacman COMMAND...: run a pacman command, hiding its question lines only when
# the command itself has --noconfirm. Without --noconfirm pacman waits for an answer, so its
# questions stay visible.
run_noconfirm_pacman() {
  local arg
  for arg in "$@"; do
    if [[ $arg == --noconfirm ]]; then
      hide_noconfirm_prompts "$@"
      return
    fi
  done
  "$@"
}
