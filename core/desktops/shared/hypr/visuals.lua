-- Visuals: the demiArch look. Gradient borders, 8/16 gaps, rounded corners with a
-- soft squircle, unfocused windows slightly see-through.
--
-- The colors follow the wallpaper. ~/.config/hypr/wallpaper.sh has matugen write
-- ~/.config/hypr/matugen/hyprland.lua (every color as a global m_<name>), then reloads
-- Hyprland. Until it first runs, the borders are the first palette's lavender and pink.

local home = os.getenv("HOME") or ""
local matugen = home .. "/.config/hypr/matugen/hyprland.lua"
pcall(dofile, matugen)   -- missing until matugen first runs; the fallbacks below cover it

local palette = {
  primary = m_primary or "rgba(c1c1ffff)",         -- lavender
  tertiary = m_tertiary or "rgba(e9b9d3ff)",       -- pink
  on_primary = m_on_primary or "rgba(292a60ff)",
  on_tertiary = m_on_tertiary or "rgba(46263aff)",
}

-- The cursor theme: Adwaita (adwaita-cursors), used wherever demiarch-cursor is not drawing
-- the pointer.
hl.env("XCURSOR_THEME", "Adwaita")
hl.env("HYPRCURSOR_THEME", "Adwaita")
hl.env("XCURSOR_SIZE", "24")
hl.env("HYPRCURSOR_SIZE", "24")

-- HDR: use solid decorations on every monitor when any enabled monitor uses HDR.
-- The original gradients remain unchanged under SDR. hyprland.lua loads display.lua first.
local decoration_hdr = false
do
  local f = io.open(home .. "/.config/hypr/display.lua", "r")
  if f then
    for line in f:lines() do
      local body = line:match("^%s*hl%.monitor%(%{(.*)%}%)%s*$")
      if body and not body:match("disabled%s*=%s*true") then
        local cm = ("," .. body):match(',%s*cm%s*=%s*["\']([%a]+)["\']')
        if cm == "hdr" or cm == "hdredid" then decoration_hdr = true end
      end
    end
    f:close()
  end
end

local decoration_original = {
  active_border = { colors = { palette.primary, palette.tertiary }, angle = 45 },
  inactive_border = { colors = { palette.on_primary, palette.on_tertiary }, angle = 45 },
  shadow = "rgba(0a0a10cc)",
}

local function decoration_color(value)
  if not decoration_hdr then return value end
  if type(value) == "table" then
    local colors = value.colors
    if type(colors) == "table" and colors[1] ~= nil then
      return colors[1]
    end
    return palette.primary
  end
  if type(value) == "string" and not value:match("^%s*rgba?%(") and value:match("%S%s+%S") then
    return value:match("^%s*(%S+)")
  end
  return value
end

local apply_decorations

demiarch_hdr_decorations = {
  set = function(enabled)
    enabled = enabled == true
    if enabled == decoration_hdr then return end
    decoration_hdr = enabled
    apply_decorations()
  end,
  -- Remember user overrides so switching back to SDR restores them.
  capture = function(c)
    if type(c) ~= "table" then return c end
    local changed_general = type(c.general) == "table" and type(c.general.col) == "table" and c.general.col or {}
    local changed_shadow = type(c.decoration) == "table" and type(c.decoration.shadow) == "table" and c.decoration.shadow or {}
    if changed_general.active_border ~= nil then decoration_original.active_border = changed_general.active_border end
    if changed_general.inactive_border ~= nil then decoration_original.inactive_border = changed_general.inactive_border end
    if changed_shadow.color ~= nil then decoration_original.shadow = changed_shadow.color end
    if changed_shadow.color_inactive ~= nil then decoration_original.shadow_inactive = changed_shadow.color_inactive end
    return c
  end,
  refresh = function()
    if decoration_hdr then apply_decorations() end
  end,
}

local decoration_active = decoration_color(decoration_original.active_border)
local decoration_inactive = decoration_color(decoration_original.inactive_border)
local decoration_shadow = decoration_color(decoration_original.shadow)

