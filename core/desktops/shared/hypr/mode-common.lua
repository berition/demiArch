-- Desktop mode: Floating or Tiling, on one shared desktop. floating/mode.lua and
-- tiling/mode.lua only say which mode a fresh install starts in, then load this file, so both
-- installs are the same desktop and can switch live.
--
--   Floating  Windows-style: floating windows, hyprbars title bars, click-to-focus, Alt+Tab.
--   Tiling    the berition Hyprland setup: centred master layout, focus-follows-mouse, vim keys.
--
-- The choice is kept in ~/.local/state/demiarch/desktop-mode (one word: floating or tiling; standard, the old name of floating, is read as floating),
-- written by "demiarch mode", the bar's mode button and the Super+Alt+M hotkey. Without that
-- file the mode is the one the install started with. Switching writes the file and reloads
-- Hyprland, which reads this file again; Waybar keeps running, so the six panels never change.

local home = os.getenv("HOME") or ""
local hypr = home .. "/.config/hypr/"

local function saved_mode()
  local state = os.getenv("XDG_STATE_HOME")
  if state == nil or state == "" then state = home .. "/.local/state" end
  local f = io.open(state .. "/demiarch/desktop-mode", "r")
  if f == nil then return nil end
  local line = f:read("*l")
  f:close()
  if line == nil then return nil end
  line = line:match("^%s*(%S*)")
  if line == "standard" then return "floating" end
  if line == "floating" or line == "tiling" then return line end
  return nil
end

local mode = saved_mode() or demiarch_default_mode or "floating"

-- Switching modes: Super+Alt+M, the same key as the psyberition.dev demo's Alt+M.

