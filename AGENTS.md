# AGENTS.md

## Repository

demiArch is an Arch Linux distribution with a Hyprland desktop, with Floating and Tiling modes.

- `core/`: the toolbox installed to `/usr/local/lib/demiarch`. The CLI is `core/bin/demiarch`;
  its commands are in `core/tools/`, shared functions in `core/lib/`, package modules in
  `core/packages/` and desktop files in `core/desktops/`.
- `core/desktops/shared/hypr/`: shared Hyprland configuration, the bar and Settings.
- `core/desktops/shared/settings-apps/`: the registry of settings apps.
- `core/tests/`: offline tests.
- `iso/`: installer image build and overlay.
- `docs/`, `wiki/`: documentation.
- `docs/AGENTS.md`: the guide installed on demiArch systems as
  `/usr/share/doc/demiarch/AGENTS.md`.

## Development

- Target pull requests at `staging`.
- Run `core/tests/run-all.sh` for the offline tests, or
  `core/tests/run-all.sh --filter PATTERN` for selected tests. Register new standalone tests
  in `core/tests/run-all.sh` or in one of the `run-*-tests.sh` suites. Run ShellCheck for shell
  changes.
- `demiarch mcp` starts the settings MCP server over stdio
  (`core/desktops/shared/hypr/settings-mcp.py`). It uses the Settings search index and the
  existing settings backends. It is read-only by default; `demiarch mcp --allow-writes` enables
  logged settings changes and the `undo` tool. Both modes also provide the read-only tools
  `get_system_info`, `get_displays`, `get_wallpaper_theme`, `get_sound` and `get_network`
  (`core/desktops/shared/hypr/mcp_system.py`), which remove personal identifiers with
  `core/desktops/shared/hypr/mcp_redact.py`.
- Change settings through those backends and keep their validation and ownership checks.
- Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a change. Do not run installers without
  `--dry-run` except on a machine intended for installation.

## AI agents reporting bugs or testing

- Search existing issues, including resolved ones, before filing a new issue.
- File one bug per issue.
- Include the demiArch version, the Hyprland version and the desktop mode (Floating or Tiling).
- Write the reproduction steps as a numbered list.
- Put commands in code blocks.
- Attach logs as files rather than pasting them into the issue text.
- Never post hostnames, usernames, IP or MAC addresses, emails or secrets. Review logs and
  attachments and remove any such data before attaching them.
