# Magic-Lamp Minimize Animation

Funnel-warp minimize and restore animation for Hyprland (`~/.config/hypr/magic-lamp.py`), integrated with `minimize.sh` and `demiarch-bar`.

The funnel animation is enabled by default again after v0.1.24 (#315).

To turn it off, set `DEMIARCH_MAGIC_LAMP=0` in the session environment, set `DEMIARCH_MAGIC_LAMP_DISABLE=1`, or write `"enabled": false` to `~/.config/demiarch/magic-lamp.json`, for example with `~/.config/hypr/magic-lamp.py disable`. `DEMIARCH_MAGIC_LAMP=1` turns it back on even when the config disables it. `DEMIARCH_MAGIC_LAMP_DISABLE=1` takes priority over `DEMIARCH_MAGIC_LAMP=1`. These environment variables apply to both `minimize.sh` and `magic-lamp.py`, and only to that session: they are never saved to `magic-lamp.json`. The `config` and `status` commands still show the saved setting.

## How it works

- **Minimize:** Before hiding a window, `minimize.sh` captures a quick frame of the window and caches it in `$XDG_RUNTIME_DIR/demiarch/magic-lamp/frames/`. If the capture succeeds, `magic-lamp.py` starts the click-through `gtk-layer-shell` funnel overlay before the window is tagged `demiarch-minimized`, and `minimize.sh` waits at most about 600 ms for the overlay's first frame so the window disappears underneath it. The overlay reads the window's taskbar pill coordinates from `demiarch-bar`'s `geometry.json` (`$XDG_RUNTIME_DIR/demiarch-bar/geometry.json`, or `/tmp/demiarch-bar/geometry.json` when `XDG_RUNTIME_DIR` is unset).
- **Restore:** `magic-lamp.py` reverses the funnel animation out of the taskbar pill to the window's geometry using the cached frame. It paints the final frame, the full window image, and keeps it on screen while `minimize.sh` reveals and focuses the live window underneath it, so there is no blank gap between the overlay and the window. Once `minimize.sh` signals that the window is shown, the overlay keeps that final frame for a settle window of 120 ms (`--hold-settle-ms`, `0..1000`) so Hyprland has composited the window underneath before the overlay closes. If `minimize.sh` never signals it, it closes by itself after the hold timeout (1 s). For windows that were tiled, maximized, or fullscreen before minimizing, the rect saved before minimizing is used as the destination. `minimize.sh` waits at most about 3 s for the final frame, then shows the window whatever the overlay did, and the overlay process is bounded by `timeout` (8 s for restore and 6 s for minimize, then killed).
- **Funnel shape:** The animation has two overlapping phases. The pinch phase, over the first third, forms the funnel and pulls the edge nearest the taskbar pill onto it. The pour phase then slides the rest of the window through that funnel. The funnel's outline stays fixed between the window's far edge and the pill, so the edge at the pill stays anchored and strips narrow as they travel into it. Each phase applies `curve` once. Restore plays the same motion in reverse.
- **Window borders:** With `borders` on, `minimize.sh` reads `general:border_size`, `decoration:rounding`, `decoration:rounding_power` and, when the plugin is loaded, the `plugin:borders-plus-plus` border sizes. It expands the captured frame by the total border thickness, clamped to the window's monitor, and `magic-lamp.py` makes the area outside the rounded corners transparent. The same frame is used on restore. If those options cannot be read or are `0` and the window has no title bar, the plain window frame is used. Fullscreen windows use the plain frame, and games keep square corners. When a window has a `hyprbars` title bar, the captured frame also includes that title bar and the border above it, so the animation shows the whole window as it appears on screen. If part of the window is off the monitor, the captured frame stops at the monitor's edge. The `hyprbars` plugin built by demiArch reports which windows show a title bar. With an older plugin, `minimize.sh` uses your saved title-bar setting and the window rules to decide.
- **Target and monitors:** Target geometry is computed in the window's own monitor coordinates (monitor offset, logical size, scale, and 90/270 degree rotation). The overlay is placed on that monitor rather than the first one. When the pill rect is unknown, stale, or on another monitor, the funnel targets the center of the bar edge on the window's monitor: the bottom bar, or the top bar when `bar.json` hides the bottom bar (`"show_bottom": false`). Top, bottom, left, and right edges are supported, and targets are clamped inside the monitor.
- **Hyprland animations:** While the funnel is actually shown, `minimize.sh` sets the window's `no_anim` property so Hyprland's own fade or resize animation does not play behind it. Hyprland checks `no_anim` on every animation tick, so the property stays set until the overlay has finished, plus a short settle delay, and is then released with `unset`. `unset` only removes this override, so a window rule that sets `no_anim` (for example for games) keeps applying. Each suppression carries a token, so an older release never clears a newer minimize or restore of the same window. If `minimize.sh` is interrupted, its exit trap releases the property; records left by a killed run are released on the next `minimize.sh` run once their processes are gone or they are more than 16 s old.
- **No geometry flash:** On minimize, `minimize.sh` tags the window `demiarch-minimized` before taking it out of maximized or fullscreen and before floating a tiled window. On restore, it puts that geometry back while the window is still hidden and only then removes the tag and focuses the window. The overlay window itself uses a transparent background.
- **Frame pacing:** The overlay advances on GTK's frame clock, once per compositor frame, and computes progress from that clock's frame time. A fixed timer at `fps` is used only when the frame clock is unavailable.
- **Graceful fallback:** If disabled, if Hyprland's `animations:enabled` is off, if the window or monitor geometry is unknown, if frame capture fails or times out, or if the overlay cannot start (no Wayland display, no GTK or gtk-layer-shell, no matching monitor), the animation is skipped and normal minimize/restore proceeds. A failed capture also removes any older cached frame.
- **Watchdog:** An overlay that does not finish within its duration plus about 2 s is closed, and a hard timer exits the process shortly after, so no overlay stays on screen.
- **Rapid toggles:** Starting a new animation for a window address automatically cancels any in-flight overlay for that same address.

## App minimize buttons

Some apps draw their own title bar and send `xdg_toplevel.set_minimized` when its minimize button is pressed. Hyprland 0.57.2 ignores that request, so the in-repo `demiarch-minimize` plugin listens for it and forwards it as the `window.minimize` event, which runs `minimize.sh`. Only mapped native Wayland windows are forwarded; XWayland windows are skipped so X11 games cannot minimize themselves. The plugin is built and loaded with the other plugins in `plugins.manifest` and can be turned off with `plugin.demiarch_minimize.enabled`.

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
~/.config/hypr/magic-lamp.py set slices 48
~/.config/hypr/magic-lamp.py set borders false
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
  "borders": true,
  "cache_frames": true,
  "capture_timeout_ms": 1000,
  "curve": "ease_in_out_cubic",
  "duration_ms": 1000,
  "edge": "auto",
  "enabled": true,
  "fps": 60,
  "respect_hyprland_animations": true,
  "slices": 48,
  "style": "funnel"
}
```

| Key | Type / Allowed values | Default | Description |
| --- | --- | --- | --- |
| `enabled` | boolean | `true` | Turn the funnel minimize/restore animation on or off (enabled by default again after v0.1.24) |
| `duration_ms` | integer (`80..1200`) | `1000` | Animation duration in milliseconds |
| `fps` | integer (`24..240`) | `60` | Frame rate of the fallback timer, used only when GTK's frame clock is unavailable |
| `slices` | integer (`8..96`) | `48` | Number of warped horizontal or vertical strips |
| `curve` | `ease_in_out_cubic`, `ease_out_quint`, `ease_in_out_sine`, `linear` | `ease_in_out_cubic` | Timing curve |
| `style` | `funnel`, `taper`, `suction` | `funnel` | Funnel envelope shape |
| `edge` | `auto`, `bottom`, `top`, `left`, `right` | `auto` | Bar edge direction (`auto` infers from pill coordinates) |
| `capture_timeout_ms` | integer (`50..2000`) | `1000` | Maximum time to wait for frame capture before falling back |
| `cache_frames` | boolean | `true` | Keep captured frames in runtime dir for restore animations |
| `respect_hyprland_animations` | boolean | `true` | Skip automatically when Hyprland `animations:enabled` is `0` |
| `borders` | boolean | `true` | Include the window borders in the captured frame and mask its rounded corners |

An existing `magic-lamp.json` keeps the `duration_ms` and `slices` saved in it. Run `~/.config/hypr/magic-lamp.py set duration_ms 1000` or `~/.config/hypr/magic-lamp.py set slices 48` to use the current defaults without resetting other settings.
