-- Tiling install: the shared desktop (mode-common.lua) starts in Tiling mode, unless a saved
-- choice (~/.local/state/demiarch/desktop-mode, written by "demiarch mode") says otherwise.
-- Tiling is the keyboard-driven Hyprland setup from berition: centered master layout, vim-style focus, arrows swap
-- windows, Super+Ctrl+H/J/K/L resizes.

demiarch_default_mode = "tiling"
dofile((os.getenv("HOME") or "") .. "/.config/hypr/mode-common.lua")
