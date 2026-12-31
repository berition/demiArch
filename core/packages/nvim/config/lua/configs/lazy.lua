-- -- ─────────────────────────────────────────────────────────────────────────────────────────────
--   local path = vim.fn.stdpath'data'..'/lazy/lazy.nvim'
--   local repo = 'https://github.com/folke/lazy.nvim.git'
--   local opts = { 'git', 'clone', '--filter=blob', '--branch=stable', repo, path }
-- -- ─────────────────────────────────────────────────────────────────────────────────────────────
--   if (vim.uv or vim.loop).fs_stat(path)then vim.fn.system(opts)end
--   vim.opt.rtp:prepend(path) require'lazy'.setup({spec = {{import = 'plugins'},},})
-- -- ─────────────────────────────────────────────────────────────────────────────────────────────

-- Bootstrap lazy.nvim
local lazypath = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
if not (vim.uv or vim.loop).fs_stat(lazypath) then
  local lazyrepo = "https://github.com/folke/lazy.nvim.git"
  local out = vim.fn.system({ "git", "clone", "--filter=blob:none", "--branch=stable", lazyrepo, lazypath })
  if vim.v.shell_error ~= 0 then
    vim.api.nvim_echo({
      { "Failed to clone lazy.nvim:\n", "ErrorMsg" },
      { out, "WarningMsg" },
      { "\nPress any key to exit..." },
    }, true, {})
    vim.fn.getchar()
    os.exit(1)
  end
end
vim.opt.rtp:prepend(lazypath)

-- Make sure to setup `mapleader` and `maplocalleader` before
-- loading lazy.nvim so that mappings are correct.
-- This is also a good place to setup other settings (vim.opt)
vim.g.mapleader = " "
vim.g.maplocalleader = "\\"

-- Setup lazy.nvim
require("lazy").setup({
  spec = {
    -- import your plugins
    { import = "plugins" },
  },
  -- Configure any other settings here. See the documentation for more details.
  -- colorscheme that will be used when installing plugins.
  install = { colorscheme = { "habamax" } },
  -- No upstream update check: lazy-lock.json pins the plugins, and demiArch releases update them.
  checker = { enabled = false },
})
