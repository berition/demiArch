# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch's bash settings for fastfetch: the dA logo beside a few lines of system info, in a
# diagonal gradient of the wallpaper colors from psy-gradient, the way PSY runs it on berition.
# bash is demiArch's shell, and ~/.bashrc reads this file. It is a link into the demiArch
# toolbox; put your own settings in ~/.bashrc instead.
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Only an interactive bash does anything here.
if [[ $- == *i* ]]; then
  # ~/.local/bin holds psy-gradient, so the pipeline finds it whatever the session's PATH is.
  case :$PATH: in *":$HOME/.local/bin:"*) ;; *) PATH="$HOME/.local/bin:$PATH" ;; esac

  # ────────────────────────────────────────────────────────────────────────────────────────────
  _demiarch_fastfetch_banner() {
    printf '\e[?7l'; fastfetch | head -n -1 | psy-gradient; printf '\e[?7h'
  }
  # The Dec 12 nushell `clear` alias, as a bash function: clear the screen, then the banner.
  # shellcheck disable=SC2317  # called by name, as the clear command
  clear() {
    command clear
    _demiarch_fastfetch_banner
  }
  # ────────────────────────────────────────────────────────────────────────────────────────────
  # Only an interactive terminal shows it; scripts and commands run through bash do not.
  if [[ -t 0 && -t 1 ]] && command -v fastfetch >/dev/null; then _demiarch_fastfetch_banner; fi
fi
