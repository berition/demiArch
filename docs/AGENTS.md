# demiArch guide for local AI agents

demiArch is an Arch Linux distribution with a Hyprland desktop. It has Floating and Tiling
modes. `/etc/os-release` identifies the installed release; `ID` remains `arch`.

## Configuration

- `/usr/local/lib/demiarch`: the installed demiArch toolbox. Offline documentation is in
  `/usr/local/lib/demiarch/docs`.
- `/etc/demiarch/state.conf`: saved install, desktop and update channel state.
- `~/.config/hypr`: the desktop's Hyprland configuration, linked from the installed mode.
- `~/.config/demiarch`: saved settings, including `hyprland-settings.json`, `bar.json` and
  `clock.json`. Use Settings or the command-line backends to change them.
- `~/.config/hypr/settings.sh`: opens Settings. `~/.config/hypr/settings.sh list` lists the
  registered settings apps.

## Commands

- `demiarch about`: version, documentation link and this guide's location.
- `demiarch --help`: list all commands.
- `demiarch version`: toolbox version.
- `demiarch mode`: show Floating or Tiling mode.
- `demiarch clock format get --json`: show clock format settings.
- `demiarch drift`: list changes that differ from the installed release.
- `demiarch mcp`: start the settings MCP server over stdio. It is read-only by default;
  `demiarch mcp --allow-writes` enables changes. See [Settings for AI agents](#settings-for-ai-agents).

## Settings for AI agents

`demiarch mcp` starts a local server that an AI agent can use to read your Settings. It is
read-only by default: the agent can list, search and read settings, but it cannot change them.
It requires the `python-mcp` package. Add this to your agent's configuration:

```json
{"mcpServers": {"demiarch-settings": {"command": "demiarch", "args": ["mcp"]}}}
```

### Allow changes

If you want the agent to change settings, start the server with `--allow-writes`:

```json
{"mcpServers": {"demiarch-settings": {"command": "demiarch", "args": ["mcp", "--allow-writes"]}}}
```

This adds two tools:

- `set_setting` changes one setting immediately and returns a `write_id`. Passing
  `preview: true` checks the change without applying it. This server does not show a
  confirmation dialog; the built-in assistant still asks you before it changes a setting.
- `undo` restores the value from before the most recent change. Call it again to go further
  back, or pass a `write_id` to undo that specific change. It refuses if the setting has
  changed since or if that setting has a later change that has not been undone.

The server records changes and undos in `~/.local/state/demiarch/settings-mcp.log`
(or in `demiarch/settings-mcp.log` under `XDG_STATE_HOME`, if that variable is set).
This history remains after a restart.
Each entry records the time, the setting, and its old and new value. To go back to read-only
access, remove `--allow-writes` and restart the agent.

Some settings cannot be changed through this server. `demiarch mcp` also cannot change
`input:scroll_method` or `input:touchpad:tap_button_map` while they have their empty default values.

## Updates

- `demiarch update --dry-run`: show what an update would do.
- `demiarch update`: update demiArch and system packages, then reapply the desktop.
- `demiarch converge`: make the system match the installed toolbox.

## Documentation and issues

- Documentation: https://github.com/berition/demiArch/tree/main/docs
- Wiki: https://psyberition.dev/dA/wiki/
- Issues: https://github.com/berition/demiArch/issues

Before posting an issue, remove hostnames, usernames, IP or MAC addresses, emails and secrets.
