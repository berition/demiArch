-- Plugins built on this computer by demiArch (demiarch update / converge; see plugins.sh and
-- plugins.manifest). Both modes load dynamic cursors, hyprfocus, borders-plus-plus, and
-- hyprbars (controlled by Settings -> Windows -> Title bars in mode-common.lua, defaulting to floating).
--
-- plugins.sh login loads the plugins that match the running Hyprland just after login, then
-- Hyprland reads this file again. Before that, and on a computer where they were not built or
-- are stale for this Hyprland, a plugin's settings would be unknown keys, so each block only
-- runs when its plugin is loaded.

local function loaded(key) return hl.get_config(key) ~= nil end

-- Dynamic cursors: the cursor stretches as it moves, and tilts over text.
if loaded("plugin.dynamic_cursors.enabled") then
  hl.config({ plugin = { dynamic_cursors = {
    enabled = true,
    mode = "stretch",
    stretch = { limit = 2000, activation = "negative_quadratic" },
    shake = { enabled = false },
    hyprcursor = { nearest = false },
  } } })
  if hl.plugin.dynamic_cursors and hl.plugin.dynamic_cursors.shape_rule then
    hl.plugin.dynamic_cursors.shape_rule({ shape = "text", mode = "tilt", tilt = { limit = 2000 } })
  end
end

-- hyprfocus: the window that gets the focus slides up a little.
if loaded("plugin.hyprfocus.enable") then
  hl.config({ plugin = { hyprfocus = {
    enable = true,
    keyboard_focus_animation = "slide",
    mouse_focus_animation = "slide",
    slide_height = 5,
  } } })
  hl.curve("hyprfocus", { type = "bezier", points = { { 0.75, 0.00 }, { 0.25, 1.00 } } })
  hl.animation({ leaf = "hyprfocusOut", enabled = true, speed = 1, bezier = "hyprfocus" })
  hl.animation({ leaf = "hyprfocusIn", enabled = true, speed = 1, bezier = "hyprfocus" })
end

-- borders-plus-plus: an extra border around each window, with the plugin's own defaults.
-- Nothing to set.

-- demiarch-cursor: matugen-themed cursor with smooth SDF shape morphing.
-- size = 0 uses the 32 px logical default while Hyprland's cursor size (HYPRCURSOR_SIZE in
-- visuals.lua) is its default 24, and follows Hyprland's cursor size if that is changed;
-- set 12-128 to fix a logical size. The cursor is drawn at the scale of the display under the pointer.
if loaded("plugin.demiarch_cursor.enabled") then
  hl.config({ plugin = { demiarch_cursor = {
    enabled = true,
    size = 0,
    morph_ms = 330,
    fps = 60,
  } } })
  -- morph_style was added after the other demiarch-cursor keys. After an update, the
  -- previous demiarch-cursor.so can stay loaded until the next login, and it does not
  -- register morph_style, so setting it then is an unknown config key.
  if loaded("plugin.demiarch_cursor.morph_style") then
    hl.config({ plugin = { demiarch_cursor = {
      morph_style = "parametric",
    } } })
  end
end

-- demiarch-minimize: forwards a Wayland app's own minimize button (xdg_toplevel.set_minimized)
-- to the window.minimize handler in mode-common.lua (#481).
if loaded("plugin.demiarch_minimize.enabled") then
  hl.config({ plugin = { demiarch_minimize = {
    enabled = true,
  } } })
end
