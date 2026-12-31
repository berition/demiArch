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
-- The demiarch Xcursor theme (#517): while demiarch-cursor is on and no cursor theme was
-- chosen in Settings -> Cursor, apps that draw their own cursor (XWayland, legacy apps) use
-- the generated demiarch theme. A chosen theme wins, and turning demiarch-cursor off falls
-- back to the chosen theme or Adwaita (visuals.lua). Runs even when no overrides file exists.
local function apply_generated_cursor_theme()
  local data = os.getenv("XDG_DATA_HOME")
  local home = os.getenv("HOME") or ""
  if data == nil or data == "" then
    if home == "" then return end
    data = home .. "/.local/share"
  end
  local function exists(path)
    local fh = io.open(path, "r")
    if fh == nil then return false end
    fh:close()
    return true
  end
  local installed = exists(data .. "/icons/demiarch/index.theme")
    or (home ~= "" and exists(home .. "/.icons/demiarch/index.theme"))
  if not installed then return end

  local chosen = false
  local enabled = true
  local jf = io.open(cfg .. "/demiarch/hyprland-settings.json", "r")
  if jf ~= nil then
    local ok, text = pcall(function() return jf:read("*a") end)
    jf:close()
    if ok and type(text) == "string" then
      if text:match('"demiarch:cursor:theme"%s*:') ~= nil then chosen = true end
      if text:match('"plugin:demiarch_cursor:enabled"%s*:%s*false') ~= nil then enabled = false end
    end
  end
  if chosen or not enabled then return end
  hl.env("XCURSOR_THEME", "demiarch")
  hl.env("HYPRCURSOR_THEME", "demiarch")
end

-- Reduced Effects / Low-Power preset (#531): ~/.config/demiarch/reduced-effects.json holds
-- {"enabled": true} while the preset is on. It is applied after the saved overrides, so it
-- wins while on, and turning it off brings back exactly the overrides or defaults from
-- before, because the preset never changes hyprland-settings.json. Runs even when no
-- overrides file exists.
local function apply_reduced_effects()
  local state = io.open(cfg .. "/demiarch/reduced-effects.json", "r")
  if state == nil then return end
  local ok, text = pcall(function() return state:read("*a") end)
  state:close()
  if not ok or type(text) ~= "string" then return end
  if text:match('"enabled"%s*:%s*true') == nil then return end
  hl.config({
    decoration = {
      blur = { enabled = false },
      shadow = { enabled = false },
      wobble = { enabled = false },
    },
    animations = { enabled = false },
  })
  -- The borderangle loop keeps redrawing the gradient border while nothing else changes,
  -- which stops VFR from letting the GPU idle. Stop it explicitly as well.
  hl.animation({ leaf = "borderangle", enabled = false })
end

local f = io.open(overrides, "r")
if f == nil then
  pcall(apply_generated_cursor_theme)
  pcall(apply_reduced_effects)
  return
end
local read_ok, text = pcall(function() return f:read("*a") end)
f:close()
if not read_ok or text == nil then
  pcall(apply_reduced_effects)
  return
end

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

-- Upgrade: a hyprland-settings.lua saved before morph_style got its own guard sets
-- plugin.demiarch_cursor.morph_style behind a check on plugin.demiarch_cursor.enabled.
-- While an older demiarch-cursor.so is still loaded after an update, enabled exists but
-- morph_style does not, so drop that block until the loaded plugin registers morph_style.
-- Each plugin override is one guarded block of three lines.
if type(hl) == "table" and type(hl.get_config) == "function"
    and hl.get_config("plugin.demiarch_cursor.morph_style") == nil then
  local filtered = {}
  local i = 1
  while i <= #kept do
    local line = kept[i]
    local body = kept[i + 1]
    local close = kept[i + 2]
    if line:match('^%s*if hl%.get_config%("plugin%.demiarch_cursor%.[%a_]+"%) ~= nil then%s*$') ~= nil
        and body ~= nil
        and body:match("^%s*hl%.config%(%{ plugin = %{ demiarch_cursor = %{ morph_style = .*%} %} %}%)%s*$") ~= nil
        and close ~= nil
        and close:match("^%s*end%s*$") ~= nil then
      i = i + 3
    else
      filtered[#filtered + 1] = line
      i = i + 1
    end
  end
  kept = filtered
end

local decorations = rawget(_G, "demiarch_hdr_decorations")
local chunk
if type(decorations) == "table" then
  -- Intercept only the saved user overrides; keep user values for later switching.
  local wrapped_hl = setmetatable({
    config = function(c, ...)
      return hl.config(decorations.capture(c), ...)
    end,
  }, { __index = hl })
  local env = setmetatable({ hl = wrapped_hl }, { __index = _G, __newindex = _G })
  chunk = load(table.concat(kept, "\n"), "@" .. overrides, "t", env)
else
  chunk = load(table.concat(kept, "\n"), "@" .. overrides, "t")
end
if chunk ~= nil then
  pcall(chunk)
  if type(decorations) == "table" then decorations.refresh() end
end
pcall(apply_generated_cursor_theme)
pcall(apply_reduced_effects)
