-- demiArch Hyprland. The session loads this one file; each line pulls in one small layer,
-- so any layer can be read or changed on its own. Hyprland 0.57+ reads Lua configs only.
--
--   hardware   generated on this computer: graphics variables, monitors, keymap
--   visuals    colors, borders, gaps, rounding, blur, shadows, animations, rendering
--   input      keyboard, mouse, touchpad, gestures
--   binds      key bindings both desktops share
--   mode       the starting mode, standard or tiling, set by the chosen install; the saved
--              mode (mode-common.lua) decides which one applies
--   rules      window and layer rules: games, Steam, dialogs, Picture-in-Picture
--   plugins    settings for the Hyprland plugins demiArch builds (each only when loaded)
--   autostart  session variables and what starts with the session

local home = os.getenv("HOME") or ""
package.path = home .. "/.config/hypr/?.lua;" .. package.path

require("hardware")
require("visuals")
require("input")
require("binds")
require("mode")
require("rules")
require("plugins")
require("autostart")
