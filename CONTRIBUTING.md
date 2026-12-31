# Contributing

Thanks for looking at demiArch. A few notes that keep the tree safe to
ship and the tests honest:

- Run the quick tests and ShellCheck before opening a change (see the
  README). They need no root and do not touch disks. Do not run
  `install.sh` or `core/install.sh` without `--dry-run` except from an
  Arch ISO you intend to wipe.
- `core/tests/fixtures/` holds synthetic example machines, not dumps of
  real hardware. Keep vendor, product, CPU and serial strings obviously
  fake. See that folder's README.
- Please do not add personal hostnames, home paths, emails, or other
  machine-identifying details.
- Pull requests merged into staging with "Closes #N" close their issues automatically.
  Start the description line, sentence or list item with the closing keyword,
  or put it at the start of the title or right after an opening parenthesis in the title.
  Use `Part of #N` to leave an issue open. To preview
  what would close:

      PR_NUMBER=123 .github/scripts/close-issues-on-staging.sh --dry-run

## AI agents reporting bugs or testing

- Search existing issues, including resolved ones, before filing a new issue.
- File one bug per issue.
- Include the demiArch version, the Hyprland version and the desktop mode (Floating or Tiling).
- Write the reproduction steps as a numbered list.
- Put commands in code blocks.
- Attach logs as files rather than pasting them into the issue text.
- On a demiArch system, an agent can use `draft_bug_report` through `demiarch mcp` to save a
  local redacted draft for the user to review and submit.
- Never post hostnames, usernames, IP or MAC addresses, emails or secrets. Review logs and
  attachments and remove any such data before attaching them.
