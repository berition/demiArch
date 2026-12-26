# Magic-Lamp Minimize Animation

Funnel-warp minimize and restore animation for Hyprland (`~/.config/hypr/magic-lamp.py`), integrated with `minimize.sh` and `demiarch-bar`.

> **Disabled by default in v0.1.24 'Paratus'.** Normal minimize and restore run without the funnel animation, and `minimize.sh` does not start `magic-lamp.py` at all. The animation and its code are kept intact so it can be re-enabled and fleshed out after v0.1.24.
>
> To opt in, either set `DEMIARCH_MAGIC_LAMP=1` in the session environment, or write `"enabled": true` to `~/.config/demiarch/magic-lamp.json`, for example with `~/.config/hypr/magic-lamp.py enable`. `DEMIARCH_MAGIC_LAMP=0` turns it off again even when the config enables it, and `DEMIARCH_MAGIC_LAMP_DISABLE=1` always skips it.

## How it works

- **Minimize:** Before hiding a window, `minimize.sh` captures a quick frame of the window and caches it in `$XDG_RUNTIME_DIR/demiarch/magic-lamp/frames/`. After tagging the window `demiarch-minimized`, `magic-lamp.py` reads the window's taskbar pill coordinates from `demiarch-bar`'s `geometry.json` (`$XDG_RUNTIME_DIR/demiarch-bar/geometry.json`, or `/tmp/demiarch-bar/geometry.json` when `XDG_RUNTIME_DIR` is unset) and plays a click-through `gtk-layer-shell` funnel animation pouring into that pill.
- **Restore:** Before unhiding the window, `magic-lamp.py` reverses the funnel animation out of the taskbar pill to the window's geometry using the cached frame, then `minimize.sh` reveals and focuses the live window.
- **Graceful fallback:** If disabled, if Hyprland's `animations:enabled` is off, if taskbar pill geometry is unavailable, or if frame capture fails or times out, `magic-lamp.py` exits cleanly and normal minimize/restore proceeds without delay.
- **Rapid toggles:** Starting a new animation for a window address automatically cancels any in-flight overlay for that same address.

## CLI commands

```bash
# Inspect current status, config, and last action
~/.config/hypr/magic-lamp.py status
~/.config/hypr/magic-lamp.py status --json
~/.config/hypr/magic-lamp.py last
~/.config/hypr/magic-lamp.py last --json
~/.config/hypr/magic-lamp.py config --json

# Enable, disable, or toggle
~/.config/hypr/magic-lamp.py enable
~/.config/hypr/magic-lamp.py disable
~/.config/hypr/magic-lamp.py toggle

# Change settings without hand-editing JSON
~/.config/hypr/magic-lamp.py set duration_ms 220
~/.config/hypr/magic-lamp.py set fps 60
~/.config/hypr/magic-lamp.py set slices 32
~/.config/hypr/magic-lamp.py set style funnel
~/.config/hypr/magic-lamp.py set curve ease_in_out_cubic
~/.config/hypr/magic-lamp.py set edge auto
~/.config/hypr/magic-lamp.py reset

# Dry-run funnel geometry without launching an overlay
~/.config/hypr/magic-lamp.py animate minimize 0x1234 --source 100,100,900,600 --target 700,1040,120,36 --dry-run --json
~/.config/hypr/magic-lamp.py animate restore 0x1234 --source 100,100,900,600 --target 700,1040,120,36 --dry-run

# Clear cached window frames
~/.config/hypr/magic-lamp.py clear-cache
~/.config/hypr/magic-lamp.py clear-cache --address 0x1234
```

## Configuration format

Stored at `~/.config/demiarch/magic-lamp.json` (written automatically by `set`, `enable`, `disable`, `toggle`, and `reset`):

```json
{
  "cache_frames": true,
  "capture_timeout_ms": 1000,
  "curve": "ease_in_out_cubic",
  "duration_ms": 260,
  "edge": "auto",
  "enabled": false,
  "fps": 60,
  "respect_hyprland_animations": true,
  "slices": 32,
  "style": "funnel"
}
```

| Key | Type / Allowed values | Default | Description |
| --- | --- | --- | --- |
| `enabled` | boolean | `false` | Turn the funnel minimize/restore animation on or off (off by default since v0.1.24) |
| `duration_ms` | integer (`80..1200`) | `260` | Animation duration in milliseconds |
| `fps` | integer (`24..240`) | `60` | Target overlay frame rate |
| `slices` | integer (`8..96`) | `32` | Number of warped horizontal or vertical strips |
| `curve` | `ease_in_out_cubic`, `ease_out_quint`, `ease_in_out_sine`, `linear` | `ease_in_out_cubic` | Timing curve |
| `style` | `funnel`, `taper`, `suction` | `funnel` | Funnel envelope shape |
| `edge` | `auto`, `bottom`, `top`, `left`, `right` | `auto` | Bar edge direction (`auto` infers from pill coordinates) |
| `capture_timeout_ms` | integer (`50..2000`) | `1000` | Maximum time to wait for frame capture before falling back |
| `cache_frames` | boolean | `true` | Keep captured frames in runtime dir for restore animations |
| `respect_hyprland_animations` | boolean | `true` | Skip automatically when Hyprland `animations:enabled` is `0` |
