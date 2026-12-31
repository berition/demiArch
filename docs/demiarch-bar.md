# demiarch-bar

Native GTK3 + `gtk-layer-shell` desktop bar for Hyprland (`demiarch-bar.py`, controlled via `~/.config/hypr/bar.sh`).

## Layout and visuals

Six edge-anchored pills sit flush against the screen edges at a fixed `44px` bar height (exclusive zone):

- **Top-left:** Settings button (`dA`), active window title, and global app menu slots (`0..7`). `Super+Ctrl+Space` and the **Settings** entry in the app launcher also open Settings in both modes.
- **Top-center:** Split date and 24-hour time cards; clicking either opens `calendar-panel.py`.
- **Top-right:** Power button.
- **Bottom-left:** Apps button.
- **Bottom-center:** Persistent workspaces `1..N` (from `~/.config/demiarch/startup.json`, default `5`) with inline taskbar cards sorted spatially by Hyprland window geometry (`at: [x, y]`, left-to-right then top-to-bottom), smooth open/close/reorder transitions, Chrome-style drag-and-drop to reorder/swap or move windows across workspaces, and expanding upward hover previews inside transparent click-through headroom.
- **Bottom-right:** System tray (`StatusNotifierItem` + `libdbusmenu-gtk3`), Floating/Tiling mode toggle, update badge, audio, network, Bluetooth, and notifications.

Pills are drawn with Hyprland's corner rounding exponent (`rounding = 7`, `rounding_power = 10.0` by default, read from Hyprland unless `bar.json` overrides them). Hyprland scales the radius by `rounding_power / 2`, so the corners use a 35px superellipse radius and stay visibly rounded, a matugen gradient border with animated `borderangle` rotation, and an outer ring in `rgba(0, 0, 0, 0.933)`, matching the `borders-plus-plus` frame. The border and the outer ring are each as wide as Hyprland's `general:border_size` (`3` by default), so bar borders match window borders; `border_size = 0` draws no border or ring. The bar picks up a changed `border_size` when Hyprland reloads its config, and values above `8` are drawn as `8px`. A `border_size` in `bar.json` overrides Hyprland only when it was set with `demiarch-bar set border_size` or edited to a value other than `3`. Inactive pills use the `on_primary` to `on_tertiary` gradient; the active workspace pill uses `primary` to `tertiary`. Each workspace in the bottom centre is its own pill: inactive pills sit `4px` lower with `3px` grouped corners facing a neighbour, and the active one rises to the full bar height with `7px` top corners.

## Bar settings

Open **Settings → Bar** to show or hide the top and bottom bars, turn on auto-hide, change
the size and borders, and set up taskbar previews and dragging. Changes apply immediately.
**Follow dragged window**, which switches to the workspace where you drop a dragged window,
is in this panel. **Reset to defaults** restores all bar settings to their defaults.

**Flush edges**, under Borders and corners, is a border style. When it is on, the corners
that touch the screen edge stay square and the borders on those edges are hidden. Turning it
off rounds every corner and draws the border on every side. It does not move the bars.

The panel shows the border size and corner rounding the bar is using, including values that
come from Hyprland. Opening the panel does not save those values as bar overrides.

The panel reads and writes through the commands below, which are also available in a terminal.

## CLI commands

All commands work through `~/.config/hypr/bar.sh` or `~/.config/hypr/demiarch-bar.py`:

```bash
# Lifecycle and visibility
~/.config/hypr/bar.sh start
~/.config/hypr/bar.sh toggle
~/.config/hypr/bar.sh show
~/.config/hypr/bar.sh hide
~/.config/hypr/bar.sh reload             # in-place palette & settings reload (SIGUSR2)
~/.config/hypr/bar.sh restart            # full stop/start with fade animation

# Inspect state and last action
~/.config/hypr/bar.sh status
~/.config/hypr/bar.sh status --json
~/.config/hypr/bar.sh last

# Open the settings panel
~/.config/hypr/bar.sh settings
~/.config/hypr/bar.sh settings --dump     # print current settings as JSON

# Read and update settings without hand-editing config files
~/.config/hypr/bar.sh get
~/.config/hypr/bar.sh get auto_hide
~/.config/hypr/bar.sh set bar_height 44 --dry-run
~/.config/hypr/bar.sh set hover_previews false

# Windows-style auto-hide (off by default)
~/.config/hypr/bar.sh auto-hide status
~/.config/hypr/bar.sh auto-hide on
~/.config/hypr/bar.sh auto-hide off --dry-run
~/.config/hypr/bar.sh set auto_hide true

# Query taskbar pill screen geometry (for minimize animations)
~/.config/hypr/bar.sh geometry --json
~/.config/hypr/bar.sh geometry --address 0x1234 --json
~/.config/hypr/bar.sh geometry --workspace 1 --json

# Reset settings to defaults
~/.config/hypr/bar.sh reset --dry-run
```

## Config and state files

### `~/.config/demiarch/bar.json`

Stores bar settings. Missing keys fall back to defaults (including `auto_hide: false`).

```json
{
  "version": 1,
  "bar_height": 44,
  "visible": true,
  "show_top": true,
  "show_bottom": true,
  "edge_flush": true,
  "rounding": 7.0,
  "rounding_power": 10.0,
  "border_size": 3.0,
  "outer_border_ring": true,
  "animate_border_angle": true,
  "hover_previews": true,
  "preview_headroom": 196,
  "spatial_taskbar_order": true,
  "chrome_dnd": true,
  "follow_dragged_window": "never",
  "auto_hide": false
}
```

## Follow dragged window

Follow dragged window controls what happens after dragging a taskbar window to another
workspace: never (default) stays on the current workspace, empty follows only when the
original workspace is left empty, and always follows every move. Change it with
~/.config/hypr/bar.sh set follow_dragged_window empty. Existing saved choices are kept.

## Auto-hide

`auto_hide` is off by default. When it is on, the top and bottom bars slide off their screen
edge after a short idle delay and fade out, and the bar reserves no exclusive zone, so windows
can use the full monitor. A thin invisible strip at that edge reveals the bar when the pointer
reaches it. The bar stays revealed while the pointer is over it or its hover preview, while a
bar menu, launcher, calendar, updater, or panel is open, and while a taskbar drag is active.
Re-entering cancels a pending hide. Top and bottom edges hide and reveal independently, except
that an open bar panel keeps both revealed.

A legacy `bar.json` that still has `oled.enabled: true` is migrated to `auto_hide: true`, and
`oled.enabled: false` becomes `auto_hide: false`. The stale `oled` section is removed when the
config is next read. If `auto_hide` is already set, it wins and `oled` is dropped.

### `~/.config/waybar/colors.css`

Active matugen palette shared by `demiarch-bar` and the GTK3 corner panels. Sending `SIGUSR2` (or running `bar.sh reload`) reloads colors in-place without restarting the bar.

### `~/.local/state/demiarch/bar-last`

Single-line UTC timestamp and summary of the most recent bar action (shown by `bar.sh last` and `bar.sh status`).

### `$XDG_RUNTIME_DIR/demiarch-bar/geometry.json`

Live screen coordinates (`x`, `y`, `width`, `height`, `monitor`, `workspace`) of taskbar window cards and workspace pills, readable directly or via `bar.sh geometry --json`.
