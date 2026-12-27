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
local read_ok, text = pcall(function() return f:read("*a") end)
f:close()
if not read_ok or text == nil then return end

-- Upgrade (#442): a file generated before dwindle.special_scale_factor and
-- master.special_scale_factor were removed can still set them, and Hyprland 0.57.2 warns
-- about both deprecated options. The generated file writes one assignment per line, so drop
-- those two assignments before running it. The saved file itself is left alone; the next
-- save from the settings GUI rewrites it without them.
local kept = {}
local group = nil
for line in (text .. "\n"):gmatch("([^\n]*)\n") do
  local name = line:match("^%s*([%a_][%w_]*)%s*=%s*{%s*$")
  if name ~= nil then
    group = name
  elseif line:match("^%s*}") ~= nil then
    group = nil
  end
  local deprecated = (group == "dwindle" or group == "master")
    and (line:match("^%s*special_scale_factor%s*=") ~= nil
      or line:match('^%s*%[%s*"special_scale_factor"%s*%]%s*=') ~= nil)
  if not deprecated then kept[#kept + 1] = line end
end

local chunk = load(table.concat(kept, "\n"), "@" .. overrides, "t")
if chunk == nil then return end
pcall(chunk)
