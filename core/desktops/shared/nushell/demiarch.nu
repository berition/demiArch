# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch's nushell settings: fastfetch in the dA logo, colored by psy-gradient with the
# wallpaper's colors, the way PSY runs it on berition. ~/.config/nushell/config.nu reads this
# file. It is a link into the demiArch toolbox; put your own settings in config.nu instead.
# ──────────────────────────────────────────────────────────────────────────────────────────────
# ~/.local/bin holds psy-gradient, so the pipeline finds it whatever the session's PATH is.
$env.PATH = ($env.PATH | prepend $"($env.HOME)/.local/bin" | uniq)
# ──────────────────────────────────────────────────────────────────────────────────────────────
alias clear = do { clear; printf "\e[?7l"; fastfetch | head -n -1 | psy-gradient; printf "\e[?7h" }
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Only an interactive terminal shows it; scripts and commands run through nushell do not.
if (is-terminal --stdin) and (is-terminal --stdout) { clear }
# ──────────────────────────────────────────────────────────────────────────────────────────────
