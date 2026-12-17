-- Plugins: PSY's from berition, built on this computer by demiArch (demiarch update / converge;
-- see plugins.sh and plugins.manifest). Both desktops load dynamic cursors, hyprfocus and
-- borders-plus-plus; Standard mode adds hyprbars title bars (mode-common.lua sets them up,
-- and turns them off in Tiling mode).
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

-- borders-plus-plus: an extra border around each window, with the plugin's own defaults, as
-- on berition. Nothing to set.
