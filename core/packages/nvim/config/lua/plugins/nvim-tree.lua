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
  end,
-- ─────────────────────────────────────────────────────────────────────────────────────────────
} return { -- commands
  R, dependencies = D, cmd = { "NvimTreeToggle", "NvimTreeOpen", "NvimTreeClose", "NvimTreeFocus" },
  opts = O, config = function()
    -- nvim-tree draws icons through nvim-web-devicons; mini.icons (already bundled) can stand in.
    pcall(function() require("mini.icons").mock_nvim_web_devicons() end)
    require(M).setup(C)
end } -- ───────────────────────────────────────────────────────────────────────────────────────
