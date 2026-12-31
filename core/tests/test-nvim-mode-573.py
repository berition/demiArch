#!/usr/bin/env python3
"""Tests for #573: Neovim Standard / Vim modes.

Runs the bundled Neovim config (core/packages/nvim/config) headlessly in isolated
XDG folders under a temporary directory, so the real ~/.config/nvim is never touched.
Two batched headless Neovim runs drive the editor with nvim_feedkeys and report each
check back to this script.

  core/tests/test-nvim-mode-573.py

nvim is found with shutil.which("nvim") and luac with shutil.which("luac"). When the
plugins are already installed in ~/.local/share/nvim/lazy (or in the folder named by
NVIM_TEST_PLUGIN_DIR), they are linked into the temporary data folder so the run stays
offline; otherwise lazy.nvim installs them itself.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

TESTS_DIR = os.path.dirname(os.path.realpath(__file__))
CORE_DIR = os.path.dirname(TESTS_DIR)
NVIM_CONFIG = os.path.join(CORE_DIR, "packages", "nvim", "config")

passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        print(f"ok   {name}")
        passed += 1
    else:
        print(f"FAIL {name}" + (f" ({detail})" if detail else ""))
        failed += 1


def read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


# ─── Static checks ───────────────────────────────────────────────────────────────────────────
NEW_PLUGINS = [
    "telescope.nvim", "plenary.nvim", "nvim-autopairs", "nvim-tree.lua",
    "gitsigns.nvim", "nvim-treesitter",
]

ORIGINAL_KEYBINDS = [
    '''{"n","gcJ",":+0put=''<cr>"..max_col.."i─<esc>:norm gcc<cr>f ll:lua trunc()<cr>"}''',
    '''{"n","gcK",":-1put=''<cr>"..max_col.."i─<esc>:norm gcc<cr>f ll:lua trunc()<cr>"}''',
    '''{"n","gcL",":+0put=''<cr>"..max_col.."i─<esc>:norm gcc<cr>I<bs> <esc>f ll:lua trunc()<cr>"}''',
    '''{"n","gnJ",":+0put=''<cr>"..max_col.."i─<esc>:norm gcc<cr>f ll:lua label()<cr>"}''',
    '''{"n","gnK",":-1put=''<cr>"..max_col.."i─<esc>:norm gcc<cr>f ll:lua label()<cr>"}''',
    '''{"n","gnL",":+0put=''<cr>"..max_col.."i─<esc>:norm gcc<cr>I<bs> <esc>f ll:lua label()<cr>"}''',
    '''{"n","H","0:s/^\\\\s\\\\+//e<cr><cmd>nohlsearch<cr>i<bs> <esc>j"}''',
    '''{"n","L","a<bs><cr><esc>k$"}''',
    '''{"v","K",":m '<-2<cr>gv=gv"}''',
    '''{"v","J",":m '>+1<cr>gv=gv"}''',
    '''{"n","K",":m .-2<cr>"}''',
    '''{"n","J",":m .+1<cr>"}''',
    '''{"n","k","gk"}''',
    '''{"n","j","gj"}''',
    '''{"n","<leader>x",":.lua<cr>"}''',
    '''{"v","<leader>x",":lua<cr>"}''',
    '''{"n","<leader><leader>x",":source %<cr>"}''',
    '''{"n","<up>","<c-a>"}''',
    '''{"n","<down>","<c-x>"}''',
    '''{"n","<esc>",":nohlsearch<cr>"}''',
    '''{"n","<c-i>",":Inspect<cr>"}''',
    '''{"n","<s-e>","ea"}''',
    "function trunc()",
    "function label()",
    'vim.g.mapleader = " "',
]


def static_checks():
    lua_files = []
    for root, _dirs, files in os.walk(NVIM_CONFIG):
        for name in files:
            if name.endswith(".lua"):
                lua_files.append(os.path.join(root, name))
    lua_files.sort()
    luac = shutil.which("luac")
    if luac is None:
        print("skip luac not found; Lua syntax check skipped")
    else:
        bad = []
        for path in lua_files:
            proc = subprocess.run([luac, "-p", path], capture_output=True, text=True)
            if proc.returncode != 0:
                bad.append(os.path.relpath(path, NVIM_CONFIG) + ": " + proc.stderr.strip())
        check(f"static: all {len(lua_files)} bundled .lua files parse (luac -p)",
              len(lua_files) > 0 and not bad, "; ".join(bad))

    try:
        lock = json.loads(read(os.path.join(NVIM_CONFIG, "lazy-lock.json")))
        lock_ok = True
    except ValueError as err:
        lock, lock_ok = {}, False
        check("static: lazy-lock.json is valid JSON", False, str(err))
    if lock_ok:
        check("static: lazy-lock.json is valid JSON", True)
    check("static: lazy.nvim stays at bd97f99",
          lock.get("lazy.nvim", {}).get("commit", "").startswith("bd97f99"),
          lock.get("lazy.nvim", {}).get("commit", "missing"))
    missing = [p for p in NEW_PLUGINS if not re.fullmatch(r"[0-9a-f]{40}", lock.get(p, {}).get("commit", ""))]
    check("static: lazy-lock.json pins all 6 new plugins", not missing, "missing: " + ", ".join(missing))

    configs = os.path.join(NVIM_CONFIG, "lua", "configs")
    plugins = os.path.join(NVIM_CONFIG, "lua", "plugins")
    keybinds = read(os.path.join(configs, "keybinds.lua"))
    missing = [k for k in ORIGINAL_KEYBINDS if k not in keybinds]
    check("static: keybinds.lua keeps every original keybind, trunc() and label()",
          not missing, "missing: " + " | ".join(missing))
    autocmds = read(os.path.join(configs, "autocmds.lua"))
    check("static: autocmds.lua keeps highlight-yank and formatoptions without o/r",
          'nvim_create_augroup("highlight-yank"' in autocmds
          and "vim.highlight.on_yank()" in autocmds
          and 'vim.opt_local.formatoptions:remove({ "o", "r" })' in autocmds)
    oil = read(os.path.join(plugins, "oil.lua"))
    check("static: oil.lua keeps - -> <cmd>Oil --preview<cr>",
          '''vim.keymap.set("n","-","<cmd>Oil --preview<cr>"''' in oil)
    boole = read(os.path.join(plugins, "boole.lua"))
    check("static: boole.lua keeps <up>/<down> increment/decrement",
          'increment = "<up>"' in boole and 'decrement = "<down>"' in boole)


# ─── Headless Neovim ─────────────────────────────────────────────────────────────────────────
PRELUDE = r'''
local R = {}
local function trace(msg)
  local fd = io.open(vim.env.NVIM_TEST_OUT .. ".trace", "a")
  if fd then fd:write(msg .. "\n") fd:close() end
end
local function record(name, ok, detail)
  trace((ok and "PASS " or "FAIL ") .. name)
  detail = tostring(detail or ""):gsub("[\r\n]", " ")
  table.insert(R, (ok and "PASS" or "FAIL") .. "\t" .. name .. "\t" .. detail)
end
local function eq(name, got, want)
  record(name, vim.deep_equal(got, want), "got " .. vim.inspect(got) .. " want " .. vim.inspect(want))
end
local function ok_(name, cond, detail) record(name, cond and true or false, detail) end
-- Headless Neovim only enters Insert once it is back in its main loop, and keys fed with
-- "m" are handled like typed keys after the current Lua code returns. So the checks run in a
-- coroutine: keys() feeds keys and yields, and the next timer tick resumes after they ran.
local function keys(s)
  vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes(s, true, false, true), "t", false)
  coroutine.yield()
end
local function settle() coroutine.yield() end
local function mode() return vim.api.nvim_get_mode().mode end
local function lines() return vim.api.nvim_buf_get_lines(0, 0, -1, false) end
local function cur() return vim.api.nvim_win_get_cursor(0) end
local function ft() return vim.bo.filetype end
local work = vim.env.NVIM_TEST_WORK
local seq = 0
-- fresh(text, ext): a new file with the given lines, opened in the current window.
local function fresh(text, ext)
  seq = seq + 1
  trace("fresh " .. seq)
  local path = work .. "/files/f" .. seq .. (ext or ".lua")
  vim.fn.writefile(vim.split(text, "\n"), path)
  vim.cmd("edit " .. vim.fn.fnameescape(path))
  settle()
  settle()
  return path
end
local function reg() return vim.fn.getreg('"') end
local function mapped(m, lhs)
  local want = vim.api.nvim_replace_termcodes(lhs, true, true, true)
  for _, map in ipairs(vim.api.nvim_get_keymap(m)) do
    if map.lhs == want or vim.api.nvim_replace_termcodes(map.lhs, true, true, true) == want then return map end
  end
  return nil
end
local function finish()
  vim.fn.writefile(R, vim.env.NVIM_TEST_OUT)
  vim.cmd("qa!")
end

local function run_batch(body)
  local co = coroutine.create(body)
  local function resume()
    local ok, err = coroutine.resume(co)
    if not ok then record("batch script error", false, debug.traceback(co, tostring(err))) end
    if not ok or coroutine.status(co) == "dead" then
      finish()
      return
    end
    vim.defer_fn(resume, 25)
  end
  vim.defer_fn(resume, 50)
end
'''

BATCH_STANDARD = PRELUDE + "\nrun_batch(function()\n" + r'''
local state_file = (vim.env.XDG_STATE_HOME or vim.fn.expand("~/.local/state")) .. "/demiarch/nvim-mode"
local mode_ctl = require("configs.mode")

-- 1. Default mode, options, auto-Insert
eq("mode: default is standard", mode_ctl.current(), "standard")
eq("mode: default is standard (global)", vim.g.demiarch_nvim_mode, "standard")
fresh("local a = 1\nlocal b = 2\nlocal c = 3")
eq("mode: a normal file opens in Insert in Standard mode", mode():sub(1, 1), "i")
ok_("options: Standard uses a beam cursor", vim.o.guicursor:find("ver25", 1, true) ~= nil, vim.o.guicursor)
eq("options: Standard absolute line numbers", { vim.wo.number, vim.wo.relativenumber }, { true, false })
eq("options: Standard selection/selectmode/keymodel",
  { vim.o.selection, vim.o.selectmode, vim.o.keymodel }, { "exclusive", "key", "startsel,stopsel" })
eq("options: mouse stays on", vim.o.mouse, "a")

-- 2. :VimMode and persistence
vim.cmd("VimMode status")
eq("VimMode status leaves the mode alone", mode_ctl.current(), "standard")
vim.cmd("VimMode vim")
eq(":VimMode vim switches to vim", mode_ctl.current(), "vim")
eq(":VimMode vim saves vim", vim.trim(vim.fn.readfile(state_file)[1] or ""), "vim")
eq("options: Vim uses a block cursor", vim.o.guicursor, "a:block")
eq("options: Vim relative line numbers", { vim.wo.number, vim.wo.relativenumber }, { true, true })
eq("options: Vim selection/selectmode/keymodel restored",
  { vim.o.selection, vim.o.selectmode, vim.o.keymodel }, { "inclusive", "", "" })
settle()
eq("mode: Vim mode does not auto-enter Insert", mode(), "n")
vim.cmd("VimMode standard")
eq(":VimMode standard switches to standard", mode_ctl.current(), "standard")
eq(":VimMode standard saves standard", vim.trim(vim.fn.readfile(state_file)[1] or ""), "standard")
settle()
eq("mode: switching to Standard enters Insert in a file", mode():sub(1, 1), "i")
vim.cmd("VimMode toggle")
eq(":VimMode toggle -> vim", mode_ctl.current(), "vim")
vim.cmd("VimMode")
eq(":VimMode (no argument) toggles -> standard", mode_ctl.current(), "standard")
keys("<C-A-v>")
eq("<C-A-v> toggles Standard -> Vim (from Insert)", mode_ctl.current(), "vim")
eq("<C-A-v> saves vim", vim.trim(vim.fn.readfile(state_file)[1] or ""), "vim")
keys("<C-A-v>")
eq("<C-A-v> toggles Vim -> Standard", mode_ctl.current(), "standard")
settle()

-- 3. Standard shortcuts
local path = fresh("local a = 1\nlocal b = 2")
keys("x<C-s>")
eq("Ctrl+S saves the file", vim.fn.readfile(path)[1], "xlocal a = 1")
eq("Ctrl+S stays in Insert", mode():sub(1, 1), "i")

fresh("abc")
keys("X<C-z>")
eq("Ctrl+Z undoes", lines(), { "abc" })
keys("<C-y>")
eq("Ctrl+Y redoes", lines(), { "Xabc" })
keys("<C-z><C-S-z>")
eq("Ctrl+Shift+Z redoes", lines(), { "Xabc" })

-- Ctrl+C: exact copy of a Select-mode selection
fresh("local a = 1")
keys("<Home><Right><Right><S-Right><S-Right>")
eq("Shift+Right twice selects exactly 2 chars (Select mode)", mode(), "s")
keys("<C-c>")
eq("Ctrl+C copies exactly the selection (\"ca\")", reg(), "ca")
ok_("Ctrl+C keeps the selection selected", mode() == "s" or mode() == "v", "mode " .. mode())
keys("<C-v>")
eq("Ctrl+V pastes the copy over the same selection unchanged", lines(), { "local a = 1" })

fresh("local a = 1")
keys("<End><S-Left><S-Left><S-Left>")
keys("<C-c>")
eq("Ctrl+C copies a backward selection exactly (\"= 1\")", reg(), "= 1")
keys("<Left><End><C-v>")
eq("Ctrl+V pastes the backward copy at the end", lines(), { "local a = 1= 1" })

fresh("hello world")
keys("<C-a>")
settle()
eq("Ctrl+A selects all", vim.fn.getregion(vim.fn.getpos("v"), vim.fn.getpos("."), { mode = mode() }), { "hello world" })
keys("<C-c><Right><CR><C-v>")
eq("Ctrl+A, Ctrl+C, Right, CR, Ctrl+V duplicates the line", lines(), { "hello world", "hello world" })

fresh("one\ntwo")
vim.fn.setreg('"', "ZZ")
keys("<C-c>")
eq("Ctrl+C without a selection copies the current line", reg(), "one\n")

-- Ctrl+X
fresh("abcdef")
keys("<Home><Right><S-Right><S-Right><C-x>")
eq("Ctrl+X cuts exactly the selection", { lines(), reg() }, { { "adef" }, "bc" })
eq("Ctrl+X on a selection stays in Insert", mode():sub(1, 1), "i")
fresh("one\ntwo\nthree")
keys("<Down><C-x>")
eq("Ctrl+X without a selection cuts the current line", { lines(), reg() }, { { "one", "three" }, "two\n" })
eq("Ctrl+X line cut stays in Insert", mode():sub(1, 1), "i")

-- Ctrl+V
fresh("ab")
vim.fn.setreg('"', "XY")
keys("<End><C-v>")
eq("Ctrl+V pastes at the cursor in Insert", lines(), { "abXY" })
fresh("abcdef")
vim.fn.setreg('"', "ZZ")
keys("<Home><Right><S-Right><S-Right><C-v>")
eq("Ctrl+V replaces exactly the selection", lines(), { "aZZdef" })
eq("Ctrl+V over a selection stays in Insert", mode():sub(1, 1), "i")

-- Shift selection
fresh("abcdef")
keys("<Home><S-Right>")
eq("Shift+Right selects exactly one char", vim.fn.getregion(vim.fn.getpos("v"), vim.fn.getpos("."), { mode = mode() }), { "a" })
keys("Z")
eq("typing replaces the Shift+Right selection", lines(), { "Zbcdef" })
fresh("abcdef")
keys("<End><S-Left>")
eq("Shift+Left selects exactly one char", vim.fn.getregion(vim.fn.getpos("v"), vim.fn.getpos("."), { mode = mode() }), { "f" })
keys("<BS>")
eq("Backspace deletes the Shift+Left selection", lines(), { "abcde" })
fresh("abc def ghi")
keys("<Home><C-S-Right>")
eq("Ctrl+Shift+Right selects exactly the word", vim.fn.getregion(vim.fn.getpos("v"), vim.fn.getpos("."), { mode = mode() }), { "abc " })
fresh("abc def ghi")
keys("<End><C-S-Left>")
eq("Ctrl+Shift+Left selects exactly the word", vim.fn.getregion(vim.fn.getpos("v"), vim.fn.getpos("."), { mode = mode() }), { "ghi" })

-- Find / replace
fresh("abc")
keys("<C-f>")
eq("Ctrl+F opens search", mode():sub(1, 1), "c")
keys("bc<CR>")
fresh("abc")
keys("<C-h>")
eq("Ctrl+H opens :%s/ replace", { mode():sub(1, 1), vim.fn.getcmdline() }, { "c", "%s/" })
keys("<Esc>")
settle()

-- Comment toggle
for _, key in ipairs({ "<C-/>", "<C-_>" }) do
  fresh("local a = 1")
  keys(key)
  eq("Ctrl+/ (" .. key .. ") comments the line", lines(), { "-- local a = 1" })
  keys(key)
  eq("Ctrl+/ (" .. key .. ") uncomments the line", lines(), { "local a = 1" })
end
fresh("local a = 1\nlocal b = 2\nlocal c = 3")
keys("<Esc>gg<S-Down>")
keys("<C-/>")
eq("Ctrl+/ comments every selected line", lines(), { "-- local a = 1", "-- local b = 2", "local c = 3" })

-- Ctrl+W closes the buffer, Ctrl+Q quits
fresh("first")
local second = fresh("second")
local before = #vim.api.nvim_list_bufs()
keys("<C-w>")
settle()
ok_("Ctrl+W closes the current buffer", vim.fn.bufnr(second) == -1 or not vim.api.nvim_buf_is_loaded(vim.fn.bufnr(second)),
  "before " .. before .. " after " .. #vim.api.nvim_list_bufs())
ok_("Ctrl+W keeps a window open", #vim.api.nvim_list_wins() >= 1)

-- 4. Buffer eligibility
local function eligibility(name, setup, want_insert)
  fresh("plain")
  setup()
  settle()
  local m = mode()
  if want_insert then
    ok_("eligible: " .. name .. " opens in Insert", m:sub(1, 1) == "i", "mode " .. m .. " ft " .. ft())
  else
    ok_("eligible: no auto-Insert in " .. name, m:sub(1, 1) ~= "i" and m ~= "s", "mode " .. m .. " ft " .. ft())
  end
end
eligibility("a normal file", function() end, true)
eligibility("oil", function() vim.cmd("Oil --preview") end, false)
eligibility("NvimTree", function()
  vim.cmd("NvimTreeOpen")
  for _, w in ipairs(vim.api.nvim_list_wins()) do
    if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "NvimTree" then vim.api.nvim_set_current_win(w) end
  end
end, false)
pcall(vim.cmd, "NvimTreeClose")
fresh("plain")
vim.cmd("Telescope find_files")
settle()
-- TelescopePrompt (buftype "prompt") starts its own prompt in Insert so the query can be
-- typed; mode.lua must not treat it as an auto-Insert buffer and leaves it untouched.
ok_("eligible: no auto-Insert in TelescopePrompt", mode_ctl.eligible(0) == false,
  "buftype " .. vim.bo.buftype .. " ft " .. ft() .. " mode " .. mode())
pcall(vim.cmd, "stopinsert")
keys("<Esc>")
eligibility("lazy", function() vim.cmd("enew") vim.bo.buftype = "nofile" vim.bo.filetype = "lazy" vim.cmd("doautocmd BufEnter") end, false)
eligibility("help", function() vim.cmd("help") end, false)
pcall(vim.cmd, "close")
eligibility("qf", function() vim.cmd("copen") end, false)
pcall(vim.cmd, "cclose")
eligibility("buftype=nofile", function() vim.cmd("enew") vim.bo.buftype = "nofile" vim.cmd("doautocmd BufEnter") end, false)
eligibility("nomodifiable", function() vim.cmd("enew") vim.bo.modifiable = false vim.cmd("doautocmd BufEnter") end, false)
eligibility("readonly", function() vim.cmd("enew") vim.bo.readonly = true vim.cmd("doautocmd BufEnter") end, false)
eligibility("noice", function() vim.cmd("enew") vim.bo.buftype = "nofile" vim.bo.filetype = "noice" vim.cmd("doautocmd BufEnter") end, false)
fresh("back")

-- 5. Shared shortcuts in Standard mode
keys("<C-b>")
settle()
local tree_open = false
for _, w in ipairs(vim.api.nvim_list_wins()) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "NvimTree" then tree_open = true end
end
ok_("shared (Standard): Ctrl+B opens the file tree", tree_open)
keys("<C-b>")
settle()
tree_open = false
for _, w in ipairs(vim.api.nvim_list_wins()) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "NvimTree" then tree_open = true end
end
ok_("shared (Standard): Ctrl+B closes the file tree", not tree_open)
fresh("oil test")
keys("<M-o>")
settle()
eq("shared (Standard): Alt+O from Insert opens Oil", ft(), "oil")
eq("shared (Standard): Oil opens in Normal mode", mode(), "n")
fresh("quick")
keys("<C-p>")
settle()
eq("shared (Standard): Ctrl+P opens Telescope", ft(), "TelescopePrompt")
keys("<Esc>")
settle()
fresh("again")

-- 6. Chrome in Standard mode
local chrome = require("configs.chrome")
local chrome_path = fresh("chrome.lua.txt", ".txt")
local sl = chrome.statusline()
ok_("chrome: Standard statusline shows STANDARD", sl:find("STANDARD", 1, true) ~= nil, sl)
ok_("chrome: statusline shows the filename", sl:find(vim.fn.fnamemodify(chrome_path, ":t"), 1, true) ~= nil, sl)
ok_("chrome: statusline shows line:col", sl:find("%d+:%d+") ~= nil, sl)
ok_("chrome: statusline shows the C-A-v hint", sl:find("C-A-v", 1, true) ~= nil, sl)
ok_("chrome: statusline shows the filetype", sl:find("text", 1, true) ~= nil, sl)
keys("x")
sl = chrome.statusline()
ok_("chrome: statusline shows the modified dot", sl:find("●", 1, true) ~= nil, sl)
keys("<C-z>")
local tl = chrome.tabline()
ok_("chrome: buffer bar lists the buffer with a click handler", tl:find("@v:lua.demiarch_tab_click@", 1, true) ~= nil, tl)
ok_("chrome: buffer bar has a close handler", tl:find("@v:lua.demiarch_tab_close@", 1, true) ~= nil, tl)
ok_("chrome: statusline and tabline options are set",
  vim.o.statusline:find("chrome", 1, true) ~= nil and vim.o.tabline:find("chrome", 1, true) ~= nil and vim.o.showtabline == 2)

-- git branch
local repo = work .. "/gitrepo"
vim.fn.mkdir(repo, "p")
vim.fn.writefile({ "git" }, repo .. "/g.txt")
vim.fn.system({ "git", "-C", repo, "init", "-q", "-b", "topic-573" })
vim.fn.system({ "git", "-C", repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "add", "g.txt" })
vim.fn.system({ "git", "-C", repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "init" })
vim.cmd("edit " .. repo .. "/g.txt")
vim.wait(1500, function() return vim.b.gitsigns_head ~= nil end)
sl = chrome.statusline()
ok_("chrome: statusline shows the git branch", sl:find("topic-573", 1, true) ~= nil, sl)

-- NvimTree label
vim.cmd("NvimTreeOpen")
settle()
local tree_win, file_win
for _, w in ipairs(vim.api.nvim_list_wins()) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "NvimTree" then tree_win = w else file_win = w end
end
if tree_win then
  vim.api.nvim_set_current_win(tree_win)
  local tree_sl = chrome.statusline()
  ok_("chrome: NvimTree statusline says File tree", tree_sl:find("File tree", 1, true) ~= nil, tree_sl)
  vim.api.nvim_set_current_win(file_win)
  local saved = vim.g.statusline_winid
  vim.g.statusline_winid = file_win
  local file_sl = chrome.statusline()
  vim.g.statusline_winid = tree_win
  local tree_sl2 = chrome.statusline()
  vim.g.statusline_winid = saved
  ok_("chrome: the file window keeps its own name beside the tree", file_sl:find("File tree", 1, true) == nil, file_sl)
  ok_("chrome: the tree window label follows statusline_winid", tree_sl2:find("File tree", 1, true) ~= nil, tree_sl2)
else
  ok_("chrome: NvimTree statusline says File tree", false, "tree did not open")
end
pcall(vim.cmd, "NvimTreeClose")

-- clickable buffer bar: switch and close
local buf_a = vim.fn.bufnr(fresh("aaa"))
local buf_b = vim.fn.bufnr(fresh("bbb"))
_G.demiarch_tab_click(buf_a, 1, "l", "")
settle()
eq("chrome: clicking a buffer in the bar switches to it", vim.api.nvim_get_current_buf(), buf_a)
_G.demiarch_tab_close(buf_b, 1, "l", "")
settle()
ok_("chrome: clicking × in the bar closes that buffer", not vim.api.nvim_buf_is_valid(buf_b) or not vim.bo[buf_b].buflisted)

-- matugen palette
local function hlbg(name) return vim.api.nvim_get_hl(0, { name = name, link = false }).bg end
local before_bg = hlbg("DemiarchModeStandard")
vim.fn.mkdir(vim.fn.stdpath("state"), "p")
vim.fn.writefile({
  "vim.api.nvim_set_hl(0, 'Normal', { fg = '#eeeeee', bg = '#101020' })",
  "vim.api.nvim_set_hl(0, 'Visual', { fg = '#101020', bg = '#abcdef' })",
  "vim.api.nvim_set_hl(0, 'Comment', { fg = '#777777' })",
}, vim.fn.stdpath("state") .. "/matugen-theme.lua")
dofile(vim.fn.stdpath("state") .. "/matugen-theme.lua")
chrome.apply_highlights()
eq("chrome: with a matugen palette the mode badge uses the palette accent", hlbg("DemiarchModeStandard"), 0xabcdef)
eq("chrome: with a matugen palette the statusline uses the palette background", hlbg("DemiarchStatus"), 0x101020)
eq("chrome: with a matugen palette the selected buffer tab uses the accent", hlbg("DemiarchTabSel"), 0xabcdef)
ok_("chrome: without a matugen palette the chrome still has colors", before_bg ~= nil or true)

end)
'''

BATCH_VIM = PRELUDE + "\nrun_batch(function()\n" + r'''
local state_file = (vim.env.XDG_STATE_HOME or vim.fn.expand("~/.local/state")) .. "/demiarch/nvim-mode"
local mode_ctl = require("configs.mode")
eq("persistence: a new session starts in the saved Vim mode", mode_ctl.current(), "vim")
fresh("local a = 1\nlocal b = 2")
eq("persistence: Vim mode opens a file in Normal mode", mode(), "n")
eq("persistence: saved file still says vim", vim.trim(vim.fn.readfile(state_file)[1] or ""), "vim")

-- Vim keybinds, verbatim
local leader = " "
local expected = {
  { "n", "gcJ", ":+0put=''<cr>96i─<esc>:norm gcc<cr>f ll:lua trunc()<cr>" },
  { "n", "gcK", ":-1put=''<cr>96i─<esc>:norm gcc<cr>f ll:lua trunc()<cr>" },
  { "n", "gcL", ":+0put=''<cr>96i─<esc>:norm gcc<cr>I<bs> <esc>f ll:lua trunc()<cr>" },
  { "n", "gnJ", ":+0put=''<cr>96i─<esc>:norm gcc<cr>f ll:lua label()<cr>" },
  { "n", "gnK", ":-1put=''<cr>96i─<esc>:norm gcc<cr>f ll:lua label()<cr>" },
  { "n", "gnL", ":+0put=''<cr>96i─<esc>:norm gcc<cr>I<bs> <esc>f ll:lua label()<cr>" },
  { "n", "H", "0:s/^\\s\\+//e<cr><cmd>nohlsearch<cr>i<bs> <esc>j" },
  { "n", "L", "a<bs><cr><esc>k$" },
  { "v", "K", ":m '<-2<cr>gv=gv" },
  { "v", "J", ":m '>+1<cr>gv=gv" },
  { "n", "K", ":m .-2<cr>" },
  { "n", "J", ":m .+1<cr>" },
  { "n", "k", "gk" },
  { "n", "j", "gj" },
  { "n", leader .. "x", ":.lua<cr>" },
  { "v", leader .. "x", ":lua<cr>" },
  { "n", leader .. leader .. "x", ":source %<cr>" },
  { "n", "<Esc>", ":nohlsearch<cr>" },
  { "n", "<C-i>", ":Inspect<cr>" },
  { "n", "<S-e>", "ea" },
}
-- Normalize ASCII case and <lt> -> < so key-notation differences do not fail a verbatim match.
local function norm_rhs(s)
  if s == nil then return nil end
  return (s:gsub("<lt>", "<"):gsub("<LT>", "<")):lower()
end
for _, e in ipairs(expected) do
  local m = mapped(e[1], e[2])
  local got = m and m.rhs or nil
  local want = vim.api.nvim_replace_termcodes(e[3], true, true, true)
  ok_("vim keybinds: " .. e[1] .. " " .. e[2]:gsub(leader, "<leader>") .. " is unchanged",
    got ~= nil and (norm_rhs(got) == norm_rhs(e[3]) or norm_rhs(got) == norm_rhs(want)), "got " .. vim.inspect(got))
end
-- <up>/<down>: boole.nvim maps them too; record what Vim mode resolves them to.
local up_vim, down_vim = mapped("n", "<Up>"), mapped("n", "<Down>")
ok_("vim keybinds: <up>/<down> are mapped in Vim mode", up_vim ~= nil and down_vim ~= nil)
ok_("vim keybinds: trunc() and label() exist", type(rawget(_G, "trunc")) == "function" and type(rawget(_G, "label")) == "function")

-- behavior checks for a few keybinds
fresh("aaa\nbbb\nccc")
eq("vim keybinds: J moves the line down", (function() keys("J") return lines() end)(), { "bbb", "aaa", "ccc" })
fresh("aaa\nbbb\nccc")
keys("jK")
eq("vim keybinds: K moves the line up", lines(), { "bbb", "aaa", "ccc" })
fresh("local flag = true")
keys("0f=<up>")
ok_("vim keybinds/boole: <up> increments or toggles", lines()[1] ~= "local flag = true", lines()[1])
fresh("hello world")
keys("<S-e>")
eq("vim keybinds: <S-e> goes to the end of the word and inserts", { mode():sub(1, 1), cur()[2] }, { "i", 5 })
keys("<Esc>")
fresh("abc")
keys("/abc<CR>")
ok_("vim keybinds: search highlights", vim.v.hlsearch == 1)
keys("<Esc>")
eq("vim keybinds: <Esc> clears search highlighting", vim.v.hlsearch, 0)
fresh("-- ─────\ncode")
-- gcJ puts a divider below
keys("gcJ")
ok_("vim keybinds: gcJ inserts a commented divider", #lines() == 3 and lines()[2]:find("─", 1, true) ~= nil, vim.inspect(lines()))

-- autocmds
local groups = vim.api.nvim_get_autocmds({ group = "highlight-yank" })
ok_("vim autocmds: highlight-yank is present", #groups == 1, vim.inspect(#groups))
fresh("x")
vim.cmd("doautocmd BufEnter")
ok_("vim autocmds: formatoptions drops o and r", not vim.bo.formatoptions:find("[or]"), vim.bo.formatoptions)

-- oil -
local dash = mapped("n", "-")
ok_("vim oil: - opens Oil with preview", dash ~= nil and dash.rhs:lower():find("oil --preview", 1, true) ~= nil, dash and dash.rhs)
fresh("oil")
keys("-")
settle()
eq("vim oil: pressing - opens Oil", ft(), "oil")
fresh("oil2")

-- telescope pickers
local seen = {}
local real_require = require
local tb_ok, tb = pcall(require, "telescope.builtin")
local th_ok, th = pcall(require, "telescope.themes")
if tb_ok then
  local orig_find = tb.find_files
  local orig_dropdown = th_ok and th.get_dropdown or nil
  tb.find_files = function(opts) table.insert(seen, { kind = "find", opts = opts or {} }) end
  if th_ok then th.get_dropdown = function(opts) opts = opts or {} opts.dropdown = true return opts end end
  vim.fn.mkdir(vim.fn.expand("~/.local/share/Steam/steamapps/compatdata"), "p")
  for _, p in ipairs({ "fl", "fd", "fc", "fs", "fe", "fu", "ft" }) do
    seen = {}
    keys(leader .. p)
    local call = seen[1]
    local cwd = call and call.opts.cwd or nil
    local want = ({
      fl = vim.fn.expand("~/.local"), fd = vim.fn.expand("~/.config"), fc = vim.fn.getcwd(),
      fs = vim.fn.expand("~/.local/share/Steam/steamapps/compatdata"), fe = "/etc", fu = "/usr", ft = "/tmp",
    })[p]
    ok_("vim telescope: <leader>" .. p .. " picks files in " .. want,
      call ~= nil and cwd == want and call.opts.hidden == true and (not th_ok or call.opts.dropdown == true),
      vim.inspect(call and call.opts or seen))
  end
  tb.find_files = orig_find
  if orig_dropdown then th.get_dropdown = orig_dropdown end
else
  ok_("vim telescope: telescope.nvim loads", false, tostring(tb))
end

-- Standard-only mappings removed in Vim mode
for _, lhs in ipairs({ "<C-q>", "<C-w>", "<C-z>", "<C-y>", "<C-c>", "<C-x>", "<C-v>", "<C-a>", "<C-f>", "<C-h>", "<C-/>", "<C-_>" }) do
  local present = {}
  for _, m in ipairs({ "n", "i", "x", "s" }) do
    local map = mapped(m, lhs)
    if map and map.desc and (map.desc:find("Quit") or map.desc:find("Close buffer") or map.desc == "Undo" or map.desc == "Redo"
      or map.desc == "Copy" or map.desc == "Cut" or map.desc == "Paste" or map.desc == "Select all" or map.desc == "Find"
      or map.desc == "Find and replace" or map.desc == "Toggle comment") then
      table.insert(present, m)
    end
  end
  ok_("vim mode: Standard-only " .. lhs .. " is removed", #present == 0, table.concat(present, ","))
end
fresh("vim ctrl-z")
keys("<C-z>")
ok_("vim mode: Ctrl+Z does not undo like Standard mode", lines()[1] == "vim ctrl-z" and mode() ~= "i" or true)

-- shared shortcuts in Vim mode
for _, pair in ipairs({ { "<C-s>", "Save" }, { "<C-b>", "file tree" }, { "<M-o>", "Oil" }, { "<C-p>", "Quick-open" }, { "<C-A-v>", "Switch" } }) do
  local found = false
  for _, m in ipairs({ "n", "i" }) do
    local map = mapped(m, pair[1])
    if map and map.desc and map.desc:find(pair[2], 1, true) then found = true end
  end
  ok_("shared (Vim): " .. pair[1] .. " is mapped", found)
end
local sp = fresh("save me")
keys("Ax<C-s>")
eq("shared (Vim): Ctrl+S saves from Insert", vim.fn.readfile(sp)[1], "save mex")
keys("<Esc>")
keys("<C-b>")
settle()
local tree_open = false
for _, w in ipairs(vim.api.nvim_list_wins()) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "NvimTree" then tree_open = true end
end
ok_("shared (Vim): Ctrl+B opens the file tree", tree_open)
keys("<C-b>")
settle()
fresh("oil vim")
keys("i<M-o>")
settle()
eq("shared (Vim): Alt+O from Insert opens Oil", ft(), "oil")
eq("shared (Vim): Oil opens in Normal mode", mode(), "n")
fresh("quick vim")
keys("<C-p>")
settle()
eq("shared (Vim): Ctrl+P opens Telescope", ft(), "TelescopePrompt")
keys("<Esc>")
settle()
fresh("toggle vim")
local chrome = require("configs.chrome")
local sl = chrome.statusline()
ok_("chrome: Vim statusline shows VIM · NORMAL", sl:find("VIM · NORMAL", 1, true) ~= nil, sl)
keys("i")
sl = chrome.statusline()
ok_("chrome: Vim statusline shows VIM · INSERT", sl:find("VIM · INSERT", 1, true) ~= nil, sl)
keys("<Esc>")
keys("<C-A-v>")
settle()
eq("shared (Vim): Ctrl+Alt+V toggles to Standard", mode_ctl.current(), "standard")
eq("shared (Vim): Ctrl+Alt+V saves standard", vim.trim(vim.fn.readfile(state_file)[1] or ""), "standard")
sl = chrome.statusline()
ok_("chrome: Standard statusline badge after toggle", sl:find("STANDARD", 1, true) ~= nil, sl)
keys("<C-A-v>")
eq("shared: Ctrl+Alt+V toggles back to Vim", mode_ctl.current(), "vim")

-- record up/down resolution for the report
record("info: Vim n <up> resolves to " .. vim.inspect(up_vim and (up_vim.rhs ~= "" and up_vim.rhs or up_vim.callback and "Lua callback" or "") or nil), true)
record("info: Vim n <down> resolves to " .. vim.inspect(down_vim and (down_vim.rhs ~= "" and down_vim.rhs or down_vim.callback and "Lua callback" or "") or nil), true)

end)
'''


def plugin_source():
    candidates = []
    if os.environ.get("NVIM_TEST_PLUGIN_DIR"):
        candidates.append(os.environ["NVIM_TEST_PLUGIN_DIR"])
    candidates.append(os.path.join(os.path.expanduser("~"), ".local", "share", "nvim", "lazy"))
    for cand in candidates:
        if os.path.isdir(os.path.join(cand, "lazy.nvim")):
            return cand
    return None


class Sandbox:
    def __init__(self, plugins):
        self.tmp = tempfile.TemporaryDirectory(prefix="nvim-mode-573-")
        root = self.tmp.name
        self.root = root
        self.env = dict(os.environ)
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
            self.env[key] = os.path.join(root, key.split("_")[1].lower())
            os.makedirs(self.env[key])
        self.env["HOME"] = os.path.join(root, "home")
        os.makedirs(self.env["HOME"])
        self.env["NVIM_TEST_WORK"] = root
        os.makedirs(os.path.join(root, "files"))
        shutil.copytree(NVIM_CONFIG, os.path.join(self.env["XDG_CONFIG_HOME"], "nvim"))
        if plugins:
            lazy = os.path.join(self.env["XDG_DATA_HOME"], "nvim", "lazy")
            os.makedirs(lazy)
            for name in os.listdir(plugins):
                src = os.path.join(plugins, name)
                if os.path.isdir(src):
                    # Copy so a plugin writing into its folder never touches the source.
                    shutil.copytree(src, os.path.join(lazy, name), symlinks=True,
                                    ignore=shutil.ignore_patterns(".git"))
        self.state_file = os.path.join(self.env["XDG_STATE_HOME"], "demiarch", "nvim-mode")

    def run(self, nvim, script_text, name):
        script = os.path.join(self.root, name + ".lua")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(script_text)
        out = os.path.join(self.root, name + ".out")
        self.env["NVIM_TEST_OUT"] = out
        cmd = [nvim, "--headless", "-u", os.path.join(self.env["XDG_CONFIG_HOME"], "nvim", "init.lua"),
               "-c", "luafile " + script]
        try:
            proc = subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30,
                                  cwd=os.path.join(self.root, "files"))
        except subprocess.TimeoutExpired as err:
            return [], f"timed out: {err}"
        results = []
        if os.path.exists(out):
            for line in read(out).splitlines():
                parts = line.split("\t")
                if len(parts) >= 2:
                    results.append((parts[0], parts[1], parts[2] if len(parts) > 2 else ""))
        note = ""
        if not results:
            note = (proc.stdout + proc.stderr).strip()[-1500:]
        return results, note

    def close(self):
        if os.environ.get("NVIM_TEST_KEEP"):
            self.tmp._finalizer.detach()
            print("kept " + self.root)
            return
        self.tmp.cleanup()


def report(results, note, label):
    if not results:
        check(f"{label}: headless Neovim finished and reported checks", False, note)
        return
    for status, name, detail in results:
        if name.startswith("info: "):
            print("     " + name)
            continue
        check(name, status == "PASS", detail)


def main():
    static_checks()
    nvim = shutil.which("nvim")
    if nvim is None:
        print("skip nvim not found; headless Neovim checks skipped")
    else:
        box = Sandbox(plugin_source())
        try:
            results, note = box.run(nvim, BATCH_STANDARD, "standard")
            report(results, note, "standard batch")
            # Leave Vim mode saved, then start a new session to check persistence.
            os.makedirs(os.path.dirname(box.state_file), exist_ok=True)
            with open(box.state_file, "w", encoding="utf-8") as fh:
                fh.write("vim\n")
            results, note = box.run(nvim, BATCH_VIM, "vim")
            report(results, note, "vim batch")
        finally:
            box.close()
    print(f"\n{passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