hl.config({
  general = {
    border_size = 3,
    gaps_in = 8,
    gaps_out = 16,
    col = {
      active_border = decoration_active,
      inactive_border = decoration_inactive,
    },
    resize_on_border = true,
    -- Games marked immediate in rules.lua may tear for lower latency, and only when
    -- fullscreen and alone on the screen. Set this to false if a game ever freezes.
    allow_tearing = true,
  },

  decoration = {
    rounding = 7,
    rounding_power = 10,
    active_opacity = 1.0,
    inactive_opacity = 0.95,
    shadow = {
      enabled = true,
      range = 8,
      render_power = 3,
      color = decoration_shadow,
    },
    blur = {
      enabled = true,
      size = 4,
      passes = 2,
      vibrancy = 0.17,
    },
    -- Wobbly windows, with the chosen settings (Hyprland 0.57 and newer). Only floating
    -- windows wobble: rules.lua turns it off for tiled ones.
    wobble = { enabled = true, intensity = 1.0, stiffness = 400, damping = 24, mass = 0.0001, mesh = 5 },
  },

  animations = {
    enabled = true,
  },

  -- Fullscreen games skip the compositor when they can.
  render = {
    direct_scanout = 2,
    -- Do not switch to HDR automatically for fullscreen apps unless enabled in
    -- Displays (#602). A monitor set to HDR in its own Color / HDR setting keeps HDR.
    cm_auto_hdr = 0,
    -- Use gamma 2.2 for SDR content, including SDR content on HDR monitors.
    cm_sdr_eotf = "gamma22",
  },

  -- Crisp X11 programs on scaled screens: Xwayland is not blurred up.
  xwayland = {
    force_zero_scaling = true,
  },

  misc = {
    -- No built-in wallpaper, logo or splash before the wallpaper (swaybg/mpvpaper) is up
    -- (#391).
    -- force_default_wallpaper only picks which built-in wallpaper; disable_hyprland_logo is
    -- what stops Hyprland from drawing one, and then the background is background_color.
    force_default_wallpaper = 0,
    disable_hyprland_logo = true,
    disable_splash_rendering = true,
    -- Dark surface color of the default palette (#131318), as a color string: Hyprland's Lua
    -- config only takes colors as strings such as "rgba(RRGGBBAA)".
    background_color = "rgba(131318ff)",
    -- If the lock screen ever crashes, a new hyprlock can take the lock over again
    -- (from a TTY: hyprctl --instance 0 dispatch 'hl.dsp.exec_cmd("hyprlock")') instead of a
    -- dead session.
    allow_session_lock_restore = true,
  },

  ecosystem = {
    no_donation_nag = true,
    no_update_news = true,
  },
})

hl.curve("easeOutQuint", { type = "bezier", points = { { 0.23, 1 }, { 0.32, 1 } } })
hl.curve("linear", { type = "bezier", points = { { 0, 0 }, { 1, 1 } } })
hl.curve("almostLinear", { type = "bezier", points = { { 0.5, 0.5 }, { 0.75, 1 } } })
hl.curve("quick", { type = "bezier", points = { { 0.15, 0 }, { 0.1, 1 } } })
hl.curve("loop", { type = "bezier", points = { { 0, 0 }, { 0, 0 } } })
hl.curve("easy", { type = "spring", mass = 1, stiffness = 238.1191, damping = 24.21279333 })

hl.animation({ leaf = "global", enabled = true, speed = 10, bezier = "default" })
hl.animation({ leaf = "border", enabled = true, speed = 5.39, bezier = "easeOutQuint" })
hl.animation({ leaf = "borderangle", enabled = true, speed = 33, bezier = "loop", style = "loop" })
hl.animation({ leaf = "windows", enabled = true, speed = 4.79, spring = "easy" })
hl.animation({ leaf = "windowsIn", enabled = true, speed = 4.1, spring = "easy", style = "popin 87%" })
hl.animation({ leaf = "windowsOut", enabled = true, speed = 1.49, bezier = "linear", style = "popin 87%" })
hl.animation({ leaf = "fadeIn", enabled = true, speed = 1.73, bezier = "almostLinear" })
hl.animation({ leaf = "fadeOut", enabled = true, speed = 1.46, bezier = "almostLinear" })
hl.animation({ leaf = "fade", enabled = true, speed = 3.03, bezier = "quick" })
hl.animation({ leaf = "layers", enabled = true, speed = 3.81, bezier = "easeOutQuint" })
hl.animation({ leaf = "layersIn", enabled = true, speed = 4, bezier = "easeOutQuint", style = "fade" })
hl.animation({ leaf = "layersOut", enabled = true, speed = 1.5, bezier = "linear", style = "fade" })
-- Layer fades (the bar's open and close, #273). Hyprland's defaults are 1.79 and 1.39; a little
-- slower, on the same ease-out curve as the layer movement, so the bars ease out and in when
-- "bar.sh restart" restarts them. Every layer fades with these.
hl.animation({ leaf = "fadeLayersIn", enabled = true, speed = 2.5, bezier = "easeOutQuint" })
hl.animation({ leaf = "fadeLayersOut", enabled = true, speed = 2.2, bezier = "easeOutQuint" })
hl.animation({ leaf = "workspaces", enabled = true, speed = 1.94, bezier = "almostLinear", style = "fade" })

function apply_decorations()
  local shadow = { color = decoration_color(decoration_original.shadow) }
  if decoration_original.shadow_inactive ~= nil then
    shadow.color_inactive = decoration_color(decoration_original.shadow_inactive)
  end
  hl.config({
    general = { col = {
      active_border = decoration_color(decoration_original.active_border),
      inactive_border = decoration_color(decoration_original.inactive_border),
    } },
    decoration = { shadow = shadow },
  })
end
