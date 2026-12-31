# Displays

Native GTK3 multi-monitor settings app and command-line tool for Hyprland.

Open **Settings → Displays** from the `dA` button or with `Super+Ctrl+Space`, or run
`~/.config/hypr/display.sh`.

## Capabilities

- **2D arrangement canvas:** Drag monitors into place with edge and center
  snapping, dashed alignment guides, arrow-key nudging, overlap highlighting,
  and a **Normalize** action to shift the layout to `0x0`.
- **Identify overlays:** Click **Identify** (or run `display.sh identify`) to
  show temporary numbered badges on each active monitor.
- **Per-monitor controls:** Enable/disable outputs, resolution, refresh rate,
  integer and fractional scaling (`1`–`3` or `auto`), rotation/flip
  (`0`–`7`), extended vs mirrored mode, adaptive sync (VRR: off, on,
  fullscreen only), bit depth (8-bit / 10-bit), color management / HDR presets,
  and primary monitor selection.
- **Safe apply with revert timer:** Live changes start a 15-second countdown
  (**Keep changes** / **Revert**) in its own confirmation popup. Closing the popup
  or pressing Escape reverts, and unconfirmed changes roll back automatically.
- **Saved hotplug profiles:** Save layouts keyed by the connected monitor
  hardware set (EDID make, model, and serial) and auto-apply them when monitors
  are plugged in or unplugged.

## SDR content in HDR

When **Color / HDR** is set to **HDR** or **HDR (EDID)**, Displays shows two sliders:
**SDR brightness** (0.5 to 3.0, default 1.2) and **SDR saturation** (0.0 to 2.0,
default 1.0). These adjust normal desktop content while HDR is on. Click **Apply**
to preview the change.

If a monitor was already using HDR before these controls were added, open Displays
and click **Apply** to save the new defaults.

From the command line:

```sh
~/.config/hypr/display.sh set DP-1 --hdr on --sdr-brightness 1.2 --sdr-saturation 1.0 --sdr-eotf gamma22
```

`--sdr-eotf` accepts `gamma22` (default), `gamma22force`, `srgb`, `auto` and
`default`. Hyprland's minimum and maximum SDR luminance settings default to 0.2 and
80. None of these options are saved for non-HDR modes.

## Automatic HDR

Automatic HDR switching for fullscreen apps is off by default. The **Automatic HDR**
switch under **All displays** in the Displays panel saves the choice in the same
store as the other Hyprland settings and reloads Hyprland immediately.
**Default** restores the shipped value (off). This setting is global and is separate
from each monitor's **Color / HDR** setting.

```sh
~/.config/hypr/hyprland-settings.py get render:cm_auto_hdr
~/.config/hypr/hyprland-settings.py set render:cm_auto_hdr 1   # enable automatic HDR
~/.config/hypr/hyprland-settings.py set render:cm_auto_hdr 0   # disable automatic HDR
~/.config/hypr/hyprland-settings.py reset render:cm_auto_hdr   # restore the default (off)
```

Values: `0` disables automatic HDR, `1` enables HDR, and `2` enables HDR using the
display's EDID.

## Command-line interface

All commands are available through `~/.config/hypr/display.sh` (or
`~/.config/hypr/displays.py`):

```bash
# Inspect current monitors, hardware-set ID, matched profile, config path, and last action
~/.config/hypr/display.sh status
~/.config/hypr/display.sh status --json
~/.config/hypr/display.sh last

# Query available modes
~/.config/hypr/display.sh list
~/.config/hypr/display.sh resolutions DP-1
~/.config/hypr/display.sh rates DP-1 3840x2160

# Preview changes without applying or writing config
~/.config/hypr/display.sh set DP-1 --mode 3840x2160@120.00 --scale 1.5 --vrr 1 --dry-run

# Apply per-monitor settings
~/.config/hypr/display.sh set DP-1 --resolution 3840x2160 --rate 120 --scale 1.5 --vrr fullscreen --hdr on --primary
~/.config/hypr/display.sh set HDMI-A-1 --position 2560x0 --transform 1
~/.config/hypr/display.sh disable HDMI-A-1
~/.config/hypr/display.sh enable HDMI-A-1
~/.config/hypr/display.sh mirror HDMI-A-1 DP-1
~/.config/hypr/display.sh extend HDMI-A-1
~/.config/hypr/display.sh arrange DP-1=0x0 HDMI-A-1=2560x0 --normalize

# Identify monitors on screen (or inspect the overlay plan)
~/.config/hypr/display.sh identify --seconds 3
~/.config/hypr/display.sh identify --dry-run

# Hardware-set hotplug profiles
~/.config/hypr/display.sh profiles save "Desk Dual"
~/.config/hypr/display.sh profiles list --json
~/.config/hypr/display.sh profiles match
~/.config/hypr/display.sh profiles apply "Desk Dual"
~/.config/hypr/display.sh profiles delete "Desk Dual"
~/.config/hypr/display.sh hotplug apply --dry-run

# Reset saved overrides back to hardware.lua defaults
~/.config/hypr/display.sh reset DP-1 --no-confirm
~/.config/hypr/display.sh reset --no-confirm
```

## Config and state files

### `~/.config/hypr/display.lua`

Loaded by `hyprland.lua` right after `hardware.lua`, so saved choices win
over auto-detected defaults and survive updates.

```lua
-- Saved by Displays (display.sh / displays.py). Loaded by hyprland.lua right after
-- hardware.lua, so these win over the auto-detected settings. Delete this file, or use
-- Reset in Displays, to go back to hardware.lua.
-- primary: DP-1

hl.monitor({ output = "DP-1", mode = "3840x2160@120.00", position = "0x0", scale = 1.5, transform = 0, vrr = 2, bitdepth = 10, cm = "hdr", sdr_eotf = "gamma22", sdrbrightness = 1.2, sdrsaturation = 1, sdr_min_luminance = 0.2, sdr_max_luminance = 80 })
hl.monitor({ output = "HDMI-A-1", mode = "2560x1440@144.00", position = "2560x0", scale = 1, transform = 0 })
```

### `~/.config/demiarch/display-profiles.json`

Stores saved per-hardware-set profiles keyed by the sorted EDID hardware tokens
(`make|model|serial`, falling back to description or connector name):

```json
{
  "version": 1,
  "profiles": [
    {
      "id": "a1b2c3d4e5f6",
      "name": "Desk Dual",
      "hardware_set": ["Dell Inc.|U2723QE|ABC123", "LG Electronics|27GL850|XYZ789"],
      "primary": "DP-1",
      "monitors": {
        "DP-1": { "name": "DP-1", "disabled": false, "mode": "3840x2160@120.00", "x": 0, "y": 0, "scale": 1.5, "transform": 0, "mirror": null, "vrr": 2, "bitdepth": 10, "cm": "hdr" }
      },
      "updated_at": "2026-12-25T10:00:00Z"
    }
  ]
}
```

### `~/.local/state/demiarch/displays-last`

Single-line UTC timestamp and summary of the most recent applied, reverted, or
profile action (shown by `display.sh last` and `display.sh status`).
