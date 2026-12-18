# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch's nushell settings: fastfetch in the dA logo, colored by psy-gradient with the
# wallpaper's colors, the way PSY runs it on berition. ~/.config/nushell/config.nu reads this
# file. It is a link into the demiArch toolbox; put your own settings in config.nu instead.
# ──────────────────────────────────────────────────────────────────────────────────────────────
# ~/.local/bin holds psy-gradient, so the pipeline finds it whatever the session's PATH is.
$env.PATH = ($env.PATH | prepend $"($env.HOME)/.local/bin" | uniq)
# ──────────────────────────────────────────────────────────────────────────────────────────────
# The dA logo comes in two heights, picked by how many of config.jsonc's top-section rows
# (cpu, gpu with "hideType": "integrated", host) fastfetch shows. With all three (CPU,
# discrete GPU, Host) there are 9 info rows, and logo.ascii's middle ─ on row 5 and bottom ─
# on row 9 line up with the separators. With two or fewer (no discrete GPU, or no Host row,
# as in a container or VM) there are 8 or fewer, so logo-short.ascii, with its ─ on rows
# 1/4/8, is used. Asking fastfetch itself for those modules matches its own output.
# Returns the short logo's path when it should be used, nothing otherwise (the default).
def _demiarch_fastfetch_short_logo [] {
  let config = ($env.XDG_CONFIG_HOME? | default "")
  let dir = (if ($config | is-empty) { $env.HOME | path join ".config" } else { $config }) | path join "fastfetch"
  let short = ($dir | path join "logo-short.ascii")
  let detect = ($dir | path join "top-detect.jsonc")
  if not ($short | path exists) or not ($detect | path exists) { return "" }
  let top = (try { fastfetch -c $detect | complete } catch { { exit_code: 1, stdout: "" } })
  if $top.exit_code != 0 { return "" }
  let rows = ($top.stdout | lines | where { |l| ($l | ansi strip | str trim | is-not-empty) } | length)
  if $rows <= 2 { $short } else { "" }
}
def _demiarch_fastfetch_banner [] {
  let logo = (_demiarch_fastfetch_short_logo)
  printf "\e[?7l"
  if ($logo | is-empty) { fastfetch | head -n -1 | psy-gradient } else { fastfetch --logo $logo | head -n -1 | psy-gradient }
  printf "\e[?7h"
}
alias clear = do { clear; _demiarch_fastfetch_banner }
# Only an interactive terminal shows it; scripts and commands run through nushell do not.
if (is-terminal --stdin) and (is-terminal --stdout) { _demiarch_fastfetch_banner }
# ──────────────────────────────────────────────────────────────────────────────────────────────
