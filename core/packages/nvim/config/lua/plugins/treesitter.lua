-- ─────────────────────────────────────────────────────────────────────────────────────────────
-- nvim-treesitter (main branch, for current Neovim). Highlighting is Neovim's own
-- vim.treesitter.start(); parsers are installed in the background when missing and the
-- tree-sitter CLI is available, and a file without a parser simply keeps regex highlighting.
  local R = "nvim-treesitter/nvim-treesitter"
  local M = "nvim-treesitter"
-- ─────────────────────────────────────────────────────────────────────────────────────────────
  local parsers = { "lua", "vim", "vimdoc", "query", "bash", "python", "markdown", "markdown_inline",
    "json", "toml", "yaml", "css", "html", "javascript", "typescript", "c", "cpp", "rust", "go" }
-- ─────────────────────────────────────────────────────────────────────────────────────────────
return { -- commands
  R, branch = "main", lazy = false, config = function()
    local ok, ts = pcall(require, M)
    if ok and ts.setup then pcall(ts.setup, {}) end
    -- Installing needs the tree-sitter CLI; without it every start would print build errors.
    if ok and ts.install and vim.fn.executable("tree-sitter") == 1 then pcall(ts.install, parsers) end
    vim.api.nvim_create_autocmd("FileType", {
      group = vim.api.nvim_create_augroup("demiarch-treesitter", { clear = true }),
      callback = function(args)
        pcall(vim.treesitter.start, args.buf)
      end,
    })
  end } -- ───────────────────────────────────────────────────────────────────────────────────────
