-- ─────────────────────────────────────────────────────────────────────────────────────────────
  local R = "nvim-tree/nvim-tree.lua"
  local M = "nvim-tree"
-- ─────────────────────────────────────────────────────────────────────────────────────────────
  local D = { -- depens
    "nvim-mini/mini.icons",
-- ─────────────────────────────────────────────────────────────────────────────────────────────
} local O = { -- options
-- ─────────────────────────────────────────────────────────────────────────────────────────────
} local C = { -- config
  view = { width = 32 },
  renderer = { group_empty = true, icons = { show = { git = false } } },
  filters = { dotfiles = false },
  git = { enable = false },
  actions = { open_file = { quit_on_open = false } },
  on_attach = function(bufnr)
    local api = require("nvim-tree.api")
    api.config.mappings.default_on_attach(bufnr)
    -- Ctrl+B closes the tree from inside it too, in both Standard and Vim mode.
    vim.keymap.set({ "n", "i" }, "<C-b>", api.tree.close, { buffer = bufnr, silent = true, desc = "Close the file tree" })
    -- One click opens a file or folds a folder, like other editors' sidebars (the default needs two).
    vim.keymap.set("n", "<LeftRelease>", function()
      local node = api.tree.get_node_under_cursor()
      if node then api.node.open.edit() end
    end, { buffer = bufnr, silent = true, desc = "Open with one click" })
  end,
-- ─────────────────────────────────────────────────────────────────────────────────────────────
} local function open_on_start()
  -- The tree opens beside the file on every interactive start, so Ctrl+B is easy to find.
  -- It stays shut for headless runs, git commit and rebase messages, diff mode, piped input,
  -- and windows too narrow to fit it; Ctrl+B closes it.
  if #vim.api.nvim_list_uis() == 0 or vim.o.diff or vim.g.demiarch_stdin then return end
  local ft = vim.bo.filetype
  if ft == "gitcommit" or ft == "gitrebase" then return end
  if vim.o.columns < 100 then return end
  local ok, api = pcall(require, "nvim-tree.api")
  if not ok or api.tree.is_visible() then return end
  api.tree.toggle({ focus = false })
end
return { -- commands
  R, dependencies = D, cmd = { "NvimTreeToggle", "NvimTreeOpen", "NvimTreeClose", "NvimTreeFocus" },
  init = function()
    vim.api.nvim_create_autocmd("StdinReadPre", { callback = function() vim.g.demiarch_stdin = true end })
    vim.api.nvim_create_autocmd("VimEnter", { callback = function() vim.schedule(open_on_start) end })
  end,
  opts = O, config = function()
    -- nvim-tree draws icons through nvim-web-devicons; mini.icons (already bundled) can stand in.
    pcall(function() require("mini.icons").mock_nvim_web_devicons() end)
    require(M).setup(C)
end } -- ───────────────────────────────────────────────────────────────────────────────────────
