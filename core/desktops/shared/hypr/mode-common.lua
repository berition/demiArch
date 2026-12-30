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

-- Tiling layout (#386): the layout and its options, saved by Settings -> Windows or
-- "windows.sh layout" in ~/.config/demiarch/tiling-layout ("key=value" lines, Hyprland option
-- names). Without a saved layout the layout is dwindle. Unknown keys and invalid values are
-- ignored, so a damaged file falls back to the defaults. Keys and ranges follow Hyprland 0.57.2.
local layout_defaults = {
  layout = "dwindle",
  ["layout:single_window_aspect_ratio"] = "4,3",
  ["layout:single_window_aspect_ratio_tolerance"] = "0.1",
  ["dwindle:force_split"] = "follow_mouse",
  ["dwindle:preserve_split"] = "false",
  ["dwindle:smart_split"] = "false",
  ["dwindle:smart_resizing"] = "true",
  ["dwindle:permanent_direction_override"] = "false",
  ["dwindle:split_width_multiplier"] = "1",
  ["dwindle:use_active_for_splits"] = "true",
  ["dwindle:default_split_ratio"] = "1",
  ["dwindle:split_bias"] = "directional",
  ["dwindle:precise_mouse_move"] = "false",
  ["master:allow_small_split"] = "true",
  ["master:mfact"] = "0.4",
  ["master:new_status"] = "slave",
  ["master:new_on_top"] = "false",
  ["master:new_on_active"] = "none",
  ["master:orientation"] = "center",
  ["master:slave_count_for_center_master"] = "3",
  ["master:center_master_fallback"] = "left",
  ["master:center_ignores_reserved"] = "false",
  ["master:smart_resizing"] = "true",
  ["master:drop_at_cursor"] = "true",
  ["master:always_keep_position"] = "false",
  ["master:focus_master_on_close"] = "false",
  ["scrolling:fullscreen_on_one_column"] = "true",
  ["scrolling:column_width"] = "0.5",
  ["scrolling:focus_fit_method"] = "fit",
  ["scrolling:follow_focus"] = "1",
  ["scrolling:follow_min_visible"] = "0.4",
  ["scrolling:explicit_column_widths"] = "0.333, 0.5, 0.667, 1.0",
  ["scrolling:direction"] = "right",
  ["scrolling:wrap_focus"] = "true",
  ["scrolling:wrap_swapcol"] = "true",
}

local function one_of(...)
  local set = {}
  for _, v in ipairs({ ... }) do set[v] = true end
  return function(v) return set[v] and v or nil end
end

local function as_bool(v)
  if v == "true" then return true end
  if v == "false" then return false end
  return nil
end

local function as_number(lo, hi, whole)
  return function(v)
    local n = tonumber(v)
    if n == nil or n ~= n or n < lo or n > hi then return nil end
    if whole then
      -- Hand-edited "3.0" must still reach Hyprland as an integer, not a Lua 5.4 float.
      n = math.tointeger(n)
      if n == nil then return nil end
    end
    return n
  end
end

local function as_vec2(v)
  local a, b = v:match("^%s*([%d%.]+)%s*,%s*([%d%.]+)%s*$")
  a, b = tonumber(a), tonumber(b)
  if a == nil or b == nil or a < 0 or a > 1000 or b < 0 or b > 1000 then return nil end
  return { a, b }
end

local function as_widths(v)
  local count = 0
  for part in (v .. ","):gmatch("([^,]*),") do
    local trimmed = part:match("^%s*(.-)%s*$")
    if trimmed ~= "" then
      local n = tonumber(trimmed)
      if n == nil or n <= 0 then return nil end
      count = count + 1
    end
  end
  if count == 0 then return nil end
  return v
end

local layout_parsers = {
  layout = one_of("dwindle", "master", "scrolling", "monocle"),
  ["layout:single_window_aspect_ratio"] = as_vec2,
  ["layout:single_window_aspect_ratio_tolerance"] = as_number(0, 1),
  ["dwindle:force_split"] = function(v)
    return ({ follow_mouse = 0, left = 1, right = 2, ["0"] = 0, ["1"] = 1, ["2"] = 2 })[v]
  end,
  ["dwindle:preserve_split"] = as_bool,
  ["dwindle:smart_split"] = as_bool,
  ["dwindle:smart_resizing"] = as_bool,
  ["dwindle:permanent_direction_override"] = as_bool,
  ["dwindle:split_width_multiplier"] = as_number(0.1, 3),
  ["dwindle:use_active_for_splits"] = as_bool,
  ["dwindle:default_split_ratio"] = as_number(0.1, 1.9),
  ["dwindle:split_bias"] = function(v)
    return ({ directional = 0, current = 1, ["0"] = 0, ["1"] = 1 })[v]
  end,
  ["dwindle:precise_mouse_move"] = as_bool,
  ["master:allow_small_split"] = as_bool,
  ["master:mfact"] = as_number(0, 1),
  ["master:new_status"] = one_of("master", "slave", "inherit"),
  ["master:new_on_top"] = as_bool,
  ["master:new_on_active"] = one_of("before", "after", "none"),
  ["master:orientation"] = one_of("left", "right", "top", "bottom", "center"),
  ["master:slave_count_for_center_master"] = as_number(0, 10, true),
  ["master:center_master_fallback"] = one_of("left", "right", "top", "bottom"),
  ["master:center_ignores_reserved"] = as_bool,
  ["master:smart_resizing"] = as_bool,
  ["master:drop_at_cursor"] = as_bool,
  ["master:always_keep_position"] = as_bool,
  ["master:focus_master_on_close"] = as_bool,
  ["scrolling:fullscreen_on_one_column"] = as_bool,
  ["scrolling:column_width"] = as_number(0.1, 1.0),
  ["scrolling:focus_fit_method"] = function(v)
    return ({ center = 0, fit = 1, ["0"] = 0, ["1"] = 1 })[v]
  end,
  ["scrolling:follow_focus"] = function(v)
    return ({ ["0"] = 0, ["1"] = 1, ["2"] = 2 })[v]
  end,
  ["scrolling:follow_min_visible"] = as_number(0, 1),
  ["scrolling:explicit_column_widths"] = as_widths,
  ["scrolling:direction"] = one_of("left", "right", "up", "down"),
  ["scrolling:wrap_focus"] = as_bool,
  ["scrolling:wrap_swapcol"] = as_bool,
}

local function saved_layout()
  local values = {}
  for k, v in pairs(layout_defaults) do values[k] = v end
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = home .. "/.config" end
  -- Like tiling-layout.py, ignore the file when it or its folder ~/.config/demiarch is a
  -- symlink, so both sides agree on the defaults. Lua has no lstat, so ask test(1).
  local dir = cfg .. "/demiarch"
  local path = dir .. "/tiling-layout"
  local function is_symlink(p)
    return os.execute("[ -L " .. "'" .. p:gsub("'", "'\\''") .. "'" .. " ]") == true
  end
  if not is_symlink(dir) and not is_symlink(path) then
    local f = io.open(path, "r")
    if f ~= nil then
      -- A directory (or unreadable file) at the path falls back to the defaults.
      local ok = pcall(function()
        for line in f:lines() do
          local key, value = line:match("^%s*([%w_:%.%-]+)%s*=%s*(.-)%s*$")
          if key ~= nil then
            key = key:gsub("%.", ":")
            if key == "tiling-layout" or key == "tiling_layout" then key = "layout" end
            if layout_parsers[key] ~= nil and value ~= "" then values[key] = value end
          end
        end
      end)
      f:close()
      if not ok then
        for k, v in pairs(layout_defaults) do values[k] = v end
      end
    end
  end
  local parsed = {}
  for key, parse in pairs(layout_parsers) do
    local v = parse(values[key])
    if v == nil then v = parse(layout_defaults[key]) end
    parsed[key] = v
  end
  return parsed
end

local layout_settings = saved_layout()

local function layout_group(prefix)
  local group = {}
  for key, value in pairs(layout_settings) do
    local name = key:match("^" .. prefix .. ":(.+)$")
    if name ~= nil then group[name] = value end
  end
  return group
end

-- Swap Caps Lock and Super (#388, Settings -> Keyboard): saved in
-- ~/.config/demiarch/caps-super-swap (on or off; default off). xkeyboard-config has no option
-- that swaps the two keys (caps:super only makes Caps Lock an extra Super), so when it is on,
-- caps-super-swap.py builds a keymap from the keyboard settings in effect, with the Caps Lock
-- key and the Super keys exchanged, and Hyprland loads it through input:kb_file. Other
-- kb_options are compiled into that keymap, so they stay in effect. Off sets no kb_file.
local function saved_caps_super_swap()
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = home .. "/.config" end
  local dir = cfg .. "/demiarch"
  local path = dir .. "/caps-super-swap"
  local function is_symlink(p)
    return os.execute("[ -L " .. "'" .. p:gsub("'", "'\\''") .. "'" .. " ]") == true
  end
  if is_symlink(dir) or is_symlink(path) then return false end
  local value = nil
  local f = io.open(path, "r")
  if f ~= nil then
    -- A directory (or unreadable file) at the path falls back to off.
    local ok, line = pcall(function() return f:read("*l") end)
    f:close()
    if ok and line ~= nil then value = line:match("^%s*(%S*)") end
  end
  if value == nil then return false end
  value = value:lower()
  return value == "on" or value == "true" or value == "yes" or value == "1"
    or value == "enabled"
end

-- The keyboard settings in effect: kb_layout from input.lua (the hardware keymap), plus any
-- kb_* a person set in the hardware layer or in display.lua, which is loaded after it.
local function keyboard_settings()
  local kb = { layout = "us" }
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = home .. "/.config" end
  for _, name in ipairs({ "hardware.lua", "display.lua" }) do
    local f = io.open(cfg .. "/hypr/" .. name, "r")
    if f ~= nil then
      local read_ok, text = pcall(function() return f:read("*a") end)
      f:close()
      if read_ok and text ~= nil then
        -- The hardware layer returns the console keymap, which input.lua uses as kb_layout.
        if name == "hardware.lua" then
          local km = text:match("\n%s*keymap%s*=%s*[\"']([^\"']+)[\"']")
          if km ~= nil then kb.layout = km end
        end
        for line in (text .. "\n"):gmatch("([^\n]*)\n") do
          if line:match("^%s*%-%-") == nil then
            for key, value in line:gmatch("kb_(%a+)%s*=%s*[\"']([^\"']*)[\"']") do
              if key == "layout" or key == "variant" or key == "model" or key == "rules"
                or key == "options" or key == "file" then
                kb[key] = value
              end
            end
          end
        end
      end
    end
  end
  return kb
end

local caps_super_keymap = nil
if saved_caps_super_swap() then
  local kb = keyboard_settings()
  local script = hypr .. "caps-super-swap.py"
  local function q(v) return "'" .. tostring(v or ""):gsub("'", "'\\''") .. "'" end
  local cmd = "python3 " .. q(script) .. " render --layout " .. q(kb.layout)
    .. " --variant " .. q(kb.variant) .. " --model " .. q(kb.model)
    .. " --rules " .. q(kb.rules) .. " --options " .. q(kb.options)
    .. " --kb-file " .. q(kb.file) .. " 2>/dev/null"
  local pipe = io.popen(cmd, "r")
  if pipe ~= nil then
    local out = pipe:read("*l")
    pipe:close()
    if out ~= nil and out ~= "" then caps_super_keymap = out end
  end
end

-- ── Shared layout, focus and input behavior ───────────────────────────────────────────────
hl.config({
  -- Layout (#386): dwindle by default, or the layout and options saved in
  -- ~/.config/demiarch/tiling-layout. The master defaults keep demiArch's centred master.
  general = {
    layout = layout_settings.layout,
    no_focus_fallback = true,
  },
  layout = layout_group("layout"),
  dwindle = layout_group("dwindle"),
  master = layout_group("master"),
  scrolling = layout_group("scrolling"),
  -- New windows get the focus.
  misc = { focus_on_activate = true },
  -- Focus on hover (#274, Settings -> Windows): hover-focus (1) in the modes the setting
  -- names, click-to-focus (2) in the others. Default tiling: hover-focus in Tiling mode,
  -- click-to-focus in Floating mode. Read again on every reload, so a mode switch applies it.
  input = { follow_mouse = follow_mouse, kb_file = caps_super_keymap },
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
  -- demiArch's own floating windows set their size before mapping; centre that size.
  hl.window_rule({
    name = "floating-size",
    match = { class = "negative:^(org.demiarch.float|demiarch-float)$", modal = false, xwayland = false },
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
local files_command = "nautilus"
if type(demiarch_chosen_app) == "function" then
  files_command = demiarch_chosen_app("files", "nautilus")
else
  -- hyprland.lua loads binds.lua first. When this file is read on its own, the helper reads
  -- the saved choice at launch time.
  local file = io.open(home .. "/.local/state/demiarch/app-choices", "r")
  if file then
    file:close()
    files_command = hypr .. "app-open.sh --keybind files"
  end
end
hl.bind("SUPER + D", hl.dsp.exec_cmd(files_command))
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
-- request.minimized. The demiarch-minimize plugin listens for that request on mapped Wayland
-- windows and emits window.minimize for it (#481); without the plugin, those buttons do
-- nothing. The hyprbars minimize button and taskbar pill clicks call minimize.sh directly.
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

-- Welcome notification, only on the first login (#398): welcome.sh keeps a persistent marker
-- in ~/.local/state/demiarch/welcome-shown and stays quiet once it exists.
hl.on("hyprland.start", function()
  hl.exec_cmd(hypr .. "welcome.sh")
end)

-- ── Title bars (hyprbars plugin, optional via Settings -> Windows, #172, #274, #411) ─────
-- Controlled by ~/.config/demiarch/hyprbars: both, tiling, floating (default), or never.
-- Detect hyprbars via its Lua plugin namespace (re-registered on every reload while the
-- plugin is loaded) as well as hl.get_config, so the catch-all no_bar rule is not gated
-- solely on plugin config being readable via hl.get_config at parse time (#411).
local hyprbars_has_config = hl.get_config("plugin.hyprbars.bar_height") ~= nil
  or hl.get_config("plugin:hyprbars:bar_height") ~= nil
local hyprbars_has_plugin = type(hl.plugin) == "table" and type(hl.plugin.hyprbars) == "table"
if hyprbars_has_plugin or hyprbars_has_config then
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
    if hyprbars_has_plugin and type(hl.plugin.hyprbars.add_button) == "function" then
      -- Buttons are added right to left: close, maximize, minimize, float (#392).
      local fg = m_on_surface or "rgba(e4e1e9ff)"
      hl.plugin.hyprbars.add_button({ bg_color = m_error or "rgba(ffb4abff)", fg_color = m_on_error or "rgba(690005ff)",
        size = 14, icon = "✕", action = [[hyprctl dispatch 'hl.dsp.window.close()']] })
      hl.plugin.hyprbars.add_button({ bg_color = m_surface_container_highest or "rgba(35343aff)", fg_color = fg,
        size = 14, icon = "□",
        action = [[hyprctl dispatch 'hl.dsp.window.fullscreen({ action = "toggle", mode = "maximized" })']] })
      hl.plugin.hyprbars.add_button({ bg_color = m_surface_container_highest or "rgba(35343aff)", fg_color = fg,
        size = 14, icon = "–",
        action = minimize_sh .. " minimize" })
      -- Floating toggle (#392), left of minimize. hyprbars focuses the clicked window before it
      -- runs the button command, so this toggles that window, like Super+E.
      hl.plugin.hyprbars.add_button({ bg_color = m_surface_container_highest or "rgba(35343aff)", fg_color = fg,
        size = 14, icon = "❐",
        action = [[hyprctl dispatch 'hl.dsp.window.float({ action = "toggle" })']] })
    end
    -- No bar on games, minimized windows, Picture-in-Picture, or the screensaver.
    hl.window_rule({ name = "floating-no-bar-games", match = { tag = "game" }, ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-minimized-no-bar", match = { tag = "demiarch-minimized" },
      ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-no-bar-pip", match = { title = "^Picture-in-Picture$" }, ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-no-bar-screensaver",
      match = { class = "^(org.demiarch.screensaver|demiarch-screensaver)$" }, ["hyprbars:no_bar"] = true })
    hl.window_rule({ name = "floating-no-bar-bar-panels",
      match = { class = "^org[.]demiarch[.]panel([.].+)?$" }, ["hyprbars:no_bar"] = true })
  else
    -- plugin:hyprbars:enabled is a bool and Lua false is accepted, but on the live desktop the
    -- bars kept drawing (outside the border, since bar_precedence_over_border stayed at its
    -- default false) when this branch only set enabled = false (#411). Hide every bar with a
    -- catch-all hyprbars:no_bar rule instead: a reload reapplies window rules to open windows
    -- and hyprbars re-reads the rule in updateRules(), and new windows get it when they map.
    -- A rule with no match never matches in Hyprland 0.57.2, so match every class.
    hl.config({ plugin = { hyprbars = { enabled = false, bar_precedence_over_border = true } } })
    hl.window_rule({ name = "demiarch-hyprbars-disabled", match = { class = ".*" },
      ["hyprbars:no_bar"] = true })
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

-- Vesktop theme (#422): while Vesktop runs closed to the tray, a theme that matugen generated
-- stays staged outside Vesktop's themes folder (vesktop-theme.sh). When a Vesktop window maps,
-- install it. The script does nothing when no staged theme differs from the installed one.
hl.on("window.open", function(w)
  if w == nil then return end
  local class = tostring(w.class or ""):lower()
  local initial = tostring(w.initial_class or ""):lower()
  if class ~= "vesktop" and initial ~= "vesktop" then return end
  hl.exec_cmd(hypr .. "vesktop-theme.sh open")
end)
