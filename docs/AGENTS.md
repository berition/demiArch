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
- `demiarch mcp`: start the settings MCP server over stdio. Local agents can start it with
  command `demiarch` and the argument `mcp`. It requires the `python-mcp` package.

- `demiarch mcp` cannot change `input:scroll_method` or `input:touchpad:tap_button_map` while they have their empty default values.

```json
{"mcpServers": {"demiarch-settings": {"command": "demiarch", "args": ["mcp"]}}}
```

## Updates

- `demiarch update --dry-run`: show what an update would do.
- `demiarch update`: update demiArch and system packages, then reapply the desktop.
- `demiarch converge`: make the system match the installed toolbox.

## Documentation and issues

- Documentation: https://github.com/berition/demiArch/tree/main/docs
- Wiki: https://psyberition.dev/dA/wiki/
- Issues: https://github.com/berition/demiArch/issues

Before posting an issue, remove hostnames, usernames, IP or MAC addresses, emails and secrets.
