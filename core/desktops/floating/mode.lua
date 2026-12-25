-- Floating install: the shared desktop (mode-common.lua) starts in Floating mode, unless a
-- saved choice (~/.local/state/demiarch/desktop-mode, written by "demiarch mode") says otherwise.
-- Floating and Tiling share the same desktop and keys; they differ only in whether windows float
-- by default.

demiarch_default_mode = "floating"
dofile((os.getenv("HOME") or "") .. "/.config/hypr/mode-common.lua")
