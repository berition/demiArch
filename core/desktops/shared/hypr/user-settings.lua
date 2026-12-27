-- User Hyprland setting overrides saved by the Hyprland settings GUI (#420).
-- Loaded after the managed config layers so explicit user overrides win without
-- modifying managed files. ~/.config/demiarch/hyprland-settings.lua is generated
-- atomically by hyprland-settings.py from ~/.config/demiarch/hyprland-settings.json.

local cfg = os.getenv("XDG_CONFIG_HOME")
if cfg == nil or cfg == "" then
  local home = os.getenv("HOME") or ""
  if home == "" then return end
  cfg = home .. "/.config"
end

local overrides = cfg .. "/demiarch/hyprland-settings.lua"
local f = io.open(overrides, "r")
if f == nil then return end
f:close()
pcall(dofile, overrides)
