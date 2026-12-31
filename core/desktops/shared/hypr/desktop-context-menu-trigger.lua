-- Desktop right-click menu trigger (demiArch #548).
--
-- The desktop menu daemon's transparent BOTTOM layer catcher (#502) only receives a
-- right-click where Hyprland finds no window under the pointer. Hyprland 0.57.2 hit-tests
-- tiled windows against their full layout slot, not the box they are drawn in, so the
-- visible empty desktop beside a single tiled window (layout:single_window_aspect_ratio
-- 4,3, gaps, pseudo-tiling) still counts as the window. The border resize grab area
-- (border_size + extend_border_grab_area) also covers the outer gaps in both modes. Those
-- right-clicks go to the window and never reach the catcher.
--
-- This module binds an unmodified right-click (mouse:273) with auto_consuming. It checks
-- the drawn geometry of the visible windows and the TOP and OVERLAY layer surfaces under
-- the pointer. On visible, unobstructed empty desktop it asks the running daemon to open
-- the menu at the pointer and consumes the click. Anywhere else it returns
-- { pass_event = true }, so the click goes on as before: to the window, the bar, a popup,
-- or the catcher on an empty workspace. SUPER + mouse:273 and ALT + mouse:272 keep their
-- modifiers, so they do not match this bind.
--
-- The daemon is asked through a coordinate file plus SIGUSR1 to the daemon's pid file, so
-- no client process is started on a click.

local M = {}

M.RIGHT_BUTTON = "mouse:273"
M.TITLEBAR_HEIGHT = 28 -- plugin.hyprbars.bar_height in mode-common.lua
M.DEFAULT_BORDER = 3
M.LAYER_TOP = 2
M.LAYER_OVERLAY = 3
M.FSMODE_FULLSCREEN = 2
M.PASS = { pass_event = true }

-- Bar strips sit on BOTTOM with input only on their pills, so only their namespaces are
-- checked by geometry; a click on a pill must still reach the bar.
M.BOTTOM_INPUT_NAMESPACES = {
  ["demiarch-bar"] = true,
  ["demiarch-bar-top"] = true,
  ["demiarch-bar-bottom"] = true,
}

-- Click-through overlays carry an empty Wayland input region, so they never take clicks.
M.CLICK_THROUGH_NAMESPACES = {
  ["demiarch-cursor-trails"] = true,
  ["demiarch-magic-lamp"] = true,
  ["demiarch-display-identify"] = true,
}

local function num(v, default)
  v = tonumber(v)
  if v == nil then return default end
  return v
end

local function inside(x, y, rx, ry, rw, rh)
  return x >= rx and y >= ry and x < rx + rw and y < ry + rh
end

-- Hyprland 0.57.2 hands monitors, windows, workspaces and layer surfaces to Lua as
-- userdata with an __index metamethod (HL.Monitor, HL.Window, HL.Workspace,
-- HL.LayerSurface), not as plain tables. Only lists, win.at, win.size and the cursor
-- position are tables. Accept both so field reads work on the real objects.
local function is_object(v)
  local t = type(v)
  return t == "table" or t == "userdata"
end
M.is_object = is_object

local function has_tag(win, tag)
  local tags = win.tags
  if type(tags) ~= "table" then return false end
  for _, t in ipairs(tags) do
    -- Hyprland may suffix dynamic tags with "*".
    if t == tag or t == tag .. "*" then return true end
  end
  return false
end
M.has_tag = has_tag

local function workspace_key(ws)
  if ws == nil then return nil end
  local ok, name = pcall(function() return ws.name end)
  if ok and name ~= nil then return tostring(name) end
  local ok_id, id = pcall(function() return ws.id end)
  if ok_id and id ~= nil then return "id:" .. tostring(id) end
  return nil
end

local function monitor_name(obj)
  if obj == nil then return nil end
  local ok, mon = pcall(function() return obj.monitor end)
  if not ok or mon == nil then return nil end
  local ok_name, name = pcall(function() return mon.name end)
  if ok_name and name ~= nil then return tostring(name) end
  return nil
end

-- Whether a window is shown on the monitor: on its active workspace, on its open special
-- workspace, or pinned.
function M.window_on_monitor(win, mon)
  if not win.mapped or win.hidden then return false end
  if has_tag(win, "demiarch-minimized") then return false end
  local wm = monitor_name(win)
  if wm ~= nil and mon.name ~= nil and wm ~= tostring(mon.name) then return false end
  if win.pinned then return true end
  local key = workspace_key(win.workspace)
  if key == nil then return wm ~= nil end
  if key == workspace_key(mon.active_workspace) then return true end
  if mon.active_special_workspace ~= nil and key == workspace_key(mon.active_special_workspace) then
    return true
  end
  return false
end

-- Whether a window gets a hyprbars title bar: hyprbars on for this mode, and not one of the
-- windows the no-bar rules cover. Windows that draw their own decorations (hide_on_csd) are
-- not visible to Lua, so the title bar strip above them counts as window. That only keeps
-- the old behavior there; a right-click on a real title bar is never taken.
function M.window_has_titlebar(win, hyprbars_enabled)
  if not hyprbars_enabled then return false end
  if has_tag(win, "game") then return false end
  if tostring(win.title or "") == "Picture-in-Picture" then return false end
  if num(win.fullscreen, 0) ~= 0 then return false end
  return true
end

-- Visible outer rectangle of a window: its drawn box plus the border on every side and the
-- title bar above it.
function M.window_rect(win, border, hyprbars_enabled)
  local at, size = win.at or {}, win.size or {}
  local x, y = num(at.x, 0), num(at.y, 0)
  local w, h = num(size.x, 0), num(size.y, 0)
  border = num(border, M.DEFAULT_BORDER)
  local top = border
  if M.window_has_titlebar(win, hyprbars_enabled) then
    top = top + M.TITLEBAR_HEIGHT
  end
  return x - border, y - top, w + 2 * border, h + top + border
end

local function layer_blocks(layer, mon, x, y)
  if layer.mapped == false then return false end
  local lm = monitor_name(layer)
  if lm ~= nil and mon.name ~= nil and lm ~= tostring(mon.name) then return false end
  local level = num(layer.layer, -1)
  local ns = tostring(layer.namespace or "")
  if M.CLICK_THROUGH_NAMESPACES[ns] then return false end
  local above = level == M.LAYER_TOP or level == M.LAYER_OVERLAY
  if not above and not M.BOTTOM_INPUT_NAMESPACES[ns] then return false end
  -- Layer geometry is relative to its monitor.
  local lx = num(mon.x, 0) + num(layer.x, 0)
  local ly = num(mon.y, 0) + num(layer.y, 0)
  return inside(x, y, lx, ly, num(layer.w, 0), num(layer.h, 0))
end

-- Decide for a snapshot: { cursor, monitor, windows, layers, border_size, hyprbars }.
-- Returns "open", nil on visible unobstructed empty desktop, else "pass", reason.
function M.decide_reason(s)
  local cur, mon = s.cursor, s.monitor
  if not is_object(cur) or not is_object(mon) then return "pass", "bad_snapshot" end
  local x, y = tonumber(cur.x), tonumber(cur.y)
  if x == nil or y == nil then return "pass", "bad_cursor" end

  for _, layer in ipairs(s.layers or {}) do
    if layer_blocks(layer, mon, x, y) then
      return "pass", "layer:" .. tostring(layer.namespace or "")
    end
  end

  for _, win in ipairs(s.windows or {}) do
    if M.window_on_monitor(win, mon) then
      if num(win.fullscreen, 0) == M.FSMODE_FULLSCREEN then
        return "pass", "fullscreen:" .. tostring(win.class or "")
      end
      local rx, ry, rw, rh = M.window_rect(win, s.border_size, s.hyprbars)
      if inside(x, y, rx, ry, rw, rh) then
        return "pass", "window:" .. tostring(win.class or "")
      end
    end
  end
  return "open", nil
end

function M.decide(s)
  local decision = M.decide_reason(s)
  return decision
end

-- ── Live Hyprland side ──────────────────────────────────────────────────────────────────

local function hyprbars_enabled_now()
  if hl == nil or hl.get_config == nil then return false end
  local ok, height = pcall(hl.get_config, "plugin.hyprbars.bar_height")
  if not ok or height == nil then return false end
  local cfg = os.getenv("XDG_CONFIG_HOME")
  if cfg == nil or cfg == "" then cfg = (os.getenv("HOME") or "") .. "/.config" end
  local setting = "floating"
  local f = io.open(cfg .. "/demiarch/hyprbars", "r")
  if f ~= nil then
    local line = f:read("*l")
    f:close()
    if line ~= nil then setting = line:match("^%s*(.-)%s*$") end
  end
  if setting == "both" then return true end
  local state = os.getenv("XDG_STATE_HOME")
  if state == nil or state == "" then state = (os.getenv("HOME") or "") .. "/.local/state" end
  local mode = "floating"
  local m = io.open(state .. "/demiarch/desktop-mode", "r")
  if m ~= nil then
    local line = m:read("*l")
    m:close()
    if line == "tiling" then mode = "tiling" elseif line == "floating" or line == "standard" then mode = "floating" end
  elseif rawget(_G, "demiarch_default_mode") == "tiling" then
    mode = "tiling"
  end
  return setting == mode
end
M.hyprbars_enabled_now = hyprbars_enabled_now

function M.snapshot()
  local border = M.DEFAULT_BORDER
  local ok, b = pcall(hl.get_config, "general:border_size")
  if ok and tonumber(b) ~= nil then border = tonumber(b) end
  return {
    cursor = hl.get_cursor_pos(),
    monitor = hl.get_monitor_at_cursor(),
    windows = hl.get_windows(),
    layers = hl.get_layers(),
    border_size = border,
    hyprbars = hyprbars_enabled_now(),
  }
end

local function runtime_dir()
  local rt = os.getenv("XDG_RUNTIME_DIR")
  if rt ~= nil and rt ~= "" then return rt end
  return nil
end

local function uid()
  local f = io.open("/proc/self/status", "r")
  if f == nil then return nil end
  local text = f:read("*a")
  f:close()
  return text:match("\nUid:%s*(%d+)")
end

-- Ask the running daemon to open the menu at global (x, y). Returns true when signaled.
function M.request_open(x, y, monitor)
  local rt, id = runtime_dir(), uid()
  if rt == nil or id == nil then return false end
  local pid_file = io.open(string.format("%s/demiarch-desktop-menu.%s.pid", rt, id), "r")
  if pid_file == nil then return false end
  local pid = tonumber((pid_file:read("*l") or ""):match("%d+"))
  pid_file:close()
  if pid == nil then return false end
  local path = string.format("%s/demiarch-desktop-menu.%s.open", rt, id)
  local tmp = path .. ".tmp"
  local f = io.open(tmp, "w")
  if f == nil then return false end
  f:write(string.format("%.0f %.0f %s\n", x, y, tostring(monitor or "")))
  f:close()
  os.rename(tmp, path)
  return os.execute("kill -USR1 " .. pid) == true
end

local function record_last_reject(reason, cur, mon)
  local rt, id = runtime_dir(), uid()
  if rt == nil or id == nil then return end
  local path = string.format("%s/demiarch-desktop-menu.%s.last", rt, id)
  local f = io.open(path, "w")
  if f == nil then return end
  local x = cur and tonumber(cur.x) or -1
  local y = cur and tonumber(cur.y) or -1
  local mname = ""
  if mon ~= nil then pcall(function() mname = tostring(mon.name or "") end) end
  f:write(string.format("reject reason=%s pos=%.0f,%.0f mon=%s\n", tostring(reason), x, y, mname))
  f:close()
end

function M.on_right_click()
  local snap = nil
  local ok, decision, reason = pcall(function()
    snap = M.snapshot()
    return M.decide_reason(snap)
  end)
  if not ok then
    pcall(record_last_reject, "error:" .. tostring(decision), nil, nil)
    return M.PASS
  end
  if decision ~= "open" then
    pcall(record_last_reject, reason or "pass", snap and snap.cursor, snap and snap.monitor)
    return M.PASS
  end
  local cur = hl.get_cursor_pos()
  local mon = hl.get_monitor_at_cursor()
  local name = nil
  if mon ~= nil then pcall(function() name = mon.name end) end
  local sent_ok, sent = pcall(M.request_open, cur.x, cur.y, name)
  if not sent_ok or not sent then
    pcall(record_last_reject, "daemon_unreachable", cur, mon)
    -- Daemon not reachable: leave the click to the BOTTOM catcher.
    return M.PASS
  end
  return { pass_event = false }
end

if hl ~= nil and hl.bind ~= nil and not rawget(_G, "DEMIARCH_DESKTOP_MENU_NO_BIND") then
  hl.bind(M.RIGHT_BUTTON, M.on_right_click, { auto_consuming = true })
end

return M
