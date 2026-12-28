-- ─────────────────────────────────────────────────────────────────────────────────────────────
-- Statusline and top buffer bar (#573), colored with the wallpaper palette.
--
-- matugen writes ~/.local/state/nvim/matugen-theme.lua, which configs/matugen.lua loads and
-- reloads on SIGUSR1. The colors here are read from the highlight groups that file sets, so the
-- chrome follows the wallpaper. Before matugen has written anything, the groups fall back to the
-- colorscheme's own StatusLine, TabLine and Normal colors.
-- ─────────────────────────────────────────────────────────────────────────────────────────────
local M = {}

local function hl(name)
  local ok, value = pcall(vim.api.nvim_get_hl, 0, { name = name, link = false })
  if ok and type(value) == "table" then return value end
  return {}
end

local function hex(n)
  if type(n) ~= "number" then return nil end
  return string.format("#%06x", n)
end

-- palette(): background, foreground, accent and muted colors, with safe fallbacks.
function M.palette()
  local normal, visual, status = hl("Normal"), hl("Visual"), hl("StatusLine")
  local comment = hl("Comment")
  local bg = hex(normal.bg) or hex(status.bg)
  local fg = hex(normal.fg) or hex(status.fg)
  local accent_bg = hex(visual.bg) or hex(status.bg)
  local accent_fg = hex(visual.fg) or hex(status.fg) or fg
  local muted = hex(comment.fg) or fg
  return { bg = bg, fg = fg, accent_bg = accent_bg, accent_fg = accent_fg, muted = muted }
end

function M.apply_highlights()
  local p = M.palette()
  local set = vim.api.nvim_set_hl
  -- Statusline
  set(0, "DemiarchStatus", { fg = p.fg, bg = p.bg })
  set(0, "DemiarchStatusMuted", { fg = p.muted, bg = p.bg })
  set(0, "DemiarchStatusHint", { fg = p.muted, bg = p.bg, italic = true })
  set(0, "DemiarchModeStandard", { fg = p.accent_fg, bg = p.accent_bg, bold = true })
  set(0, "DemiarchModeVim", { fg = p.bg or p.accent_fg, bg = p.fg or p.accent_bg, bold = true })
  set(0, "DemiarchModified", { fg = p.accent_bg, bg = p.bg, bold = true })
  set(0, "StatusLine", { fg = p.fg, bg = p.bg })
  set(0, "StatusLineNC", { fg = p.muted, bg = p.bg })
  -- Top buffer bar
  set(0, "TabLineFill", { fg = p.muted, bg = p.bg })
  set(0, "TabLine", { fg = p.muted, bg = p.bg })
  set(0, "TabLineSel", { fg = p.accent_fg, bg = p.accent_bg, bold = true })
  set(0, "DemiarchTab", { fg = p.muted, bg = p.bg })
  set(0, "DemiarchTabSel", { fg = p.accent_fg, bg = p.accent_bg, bold = true })
  set(0, "DemiarchTabModified", { fg = p.accent_bg, bg = p.bg })
  set(0, "DemiarchTabClose", { fg = p.muted, bg = p.bg })
  set(0, "DemiarchTabSelClose", { fg = p.accent_fg, bg = p.accent_bg })
end

local mode_names = {
  n = "NORMAL", no = "OP", nov = "OP", noV = "OP", ["no\22"] = "OP",
  niI = "NORMAL", niR = "NORMAL", niV = "NORMAL", nt = "NORMAL", ntT = "NORMAL",
  v = "VISUAL", vs = "VISUAL", V = "V-LINE", Vs = "V-LINE",
  ["\22"] = "V-BLOCK", ["\22s"] = "V-BLOCK",
  s = "SELECT", S = "S-LINE", ["\19"] = "S-BLOCK",
  i = "INSERT", ic = "INSERT", ix = "INSERT", R = "REPLACE", Rc = "REPLACE",
  Rv = "V-REPLACE", Rx = "REPLACE", c = "COMMAND", cv = "EX", ce = "EX",
  r = "PROMPT", rm = "MORE", ["r?"] = "CONFIRM", ["!"] = "SHELL", t = "TERMINAL",
}

local function editor_mode()
  return vim.api.nvim_get_mode().mode
end

function M.badge()
  -- Read the global rather than requiring configs.mode: the statusline can be redrawn while
  -- configs.mode is still loading, and requiring it then would be a circular load.
  if vim.g.demiarch_nvim_mode ~= "vim" then
    local m = editor_mode()
    if m == "s" or m == "S" or m == "\19" or m == "v" or m == "V" or m == "\22" then
      return " STANDARD · SELECT "
    end
    return " STANDARD "
  end
  local name = mode_names[editor_mode()] or editor_mode():upper()
  return " VIM · " .. name .. " "
end

local function escape(text)
  return (text:gsub("%%", "%%%%"))
end

-- The window whose statusline is being drawn. Without this, every window would show the
-- current window's buffer (for example the file window showing "File tree").
local function drawn_win()
  local win = vim.g.statusline_winid
  if type(win) == "number" and vim.api.nvim_win_is_valid(win) then return win end
  return vim.api.nvim_get_current_win()
end

local special_titles = {
  oil = "Oil", oil_preview = "Oil", NvimTree = "File tree", help = "Help", qf = "Quickfix",
  lazy = "Plugins", checkhealth = "Health", TelescopePrompt = "Telescope",
  TelescopeResults = "Telescope", man = "Manual",
}

local function filename(buf)
  local name = vim.api.nvim_buf_get_name(buf)
  local ft = vim.bo[buf].filetype
  if special_titles[ft] then return special_titles[ft] end
  if ft:match("^noice") then return "Messages" end
  if vim.bo[buf].buftype == "terminal" then return "Terminal" end
  if name == "" then return "[No Name]" end
  return vim.fn.fnamemodify(name, ":t")
end

function M.statusline()
  local win = drawn_win()
  local buf = vim.api.nvim_win_get_buf(win)
  local standard = vim.g.demiarch_nvim_mode ~= "vim"
  local badge_group = standard and "%#DemiarchModeStandard#" or "%#DemiarchModeVim#"
  local parts = {
    badge_group, escape(M.badge()),
    "%#DemiarchStatus# ", escape(filename(buf)),
  }
  if vim.bo[buf].modified then table.insert(parts, " %#DemiarchModified#●") end
  -- Keep the mode badge and the name when the window is narrow (the file tree, splits):
  -- anything past %< is cut first, instead of the start of the line.
  table.insert(parts, "%<")
  local narrow = vim.api.nvim_win_get_width(win) < 48
  local branch = vim.b[buf].gitsigns_head
  table.insert(parts, "%#DemiarchStatusMuted#")
  if type(branch) == "string" and branch ~= "" then
    table.insert(parts, "  " .. escape(branch))
  end
  table.insert(parts, "%=")
  if not narrow then
    local ft = vim.bo[buf].filetype
    if ft ~= "" then table.insert(parts, escape(ft) .. "  ") end
    local cursor = vim.api.nvim_win_get_cursor(win)
    table.insert(parts, "%#DemiarchStatus#" .. cursor[1] .. ":" .. (cursor[2] + 1) .. "  ")
    table.insert(parts, "%#DemiarchStatusHint#C-A-v ")
  end
  return table.concat(parts)
end

-- ─── Top buffer bar ──────────────────────────────────────────────────────────────────────────
local function listed_buffers()
  local out = {}
  for _, b in ipairs(vim.api.nvim_list_bufs()) do
    if vim.api.nvim_buf_is_valid(b) and vim.bo[b].buflisted and vim.bo[b].filetype ~= "NvimTree" then
      table.insert(out, b)
    end
  end
  return out
end
M.listed_buffers = listed_buffers

local function tab_name(b)
  local name = vim.api.nvim_buf_get_name(b)
  if vim.bo[b].filetype == "oil" then return "Oil" end
  if name == "" then return "[No Name]" end
  return vim.fn.fnamemodify(name, ":t")
end

function M.tabline()
  local current = vim.api.nvim_get_current_buf()
  local parts = {}
  for _, b in ipairs(listed_buffers()) do
    local selected = b == current
    local label = selected and "%#DemiarchTabSel#" or "%#DemiarchTab#"
    local close = selected and "%#DemiarchTabSelClose#" or "%#DemiarchTabClose#"
    table.insert(parts, label .. "%" .. b .. "@v:lua.demiarch_tab_click@ " .. escape(tab_name(b)))
    if vim.bo[b].modified then table.insert(parts, " ●") end
    table.insert(parts, " ")
    table.insert(parts, close .. "%" .. b .. "@v:lua.demiarch_tab_close@×%X")
    table.insert(parts, label .. " %X")
  end
  table.insert(parts, "%#TabLineFill#%T")
  return table.concat(parts)
end

local function focus_buffer(buf)
  for _, win in ipairs(vim.api.nvim_list_wins()) do
    if vim.api.nvim_win_get_buf(win) == buf then
      vim.api.nvim_set_current_win(win)
      return
    end
  end
  -- Prefer a window that is not the file tree.
  for _, win in ipairs(vim.api.nvim_list_wins()) do
    local b = vim.api.nvim_win_get_buf(win)
    if vim.bo[b].filetype ~= "NvimTree" and vim.api.nvim_win_get_config(win).relative == "" then
      vim.api.nvim_set_current_win(win)
      vim.api.nvim_win_set_buf(win, buf)
      return
    end
  end
  vim.cmd("botright split")
  vim.api.nvim_win_set_buf(0, buf)
end

function _G.demiarch_tab_click(buf, _clicks, button, _mods)
  if not vim.api.nvim_buf_is_valid(buf) then return end
  if button == "m" then
    _G.demiarch_tab_close(buf, 1, "l", "")
    return
  end
  if button ~= "l" then return end
  focus_buffer(buf)
end

function _G.demiarch_tab_close(buf, _clicks, button, _mods)
  if button ~= "l" and button ~= "m" then return end
  if not vim.api.nvim_buf_is_valid(buf) then return end
  if vim.bo[buf].modified then
    local choice = vim.fn.confirm("Save changes to " .. tab_name(buf) .. "?", "&Yes\n&No\n&Cancel", 1)
    if choice == 1 then
      local ok = pcall(vim.api.nvim_buf_call, buf, function() vim.cmd("silent write") end)
      if not ok then return end
    elseif choice ~= 2 then
      return
    end
  end
  pcall(vim.cmd, "confirm bdelete " .. buf)
  if vim.bo[buf].modified and vim.api.nvim_buf_is_valid(buf) then
    pcall(vim.api.nvim_buf_delete, buf, { force = true })
  end
end

function M.setup()
  M.apply_highlights()
  vim.opt.showtabline = 2
  vim.opt.laststatus = 2
  vim.o.statusline = "%!v:lua.require'configs.chrome'.statusline()"
  vim.o.tabline = "%!v:lua.require'configs.chrome'.tabline()"
  local group = vim.api.nvim_create_augroup("demiarch-nvim-chrome", { clear = true })
  vim.api.nvim_create_autocmd({ "ColorScheme", "VimEnter" }, {
    group = group,
    callback = function() M.apply_highlights() end,
  })
  -- matugen reloads its theme on SIGUSR1; refresh the chrome right after.
  vim.api.nvim_create_autocmd("Signal", {
    group = group,
    pattern = "SIGUSR1",
    callback = function() vim.schedule(function() M.apply_highlights() end) end,
  })
  vim.api.nvim_create_autocmd("ModeChanged", {
    group = group,
    callback = function() pcall(vim.cmd, "redrawstatus") end,
  })
end

M.setup()

return M
-- ─────────────────────────────────────────────────────────────────────────────────────────────
