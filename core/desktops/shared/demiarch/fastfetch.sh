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
  # The dA logo comes in two heights, picked by how many of config.jsonc's top-section rows
  # (cpu, gpu with "hideType": "integrated", host) fastfetch shows. With all three (CPU,
  # discrete GPU, Host) there are 9 info rows, and logo.ascii's middle ─ on row 5 and bottom ─
  # on row 9 line up with the separators. With two or fewer (no discrete GPU, or no Host row,
  # as in a container or VM) there are 8 or fewer, so logo-short.ascii, with its ─ on rows
  # 1/4/8, is used. Asking fastfetch itself for those modules matches its own output.
  # Prints the short logo's path when it should be used, nothing otherwise (the default).
  _demiarch_fastfetch_short_logo() {
    local dir="${XDG_CONFIG_HOME:-$HOME/.config}/fastfetch" top rows
    [[ -r $dir/logo-short.ascii && -r $dir/top-detect.jsonc ]] || return 0
    top=$(fastfetch -c "$dir/top-detect.jsonc" 2>/dev/null) || return 0
    rows=$(grep -c '[^[:space:]]' <<< "$top")
    (( rows <= 2 )) && printf '%s' "$dir/logo-short.ascii"
    return 0
  }
  # shellcheck disable=SC2317  # called by name, from the banner
  _demiarch_fastfetch_banner() {
    local logo
    logo=$(_demiarch_fastfetch_short_logo)
    printf '\e[?7l'
    if [[ -n $logo ]]; then fastfetch --logo "$logo" | head -n -1 | psy-gradient
    else fastfetch | head -n -1 | psy-gradient; fi
    printf '\e[?7h'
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
