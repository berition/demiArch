-- Standard desktop: Windows-style. Windows open floating and centred, Alt+Tab switches,
-- the taskbar along the bottom shows open windows, and the mouse moves and resizes them.

local home = os.getenv("HOME") or ""

hl.config({
  general = { layout = "dwindle" },
  dwindle = { preserve_split = true },
  -- New windows get the focus, like on Windows.
  misc = { focus_on_activate = true },
  -- Click to focus, like Windows: moving the mouse over a window does not activate it, but
  -- the window under the pointer still gets the scroll wheel.
  input = { follow_mouse = 2 },
  -- Only the mouse moves the cursor: focusing a window from the taskbar, Alt+Tab or a key
  -- never warps it there.
  cursor = { no_warps = true },
})

-- Every window floats, centred, at a comfortable size it remembers per app. Dialogs,
-- games, Steam, kitty and Picture-in-Picture get their own rules in rules.lua, which wins.
-- Centring is a separate rule that skips untitled windows. Menus and pop-ups of Xwayland apps
-- such as Steam are untitled windows, and since Hyprland 0.57 a catch-all center rule moves
-- them to the middle of the screen instead of leaving them at the menu bar or the cursor.
hl.window_rule({ name = "standard-float", match = { class = ".*" }, float = true })
hl.window_rule({ name = "standard-center", match = { class = ".*", title = "^(.+)$" }, center = true })
hl.window_rule({
  name = "standard-size",
  match = { class = ".*", modal = false, xwayland = false },
  size = { "monitor_w*0.62", "monitor_h*0.68" },
  persistent_size = true,
})

-- Familiar keys
hl.bind("ALT + Tab", function()
  hl.dispatch(hl.dsp.window.cycle_next())
  hl.dispatch(hl.dsp.window.alter_zorder({ mode = "top" }))
end)
hl.bind("ALT + SHIFT + Tab", function()
  hl.dispatch(hl.dsp.window.cycle_next({ next = false }))
  hl.dispatch(hl.dsp.window.alter_zorder({ mode = "top" }))
end)
hl.bind("SUPER + R", hl.dsp.exec_cmd(home .. "/.config/hypr/launcher.sh"))
hl.bind("SUPER + E", hl.dsp.exec_cmd("nautilus"))
hl.bind("SUPER + L", hl.dsp.exec_cmd("loginctl lock-session"))
hl.bind("SUPER + D", hl.dsp.workspace.toggle_special("minimized"))
hl.bind("SUPER + up", hl.dsp.window.fullscreen({ action = "toggle", mode = "maximized" }))
hl.bind("SUPER + V", hl.dsp.window.float({ action = "toggle" }))
hl.bind("ALT + mouse:272", hl.dsp.window.drag(), { mouse = true })

-- Minimize: Super+Down, or the taskbar. A minimized window waits on a hidden workspace and
-- comes back where you are when you click it in the taskbar.
local function minimize(w)
  if w ~= nil then
    hl.dispatch(hl.dsp.window.move({ window = w, workspace = "special:minimized", follow = false }))
  end
end
local function restore(w)
  if w == nil or w.workspace == nil or w.workspace.name ~= "special:minimized" then return end
  local target = w.monitor and w.monitor.active_workspace
  if target == nil then return end
  hl.dispatch(hl.dsp.window.move({ window = w, workspace = target.id, follow = true }))
  hl.dispatch(hl.dsp.focus({ window = w }))
end
hl.bind("SUPER + down", function() minimize(hl.get_active_window()) end)
hl.on("window.minimize", function(w, minimized)
  if minimized then minimize(w) else restore(w) end
end)
hl.on("window.active", restore)

-- Window placement: windowpos.py puts each app's window back where it was closed, and
-- cascades new windows instead of stacking them (one copy runs; see windowpos.py).
hl.on("hyprland.start", function()
  hl.exec_cmd(home .. "/.config/hypr/windowpos.py")
end)

hl.on("hyprland.start", function()
  hl.exec_cmd([[sh -c 'sleep 2; notify-send demiArch "Click Apps or press Super+Space to open programs. Super+/ lists the keys."']])
end)

-- Title bars (the hyprbars plugin, which demiArch builds; see plugins.lua). Each window gets a
-- bar with its title and minimize, maximize and close buttons on the right, like Windows.
-- Double-click a bar to maximize. Colors follow the wallpaper, like the borders.
if hl.get_config("plugin.hyprbars.bar_height") ~= nil then
  hl.config({ plugin = { hyprbars = {
    enabled = true,
    bar_height = 28,
    -- The bar is black and the title uses primary, the first color of the active border
    -- gradient, so the title matches the borders.
    -- hyprbars has one bar color and no inactive one (only inactive_button_color, for buttons).
    bar_color = "rgba(000000ff)",
    col = { text = m_primary or "rgba(c1c1ffff)" },
    bar_text_font = "Noto Sans",
    bar_text_size = 11,
    bar_text_align = "left",
    bar_padding = 10,
    bar_button_padding = 8,
    bar_precedence_over_border = true,
    on_double_click = [[hyprctl dispatch 'hl.dsp.window.fullscreen({ action = "toggle", mode = "maximized" })']],
  } } })
  -- Buttons are added right to left: close, maximize, minimize.
  local fg = m_on_surface or "rgba(e4e1e9ff)"
  hl.plugin.hyprbars.add_button({ bg_color = m_error or "rgba(ffb4abff)", fg_color = m_on_error or "rgba(690005ff)",
    size = 14, icon = "✕", action = [[hyprctl dispatch 'hl.dsp.window.close()']] })
  hl.plugin.hyprbars.add_button({ bg_color = m_surface_container_highest or "rgba(35343aff)", fg_color = fg,
    size = 14, icon = "□",
    action = [[hyprctl dispatch 'hl.dsp.window.fullscreen({ action = "toggle", mode = "maximized" })']] })
  hl.plugin.hyprbars.add_button({ bg_color = m_surface_container_highest or "rgba(35343aff)", fg_color = fg,
    size = 14, icon = "–",
    action = [[hyprctl dispatch 'hl.dsp.window.move({ workspace = "special:minimized", follow = false })']] })
  -- No bar on games or Picture-in-Picture.
  hl.window_rule({ name = "standard-no-bar-games", match = { tag = "game" }, ["hyprbars:no_bar"] = true })
  hl.window_rule({ name = "standard-no-bar-pip", match = { title = "^Picture-in-Picture$" }, ["hyprbars:no_bar"] = true })
end
