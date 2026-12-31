-- Input: fast key repeat, focus follows the mouse, and the keymap and
-- touchpad direction from the generated hardware layer.

local hw = require("hardware")
if type(hw) ~= "table" then hw = {} end

hl.config({
  input = {
    kb_layout = hw.keymap or "us",
    -- Settings -> Keyboard and Settings -> Advanced override this in user-settings.lua (#589).
    numlock_by_default = true,
    repeat_delay = 200,
    repeat_rate = 50,
    follow_mouse = 1,
    sensitivity = 0,
    touchpad = {
      natural_scroll = hw.natural_scroll and true or false,
    },
  },
  binds = {
    scroll_event_delay = 0,
  },
})

-- Three fingers left or right on a touchpad switch workspaces.
hl.gesture({ fingers = 3, direction = "horizontal", action = "workspace" })