-- Read workspace options saved by Startup settings (~/.config/demiarch/startup.json, #162).
-- Defaults stay 5 persistent workspaces and starting on workspace 3 (#141).
local function startup_option(key, default)
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = home .. "/.config" end
  local f = io.open(cfg .. "/demiarch/startup.json", "r")
  if f == nil then return default end
  local raw = f:read("*a")
  f:close()
  if raw == nil then return default end
  local prefix = raw:match('^(.-)"items"%s*:') or raw
  local val = tonumber(prefix:match('"' .. key .. '"%s*:%s*(%d+)'))
  if val == nil then val = tonumber(raw:match('"' .. key .. '"%s*:%s*(%d+)')) end
  if val ~= nil and val >= 1 and val <= 10 and math.floor(val) == val then
    return val
  end
  return default
end

local workspace_count = startup_option("workspace_count", 5)
local start_workspace = startup_option("start_workspace", 3)

-- Persistent workspaces always exist, so the bottom centre panel can show them
-- (persistent-workspaces in the Waybar config) even while they are empty and unvisited.
for i = 1, workspace_count do
  hl.workspace_rule({ workspace = tostring(i), persistent = true })
end

-- A new session starts on workspace 1, Hyprland's own default. Start on the chosen workspace
-- instead (workspace 3 by default, #141 / #162). Only at the start of a session, not on a
-- reload, so switching modes or changing settings keeps the workspace in view.
hl.on("hyprland.start", function()
  hl.dispatch(hl.dsp.focus({ workspace = start_workspace }))
end)
hl.bind("SUPER + ALT + M", hl.dsp.exec_cmd("demiarch mode toggle"))

if mode == "tiling" then
-- ── Tiling ──────────────────────────────────────────────────────────────────────────────
  hl.config({
    general = { layout = "master" },
    layout = { single_window_aspect_ratio = { 4, 3 } },
    master = {
      allow_small_split = true,
      orientation = "center",
      mfact = 0.4,
      slave_count_for_center_master = 3,
    },
    cursor = { hide_on_key_press = true },
  })
  -- berition: closing a window never sends the focus to another monitor.
  hl.config({ ["general.no_focus_fallback"] = true })

  -- Apps never maximize themselves over the tiles.
  hl.window_rule({ name = "tiling-no-maximize", match = { class = ".*" }, suppress_event = "maximize" })

  -- Apps
  hl.bind("SUPER + D", hl.dsp.exec_cmd("nautilus"))
  hl.bind("SUPER + R", hl.dsp.exec_cmd((os.getenv("HOME") or "") .. "/.config/hypr/launcher.sh"))

  -- Windows
  hl.bind("SUPER + E", hl.dsp.window.float({ action = "toggle" }))
  hl.bind("SUPER + M", hl.dsp.layout("addmaster"))
  hl.bind("SUPER + CTRL + M", hl.dsp.layout("removemaster"))
  hl.bind("SUPER + ALT + L", hl.dsp.exec_cmd("loginctl lock-session"))

  -- Focus with H/J/K/L, swap with the arrows
  hl.bind("SUPER + H", hl.dsp.focus({ direction = "l" }))
  hl.bind("SUPER + J", hl.dsp.focus({ direction = "d" }))
  hl.bind("SUPER + K", hl.dsp.focus({ direction = "u" }))
  hl.bind("SUPER + L", hl.dsp.focus({ direction = "r" }))
  hl.bind("SUPER + left", hl.dsp.window.swap({ direction = "l" }))
  hl.bind("SUPER + down", hl.dsp.window.swap({ direction = "d" }))
  hl.bind("SUPER + up", hl.dsp.window.swap({ direction = "u" }))
  hl.bind("SUPER + right", hl.dsp.window.swap({ direction = "r" }))

  -- Resize with Super+Ctrl+H/J/K/L (held)
  local held = { repeating = true }
  hl.bind("SUPER + CTRL + H", hl.dsp.window.resize({ x = -10, y = 0, relative = true }), held)
  hl.bind("SUPER + CTRL + J", hl.dsp.window.resize({ x = 0, y = 10, relative = true }), held)
  hl.bind("SUPER + CTRL + K", hl.dsp.window.resize({ x = 0, y = -10, relative = true }), held)
  hl.bind("SUPER + CTRL + L", hl.dsp.window.resize({ x = 10, y = 0, relative = true }), held)

  hl.on("hyprland.start", function()
    hl.exec_cmd([[sh -c 'sleep 2; notify-send demiArch "Super+Space opens apps. Super+Shift+B hides the bar. Super+/ shows the keys."']])
  end)

  -- No title bars in Tiling. hyprbars is built and loaded for both installs now, and its
  -- default is on, so Tiling turns it off.
  if hl.get_config("plugin.hyprbars.bar_height") ~= nil then
    hl.config({ plugin = { hyprbars = { enabled = false } } })
  end

else
-- ── Floating ────────────────────────────────────────────────────────────────────────────
  hl.config({
    general = { layout = "dwindle" },
    dwindle = { preserve_split = true },
    -- New windows get the focus, like on Windows.
    misc = { focus_on_activate = true },
    -- Click to focus, like Windows: moving the mouse over a window does not activate it, but
    -- the window under the pointer still gets the scroll wheel.
    input = { follow_mouse = 2 },
    -- Only the mouse moves the cursor: focusing a window from the taskbar, Alt+Tab or most
    -- keys never warps it there. Super+H/J/K/L still move the cursor (see the binds below).
    cursor = { no_warps = true },
  })

  -- Every window floats, centred, at a comfortable size it remembers per app. Dialogs,
  -- games, Steam, kitty and Picture-in-Picture get their own rules in rules.lua, which wins.
  -- Centring is a separate rule that skips untitled windows. Menus and pop-ups of Xwayland apps
  -- such as Steam are untitled windows, and since Hyprland 0.57 a catch-all center rule moves
  -- them to the middle of the screen instead of leaving them at the menu bar or the cursor.
  hl.window_rule({ name = "floating-float", match = { class = ".*" }, float = true })
  hl.window_rule({ name = "floating-center", match = { class = ".*", title = "^(.+)$" }, center = true })
  hl.window_rule({
    name = "floating-size",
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
  hl.bind("SUPER + SHIFT + L", hl.dsp.exec_cmd("loginctl lock-session"))
  hl.bind("SUPER + D", hl.dsp.exec_cmd(hypr .. "minimize.sh show-desktop"))
  hl.bind("SUPER + up", hl.dsp.window.fullscreen({ action = "toggle", mode = "maximized" }))
  hl.bind("SUPER + V", hl.dsp.window.float({ action = "toggle" }))
  -- Focus with H/J/K/L, the same as Tiling. no_warps stays on so taskbar clicks, Alt+Tab
  -- and other focus changes leave the pointer; these keys still move it to the window.
  local function focus_dir_and_warp(direction)
    hl.dispatch(hl.dsp.focus({ direction = direction }))
    local w = hl.get_active_window()
    -- Focusing a window does not change the stacking order, so a window that was behind
    -- another stays behind. Raise the newly focused window, the same way Alt+Tab does (#197).
    if w ~= nil then
      hl.dispatch(hl.dsp.window.alter_zorder({ mode = "top" }))
    end
    if w == nil or w.at == nil or w.size == nil then return end
    hl.dispatch(hl.dsp.cursor.move({
      x = w.at.x + w.size.x / 2,
      y = w.at.y + w.size.y / 2,
    }))
  end
  hl.bind("SUPER + H", function() focus_dir_and_warp("l") end)
  hl.bind("SUPER + J", function() focus_dir_and_warp("d") end)
  hl.bind("SUPER + K", function() focus_dir_and_warp("u") end)
  hl.bind("SUPER + L", function() focus_dir_and_warp("r") end)
  hl.bind("ALT + mouse:272", hl.dsp.window.drag(), { mouse = true })

  -- Minimize: Super+Down, the hyprbars minimize button, an app's own minimize request and the
  -- taskbar all go through minimize.sh. A minimized window stays on its own workspace, so it
  -- stays in that workspace's taskbar, and is hidden there by the rule below (tag
  -- demiarch-minimized). Super+D shows or hides the minimized windows in place.
  local minimize_sh = hypr .. "minimize.sh"
  hl.bind("SUPER + down", hl.dsp.exec_cmd(minimize_sh .. " minimize"))
  hl.on("window.minimize", function(w, minimized)
    if w == nil or w.address == nil then return end
    local address = w.address
    if address:sub(1, 2) ~= "0x" then address = "0x" .. address end
    if not address:match("^0x%x+$") then return end
    hl.exec_cmd(minimize_sh .. (minimized and " minimize " or " restore ") .. address)
  end)

  -- Minimized windows: invisible, and deaf to clicks and focus, but still on their workspace.
  hl.window_rule({
    name = "floating-minimized",
    match = { tag = "demiarch-minimized" },
    opacity = "0",
    no_focus = true,
    no_shadow = true,
    no_blur = true,
    border_size = 0,
    decorate = false,
  })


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
      -- Apps that draw their own title bar and buttons (GTK apps, Chromium, Electron, Grok Bot)
      -- get no hyprbars bar, so each window has one title bar. Steam and other X11 windows keep
      -- theirs, so they stay draggable. Needs the patched hyprbars that plugins.sh builds.
      hide_on_csd = true,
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
      action = minimize_sh .. " minimize" })
    -- No bar on games or Picture-in-Picture.
    hl.window_rule({ name = "floating-no-bar-games", match = { tag = "game" }, ["hyprbars:no_bar"] = true })
    -- Minimized windows lose their title bar too.
    hl.window_rule({ name = "floating-minimized-no-bar", match = { tag = "demiarch-minimized" },
      ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-no-bar-pip", match = { title = "^Picture-in-Picture$" }, ["hyprbars:no_bar"] = true })
  end
end

-- Window placement (windowpos.py) only moves floating windows, so it runs in both modes and
-- does nothing while everything is tiled. Started once per session; a reload does not start
-- it again, and a second copy exits.
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "windowpos.py")
end)

-- Windows left on special:minimized by an older config come back to the workspace in view,
-- minimized, so they show up in its taskbar (Floating mode only; minimize.sh checks the mode).
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "minimize.sh adopt")
end)
