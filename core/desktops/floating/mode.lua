-- Floating install: the shared desktop (mode-common.lua) starts in Floating mode, unless a
-- saved choice (~/.local/state/demiarch/desktop-mode, written by "demiarch mode") says otherwise.
-- Floating is Windows-style: windows open floating and centred, Alt+Tab switches, hyprbars
-- title bars, and the mouse moves and resizes windows.

demiarch_default_mode = "floating"
dofile((os.getenv("HOME") or "") .. "/.config/hypr/mode-common.lua")
