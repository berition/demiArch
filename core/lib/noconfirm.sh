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
# is demiarch update's own "Proceed with the update? [Y/n]".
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

# noconfirm_sh_quote STRING: STRING in single quotes, safe for the POSIX shell that
# script -c uses (/bin/sh, which is dash on some systems). Bash's printf %q can write $'...'
# quoting, which dash does not understand.
noconfirm_sh_quote() {
  local s=${1//\'/\'\\\'\'}
  printf "'%s'" "$s"
}

# hide_noconfirm_prompts COMMAND...: run a --noconfirm pacman, pacstrap or makepkg command.
# On a terminal the command runs on a pseudo-terminal, so it still draws colors and progress
# bars, and its output is shown without the question lines. Otherwise it runs unchanged.
# Returns the command's exit status.
#
# script -c hands its command to /bin/sh, so the command is an explicit bash -c. When COMMAND
# starts with as_root or as_config_user, that new bash loads common.sh and packages.sh, which
# define those functions and everything they call (config_user, config_home, die).
hide_noconfirm_prompts() {
  if [[ ! -t 1 ]] || ! command -v script > /dev/null 2>&1 || ! command -v gawk > /dev/null 2>&1; then
    "$@"
    return
  fi
  local rc=0 had_pipefail='' lib command arg inner
  local -a runner=()
  [[ -o pipefail ]] && had_pipefail=1
  set -o pipefail
  lib=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
  case ${1:-} in
    as_root|as_config_user)
      inner='lib=$1; shift
'
      inner+=$'source "$lib/common.sh" || exit 127\n'
      inner+=$'source "$lib/packages.sh" || exit 127\n'
      inner+='"$@"'
      runner=("$lib") ;;
    *)
      inner='"$@"' ;;
  esac
  command="exec bash -c $(noconfirm_sh_quote "$inner") bash"
  for arg in "${runner[@]}" "$@"; do
    command+=" $(noconfirm_sh_quote "$arg")"
  done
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
