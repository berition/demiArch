-- Desktop mode: Floating or Tiling, on one shared desktop. floating/mode.lua and
-- tiling/mode.lua only say which mode a fresh install starts in, then load this file, so both
-- installs are the same desktop and can switch live.
--
-- Floating and Tiling differ only in whether windows float by default (#172). Title bars
-- (hyprbars) are controlled independently by ~/.config/demiarch/hyprbars (both, tiling,
-- floating, or never; default floating). Focus on hover (input:follow_mouse) is controlled
-- by ~/.config/demiarch/focus-on-hover (both, tiling, floating, or never; default tiling), #274.
--
-- The desktop mode choice is kept in ~/.local/state/demiarch/desktop-mode (one word: floating
-- or tiling; standard, the old name of floating, is read as floating), written by "demiarch mode",
-- the bar's mode button and the Super+Alt+M hotkey. Without that file the mode is the one the
-- install started with. Switching writes the file and reloads Hyprland, which reads this file
-- again; Waybar keeps running, so the six panels never change.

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

local function saved_hyprbars()
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = home .. "/.config" end
  local f = io.open(cfg .. "/demiarch/hyprbars", "r")
  if f == nil then return "floating" end
  local line = f:read("*l")
  f:close()
  if line == nil then return "floating" end
  line = line:match("^%s*(%S*)")
  if line == "both" or line == "tiling" or line == "floating" or line == "never" then
    return line
  end
  return "floating"
end

-- Focus on hover (#274): the modes where moving the mouse over a window focuses it.
local function saved_focus_on_hover()
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = home .. "/.config" end
  local f = io.open(cfg .. "/demiarch/focus-on-hover", "r")
  if f == nil then return "tiling" end
  local line = f:read("*l")
  f:close()
  if line == nil then return "tiling" end
  line = line:match("^%s*(%S*)")
  if line == "both" or line == "tiling" or line == "floating" or line == "never" then
    return line
  end
  return "tiling"
end

local mode = saved_mode() or demiarch_default_mode or "floating"
local hyprbars_setting = saved_hyprbars()
local hyprbars_enabled = (hyprbars_setting == "both") or (hyprbars_setting == mode)
local focus_setting = saved_focus_on_hover()
local hover_focus = (focus_setting == "both") or (focus_setting == mode)
-- 1: hover-focus (focus follows the mouse). 2: click-to-focus (moving the mouse over a
-- window does not activate it, while the window under the pointer still gets the scroll wheel).
local follow_mouse = hover_focus and 1 or 2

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

-- ── Shared layout, focus and input behavior ───────────────────────────────────────────────
hl.config({
  general = {
    layout = "master",
    no_focus_fallback = true,
  },
  layout = { single_window_aspect_ratio = { 4, 3 } },
  master = {
    allow_small_split = true,
    orientation = "center",
    mfact = 0.4,
    slave_count_for_center_master = 3,
  },
  -- New windows get the focus.
  misc = { focus_on_activate = true },
  -- Focus on hover (#274, Settings -> Windows): hover-focus (1) in the modes the setting
  -- names, click-to-focus (2) in the others. Default tiling: hover-focus in Tiling mode,
  -- click-to-focus in Floating mode. Read again on every reload, so a mode switch applies it.
  input = { follow_mouse = follow_mouse },
  -- Hide cursor while typing; only the mouse (and Super+H/J/K/L below) moves the cursor, so
  -- taskbar clicks, Alt+Tab and other focus changes never warp it.
  cursor = {
    hide_on_key_press = true,
    no_warps = true,
  },
})

-- ── Mode difference: whether windows float by default ────────────────────────────────────
if mode == "floating" then
  -- Every window floats by default, centred, at a comfortable size it remembers per app.
  -- Dialogs, games, Steam, terminals and Picture-in-Picture get their own rules in rules.lua,
  -- which wins. Centring is a separate rule that skips untitled windows: menus and pop-ups of
  -- Xwayland apps such as Steam are untitled, so they stay where they opened.
  hl.window_rule({ name = "floating-float", match = { class = ".*" }, float = true })
  hl.window_rule({ name = "floating-center", match = { class = ".*", title = "^(.+)$" }, center = true })
  hl.window_rule({
    name = "floating-size",
    match = { class = ".*", modal = false, xwayland = false },
    size = { "monitor_w*0.62", "monitor_h*0.68" },
    persistent_size = true,
  })
end

-- ── Shared keys (identical in Floating and Tiling) ───────────────────────────────────────
hl.bind("ALT + Tab", function()
  hl.dispatch(hl.dsp.window.cycle_next())
  hl.dispatch(hl.dsp.window.alter_zorder({ mode = "top" }))
end)
hl.bind("ALT + SHIFT + Tab", function()
  hl.dispatch(hl.dsp.window.cycle_next({ next = false }))
  hl.dispatch(hl.dsp.window.alter_zorder({ mode = "top" }))
end)
hl.bind("SUPER + R", hl.dsp.exec_cmd(home .. "/.config/hypr/launcher.sh"))
hl.bind("SUPER + D", hl.dsp.exec_cmd("nautilus"))
hl.bind("SUPER + E", hl.dsp.window.float({ action = "toggle" }))
hl.bind("SUPER + SHIFT + L", hl.dsp.exec_cmd("loginctl lock-session"))
hl.bind("SUPER + ALT + L", hl.dsp.exec_cmd("loginctl lock-session"))
hl.bind("SUPER + V", hl.dsp.window.float({ action = "toggle" }))
hl.bind("SUPER + M", hl.dsp.layout("addmaster"))
hl.bind("SUPER + CTRL + M", hl.dsp.layout("removemaster"))

-- Focus with H/J/K/L: focus in direction, raise the newly focused window to top (#197), and
-- move the cursor to its centre (no_warps stays on so taskbar clicks and Alt+Tab never warp).
local function focus_dir_and_warp(direction)
  hl.dispatch(hl.dsp.focus({ direction = direction }))
  local w = hl.get_active_window()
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

-- Super+arrows move the active window in that direction (#385): a tiled window swaps with
-- its neighbour, and a floating window moves to that edge of the screen. This replaces
-- Super+Up (maximize) and Super+Down (minimize). Super+Shift+arrows still swap.
hl.bind("SUPER + left", hl.dsp.window.move({ direction = "l" }))
hl.bind("SUPER + down", hl.dsp.window.move({ direction = "d" }))
hl.bind("SUPER + up", hl.dsp.window.move({ direction = "u" }))
hl.bind("SUPER + right", hl.dsp.window.move({ direction = "r" }))

-- Swap windows with Super+Shift+arrows.
hl.bind("SUPER + SHIFT + left", hl.dsp.window.swap({ direction = "l" }))
hl.bind("SUPER + SHIFT + down", hl.dsp.window.swap({ direction = "d" }))
hl.bind("SUPER + SHIFT + up", hl.dsp.window.swap({ direction = "u" }))
hl.bind("SUPER + SHIFT + right", hl.dsp.window.swap({ direction = "r" }))

-- Resize with Super+Ctrl+H/J/K/L (held).
local held = { repeating = true }
hl.bind("SUPER + CTRL + H", hl.dsp.window.resize({ x = -10, y = 0, relative = true }), held)
hl.bind("SUPER + CTRL + J", hl.dsp.window.resize({ x = 0, y = 10, relative = true }), held)
hl.bind("SUPER + CTRL + K", hl.dsp.window.resize({ x = 0, y = -10, relative = true }), held)
hl.bind("SUPER + CTRL + L", hl.dsp.window.resize({ x = 10, y = 0, relative = true }), held)

hl.bind("ALT + mouse:272", hl.dsp.window.drag(), { mouse = true })

-- Minimize: the hyprbars minimize button, an app's own minimize request and the
-- taskbar all go through minimize.sh. A minimized window stays on its own workspace, so it
-- stays in that workspace's taskbar, and is hidden there by the rule below (tag
-- demiarch-minimized). minimize.sh show-desktop shows or hides the minimized windows in
-- place; it has no key binding for now (#385 moved Super+D to the file manager).
local minimize_sh = hypr .. "minimize.sh"
-- Hyprland 0.57.2 only emits window.minimize for wlr-foreign-toplevel requests (for example a
-- taskbar or panel asking through that protocol), not for a client-side title bar's own
-- minimize button, which sends xdg_toplevel::set_minimized: CWindow::onUpdateState() drops
-- request.minimized, so no Lua event or IPC event fires for it. Super+Down, the hyprbars
-- minimize button and taskbar pill clicks call minimize.sh directly and are unaffected.
-- Super+Down no longer minimizes (#385); minimizing stays on the title bar and the taskbar.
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

-- ── Title bars (hyprbars plugin, optional via Settings -> Windows, #172, #274) ───────────
-- Controlled by ~/.config/demiarch/hyprbars: both, tiling, floating (default), or never.
if hl.get_config("plugin.hyprbars.bar_height") ~= nil then
  if hyprbars_enabled then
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
    -- No bar on games, minimized windows, or Picture-in-Picture.
    hl.window_rule({ name = "floating-no-bar-games", match = { tag = "game" }, ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-minimized-no-bar", match = { tag = "demiarch-minimized" },
      ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-no-bar-pip", match = { title = "^Picture-in-Picture$" }, ["hyprbars:no_bar"] = true })
  else
    hl.config({ plugin = { hyprbars = { enabled = false } } })
  end
end

-- Window placement (windowpos.py) only moves floating windows, so it runs in both modes and
-- does nothing while everything is tiled. Started once per session; a reload does not start
-- it again, and a second copy exits.
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "windowpos.py")
end)

-- Windows left on special:minimized by an older config come back to the workspace in view,
-- minimized, so they show up in its taskbar.
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "minimize.sh adopt")
end)
