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
  `demiarch mcp --allow-writes` enables changes. See
  [Settings for AI agents](#settings-for-ai-agents).

## Settings for AI agents

`demiarch mcp` starts a local server that an AI agent can use to read your Settings. It is
read-only by default: the agent can list, search and read settings and diagnostics, but
cannot change settings. With your approval, it can also read logs or save a local bug report
draft.
It requires the `python-mcp` package. Add this to your agent's configuration:

```json
{"mcpServers": {"demiarch-settings": {"command": "demiarch", "args": ["mcp"]}}}
```

### Tools

<!-- mcp-tools-default:start -->
- Available by default and with `--allow-writes`: `list_categories`, `list_settings`,
  `search_settings`, `get_setting`, `get_system_info`, `get_displays`, `get_wallpaper_theme`,
  `get_sound`, `get_network`, `draft_bug_report`, `run_diagnostics`, `read_logs`
<!-- mcp-tools-default:end -->

<!-- mcp-tools-writes:start -->
- Only with `--allow-writes`: `set_setting`, `undo`
<!-- mcp-tools-writes:end -->

- `list_categories`: Settings categories and pages.
- `list_settings`: paged list of settings.
- `search_settings`: search settings.
- `get_setting`: read one setting.

### Read system and desktop information

These tools only read information. They are available whether or not you allow changes, and
they take no arguments:

- `get_system_info`: demiArch version and update channel, kernel, Hyprland version, session
  type, desktop mode, graphics card vendor and driver, display resolutions, locale and installed
  demiArch components.
- `get_displays`: each display's resolution, refresh rate, scale, position and rotation.
- `get_wallpaper_theme`: wallpaper rotation mode, color scheme and main theme colors.
- `get_sound`: number of sound inputs and outputs, and the default volume and mute state.
- `get_network`: connection status and Wi-Fi state.

For example, ask your agent: "Use get_system_info to show my demiArch and Hyprland versions."
If a program needed for a value is missing, the tool returns null or says the information is
unavailable. These tools use `mcp_redact.py` to remove hostnames, usernames, addresses and
hardware identifiers, and show paths in your home folder starting with `~`. Wallpaper files,
sound device names and network names are not returned.

`get_system_info` and `draft_bug_report` read the desktop mode through `desktop_mode.py`.
This is the current mode shown in Settings and by `demiarch mode`: the saved choice in
`${XDG_STATE_HOME:-~/.local/state}/demiarch/desktop-mode`, or the mode the install started with.

### Diagnostics, logs and bug reports

These tools are available whether or not you allow settings changes:

- `run_diagnostics`: read diagnostics for Hyprland configuration errors, failed services, disk
  space and video decoding. It returns 10 lines per check by default, at most 50, and writes
  nothing.
- `read_logs`: read recent logs from demiArch, Hyprland, the bar, audio, NetworkManager,
  Bluetooth or the settings change history. It asks for your approval on the desktop first. It
  returns 20 lines by default, at most 200.
- `draft_bug_report`: after you approve collection on the desktop, save a draft under
  `${XDG_STATE_HOME:-~/.local/state}/demiarch/bug-reports/drafts`. Nothing is submitted
  automatically. Review the draft and submit it yourself at
  https://github.com/berition/demiArch/issues.

Diagnostics, logs and bug report drafts use the same `mcp_redact.py` to remove hostnames,
usernames, paths under your home folder, MAC and IP addresses and serial numbers. Review a draft
before submitting it. The modules are in `/usr/local/lib/demiarch/desktops/shared/hypr/`.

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
