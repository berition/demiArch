# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch's nushell settings: fastfetch in the dA logo, colored by psy-gradient with the
# wallpaper's colors, the way PSY runs it on berition. ~/.config/nushell/config.nu reads this
# file. It is a link into the demiArch toolbox; put your own settings in config.nu instead.
# ──────────────────────────────────────────────────────────────────────────────────────────────
# ~/.local/bin holds psy-gradient, so the pipeline finds it whatever the session's PATH is.
$env.PATH = ($env.PATH | prepend $"($env.HOME)/.local/bin" | uniq)
# ──────────────────────────────────────────────────────────────────────────────────────────────
# The dA logo comes in three heights, picked to match how tall the info block is.
# First the banner asks fastfetch for config.jsonc's modules with no logo, which is the
# info block itself. When that is 7 lines tall (a TTY shell without a graphical session
# or WM, with two or fewer top-section rows), logo-7.ascii, with its ─ on rows 1/4/7, is
# used. Otherwise it asks fastfetch for the top-section rows (cpu, gpu with "hideType":
# "integrated", host). With all three (CPU, discrete GPU, Host) there are 9 info rows,
# and logo.ascii's middle ─ on row 5 and bottom ─ on row 9 line up with the separators.
# With two or fewer (no discrete GPU, or no Host row, as in a container or VM) there are
# 8 or fewer, so logo-short.ascii, with its ─ on rows 1/4/8, is used. Asking fastfetch
# itself matches its own output.
# Returns the logo's path when a non-default one should be used, nothing for logo.ascii.
def _demiarch_fastfetch_logo [] {
  let config = ($env.XDG_CONFIG_HOME? | default "")
  let dir = (if ($config | is-empty) { $env.HOME | path join ".config" } else { $config }) | path join "fastfetch"
  let seven = ($dir | path join "logo-7.ascii")
  let height = ($dir | path join "height-detect.jsonc")
  if ($seven | path exists) and ($height | path exists) {
    let info = (try { fastfetch -c $height | complete } catch { { exit_code: 1, stdout: "" } })
    if $info.exit_code == 0 {
      let lines = ($info.stdout | lines | where { |l| ($l | ansi strip | str trim | is-not-empty) } | length)
      if $lines == 7 { return $seven }
    }
  }
  let short = ($dir | path join "logo-short.ascii")
  let detect = ($dir | path join "top-detect.jsonc")
  if not ($short | path exists) or not ($detect | path exists) { return "" }
  let top = (try { fastfetch -c $detect | complete } catch { { exit_code: 1, stdout: "" } })
  if $top.exit_code != 0 { return "" }
  let rows = ($top.stdout | lines | where { |l| ($l | ansi strip | str trim | is-not-empty) } | length)
  if $rows <= 2 { $short } else { "" }
}
def _demiarch_fastfetch_banner [] {
  let logo = (_demiarch_fastfetch_logo)
  printf "\e[?7l"
  if ($logo | is-empty) { fastfetch | head -n -1 | psy-gradient } else { fastfetch --logo $logo | head -n -1 | psy-gradient }
  printf "\e[?7h"
}
alias clear = do { clear; _demiarch_fastfetch_banner }
# Only an interactive terminal shows it; scripts and commands run through nushell do not.
if (is-terminal --stdin) and (is-terminal --stdout) { _demiarch_fastfetch_banner }
# ──────────────────────────────────────────────────────────────────────────────────────────────
