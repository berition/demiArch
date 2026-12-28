-- ─────────────────────────────────────────────────────────────────────────────────────────────
-- Standard / Vim mode controller (#573).
--
-- Standard (the default) feels like a plain text editor: regular files open ready to type, the
-- cursor is a beam, line numbers are absolute, and familiar shortcuts (Ctrl+Z, Ctrl+C, Ctrl+F,
-- Shift+Arrow selection, ...) work. Vim is Neovim as it was: modal, block cursor, relative line
-- numbers, and every existing keybind untouched.
--
-- Ctrl+Alt+V and :VimMode switch modes. The choice is saved in $XDG_STATE_HOME/demiarch/nvim-mode
-- (~/.local/state/demiarch/nvim-mode) and read again on the next start.
--
-- Shared by both modes: Ctrl+S save, Ctrl+B file tree, Alt+O Oil, Ctrl+P quick-open, Ctrl+Alt+V.
-- Standard-only shortcuts are set when Standard mode starts and removed when Vim mode starts, so
-- Vim mode keeps Neovim's own meaning for those keys.
-- ─────────────────────────────────────────────────────────────────────────────────────────────
local M = {}

M.DEFAULT = "standard"

local function state_path()
  local base = vim.env.XDG_STATE_HOME
  if base == nil or base == "" then base = vim.fn.expand("~/.local/state") end
  return base .. "/demiarch/nvim-mode"
end
M.state_path = state_path

-- read(): the saved mode, or "standard" when nothing valid is saved.
function M.read()
  local fd = io.open(state_path(), "r")
  if not fd then return M.DEFAULT end
  local text = fd:read("*a") or ""
  fd:close()
  local value = vim.trim(text):lower()
  if value == "vim" or value == "standard" then return value end
  return M.DEFAULT
end

-- write(mode): save the mode. Returns true, or false and an error message.
function M.write(mode)
  local path = state_path()
  local dir = vim.fs.dirname(path)
  if vim.fn.isdirectory(dir) == 0 then vim.fn.mkdir(dir, "p") end
  local fd, err = io.open(path, "w")
  if not fd then return false, err end
  fd:write(mode .. "\n")
  fd:close()
  return true
end

function M.current()
  return M.mode or M.DEFAULT
end

-- ─── Buffer eligibility ──────────────────────────────────────────────────────────────────────
-- Special buffers that Standard mode leaves alone (no automatic Insert, no typing shortcuts).
local special_filetypes = {
  oil = true, oil_preview = true, NvimTree = true, TelescopePrompt = true, TelescopeResults = true,
  lazy = true, lazy_backdrop = true, help = true, qf = true, noice = true, checkhealth = true,
  man = true, ["dap-repl"] = true, toggleterm = true, fugitive = true, gitcommit = false,
}

-- eligible(buf): true for a normal, editable file buffer.
function M.eligible(buf)
  buf = buf or 0
  if not vim.api.nvim_buf_is_valid(buf) then return false end
  if vim.bo[buf].buftype ~= "" then return false end
  if special_filetypes[vim.bo[buf].filetype] then return false end
  if vim.bo[buf].filetype:match("^noice") then return false end
  if not vim.bo[buf].modifiable or vim.bo[buf].readonly then return false end
  return true
end

-- ─── Helpers for the Standard shortcuts ──────────────────────────────────────────────────────
local function esc(keys)
  return vim.api.nvim_replace_termcodes(keys, true, false, true)
end

-- "n" queues the keys to be typed as if they came from the keyboard, so they run in order
-- after the mapping returns (with "x" keys fed from a Lua mapping could be dropped).
local function feed(keys)
  vim.api.nvim_feedkeys(esc(keys), "n", false)
end

local function is_visual(m)
  return m == "v" or m == "V" or m == "\22"
end

local function is_select(m)
  return m == "s" or m == "S" or m == "\19"
end

local function in_file()
  return M.eligible(0)
end

-- Leave Insert when nothing is queued after it (entering a special buffer, Alt+O).
-- Shortcuts that leave Insert and then run Normal-mode keys feed one string that starts
-- with <Esc>, so <Esc> and the keys after it are processed together, in order.
local function stop_insert()
  local m = vim.fn.mode()
  if m:sub(1, 1) == "i" or m == "R" then
    vim.cmd("stopinsert")
  end
end

local function save()
  if vim.bo.buftype ~= "" then return end
  if vim.api.nvim_buf_get_name(0) == "" then
    vim.cmd("browse confirm write")
  else
    vim.cmd("silent! update")
  end
end
M.save = save

local function close_buffer()
  local ft = vim.bo.filetype
  if ft == "NvimTree" then
    pcall(vim.cmd, "NvimTreeClose")
    return
  end
  if ft == "oil" then
    vim.cmd("close")
    return
  end
  -- Switch to another listed buffer first so the window stays open.
  vim.cmd("confirm bdelete")
end
M.close_buffer = close_buffer

local function quit()
  vim.cmd("confirm qall")
end

local function undo()
  if vim.fn.mode() == "i" then
    feed("<C-o>u")
  else
    if is_select(vim.fn.mode()) then feed("<Esc>") end
    feed("u")
  end
end

local function redo()
  if vim.fn.mode() == "i" then
    feed("<C-o><C-r>")
  else
    if is_select(vim.fn.mode()) then feed("<Esc>") end
    feed("<C-r>")
  end
end

-- Clipboard: use the + register when Neovim has clipboard support and a provider works,
-- otherwise the unnamed " register.
local function clipboard_works()
  if vim.fn.has("clipboard") ~= 1 then return false end
  if type(vim.g.clipboard) == "table" then return true end
  if vim.g.loaded_clipboard_provider == nil then
    pcall(vim.cmd, "runtime autoload/provider/clipboard.vim")
  end
  local loaded = vim.g.loaded_clipboard_provider
  return loaded ~= nil and loaded ~= 0 and loaded ~= false
end
M.clipboard_works = clipboard_works

local function unnamed_is_plus()
  return vim.o.clipboard:find("unnamedplus", 1, true) ~= nil
end

local function store(text, regtype)
  vim.fn.setreg('"', text, regtype)
  if clipboard_works() and not unnamed_is_plus() then pcall(vim.fn.setreg, "+", text, regtype) end
end

-- clip_reg(): the register paste reads from. With clipboard=unnamedplus the unnamed register
-- already is the + register, so use " there (reading + would fail without a provider).
local function clip_reg()
  if clipboard_works() and not unnamed_is_plus() then return "+" end
  return '"'
end

-- The current Visual/Select selection: its text lines, its register type and the buffer range
-- it covers. getregion()/getregionpos() follow 'selection', so exclusive Select mode gives the
-- exact characters shown as selected.
local function selection()
  local m = vim.fn.mode()
  local kind = "v"
  if m == "V" or m == "S" then kind = "V"
  elseif m == "\22" or m == "\19" then kind = "\22" end
  local p1, p2 = vim.fn.getpos("v"), vim.fn.getpos(".")
  local lines = vim.fn.getregion(p1, p2, { type = kind })
  local pos = vim.fn.getregionpos(p1, p2, { type = kind })
  return lines, kind, pos
end

local function regtype_of(kind, lines)
  if kind == "V" then return "V" end
  if kind == "\22" then return "\22" .. math.max(1, vim.fn.strchars(lines[1] or "")) end
  return "v"
end

-- Leave Visual/Select mode without moving the cursor more than needed.
local function leave_selection()
  local m = vim.fn.mode()
  if is_select(m) or is_visual(m) then
    vim.api.nvim_feedkeys(esc("<Esc>"), "nx", false)
  end
end

-- delete_selection(kind, pos): remove the selected text and put the cursor where it started.
-- Returns the row (0-based) and byte column where the text started.
local function delete_selection(kind, pos)
  local buf = 0
  local first, last = pos[1][1], pos[#pos][2]
  if kind == "V" then
    local l1, l2 = first[2], last[2]
    local count = vim.api.nvim_buf_line_count(buf)
    if l2 < count then
      vim.api.nvim_buf_set_lines(buf, l1 - 1, l2, false, {})
    elseif l1 > 1 then
      vim.api.nvim_buf_set_lines(buf, l1 - 1, l2, false, {})
    else
      vim.api.nvim_buf_set_lines(buf, 0, -1, false, { "" })
    end
    local row = math.min(l1 - 1, vim.api.nvim_buf_line_count(buf) - 1)
    vim.api.nvim_win_set_cursor(0, { row + 1, 0 })
    return row, 0
  end
  if kind == "\22" then
    -- Block: delete each line's segment from the bottom up.
    local start_col
    for i = #pos, 1, -1 do
      local s, e = pos[i][1], pos[i][2]
      local line = vim.api.nvim_buf_get_lines(buf, s[2] - 1, s[2], false)[1] or ""
      local end_col = e[3]
      if e[3] > #line then end_col = #line end
      vim.api.nvim_buf_set_text(buf, s[2] - 1, s[3] - 1, e[2] - 1, end_col, {})
      start_col = s[3] - 1
    end
    local row = first[2] - 1
    vim.api.nvim_win_set_cursor(0, { row + 1, start_col or 0 })
    return row, start_col or 0
  end
  local s, e = first, last
  local end_line = vim.api.nvim_buf_get_lines(buf, e[2] - 1, e[2], false)[1] or ""
  local end_col = e[3] -- 1-based inclusive end column -> 0-based exclusive
  if e[3] > #end_line then end_col = #end_line end
  local start_col = math.min(s[3] - 1, #(vim.api.nvim_buf_get_lines(buf, s[2] - 1, s[2], false)[1] or ""))
  vim.api.nvim_buf_set_text(buf, s[2] - 1, start_col, e[2] - 1, end_col, {})
  vim.api.nvim_win_set_cursor(0, { s[2], start_col })
  return s[2] - 1, start_col
end

-- insert_text(row, col, text, regtype): insert register text at a position, like p in Insert.
-- Returns the row and column just after the inserted text.
local function insert_text(row, col, text, regtype)
  local buf = 0
  if text == "" then return row, col end
  if regtype == "V" then
    local new = vim.split(text, "\n", { plain = true })
    if new[#new] == "" then table.remove(new) end
    local count = vim.api.nvim_buf_line_count(buf)
    local line = vim.api.nvim_buf_get_lines(buf, row, row + 1, false)[1]
    if line == "" and count == 1 then
      vim.api.nvim_buf_set_lines(buf, 0, 1, false, new)
      return #new - 1, #(new[#new] or "")
    end
    vim.api.nvim_buf_set_lines(buf, row, row, false, new)
    return row + #new - 1, #(new[#new] or "")
  end
  local parts = vim.split(text, "\n", { plain = true })
  vim.api.nvim_buf_set_text(buf, row, col, row, col, parts)
  if #parts == 1 then return row, col + #parts[1] end
  return row + #parts - 1, #parts[#parts]
end

local function copy()
  local m = vim.fn.mode()
  if is_select(m) or is_visual(m) then
    -- Only read the selection, so it stays selected.
    local lines, kind = selection()
    store(table.concat(lines, "\n") .. (kind == "V" and "\n" or ""), regtype_of(kind, lines))
  else
    -- No selection: copy the current line, like most plain editors.
    store(vim.api.nvim_get_current_line() .. "\n", "V")
  end
end

-- Cut: the selection (or the current line) goes to the clipboard register, and Insert mode
-- continues at the cut point.
local function cut()
  local m = vim.fn.mode()
  if is_select(m) or is_visual(m) then
    local lines, kind, pos = selection()
    store(table.concat(lines, "\n") .. (kind == "V" and "\n" or ""), regtype_of(kind, lines))
    leave_selection()
    delete_selection(kind, pos)
    vim.cmd("startinsert")
    return
  end
  local lnum = vim.fn.line(".")
  store(vim.api.nvim_get_current_line() .. "\n", "V")
  local count = vim.api.nvim_buf_line_count(0)
  if count == 1 then
    vim.api.nvim_buf_set_lines(0, 0, 1, false, { "" })
  else
    vim.api.nvim_buf_set_lines(0, lnum - 1, lnum, false, {})
  end
  local row = math.min(lnum, vim.api.nvim_buf_line_count(0))
  vim.api.nvim_win_set_cursor(0, { row, 0 })
  vim.cmd("startinsert")
end

-- Paste: in Insert mode the clipboard is inserted literally at the cursor; over a selection
-- the selection is deleted first and the clipboard is inserted where it started.
local function paste()
  local m = vim.fn.mode()
  local reg = clip_reg()
  local text = vim.fn.getreg(reg)
  local regtype = vim.fn.getregtype(reg)
  if is_select(m) or is_visual(m) then
    local _, kind, pos = selection()
    leave_selection()
    local row, col = delete_selection(kind, pos)
    local erow, ecol = insert_text(row, col, text, regtype)
    vim.api.nvim_win_set_cursor(0, { erow + 1, ecol })
    vim.cmd("startinsert!")
    return
  end
  if m == "i" then
    local cur = vim.api.nvim_win_get_cursor(0)
    local line = vim.api.nvim_get_current_line()
    local col = cur[2]
    -- In Insert the cursor sits before the character to its right; at end of line it is past it.
    local erow, ecol = insert_text(cur[1] - 1, col, text, regtype)
    if regtype == "V" then
      vim.api.nvim_win_set_cursor(0, { erow + 1, 0 })
    else
      vim.api.nvim_win_set_cursor(0, { erow + 1, ecol })
    end
    return
  end
  feed('"' .. reg .. 'p')
end

local function select_all()
  local m = vim.fn.mode()
  if m:sub(1, 1) == "i" or m == "R" then
    -- One string: leave Insert, then select the whole buffer in Select mode.
    feed("<Esc>gg0vG$<C-g>")
    return
  end
  if is_select(m) then feed("<Esc>") end
  feed("gggH<C-o>G")
end

-- Shift+Arrow / Ctrl+Shift+Arrow selection is left to Neovim itself: in Standard mode
-- selection=exclusive, selectmode=key and keymodel=startsel,stopsel make Shift+arrows start
-- and extend a Select-mode selection with exact character boundaries, typing or Backspace
-- replaces it, and plain arrows stop it.

-- Ctrl+/ toggles the comment on the current line, or on every line of a Visual/Select
-- selection, and typing continues in Insert mode. Neovim's gcc/gc are mappings, and the
-- queued keys from feed() are not remapped, so the comment is toggled directly instead.
local function toggle_comment()
  local m = vim.fn.mode()
  local comment = require("vim._comment")
  if is_visual(m) or is_select(m) then
    local first, last = vim.fn.line("v"), vim.fn.line(".")
    if first > last then first, last = last, first end
    vim.api.nvim_feedkeys(esc("<Esc>"), "nx", false)
    comment.toggle_lines(first, last)
    vim.cmd("startinsert")
    return
  end
  local lnum = vim.fn.line(".")
  comment.toggle_lines(lnum, lnum)
  if m ~= "i" then vim.cmd("startinsert") end
end

-- ─── Keymaps ─────────────────────────────────────────────────────────────────────────────────
local o = { silent = true }

-- Standard-only shortcuts: { modes, lhs, rhs, description }
local standard_maps = {
  { { "n", "i", "x", "s" }, "<C-q>", quit, "Quit (asks to save)" },
  { { "n", "i", "x", "s" }, "<C-w>", close_buffer, "Close buffer" },
  { { "n", "i", "s" }, "<C-z>", undo, "Undo" },
  { { "n", "i", "s" }, "<C-y>", redo, "Redo" },
  { { "n", "i", "s" }, "<C-S-z>", redo, "Redo" },
  { { "n", "i", "x", "s" }, "<C-c>", copy, "Copy" },
  { { "n", "i", "x", "s" }, "<C-x>", cut, "Cut" },
  { { "n", "i", "x", "s" }, "<C-v>", paste, "Paste" },
  { { "n", "i", "x", "s" }, "<C-a>", select_all, "Select all" },
  -- Plain key strings, not Lua callbacks: in the "niI" state left by a Shift-selection a
  -- callback would swallow the Normal command and return to Insert before it runs.
  { { "n" }, "<C-f>", "/", "Find" },
  { { "i", "s", "x" }, "<C-f>", "<Esc>/", "Find" },
  { { "n" }, "<C-h>", ":%s/", "Find and replace" },
  { { "i", "s", "x" }, "<C-h>", "<Esc>:%s/", "Find and replace" },
  -- Unshifted movement leaves a Select-mode selection and continues in Insert mode.
  { { "s" }, "<Right>", "<Esc>a", "Leave the selection to the right" },
  { { "s" }, "<Left>", "<Esc>i", "Leave the selection to the left" },
  { { "s" }, "<Up>", "<Esc>ki", "Leave the selection upward" },
  { { "s" }, "<Down>", "<Esc>ji", "Leave the selection downward" },
  { { "s" }, "<Home>", "<Esc>0i", "Leave the selection to the line start" },
  { { "s" }, "<End>", "<Esc>$a", "Leave the selection to the line end" },
  { { "n", "i", "x", "s" }, "<C-/>", toggle_comment, "Toggle comment" },
  { { "n", "i", "x", "s" }, "<C-_>", toggle_comment, "Toggle comment" },
}

local function set_standard_maps()
  for _, map in ipairs(standard_maps) do
    vim.keymap.set(map[1], map[2], map[3], vim.tbl_extend("force", o, { desc = map[4] }))
  end
  M.standard_maps_active = true
end

local function clear_standard_maps()
  if not M.standard_maps_active then return end
  for _, map in ipairs(standard_maps) do
    for _, lhs_mode in ipairs(map[1]) do
      pcall(vim.keymap.del, lhs_mode, map[2])
    end
  end
  M.standard_maps_active = false
end

local function tree_toggle()
  local ok = pcall(vim.cmd, "NvimTreeToggle")
  if not ok then vim.notify("The file tree is not available", vim.log.levels.WARN) end
end

local function oil_open()
  -- Oil should always open in Normal mode, also when Alt+O is pressed while typing or selecting.
  local m = vim.fn.mode()
  if m:sub(1, 1) == "i" or m == "R" or is_select(m) or is_visual(m) then
    vim.cmd("stopinsert")
    if is_visual(vim.fn.mode()) or is_select(vim.fn.mode()) then
      vim.api.nvim_feedkeys(esc("<Esc>"), "nx", false)
    end
  end
  local ok = pcall(vim.cmd, "Oil --preview")
  if not ok then vim.cmd("edit %:h") end
end

local function quick_open()
  local ok, telescope = pcall(require, "telescope.builtin")
  if ok then telescope.find_files({ hidden = true }) else vim.cmd("browse oldfiles") end
end

local shared_maps = {
  { { "n", "i", "x", "s" }, "<C-s>", save, "Save" },
  { { "n", "i" }, "<C-b>", tree_toggle, "Toggle the file tree" },
  { { "n", "i" }, "<M-o>", oil_open, "Open the parent directory in Oil" },
  { { "n", "i" }, "<C-p>", quick_open, "Quick-open a file" },
  { { "n", "i", "x", "s" }, "<C-M-v>", function() M.toggle() end, "Switch Standard / Vim mode" },
  { { "n", "i", "x", "s" }, "<C-A-v>", function() M.toggle() end, "Switch Standard / Vim mode" },
}

local function set_shared_maps()
  if M.shared_maps_active then return end
  for _, map in ipairs(shared_maps) do
    vim.keymap.set(map[1], map[2], map[3], vim.tbl_extend("force", o, { desc = map[4] }))
  end
  M.shared_maps_active = true
end

-- Telescope quick-dir pickers (Vim Normal mode).
local function steam_compatdata()
  local candidates = {
    vim.fn.expand("~/.local/share/Steam/steamapps/compatdata"),
    vim.fn.expand("~/.steam/steam/steamapps/compatdata"),
    vim.fn.expand("~/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/compatdata"),
  }
  for _, dir in ipairs(candidates) do
    if vim.fn.isdirectory(dir) == 1 then return dir end
  end
  return candidates[1]
end

local pickers = {
  { "<leader>fl", function() return vim.fn.expand("~/.local") end, "Find in ~/.local" },
  { "<leader>fd", function() return vim.fn.expand("~/.config") end, "Find in ~/.config" },
  { "<leader>fc", function() return vim.fn.getcwd() end, "Find in the current directory" },
  { "<leader>fs", steam_compatdata, "Find in Steam compatdata" },
  { "<leader>fe", function() return "/etc" end, "Find in /etc" },
  { "<leader>fu", function() return "/usr" end, "Find in /usr" },
  { "<leader>ft", function() return "/tmp" end, "Find in /tmp" },
}

local function set_picker_maps()
  for _, p in ipairs(pickers) do
    vim.keymap.set("n", p[1], function()
      local ok, telescope = pcall(require, "telescope.builtin")
      if not ok then
        vim.notify("Telescope is not available", vim.log.levels.WARN)
        return
      end
      local opts = { hidden = true, cwd = p[2]() }
      local themes_ok, themes = pcall(require, "telescope.themes")
      if themes_ok then opts = themes.get_dropdown(opts) end
      telescope.find_files(opts)
    end, { silent = true, desc = p[3] })
  end
end

-- ─── Options ─────────────────────────────────────────────────────────────────────────────────
local function apply_options(mode)
  if mode == "standard" then
    vim.opt.guicursor = "n-v-c-sm:ver25,i-ci-ve:ver25,r-cr-o:hor20"
    vim.opt.mouse = "a"
    vim.o.selection = "exclusive"
    vim.o.selectmode = "key"
    vim.o.keymodel = "startsel,stopsel"
  else
    vim.opt.guicursor = "a:block"
    vim.o.selection = "inclusive"
    vim.o.selectmode = ""
    vim.o.keymodel = ""
  end
  for _, win in ipairs(vim.api.nvim_list_wins()) do
    if vim.api.nvim_win_get_config(win).relative == "" then
      if mode == "standard" then
        vim.wo[win].number = true
        vim.wo[win].relativenumber = false
      else
        vim.wo[win].number = true
        vim.wo[win].relativenumber = true
      end
    end
  end
end

-- ─── Automatic Insert in Standard mode ───────────────────────────────────────────────────────
-- Set when a buffer is entered while the previous Select/Visual selection is still being left
-- (mode "niI"); Insert starts once that finishes and Normal mode is reached.
local pending_insert = false

local function maybe_insert()
  if M.current() ~= "standard" then pending_insert = false return end
  local m = vim.fn.mode()
  if m ~= "n" then
    if m ~= "niI" then pending_insert = false end
    return
  end
  pending_insert = false
  if vim.api.nvim_get_current_buf() ~= vim.api.nvim_win_get_buf(0) then return end
  if not M.eligible(0) then return end
  vim.cmd("startinsert")
end

-- Leaving Insert when a special buffer (Oil, the file tree, help, ...) becomes current, so it
-- keeps its Normal-mode keys. Prompt buffers such as Telescope's start in Insert on their own.
local function leave_insert_if_special()
  if M.current() ~= "standard" then return end
  if vim.bo.buftype == "prompt" then return end
  if M.eligible(0) then return end
  local m = vim.fn.mode()
  if m:sub(1, 1) == "i" or m == "R" then
    stop_insert()
  end
end

-- ─── Switching ───────────────────────────────────────────────────────────────────────────────
-- set(mode, persist): switch to "standard" or "vim".
function M.set(mode, persist)
  if mode ~= "standard" and mode ~= "vim" then return false end
  local previous = M.mode
  M.mode = mode
  if mode == "standard" then
    set_standard_maps()
  else
    clear_standard_maps()
    local m = vim.fn.mode()
    if is_select(m) or (previous == "standard" and m == "i") then
      vim.cmd("stopinsert")
    end
  end
  apply_options(mode)
  if persist ~= false then M.write(mode) end
  vim.g.demiarch_nvim_mode = mode
  pcall(vim.cmd, "redrawstatus")
  pcall(vim.cmd, "redrawtabline")
  if mode == "standard" then maybe_insert() end
  return true
end

function M.toggle()
  M.set(M.current() == "standard" and "vim" or "standard")
end

function M.status()
  return M.current() == "standard" and "Standard" or "Vim"
end

-- ─── Setup ───────────────────────────────────────────────────────────────────────────────────
function M.setup()
  if M.did_setup then return end
  M.did_setup = true
  set_shared_maps()
  set_picker_maps()

  vim.api.nvim_create_user_command("VimMode", function(opts)
    local arg = vim.trim(opts.args or ""):lower()
    if arg == "" or arg == "toggle" then
      M.toggle()
      vim.notify("Neovim mode: " .. M.status())
    elseif arg == "standard" or arg == "vim" then
      M.set(arg)
      vim.notify("Neovim mode: " .. M.status())
    elseif arg == "status" then
      vim.notify("Neovim mode: " .. M.status())
    else
      vim.notify("VimMode: use toggle, standard, vim or status", vim.log.levels.WARN)
    end
  end, {
    nargs = "?",
    desc = "Switch between Standard and Vim mode",
    complete = function() return { "toggle", "standard", "vim", "status" } end,
  })

  local group = vim.api.nvim_create_augroup("demiarch-nvim-mode", { clear = true })
  vim.api.nvim_create_autocmd({ "BufEnter", "WinEnter" }, {
    group = group,
    callback = function()
      pending_insert = true
      vim.schedule(function()
        leave_insert_if_special()
        maybe_insert()
      end)
    end,
  })
  vim.api.nvim_create_autocmd("ModeChanged", {
    group = group,
    pattern = "*:n",
    callback = function()
      if pending_insert then vim.schedule(maybe_insert) end
    end,
  })
  vim.api.nvim_create_autocmd({ "VimEnter", "WinNew", "BufWinEnter" }, {
    group = group,
    callback = function()
      apply_options(M.current())
    end,
  })
  vim.api.nvim_create_autocmd("VimEnter", {
    group = group,
    callback = function()
      vim.schedule(maybe_insert)
    end,
  })

  -- Options are applied now and again on VimEnter, whichever order the config files load in
  -- (opts.lua sets the Vim defaults).
  M.set(M.read(), false)
end

M.setup()

return M
-- ─────────────────────────────────────────────────────────────────────────────────────────────
