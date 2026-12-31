"""Shared look and helpers for demiArch's native settings apps (Python + GTK3).

Settings apps are GTK3 windows, while the Settings Hub and the Everything Launcher stay rofi
(demiArch #46). This module gives every settings app the same window setup, the demiArch dark
palette (the wallpaper colors matugen writes for Waybar, the first palette until then),
the rounded cards, buttons and switches of the bar, and a WM_CLASS of org.demiarch.float so
Hyprland floats and centers the window (rules.lua, "utilities-float").

    import demiarch_gtk as dg
    dg.init("org.demiarch.float")          # before the first window
    win = dg.SettingsWindow("Wallpaper Manager", 980, 680)
    win.content.pack_start(..., True, True, 0)
    win.show_all(); Gtk.main()

Without GTK3 / python-gobject the import raises ImportError; callers fall back gracefully.
"""
import ctypes
import fcntl
import json
import math
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import weakref
import threading
import time


def preload_gtk_layer_shell():
    """Load libgtk-layer-shell before GTK and libwayland-client are imported.

    The GObject introspection bindings load libgtk-layer-shell lazily, on the first
    GtkLayerShell call, which is after gi.repository.Gtk has loaded GTK and
    libwayland-client. gtk-layer-shell only works as a layer surface when its library
    is loaded first, so load it here with RTLD_GLOBAL (the same global symbol scope
    LD_PRELOAD uses). Missing library: the panels keep their floating fallback.
    """
    for name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            continue
    return False


LAYER_SHELL_PRELOADED = preload_gtk_layer_shell()

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

APP_CLASS = "org.demiarch.float"
PANEL_CLASS = "org.demiarch.panel"
BAR_HEIGHT = 44  # both Waybar bars are 44px tall
PANEL_NAMESPACE = "demiarch-bar-panel"
BACKDROP_NAMESPACE = "demiarch-bar-panel-backdrop"
FLOATING_BACKDROP_NAMESPACE = "demiarch-floating-popup-backdrop"
PANEL_BG_ALPHA = 0.88  # translucent surface so Hyprland background blur shows through
ANCHORS = (
    "center", "north", "south", "east", "west",
    "northwest", "northeast", "southwest", "southeast",
)
ANCHOR_ALIASES = {
    "bottom-center": "south",
    "bottom_center": "south",
    "bottom": "south",
    "top-center": "north",
    "top_center": "north",
    "top": "north",
    "left": "west",
    "right": "east",
    "top-left": "northwest",
    "top_left": "northwest",
    "top-right": "northeast",
    "top_right": "northeast",
    "bottom-left": "southwest",
    "bottom_left": "southwest",
    "bottom-right": "southeast",
    "bottom_right": "southeast",
    "centre": "center",
}


def normalize_panel_anchor(anchor, default="southeast"):
    """Normalize an anchor name or alias (e.g. 'bottom-center' -> 'south')."""
    if not isinstance(anchor, str):
        return default
    key = anchor.strip().lower()
    if key == "calendar" or key in ANCHORS:
        return key
    mapped = ANCHOR_ALIASES.get(key)
    if mapped is not None:
        return mapped
    return default

# The first palette, the same defaults as waybar/colors.css.
DEFAULTS = {
    "surface": "#131318",
    "container": "#1f1f25",
    "text": "#e4e1e9",
    "muted": "#918f9a",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "urgent": "#ffb4ab",
}

CSS = """
window.demiarch-settings {{
  background-color: {surface};
  color: {text};
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-settings headerbar {{
  background-color: {container};
  background-image: none;
  color: {text};
  border-bottom: 2px solid alpha({primary}, 0.35);
  min-height: 44px;
  padding: 4px 8px;
}}
.demiarch-settings headerbar .title {{ font-weight: bold; color: {primary}; }}
.demiarch-settings headerbar .subtitle {{ color: {muted}; }}
.demiarch-card {{
  background-color: {container};
  border: 2px solid alpha({primary}, 0.20);
  border-radius: 10px;
  padding: 8px;
}}
.demiarch-card.active {{ border-color: {primary}; }}
.demiarch-card .name {{ color: {text}; }}
.demiarch-badge {{
  background-color: {primary};
  color: {surface};
  border-radius: 7px;
  padding: 2px 8px;
  font-weight: bold;
}}
.demiarch-settings button {{
  background-color: {container};
  background-image: none;
  color: {text};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 7px;
  padding: 4px 12px;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-settings button:hover {{ background-color: alpha({primary}, 0.18); border-color: {primary}; }}
.demiarch-settings button.suggested-action {{
  background-color: {primary};
  color: {surface};
  border-color: {primary};
}}
.demiarch-settings button.flat {{ background-color: transparent; border-color: transparent; }}
.demiarch-settings switch {{
  background-color: {surface};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 12px;
}}
.demiarch-settings switch:checked {{ background-color: {primary}; }}
.demiarch-settings switch slider {{ background-color: {text}; border-radius: 12px; }}
.demiarch-status {{
  background-color: {container};
  color: {text};
  border-top: 2px solid alpha({primary}, 0.35);
  padding: 6px 12px;
}}
.demiarch-status.error {{ color: {urgent}; border-top-color: {urgent}; }}
.demiarch-empty {{ color: {muted}; font-size: 13pt; }}
.demiarch-setting-title, .demiarch-card .demiarch-setting-title {{
  color: {text};
  font-size: 12pt;
  font-weight: 600;
}}
.demiarch-setting-description, .demiarch-card .demiarch-setting-description {{
  color: {muted};
  font-size: 10pt;
  font-weight: normal;
}}
.demiarch-setting-source, .demiarch-card .demiarch-setting-source {{
  color: alpha({muted}, 0.85);
  font-size: 9pt;
  font-weight: normal;
  background-color: transparent;
  background-image: none;
  border: none;
  padding: 0;
}}
.demiarch-setting-row {{
  padding-top: 8px;
  padding-bottom: 8px;
  border-top: 1px solid transparent;
}}
.demiarch-setting-row.demiarch-setting-divided {{
  border-top-color: alpha({primary}, 0.20);
}}
.demiarch-setting-divider {{
  background-color: alpha({primary}, 0.20);
  min-height: 1px;
}}
.demiarch-modified-indicator {{
  background-color: {primary};
  border-radius: 1px;
}}
/* Lists, rows and number/text entries follow the dark cards instead of the GTK theme's
   own (often light) background, e.g. the Cursor theme list and its spin buttons. */
.demiarch-settings list, .demiarch-settings list row {{
  background-color: transparent;
  background-image: none;
  color: {text};
}}
.demiarch-settings list row:hover {{ background-color: alpha({primary}, 0.08); }}
/* Keep a visible selected row (Advanced category sidebar, Startup app picker). */
.demiarch-settings list row:selected,
.demiarch-settings list row:selected:hover {{
  background-color: alpha({primary}, 0.22);
  background-image: none;
  color: {text};
  box-shadow: inset 3px 0 0 {primary};
}}
.demiarch-settings list row:selected label {{ color: {text}; }}
.demiarch-settings entry, .demiarch-settings spinbutton {{
  background-color: {surface};
  background-image: none;
  color: {text};
  border: 1px solid alpha({primary}, 0.40);
  border-radius: 7px;
}}
.demiarch-settings spinbutton button {{
  background-color: transparent;
  background-image: none;
  border-color: transparent;
  color: {text};
}}
.demiarch-settings scrolledwindow, .demiarch-settings viewport, .demiarch-settings flowbox,
.demiarch-settings flowboxchild {{ background-color: transparent; }}
.demiarch-settings flowboxchild {{ padding: 4px; border-radius: 10px; }}
.demiarch-settings flowboxchild:selected {{ background-color: alpha({primary}, 0.12); }}
window.demiarch-panel, .demiarch-panel {{
  background-color: {surface};
  color: {text};
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-panel headerbar {{
  background-color: alpha({container}, 0.88);
  background-image: none;
  color: {text};
  border-bottom: 2px solid alpha({primary}, 0.35);
  min-height: 40px;
  padding: 4px 8px;
}}
.demiarch-panel headerbar .title {{ font-weight: bold; color: {primary}; }}
.demiarch-panel headerbar .subtitle {{ color: {muted}; }}
.demiarch-panel button {{
  background-color: {container};
  background-image: none;
  color: {text};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 7px;
  padding: 4px 12px;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-panel button:hover {{ background-color: alpha({primary}, 0.18); border-color: {primary}; }}
.demiarch-panel button.suggested-action {{
  background-color: {primary};
  color: {surface};
  border-color: {primary};
}}
.demiarch-panel button.flat {{ background-color: transparent; border-color: transparent; }}
.demiarch-panel switch {{
  background-color: {surface};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 12px;
}}
.demiarch-panel switch:checked {{ background-color: {primary}; }}
.demiarch-panel switch slider {{ background-color: {text}; border-radius: 12px; }}
/* Floating corner popups (#536, #697): GTK draws the border and rounding so border and
   content fade together; Hyprland's shared bar-corner-panel rule blurs behind this
   translucent surface. */
.demiarch-panel-frame {{
  background-color: alpha({surface}, 0.88);
}}
.demiarch-panel scrolledwindow, .demiarch-panel viewport {{ background-color: transparent; }}
.demiarch-panel scale trough {{
  background-color: {container};
  border-radius: 7px;
  min-height: 8px;
}}
.demiarch-panel scale highlight {{
  background-color: {primary};
  border-radius: 7px;
}}
.demiarch-panel entry {{
  background-color: {surface};
  color: {text};
  border: 1px solid alpha({primary}, 0.40);
  border-radius: 7px;
  padding: 6px 10px;
}}
window.demiarch-calendar-overlay, window.demiarch-calendar-window {{
  background-color: transparent;
}}
.demiarch-calendar {{
  background-color: alpha({surface}, 0.88);
  color: {text};
  padding: 12px 14px 14px 14px;
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-calendar .time {{
  color: {primary};
  font-size: 22pt;
  font-weight: bold;
}}
.demiarch-calendar .date {{
  color: {text};
  font-size: 11pt;
}}
.demiarch-calendar .month {{
  color: {primary};
  font-weight: bold;
}}
.demiarch-calendar .weekday {{
  color: {muted};
  font-size: 9pt;
}}
.demiarch-calendar button {{
  background-color: transparent;
  background-image: none;
  color: {text};
  border: 1px solid transparent;
  border-radius: 7px;
  padding: 4px 0;
  min-width: 32px;
  min-height: 28px;
  text-shadow: none;
  box-shadow: none;
}}
.demiarch-calendar button:hover {{
  background-color: alpha({primary}, 0.18);
  border-color: {primary};
}}
.demiarch-calendar button.nav {{
  color: {primary};
  min-width: 28px;
  padding: 2px 8px;
}}
.demiarch-calendar button.other-month {{ color: {muted}; }}
.demiarch-calendar button.today {{
  border-color: alpha({primary}, 0.55);
  color: {primary};
  font-weight: bold;
}}
.demiarch-calendar button.selected {{
  background-color: {primary};
  color: {surface};
  border-color: {primary};
}}
"""


# ─────────────────────────────────────────────── Tooltip borders (#493) ──
# Tooltips follow the user's Hyprland border settings: general:border_size (width),
# decoration:rounding (corner radius) and general:col.active_border (color). User overrides
# live in ~/.config/demiarch/hyprland-settings.json (Settings -> Hyprland); otherwise the
# shipped visuals.lua values apply (border_size 3, rounding 7, primary/tertiary gradient).

TOOLTIP_BORDER_SIZE_DEFAULT = 3.0
TOOLTIP_ROUNDING_DEFAULT = 7.0
_TOOLTIP_BORDER_KEYS = (
    "general:border_size",
    "decoration:rounding",
    "general:col.active_border",
)


def hyprland_settings_overrides_path():
    return os.path.join(config_home(), "demiarch", "hyprland-settings.json")


def hyprland_visuals_path():
    installed = os.path.join(config_home(), "hypr", "visuals.lua")
    if os.path.isfile(installed):
        return installed
    return os.path.join(os.path.dirname(os.path.realpath(__file__)), "visuals.lua")


def read_hyprland_settings_overrides(path=None):
    """Saved Hyprland settings overrides as a dict ({} when missing or unreadable)."""
    try:
        with open(path or hyprland_settings_overrides_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _tooltip_number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _visuals_lua_number(section, key, path=None):
    try:
        with open(path or hyprland_visuals_path(), encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    block = re.search(r"\b" + section + r"\s*=\s*\{(.*?)\n\s*\}", text, re.S)
    scope = block.group(1) if block else text
    match = re.search(r"\b" + key + r"\s*=\s*([0-9]+(?:\.[0-9]+)?)", scope)
    return float(match.group(1)) if match else None


def hyprland_color_to_css(token):
    """Convert one Hyprland color token (rgba(RRGGBBAA), rgb(), #hex, 0xAARRGGBB) to CSS."""
    s = str(token or "").strip().lower()
    rgba = None
    m = re.fullmatch(r"rgba?\(\s*([0-9a-f]{6}|[0-9a-f]{8})\s*\)", s)
    if m:
        rgba = m.group(1)
    elif re.fullmatch(r"#?[0-9a-f]{6}|#?[0-9a-f]{8}", s):
        rgba = s.lstrip("#")
    else:
        m = re.fullmatch(r"0x([0-9a-f]{8})", s)
        if m:  # Hyprland 0xAARRGGBB
            rgba = m.group(1)[2:] + m.group(1)[:2]
    if rgba is None:
        return None
    if len(rgba) == 6 or rgba[6:] == "ff":
        return "#" + rgba[:6]
    alpha = int(rgba[6:], 16) / 255.0
    return "rgba({}, {}, {}, {:.3f})".format(
        int(rgba[0:2], 16), int(rgba[2:4], 16), int(rgba[4:6], 16), alpha
    )


def active_border_css_color(value):
    """First color of a saved active_border gradient as CSS, or None when unset/invalid.

    GTK3 cannot draw a gradient border with rounded corners, so a multi-stop gradient uses
    its first stop. Hyprland gradients read "<color> [<color> ...] [<angle>deg]".
    """
    if isinstance(value, dict):
        colors = value.get("colors")
        value = colors[0] if isinstance(colors, list) and colors else None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if not isinstance(value, str):
        return None
    for token in value.split():
        css = hyprland_color_to_css(token)
        if css is not None:
            return css
    return None


def _css_px(value):
    value = max(0.0, float(value))
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return ("%.2f" % value).rstrip("0").rstrip(".")


def tooltip_border_settings(overrides=None, visuals_path=None, border_size=None, rounding=None):
    """Tooltip border width, radius and color (None color = follow the theme primary).

    border_size / rounding, when given, replace the resolved Hyprland values (the bar passes
    its effective values, which already honor bar.json overrides and the live Hyprland ones).
    """
    saved = read_hyprland_settings_overrides() if overrides is None else overrides
    if not isinstance(saved, dict):
        saved = {}
    width = _tooltip_number(border_size)
    if width is None:
        width = _tooltip_number(saved.get("general:border_size"))
    if width is None:
        width = _visuals_lua_number("general", "border_size", visuals_path)
    if width is None:
        width = TOOLTIP_BORDER_SIZE_DEFAULT
    radius = _tooltip_number(rounding)
    if radius is None:
        radius = _tooltip_number(saved.get("decoration:rounding"))
    if radius is None:
        radius = _visuals_lua_number("decoration", "rounding", visuals_path)
    if radius is None:
        radius = TOOLTIP_ROUNDING_DEFAULT
    color = active_border_css_color(saved.get("general:col.active_border"))
    return {"border_size": max(0.0, width), "rounding": max(0.0, radius), "color": color}


def tooltip_border_css(
    settings=None, primary="@primary", selectors=("tooltip", "tooltip.background")
):
    """CSS rules giving the tooltip selectors the configured border width, radius and color."""
    s = settings or tooltip_border_settings()
    color = s.get("color") or primary
    body = (
        " {\n"
        "  border: " + _css_px(s["border_size"]) + "px solid " + color + ";\n"
        "  border-radius: " + _css_px(s["rounding"]) + "px;\n"
        "}\n"
    )
    # One rule per selector, so each selector (e.g. "tooltip {") stays easy to find.
    return "".join(selector + body for selector in selectors)


_WATCH_EVENTS = {
    Gio.FileMonitorEvent.CHANGED,
    Gio.FileMonitorEvent.CHANGES_DONE_HINT,
    Gio.FileMonitorEvent.CREATED,
    Gio.FileMonitorEvent.DELETED,
    Gio.FileMonitorEvent.MOVED_IN,
    Gio.FileMonitorEvent.RENAMED,
}
_theme_monitor = None
_theme_provider = None
_tooltip_border_monitors = []
_theme_pending = None


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def colors_path():
    return os.path.join(config_home(), "waybar", "colors.css")


def palette(path=None):
    """The named colors from ~/.config/waybar/colors.css, defaults for missing ones."""
    colors = dict(DEFAULTS)
    try:
        with open(path or colors_path(), encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return colors
    for name, value in re.findall(r"@define-color\s+([A-Za-z_]+)\s+(#[0-9a-fA-F]{6})\s*;", text):
        if name in colors:
            colors[name] = value
    return colors


POPUP_BORDER_INSET_PX = 2


def popup_outer_pad(settings=None, inset=POPUP_BORDER_INSET_PX):
    """Total outer px per side for a popup frame (border width plus transparent inset)."""
    s = settings or tooltip_border_settings()
    border_px = max(0, int(round(float(s.get("border_size", TOOLTIP_BORDER_SIZE_DEFAULT)))))
    inset_px = max(0, int(round(float(inset))))
    return border_px + inset_px


def popup_border_css(settings=None, primary="@primary", selectors=None, inset=POPUP_BORDER_INSET_PX):
    """CSS rules drawing the Hyprland-matched border inside floating corner popups and Calendar (#697)."""
    s = settings or tooltip_border_settings()
    color = s.get("color") or primary
    width = max(0.0, float(s.get("border_size", TOOLTIP_BORDER_SIZE_DEFAULT)))
    radius = max(0.0, float(s.get("rounding", TOOLTIP_ROUNDING_DEFAULT)))
    inset_px = max(0.0, float(inset))
    inner_radius = max(0.0, radius - width)
    w_px = _css_px(width)
    r_px = _css_px(radius)
    ir_px = _css_px(inner_radius)
    margin_line = ("  margin: " + _css_px(inset_px) + "px;\n") if inset_px > 0 else ""
    if selectors is not None:
        return (
            "\n" + ", ".join(selectors) + " {\n"
            "  border: " + w_px + "px solid " + color + ";\n"
            "  border-radius: " + r_px + "px;\n"
            + margin_line +
            "}\n"
        )
    return (
        "\nwindow.demiarch-panel {\n"
        "  background-color: transparent;\n"
        "}\n"
        ".demiarch-panel-frame, .demiarch-calendar {\n"
        "  border: " + w_px + "px solid " + color + ";\n"
        "  border-radius: " + r_px + "px;\n"
        + margin_line +
        "}\n"
        ".demiarch-panel headerbar {\n"
        "  border-top-left-radius: " + ir_px + "px;\n"
        "  border-top-right-radius: " + ir_px + "px;\n"
        "}\n"
    )


def _enable_rgba_visual(window):
    """Enable an RGBA visual so rounded GTK popup corners are transparent outside border-radius."""
    try:
        screen = window.get_screen() or Gdk.Screen.get_default()
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                window.set_visual(visual)
        window.set_app_paintable(True)
    except Exception:
        pass


def stylesheet(colors=None, path=None):
    colors = colors or palette(path)
    # Tooltips and floating bar popups follow the chosen border settings (#493, #697).
    border_settings = tooltip_border_settings()
    tooltips = (
        "\ntooltip {\n"
        "  background-color: " + colors["container"] + ";\n"
        "  color: " + colors["text"] + ";\n"
        "}\n"
        + tooltip_border_css(settings=border_settings, primary=colors["primary"])
        + "\ntooltip label {\n  color: " + colors["text"] + ";\n}\n"
        + popup_border_css(settings=border_settings, primary=colors["primary"])
    )
    return CSS.format(**colors) + tooltips


def watch_colors(provider, path=None, debounce_ms=50, initial_css=None):
    """Watch the matugen colors file and reload provider live when it changes."""
    global _theme_monitor, _theme_provider, _theme_pending
    if _theme_pending is not None:
        GLib.source_remove(_theme_pending)
        _theme_pending = None
    if _theme_monitor is not None:
        _theme_monitor.cancel()
        _theme_monitor = None
    _theme_provider = provider
    target = path or colors_path()
    try:
        monitor = Gio.File.new_for_path(target).monitor_file(
            Gio.FileMonitorFlags.WATCH_MOVES, None)
    except GLib.Error:
        return None
    last_css = [initial_css if initial_css is not None else stylesheet(path=target)]

    def reload_css():
        global _theme_pending
        _theme_pending = None
        css = stylesheet(path=target)
        if css != last_css[0]:
            try:
                provider.load_from_data(css.encode("utf-8"))
                last_css[0] = css
            except GLib.Error:
                pass
        return False

    def on_changed(_monitor, _file, _other_file, event_type):
        global _theme_pending
        if event_type not in _WATCH_EVENTS:
            return
        if _theme_pending is not None:
            GLib.source_remove(_theme_pending)
        _theme_pending = GLib.timeout_add(debounce_ms, reload_css)

    monitor.connect("changed", on_changed)
    _theme_monitor = monitor
    _watch_tooltip_border_sources(on_changed)
    return monitor


def _watch_tooltip_border_sources(on_changed):
    """Reload the stylesheet when the saved Hyprland border settings change (#493).

    Watches the directories holding ~/.config/demiarch/hyprland-settings.json and
    ~/.config/hypr/visuals.lua, so atomic replacements and files created later are seen.
    """
    global _tooltip_border_monitors
    for mon in _tooltip_border_monitors:
        mon.cancel()
    _tooltip_border_monitors = []
    watched = {
        os.path.dirname(hyprland_settings_overrides_path()): "hyprland-settings.json",
        os.path.dirname(os.path.join(config_home(), "hypr", "visuals.lua")): "visuals.lua",
    }
    for directory, name in watched.items():
        try:
            # Watch the nearest existing parent instead of creating config directories.
            while not os.path.isdir(directory) and os.path.dirname(directory) != directory:
                directory = os.path.dirname(directory)
            mon = Gio.File.new_for_path(directory).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None)
        except (OSError, GLib.Error):
            continue

        def handler(_monitor, file, other_file, event_type, _name=name):
            names = [f.get_basename() for f in (file, other_file) if f is not None]
            if _name in names:
                on_changed(_monitor, file, other_file, event_type)

        mon.connect("changed", handler)
        _tooltip_border_monitors.append(mon)


def init(wm_class=APP_CLASS):
    """Set the Wayland app id / X11 WM_CLASS, prefer dark theme, load and watch demiArch CSS."""
    # GTK3's Wayland backend uses GLib's prgname (not Gdk's program_class) for xdg_toplevel
    # app_id, which Hyprland matches as window class. Set both so Wayland and X11 match.
    global _theme_provider
    GLib.set_prgname(wm_class)
    Gdk.set_program_class(wm_class)
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    provider = Gtk.CssProvider()
    css = stylesheet()
    provider.load_from_data(css.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _theme_provider = provider
    watch_colors(provider, initial_css=css)
    if _panel_trace_on():
        trace = _panel_trace
        if trace is None or trace["attached"]:
            trace = begin_panel_trace(wm_class)
        _panel_trace_write(trace, "gtk_init")
    return provider


def style(widget, *classes):
    ctx = widget.get_style_context()
    for name in classes:
        ctx.add_class(name)
    return widget


# ── Settings window size (#609 follow-up) ─────────────────────────────────────────────────
# Set the fitted size before mapping. rules.lua ("utilities-float") floats and centres these
# windows without forcing a size, so Hyprland centres the final size on the first frame.
# Under Hyprland, size and position come from Hyprland's monitor data; GDK and bar.json are
# fallbacks.

def monitor_logical_rect(mon):
    """Return ((mx, my, mw, mh), (wx, wy, ww, wh)) in global logical coordinates.

    Matches Hyprland 0.57.2 Monitor::m_size ((xfmd / scale).round()) and work area
    (reserved [left, top, right, bottom] excluded). Handles fractional scale, 90/270
    rotation (odd transform), and negative multi-monitor offsets.
    """
    mx = int(round(float(mon.get("x", 0))))
    my = int(round(float(mon.get("y", 0))))
    pw = float(mon.get("width") or 0)
    ph = float(mon.get("height") or 0)
    if int(mon.get("transform") or 0) % 2 == 1:
        pw, ph = ph, pw
    scale = float(mon.get("scale") or 1.0)
    if scale <= 0:
        scale = 1.0
    mw = max(1, int(round(pw / scale)))
    mh = max(1, int(round(ph / scale)))
    reserved = list(mon.get("reserved") or (0, 0, 0, 0))
    while len(reserved) < 4:
        reserved.append(0)
    rl, rt, rr, rb = (max(0, int(round(float(v or 0)))) for v in reserved[:4])
    wx = mx + rl
    wy = my + rt
    ww = max(1, mw - rl - rr)
    wh = max(1, mh - rt - rb)
    return (mx, my, mw, mh), (wx, wy, ww, wh)


SETTINGS_WINDOW_MARGIN = 8


def _hypr_focused_monitor():
    """The monitor Hyprland maps a new window on, or None outside Hyprland."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    import subprocess
    try:
        out = subprocess.run(["hyprctl", "-j", "monitors"], capture_output=True, text=True,
                             timeout=2, check=True)
        monitors = json.loads(out.stdout)
        if not isinstance(monitors, list):
            return None
        enabled = [m for m in monitors if isinstance(m, dict) and not m.get("disabled")]
        mon = next((m for m in enabled if m.get("focused")), enabled[0] if enabled else None)
        if mon is not None:
            monitor_logical_rect(mon)
        return mon
    except (OSError, ValueError, TypeError, OverflowError, subprocess.SubprocessError):
        return None


def settings_window_geometry(mon, width, height):
    """Global (x, y, w, h) of a settings window fitted to, and centred in, its usable area."""
    _, (wx, wy, ww, wh) = monitor_logical_rect(mon)
    width = width if width and width > 0 else 900
    height = height if height and height > 0 else 640
    mx = min(SETTINGS_WINDOW_MARGIN, (ww - 1) // 2)
    my = min(SETTINGS_WINDOW_MARGIN, (wh - 1) // 2)
    w = max(1, min(int(width), ww - 2 * mx))
    h = max(1, min(int(height), wh - 2 * my))
    return wx + (ww - w) // 2, wy + (wh - h) // 2, w, h


def _lua_string(value):
    chars = []
    for b in str(value).encode("utf-8"):
        c = chr(b)
        chars.append(c if 32 <= b < 127 and c not in '"\\' else "\\%03d" % b)
    return '"' + "".join(chars) + '"'


def prepare_settings_placement(title):
    """Place this settings window when Hyprland opens it, using the monitor it opens on.

    The compositor sees the final size, including the GTK header bar, and runs this once
    before the window is shown to the user.
    """
    import subprocess
    lua = """
local sub
local done = false
local function cleanup()
  if done then return end
  done = true
  sub:remove()
end
sub = hl.on("window.open", function(w)
  if done then return end
  if w == nil or w.pid ~= %d then return end
  if w.class ~= "org.demiarch.float" and w.class ~= "demiarch-float" then return end
  if w.initial_title ~= %s and w.title ~= %s then return end
  cleanup()
  local m = w.monitor
  if m == nil or not w.floating then return end
  local mw, mh = m.size.width, m.size.height
  if (m.transform or 0) %% 2 == 1 then mw, mh = mh, mw end
  local scale = m.scale or 1
  if scale <= 0 then scale = 1 end
  mw = math.max(1, math.floor(mw / scale + 0.5))
  mh = math.max(1, math.floor(mh / scale + 0.5))
  local r = m.reserved or {}
  local left, top = math.max(0, r.left or 0), math.max(0, r.top or 0)
  local right, bottom = math.max(0, r.right or 0), math.max(0, r.bottom or 0)
  local ww, wh = math.max(1, mw - left - right), math.max(1, mh - top - bottom)
  local gx = math.min(%d, math.floor((ww - 1) / 2))
  local gy = math.min(%d, math.floor((wh - 1) / 2))
  local width = math.max(1, math.min(w.size.x, math.floor(ww - 2 * gx)))
  local height = math.max(1, math.min(w.size.y, math.floor(wh - 2 * gy)))
  local x = math.ceil(m.x + left + math.max(0, math.floor((ww - width) / 2)))
  local y = math.ceil(m.y + top + math.max(0, math.floor((wh - height) / 2)))
  local sel = "address:" .. w.address
  if width ~= w.size.x or height ~= w.size.y then
    hl.dispatch(hl.dsp.window.resize({ x = width, y = height, window = sel }))
  end
  hl.dispatch(hl.dsp.window.move({ x = x, y = y, window = sel }))
end)
-- Remove the handler if the window never opens. This one-shot timer releases itself.
hl.timer(cleanup, { timeout = 10000, type = "oneshot" })
""".strip() % (os.getpid(), _lua_string(title), _lua_string(title),
               SETTINGS_WINDOW_MARGIN, SETTINGS_WINDOW_MARGIN)
    try:
        subprocess.run(["hyprctl", "eval", lua], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def configured_bar_height():
    """Total logical height reserved by the top and bottom bars in bar.json (read-only)."""
    try:
        with open(os.path.join(config_home(), "demiarch", "bar.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    if not isinstance(cfg, dict):
        return 2 * BAR_HEIGHT
    try:
        height = max(28, min(72, int(cfg.get("bar_height", BAR_HEIGHT))))
    except (TypeError, ValueError, OverflowError):
        height = BAR_HEIGHT

    def flag(value):
        if isinstance(value, str):
            return value.strip().lower() not in ("false", "off", "no", "0", "")
        return bool(value)

    auto_hide = cfg.get("auto_hide")
    if "auto_hide" not in cfg and "oled" in cfg:
        legacy = cfg["oled"]
        auto_hide = legacy.get("enabled", False) if isinstance(legacy, dict) else legacy
    if flag(auto_hide) or not cfg.get("visible", True):
        return 0
    bars = int(bool(cfg.get("show_top", True))) + int(bool(cfg.get("show_bottom", True)))
    return bars * height


def fit_settings_size(monitor, width, height):
    """Cap a settings window to its monitor's usable area, in logical pixels."""
    width = width if width and width > 0 else 900
    height = height if height and height > 0 else 640
    if monitor is None:
        return width, height
    # GDK reports application (logical) pixels, already adjusted for scaling and rotation.
    # Window sizes use the same units, so do not divide by the scale factor again.
    geometry = monitor.get_geometry()
    workarea = monitor.get_workarea()
    if (workarea.width > 0 and workarea.height > 0
            and (workarea.width < geometry.width or workarea.height < geometry.height)):
        available_w, available_h = workarea.width, workarea.height
    else:
        # Wayland's GDK workarea does not include layer-shell exclusive zones.
        available_w = geometry.width
        available_h = geometry.height - configured_bar_height()
    if available_w > 0:
        width = min(width, int(available_w))
    if available_h > 0:
        height = min(height, int(available_h))
    return width, height


class SettingsWindow(Gtk.Window):
    """A demiArch settings window: header bar with title, a content box, a status line."""

    def __init__(self, title, width=900, height=640, subtitle=None):
        super().__init__(title=title)
        hypr_monitor = _hypr_focused_monitor()
        max_w = max_h = 0
        if hypr_monitor is not None:
            _, _, width, height = settings_window_geometry(hypr_monitor, width, height)
            _, _, max_w, max_h = settings_window_geometry(hypr_monitor, 10**6, 10**6)
        else:
            monitor, _ = _monitor_for_pointer()
            width, height = fit_settings_size(monitor, width, height)
            if monitor is not None:
                max_w, max_h = fit_settings_size(monitor, 10**6, 10**6)
        self.set_default_size(width, height)
        if max_w > 0 and max_h > 0:
            hints = Gdk.Geometry()
            hints.max_width = int(max_w)
            hints.max_height = int(max_h)
            self.set_geometry_hints(None, hints, Gdk.WindowHints.MAX_SIZE)
        self._settings_placement = hypr_monitor is not None
        self.set_position(Gtk.WindowPosition.CENTER)
        style(self, "demiarch-settings")
        header = Gtk.HeaderBar(title=title, show_close_button=True)
        if subtitle:
            header.set_subtitle(subtitle)
        self.set_titlebar(header)
        self.header = header
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.content.set_border_width(12)
        root.pack_start(self.content, True, True, 0)
        self.status = Gtk.Label(label="", xalign=0)
        self.status.set_ellipsize(3)  # Pango.EllipsizeMode.END
        style(self.status, "demiarch-status")
        self.status_box = Gtk.Box()
        self.status_box.pack_start(self.status, True, True, 0)
        root.pack_start(self.status_box, False, False, 0)
        self.connect("destroy", Gtk.main_quit)
        self.connect("key-press-event", self.on_key_press)
        install_window_scroll_guards(self)
        if self._settings_placement:
            self.connect("realize", self._prepare_placement)

    def _prepare_placement(self, *_):
        # Register once, before mapping. Hyprland removes the handler after the first open.
        if self._settings_placement:
            self._settings_placement = False
            prepare_settings_placement(self.get_title() or "")

    def on_key_press(self, _widget, event):
        """Esc closes the window, like the other demiArch settings menus."""
        if event.keyval == Gdk.KEY_Escape:
            dismiss = getattr(self, "dismiss_search", None)
            if dismiss is not None and dismiss():
                return True
            self.close()
            return True
        return False

    def add_header_button(self, label, callback, suggested=False, at_start=False):
        button = Gtk.Button(label=label)
        if suggested:
            style(button, "suggested-action")
        button.connect("clicked", callback)
        if at_start:
            self.header.pack_start(button)
        else:
            self.header.pack_end(button)
        return button

    def set_status(self, text, error=False):
        self.status.set_text(text)
        ctx = self.status.get_style_context()
        if error:
            ctx.add_class("error")
        else:
            ctx.remove_class("error")


def secure_runtime_dir(environ=None):
    """Return XDG_RUNTIME_DIR, or a user-private 0700 fallback directory in /tmp."""
    env = os.environ if environ is None else environ
    xdg = env.get("XDG_RUNTIME_DIR")
    if xdg:
        return xdg
    uid = os.getuid()
    fallback = f"/tmp/demiarch-runtime-{uid}"
    try:
        os.mkdir(fallback, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(fallback)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o777) != 0o700:
        raise RuntimeError(
            f"unsafe runtime fallback directory {fallback!r}: "
            f"expected directory owned by uid {uid} with mode 0700"
        )
    return fallback


_clearance_module = None


def track_panel_clearance(window, anchor, widget=None, enabled=True, offset=(0, 0)):
    """Report a panel's covered rectangle so notifications move clear of it (#384).

    Loads notification-clearance.py next to this file once and calls its track(). Does
    nothing, and never raises, when that helper is missing or fails.
    """
    global _clearance_module
    try:
        if _clearance_module is None:
            import importlib.machinery
            import importlib.util
            path = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                                "notification-clearance.py")
            if not os.path.isfile(path):
                _clearance_module = False
            else:
                loader = importlib.machinery.SourceFileLoader(
                    "demiarch_notification_clearance", path)
                spec = importlib.util.spec_from_loader(loader.name, loader)
                module = importlib.util.module_from_spec(spec)
                loader.exec_module(module)
                _clearance_module = module
        if _clearance_module:
            _clearance_module.track(window, anchor, widget=widget, enabled=enabled,
                                    offset=offset)
    except Exception:  # noqa: BLE001 - clearance is best effort
        pass


def panel_pidfile():
    runtime = secure_runtime_dir()
    return os.path.join(runtime, f"demiarch-bar-panel.{os.getuid()}")


# Detailed, opt-in panel timing. The resident menu daemon can enable it per request.
_panel_trace = None
_panel_trace_forwarded = False
_panel_trace_lock = threading.RLock()


def _panel_trace_on():
    return _panel_trace_forwarded or os.environ.get("DEMIARCH_PANEL_TIMING") == "1"


def panel_process_start_ms(pid=None):
    """Return a Linux process start on the monotonic clock, in milliseconds."""
    try:
        pid = os.getpid() if pid is None else pid
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            fields = fh.read().rsplit(")", 1)[1].split()
        started = int(fields[19]) / os.sysconf("SC_CLK_TCK")
        age = time.clock_gettime(time.CLOCK_BOOTTIME) - started
        return (time.monotonic() - max(0.0, age)) * 1000.0
    except (OSError, ValueError, IndexError):
        return time.monotonic() * 1000.0


def _panel_trace_write(trace, stage, at=None, **fields):
    if trace is None:
        return
    try:
        with _panel_trace_lock:
            now = time.monotonic() * 1000.0 if at is None else at
            data = {
                "panel": trace["panel"],
                "trace": trace["id"],
                "pid": os.getpid(),
                "stage": stage,
                "elapsed_ms": round(now - trace["start"], 2),
                "t_mono_ms": round(now, 2),
            }
            data.update(fields)
            line = (json.dumps(data) + "\n").encode("utf-8")
            path = trace.get("path") or os.path.join(secure_runtime_dir(), "timing-frames.jsonl")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
    except (OSError, TypeError, ValueError):
        pass


def begin_panel_trace(panel="panel", start=None, trace_id=None, path=None, resident=False):
    global _panel_trace
    with _panel_trace_lock:
        if start is None:
            start = panel_process_start_ms()
        trace = {
            "id": trace_id or os.environ.get("DEMIARCH_PANEL_TIMING_ID")
                  or f"{os.getpid()}-{time.monotonic_ns()}",
            "panel": panel,
            "path": path or os.environ.get("DEMIARCH_PANEL_TIMING_FILE"),
            "start": start,
            "attached": False,
            "socket_ms": 0.0,
            "socket_calls": 0,
            "placement_started": False,
            "confirmed": False,
            "slide_started": None,
            "slide_count": 0,
            "slide_logged": False,
            "opacity_done": False,
        }
        _panel_trace = trace
        _panel_trace_write(trace, "process_start", at=start, resident=resident)
        return trace


def forward_panel_timing(request=None):
    """Enable or disable timing for one request handled by the resident menu daemon."""
    global _panel_trace_forwarded, _panel_trace
    if isinstance(request, dict):
        _panel_trace_forwarded = True
        start = request.get("start_ms")
        if not isinstance(start, (int, float)):
            start = time.monotonic() * 1000.0
        path = request.get("path")
        begin_panel_trace(
            request.get("panel") or "menu",
            start=float(start),
            trace_id=request.get("id") if isinstance(request.get("id"), str) else None,
            path=path if isinstance(path, str) and os.path.isabs(path) else None,
            resident=True,
        )
    elif _panel_trace_forwarded:
        _panel_trace_forwarded = False
        _panel_trace = None
    elif os.environ.get("DEMIARCH_PANEL_TIMING") == "1":
        begin_panel_trace("menu", start=time.monotonic() * 1000.0, resident=True)


def _panel_trace_socket(command, elapsed_ms):
    trace = _panel_trace
    if trace is None:
        return
    if command.startswith("[[BATCH]]"):
        label = command[len("[[BATCH]]"):]
    elif command.startswith("/eval"):
        label = "eval"
    elif command.startswith("/dispatch"):
        m = re.match(r"/dispatch\s+(hl\.dsp\.[\w.]+)", command)
        label = "dispatch " + (m.group(1) if m else "")
    else:
        label = command
    with _panel_trace_lock:
        trace["socket_ms"] += elapsed_ms
        trace["socket_calls"] += 1
        _panel_trace_write(trace, "hyprctl", command=label, duration_ms=round(elapsed_ms, 2))


def _panel_trace_attach(placer):
    global _panel_trace
    trace = _panel_trace
    if trace is None or trace["attached"]:
        trace = begin_panel_trace(placer.wm_class)
    trace["attached"] = True
    trace["panel"] = placer.wm_class
    placer._trace = trace
    window = placer.window
    if window is None:
        return
    try:
        window._panel_trace = trace
    except Exception:
        pass

    seen = set()

    def once(stage, **fields):
        if stage not in seen:
            seen.add(stage)
            _panel_trace_write(trace, stage, **fields)

    def first_tick(_widget, _clock):
        once("first_frame_tick")
        return False

    def on_mapped(w):
        if "map" in seen:
            return
        once("map")
        try:
            w.add_tick_callback(first_tick)
        except Exception:
            pass

    def on_realized(_w):
        once("realize")

    def on_allocated(_w, alloc):
        if window.get_mapped() and alloc.width > 1 and alloc.height > 1:
            once("size_allocate", size=[int(alloc.width), int(alloc.height)])

    try:
        if window.get_realized():
            once("realize")
        else:
            window.connect("realize", on_realized)
        window.connect("map", on_mapped)
        window.connect("size-allocate", on_allocated)
    except Exception:
        pass


def _panel_trace_slide(trace, force=False):
    if trace is None or trace["slide_logged"]:
        return
    if not force and trace["slide_started"] is None:
        return
    trace["slide_logged"] = True
    started = trace["slide_started"]
    total = 0.0 if started is None else (time.monotonic() - started) * 1000.0
    _panel_trace_write(trace, "defer_slide", count=trace["slide_count"], total_ms=round(total, 2))


def panel_timing_enabled():
    """True when DEMIARCH_PANEL_TIMING=1 or popup debugging is enabled."""
    if _panel_trace_forwarded or os.environ.get("DEMIARCH_PANEL_TIMING") == "1":
        return True
    return popup_debug_enabled()


def panel_timing_log(panel, stage, **fields):
    """Append a monotonic timestamp timing line to $XDG_RUNTIME_DIR/demiarch-popup.log."""
    if not panel_timing_enabled():
        return
    try:
        rt = secure_runtime_dir()
        path = os.path.join(rt, "demiarch-popup.log")
        now = time.time()
        lt = time.localtime(now)
        ms = int((now - int(now)) * 1000)
        ts = f"{time.strftime('%Y-%m-%d %H:%M:%S', lt)}.{ms:03d}"
        mono_ms = round(time.monotonic() * 1000.0, 2)
        extras = " ".join(f"{k}={v!r}" for k, v in fields.items())
        line = f"{ts} pid={os.getpid()} [timing] panel={panel!r} stage={stage!r} t_mono_ms={mono_ms:.2f}"
        if extras:
            line += " " + extras
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def popup_debug_enabled():
    """True when DEMIARCH_POPUP_DEBUG=1 or $XDG_RUNTIME_DIR/demiarch-popup-debug exists."""
    if os.environ.get("DEMIARCH_POPUP_DEBUG") == "1":
        return True
    try:
        return os.path.exists(os.path.join(secure_runtime_dir(), "demiarch-popup-debug"))
    except OSError:
        return False


def popup_debug_log(component, message, **fields):
    """Append a timestamped debug line to $XDG_RUNTIME_DIR/demiarch-popup.log when enabled."""
    if not popup_debug_enabled():
        return
    try:
        rt = secure_runtime_dir()
        path = os.path.join(rt, "demiarch-popup.log")
        now = time.time()
        lt = time.localtime(now)
        ms = int((now - int(now)) * 1000)
        ts = f"{time.strftime('%Y-%m-%d %H:%M:%S', lt)}.{ms:03d}"
        extras = " ".join(f"{k}={v!r}" for k, v in fields.items())
        line = f"{ts} pid={os.getpid()} [{component}] {message}"
        if extras:
            line += " " + extras
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def panel_debug_log(step, **fields):
    """Append a timestamped panel step to $XDG_RUNTIME_DIR/demiarch-popup.log.

    Enabled only by DEMIARCH_PANEL_DEBUG=1, so normal runs write nothing.
    """
    if os.environ.get("DEMIARCH_PANEL_DEBUG") != "1":
        return
    try:
        path = os.path.join(secure_runtime_dir(), "demiarch-popup.log")
        now = time.time()
        lt = time.localtime(now)
        ms = int((now - int(now)) * 1000)
        ts = f"{time.strftime('%Y-%m-%d %H:%M:%S', lt)}.{ms:03d}"
        extras = " ".join(f"{k}={v!r}" for k, v in fields.items())
        line = f"{ts} pid={os.getpid()} [panel-debug] {step}"
        if extras:
            line += " " + extras
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def panel_closed_file():
    """Path recording the last focus-out close of a bar popup to avoid click-toggle races."""
    runtime = secure_runtime_dir()
    return os.path.join(runtime, f"demiarch-bar-panel.closed.{os.getuid()}")


def _atomic_write_text(path, content):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".demiarch-panel.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_panel_focus_close(app_id, now_ms=None):
    """Record a focus-out close timestamp so bar-panel.sh does not reopen on the same click."""
    if not app_id:
        return None
    ts = int(time.time() * 1000) if now_ms is None else int(now_ms)
    path = panel_closed_file()
    try:
        _atomic_write_text(path, f"{app_id} {ts}\n")
        return path
    except OSError:
        return None


def _split_panel_record(text):
    """Parse a bar-panel pidfile record "APP PID [TOKEN]".

    The optional third field is the open generation (token). Returns
    (app, pid, token) or (None, None, None).
    """
    parts = str(text or "").strip().split()
    if len(parts) < 2:
        return None, None, None
    return parts[0], parts[1], (parts[2] if len(parts) >= 3 else None)


def _next_panel_token_locked():
    """Return a new, ever-increasing open token. Caller holds the pidfile lock."""
    path = panel_pidfile() + ".gen"
    try:
        with open(path, encoding="utf-8") as fh:
            current = int(fh.read().strip() or 0)
    except (OSError, ValueError):
        current = 0
    current += 1
    try:
        _atomic_write_text(path, f"{current}\n")
    except OSError:
        pass
    return str(current)


def current_panel_token():
    """Token of the panel currently recorded in the shared pidfile, or None."""
    try:
        with open(panel_pidfile(), encoding="utf-8") as fh:
            return _split_panel_record(fh.read())[2]
    except OSError:
        return None


def is_panel_owner(app_id):
    path = panel_pidfile()
    try:
        with open(path, encoding="utf-8") as fh:
            line = fh.read().strip()
    except OSError:
        return False
    app, pid, _token = _split_panel_record(line)
    return app == app_id and pid == str(os.getpid())


def write_panel_pid(app_id):
    """Record this process as the open bar panel, keeping its open token when it has one.

    bar-panel.sh and claim_bar_panel() write "APP PID TOKEN". Re-writing the record for
    the same app and pid keeps that token; otherwise a new token is assigned.
    """
    path = panel_pidfile()
    lock_path = path + ".lock"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        token = None
        try:
            with open(path, encoding="utf-8") as fh:
                app, pid, token = _split_panel_record(fh.read())
            if app != app_id or pid != str(os.getpid()):
                token = None
        except OSError:
            token = None
        if not token:
            token = _next_panel_token_locked()
        _atomic_write_text(path, f"{app_id} {os.getpid()} {token}\n")
    return path


def clear_panel_pid(app_id=None):
    path = panel_pidfile()
    try:
        with open(path, encoding="utf-8") as fh:
            line = fh.read().strip()
    except OSError:
        return
    stored_app, stored_pid, _token = _split_panel_record(line)
    if stored_app is None:
        return
    if app_id and stored_app != app_id:
        return
    if stored_pid != str(os.getpid()):
        return
    try:
        os.remove(path)
    except OSError:
        pass


def _panel_pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def _terminate_panel_pid(pid, wait_sec=0.25):
    try:
        pid = int(pid)
    except (ValueError, TypeError):
        return
    if pid <= 1 or pid == os.getpid():
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + float(wait_sec)
    while time.monotonic() < deadline and _panel_pid_alive(pid):
        time.sleep(0.01)


def _panel_closed_just_now(app_id, window_ms=400):
    closed = panel_closed_file()
    try:
        with open(closed, encoding="utf-8") as fh:
            parts = fh.read().strip().split()
    except OSError:
        return False
    if len(parts) != 2 or parts[0] != app_id:
        return False
    try:
        delta = int(time.time() * 1000) - int(parts[1])
    except ValueError:
        return False
    if 0 <= delta < int(window_ms):
        try:
            os.remove(closed)
        except OSError:
            pass
        return True
    return False


def claim_bar_panel(app_id, pid=None):
    """Atomically claim or toggle the shared bar-panel pidfile under flock.

    Matches bar-panel.sh so Python-launched panels (Calendar, Menu, Launcher, Assistant)
    switch directly with shell-launched panels (Sound, Bluetooth, Network, Updater).
    Returns 'toggle' when the same panel was already open (or closed by focus-out on this
    click), or 'open' after signaling any different open panel and claiming the pidfile.
    """
    my_pid = os.getpid() if pid is None else int(pid)
    pid_path = panel_pidfile()
    lock_path = pid_path + ".lock"
    os.makedirs(os.path.dirname(pid_path), exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        stored_app = stored_pid = None
        try:
            with open(pid_path, encoding="utf-8") as fh:
                parts = fh.read().strip().split()
            if len(parts) >= 2:
                stored_app, stored_pid = parts[0], int(parts[1])
        except (OSError, ValueError):
            stored_app = stored_pid = None
        if stored_app and stored_pid and _panel_pid_alive(stored_pid):
            if stored_pid != my_pid:
                _terminate_panel_pid(stored_pid)
            if stored_app == app_id:
                try:
                    os.remove(pid_path)
                except OSError:
                    pass
                return "toggle"
        else:
            if stored_app is not None:
                try:
                    os.remove(pid_path)
                except OSError:
                    pass
            if _panel_closed_just_now(app_id):
                return "toggle"
        _atomic_write_text(pid_path, f"{app_id} {my_pid} {_next_panel_token_locked()}\n")
        return "open"


def close_notification_center():
    """Close the swaync notification center in the background if it is showing (#694).

    swaync is a separate layer surface and is not recorded in the shared bar-panel
    pidfile. Check Hyprland's layers first so that swaync-client is never called
    when the notification center is hidden or swaync is not running.
    """
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None

    def walk(node):
        if isinstance(node, dict):
            if node.get("namespace") == "swaync-control-center":
                return True
            return any(walk(value) for value in node.values())
        if isinstance(node, list):
            return any(walk(value) for value in node)
        return False

    def worker():
        try:
            client = shutil.which("swaync-client")
            if not client:
                return
            layers = hyprctl_json(["layers"], timeout=0.5)
            if not walk(layers):
                return
            subprocess.run(
                [client, "-cp"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError, RecursionError):
            pass

    try:
        thread = threading.Thread(target=worker, name="close-notification-center", daemon=True)
        thread.start()
    except RuntimeError:
        return None
    return thread


def close_other_bar_panel(app_id):
    """Close any other bar panel currently recorded in the shared pidfile."""
    pid_path = panel_pidfile()
    lock_path = pid_path + ".lock"
    os.makedirs(os.path.dirname(pid_path), exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            with open(pid_path, encoding="utf-8") as fh:
                parts = fh.read().strip().split()
        except OSError:
            return False
        if len(parts) < 2:
            return False
        stored_app, stored_pid = parts[0], parts[1]
        own_proxy = _resident_panel.get("proc")
        own_proxy_pid = str(own_proxy.pid) if own_proxy is not None else None
        if stored_app == app_id or stored_pid == str(os.getpid()) or (own_proxy_pid and stored_pid == own_proxy_pid):
            return False
        if _panel_pid_alive(stored_pid):
            _terminate_panel_pid(stored_pid)
        try:
            os.remove(pid_path)
        except OSError:
            pass
        return True


_resident_panel = {"proc": None, "app_id": None, "token": None}

# Proxy process registered in the shared bar-panel pidfile on behalf of a resident
# daemon (anchored demiarch_menu.py menus, anchored app-launcher.py drawer). The
# pidfile protocol closes a panel with SIGTERM, which would stop a resident daemon,
# so the proxy takes the SIGTERM and asks the daemon to hide instead (or SIGTERMs a
# one-shot owner, which exits on its own). Closing the proxy's stdin tells it to
# leave quietly when the panel closes by itself.
_RESIDENT_PROXY_CODE = """
import os, select, signal, subprocess, sys
owner = int(sys.argv[1])
dismiss = sys.argv[2:]
# The first dismiss argument is the open generation (token) this proxy stands for.
# It is exported so the daemon's dismiss command can ignore a close that belongs to
# an older generation (a late close must not hide the panel that opened after it).
if dismiss:
    os.environ["DEMIARCH_PANEL_TOKEN"] = dismiss.pop(0)
parent = os.getppid()
term = []
rfd, wfd = os.pipe()
os.set_blocking(rfd, False)
os.set_blocking(wfd, False)
signal.set_wakeup_fd(wfd, warn_on_full_buffer=False)
signal.signal(signal.SIGTERM, lambda *_: term.append(1))
signal.signal(signal.SIGINT, signal.SIG_IGN)
# SIGTERM is blocked at spawn so a switch right after opening cannot kill the proxy
# before this handler is installed; a pending SIGTERM is delivered once unblocked.
signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
while True:
    if not term:
        try:
            ready, _, _ = select.select([0, rfd], [], [], 0.2)
        except (InterruptedError, OSError):
            ready = []
    else:
        ready = []
    if rfd in ready:
        try:
            os.read(rfd, 64)
        except OSError:
            pass
    if 0 in ready:
        try:
            data = os.read(0, 64)
        except OSError:
            data = b""
        if not data:
            sys.exit(0)
    if term:
        if dismiss:
            try:
                # Fire-and-forget so the proxy exits immediately on SIGTERM instead of
                # deadlocking with the daemon's release_resident_bar_panel() proc.wait()
                # and bar-panel.sh's flock wait loop.
                subprocess.Popen(
                    dismiss,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception:
                pass
        elif owner > 1:
            try:
                os.kill(owner, signal.SIGTERM)
            except OSError:
                pass
        sys.exit(0)
    if os.getppid() != parent:
        sys.exit(0)
"""


def _write_panel_pid_locked(app_id, pid, token=None):
    path = panel_pidfile()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        if token is None:
            token = _next_panel_token_locked()
        _atomic_write_text(path, f"{app_id} {int(pid)} {token}\n")
    return token


def register_resident_bar_panel(app_id, dismiss_cmd=None):
    """Record an open resident-daemon panel in the shared bar-panel pidfile.

    Stores a proxy pid, so bar-panel.sh and close_other_bar_panel() close the panel
    through the normal SIGTERM path without stopping the daemon. dismiss_cmd is the
    daemon's hide command; without it the proxy SIGTERMs this process (one-shot).
    Calling it again for the same open panel keeps the existing proxy.
    """
    app_id = str(app_id or "panel")
    proc = _resident_panel["proc"]
    if proc is not None and proc.poll() is None and _resident_panel["app_id"] == app_id:
        token = _write_panel_pid_locked(app_id, proc.pid, _resident_panel.get("token"))
        _resident_panel["token"] = token
        return proc.pid
    release_resident_bar_panel()
    path = panel_pidfile()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        token = _next_panel_token_locked()
    argv = [sys.executable, "-c", _RESIDENT_PROXY_CODE, str(os.getpid())]
    if dismiss_cmd:
        argv.append(str(token))
    if dismiss_cmd:
        argv.extend(str(part) for part in dismiss_cmd)
    blocked = None
    try:
        blocked = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    except (AttributeError, OSError, ValueError):
        blocked = None
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return None
    finally:
        if blocked is not None:
            signal.pthread_sigmask(signal.SIG_SETMASK, blocked)
    # Reap the proxy promptly when it exits on SIGTERM so kill -0 in bar-panel.sh
    # does not see a zombie waiting for release_resident_bar_panel().
    threading.Thread(target=proc.wait, name="panel-proxy-reap", daemon=True).start()
    _resident_panel["proc"] = proc
    _resident_panel["app_id"] = app_id
    _resident_panel["token"] = token
    _write_panel_pid_locked(app_id, proc.pid, token)
    return proc.pid


def resident_bar_panel_token():
    """Token of this process's currently registered resident panel, or None."""
    return _resident_panel.get("token")


def panel_close_token_is_stale(token):
    """True when a close request names an older open generation than the current one."""
    if token is None or token == "":
        return False
    current = resident_bar_panel_token()
    if current is None:
        return False
    return str(token) != str(current)


def release_resident_bar_panel(app_id=None, token=None):
    """Stop this process's panel proxy and clear the pidfile if it still names it."""
    proc = _resident_panel["proc"]
    if proc is None:
        return
    if app_id and _resident_panel["app_id"] and str(app_id) != _resident_panel["app_id"]:
        return
    if token is not None and str(token) != str(_resident_panel.get("token")):
        return
    _resident_panel["proc"] = None
    _resident_panel["app_id"] = None
    _resident_panel["token"] = None
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=1.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except Exception:
            pass
    path = panel_pidfile()
    try:
        with open(path + ".lock", "w", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                with open(path, encoding="utf-8") as fh:
                    parts = fh.read().strip().split()
            except OSError:
                return
            if len(parts) >= 2 and parts[1] == str(proc.pid):
                try:
                    os.remove(path)
                except OSError:
                    pass
    except OSError:
        pass


def _layer_shell():
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell
        return GtkLayerShell
    except (ImportError, ValueError):
        return None


def _monitor_for_pointer():
    display = Gdk.Display.get_default()
    if display is None:
        return None, 0
    seat = display.get_default_seat()
    pointer = seat.get_pointer() if seat is not None else None
    if pointer is not None:
        _screen, x, y = pointer.get_position()
        monitor = display.get_monitor_at_point(x, y)
        if monitor is not None:
            geom = monitor.get_geometry()
            return monitor, display.get_n_monitors()
    monitor = display.get_primary_monitor() or display.get_monitor(0)
    return monitor, display.get_n_monitors()


POPUP_DIM_DEFAULT_OPACITY = 0.20


def popup_dim_settings():
    """Read the dim preference once, when a popup backdrop opens."""
    enabled, opacity = True, POPUP_DIM_DEFAULT_OPACITY
    try:
        with open(os.path.join(config_home(), "demiarch", "bar.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    if isinstance(cfg, dict):
        if isinstance(cfg.get("popup_dim"), bool):
            enabled = cfg["popup_dim"]
        value = cfg.get("popup_dim_opacity", opacity)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = float(value)
            if value == value and abs(value) != float("inf"):
                opacity = max(0.0, min(1.0, value))
    return enabled, opacity


def popup_dim_color():
    """RGBA scrim derived from the current matugen surface color."""
    enabled, opacity = popup_dim_settings()
    if not enabled or opacity <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    surface = palette()["surface"]
    # Keep the theme's hue while ensuring the scrim darkens even a light surface.
    r, g, b = (int(surface[i:i + 2], 16) / 255.0 * 0.5 for i in (1, 3, 5))
    return (r, g, b, opacity)


def popup_dim_monitor(display, source=None, placer=None):
    """Choose one Gdk monitor for a popup, matching the compositor's target."""
    count = display.get_n_monitors()
    monitors = [display.get_monitor(i) for i in range(count)]
    if count <= 1:
        return monitors[0] if monitors else None
    target = None
    name = None
    if placer is not None:
        candidate = getattr(placer, "_target_monitor_name", None)
        name = candidate if isinstance(candidate, str) and candidate else None
    if isinstance(source, dict) and (not name or source.get("name") == name):
        target = source
    elif os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        listing = hyprctl_json(["monitors"])
        if isinstance(listing, list):
            if name:
                target = next((m for m in listing if isinstance(m, dict) and m.get("name") == name), None)
            if target is None:
                cursor = getattr(placer, "_launch_cursor", None) if placer is not None else None
                point = tuple(cursor) if isinstance(cursor, (tuple, list)) and len(cursor) == 2 else None
                if point is None:
                    pos = hyprctl_json(["cursorpos"])
                    if isinstance(pos, dict) and "x" in pos and "y" in pos:
                        point = (pos["x"], pos["y"])
                target = pick_monitor_for_cursor(listing, point)
    if target is not None:
        (x, y, w, h), _ = monitor_logical_rect(target)
        for monitor in monitors:
            if monitor is None:
                continue
            g = monitor.get_geometry()
            if (g.x, g.y) == (x, y):
                return monitor
        monitor = display.get_monitor_at_point(int(x + w / 2), int(y + h / 2))
        if monitor is not None:
            return monitor
        cx, cy = x + w / 2.0, y + h / 2.0
        best = min(
            (m for m in monitors if m is not None),
            key=lambda m: (
                (m.get_geometry().x + m.get_geometry().width / 2.0 - cx) ** 2
                + (m.get_geometry().y + m.get_geometry().height / 2.0 - cy) ** 2
            ),
            default=None,
        )
        if best is not None:
            return best
    monitor, _ = _monitor_for_pointer()
    return monitor


def same_popup_monitor(a, b):
    if a is None or b is None:
        return False
    if a is b:
        return True
    try:
        ga, gb = a.get_geometry(), b.get_geometry()
        return (ga.x, ga.y, ga.width, ga.height) == (gb.x, gb.y, gb.width, gb.height)
    except AttributeError:
        return False


def draw_popup_dim(cr, color):
    # SOURCE replaces the window background, including with full transparency.
    cr.set_operator(1)
    cr.set_source_rgba(*color)
    cr.paint()
    return False


class _PanelBackdrop:
    """Transparent layer covering the screen so a click outside the panel can close it."""

    def __init__(self, on_click, floating=False, source=None, placer=None, owner=None):
        self.on_click = on_click
        self.windows = []
        self._owner = owner if floating else None
        self._dim_window = None
        self._hidden = False
        LayerShell = _layer_shell()
        display = Gdk.Display.get_default()
        if LayerShell is None or display is None or not LayerShell.is_supported():
            return
        dim_color = popup_dim_color() if floating else (0.0, 0.0, 0.0, 0.0)
        dim_monitor = (popup_dim_monitor(display, source=source, placer=placer)
                       if floating and dim_color[3] > 0 else None)
        bar_h, show_top, show_bottom, auto_hide = bar_settings() if floating else (0, False, False, False)
        for index in range(display.get_n_monitors()):
            window = Gtk.Window()
            window.set_app_paintable(True)
            visual = window.get_screen().get_rgba_visual()
            if visual:
                window.set_visual(visual)
            LayerShell.init_for_window(window)
            if floating:
                # Below floating windows. GTK draws and fades the dim without compositor blur.
                LayerShell.set_namespace(window, FLOATING_BACKDROP_NAMESPACE)
                LayerShell.set_layer(window, LayerShell.Layer.BOTTOM)
                # 0 respects the bars' reserved areas. Auto-hide bars reserve nothing.
                LayerShell.set_exclusive_zone(window, 0)
                if auto_hide:
                    LayerShell.set_margin(window, LayerShell.Edge.TOP, bar_h if show_top else 0)
                    LayerShell.set_margin(window, LayerShell.Edge.BOTTOM, bar_h if show_bottom else 0)
            else:
                # App launcher: keep its dimming backdrop above windows and the bar.
                LayerShell.set_namespace(window, BACKDROP_NAMESPACE)
                LayerShell.set_layer(window, LayerShell.Layer.TOP)
                LayerShell.set_exclusive_zone(window, -1)
            LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.NONE)
            for edge in (LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM,
                         LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT):
                LayerShell.set_anchor(window, edge, True)
            monitor = display.get_monitor(index)
            if monitor is not None:
                LayerShell.set_monitor(window, monitor)
            area = Gtk.DrawingArea()
            window.add(area)
            if floating and same_popup_monitor(monitor, dim_monitor):
                area.connect("draw", lambda _area, cr: draw_popup_dim(cr, dim_color))
                if owner is not None:
                    self._dim_window = window
                    owner._popup_dim_window = window
            window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            window.connect("button-press-event", self._clicked)
            window.connect("delete-event", lambda *_: True)
            self.windows.append(window)
        # The backdrop surfaces belong to the popup's process. The display server removes
        # them if that process is killed; destroying the popup also removes them.
        if floating and owner is not None:
            owner.connect("destroy", lambda *_: self.destroy())

    def _set_window_passthrough(self, window, passthrough):
        try:
            window.set_accept_focus(False)
        except Exception:
            pass
        try:
            gdk_win = window.get_window()
            if gdk_win is not None and hasattr(gdk_win, "set_pass_through"):
                gdk_win.set_pass_through(bool(passthrough))
        except Exception:
            pass

    def _on_window_realize(self, window, *_):
        if self._hidden:
            self._set_window_passthrough(window, True)

    def _clicked(self, *_):
        if self._hidden:
            return False
        self.on_click()
        return True

    def show(self, hidden=False):
        self._hidden = bool(hidden)
        if not hidden and self._dim_window is not None:
            anim = getattr(self._owner, "_popup_opacity_anim", None)
            if isinstance(anim, PopupOpacityAnimation):
                anim.add_target(self._dim_window)
                self._dim_window.set_opacity(anim.value)
        for window in self.windows:
            if hidden:
                if not getattr(window, "_dim_realize_bound", False):
                    window._dim_realize_bound = True
                    window.connect("realize", self._on_window_realize)
                self._set_window_passthrough(window, True)
                try:
                    window.set_opacity(0.0)
                except Exception:
                    pass
            window.show_all()

    def reveal(self):
        self._hidden = False
        for window in self.windows:
            self._set_window_passthrough(window, False)
            if window is not self._dim_window:
                try:
                    window.set_opacity(1.0)
                except Exception:
                    pass

    def hide(self):
        for window in self.windows:
            window.hide()

    def destroy(self):
        if self._dim_window is not None:
            anim = getattr(self._owner, "_popup_opacity_anim", None)
            if isinstance(anim, PopupOpacityAnimation) and self._dim_window in anim.targets:
                anim.targets.remove(self._dim_window)
            if getattr(self._owner, "_popup_dim_window", None) is self._dim_window:
                self._owner._popup_dim_window = None
            self._dim_window = None
        for window in self.windows:
            window.destroy()
        self.windows = []


PANEL_CORNER_GAP = 8  # px between a floating corner popup and the monitor edges (#536)
PANEL_LIST_MAX_HEIGHT = 720  # logical px cap for list-style corner popups
PANEL_DRAG_THRESHOLD = 12  # px drift from last placed spot counts as a user drag
PANEL_OWN_MOVE_SEC = 0.45  # after our move, a shifted position is still ours
PANEL_DEFAULT_BORDER = 3
PANEL_PLACEMENT_GUARD_SEC = 0.35
PANEL_FOCUS_OUT_MS = 120
PANEL_LEAVE_CLOSE_MS = 350


def _hyprland_socket_path():
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig:
        return None
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    path = os.path.join(rt, "hypr", sig, ".socket.sock")
    return path if os.path.exists(path) else None


def _hyprland_socket_request_raw(command, timeout=1.0):
    """Send one raw IPC command to Hyprland's .socket.sock, or return None if unavailable."""
    sock_path = _hyprland_socket_path()
    if not sock_path:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(sock_path)
            sock.sendall(command.encode("utf-8"))
            chunks = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
        return b"".join(chunks).decode("utf-8", "replace")
    except OSError:
        return None


def _hyprland_socket_request(command, timeout=1.0):
    """Send one raw IPC command to Hyprland's .socket.sock, or return None if unavailable."""
    if not (_panel_trace_forwarded or os.environ.get("DEMIARCH_PANEL_TIMING") == "1"):
        return _hyprland_socket_request_raw(command, timeout=timeout)
    started = time.monotonic()
    try:
        return _hyprland_socket_request_raw(command, timeout=timeout)
    finally:
        _panel_trace_socket(command, (time.monotonic() - started) * 1000.0)


def hyprctl_json(args, timeout=1.0):
    """Query Hyprland JSON via .socket.sock (falling back to hyprctl -j <args>)."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    raw = _hyprland_socket_request("j/" + " ".join(str(a) for a in args), timeout=timeout)
    if raw is not None:
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None
    try:
        proc = subprocess.run(
            ["hyprctl", "-j", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return None


def hyprctl_clients_monitors(timeout=1.0):
    """Read clients and monitors in one socket round trip; None means use separate queries."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    raw = _hyprland_socket_request("[[BATCH]]j/clients;j/monitors", timeout=timeout)
    if not raw:
        return None
    try:
        decoder = json.JSONDecoder()
        text = raw.lstrip()
        clients, end = decoder.raw_decode(text)
        text = text[end:].lstrip()
        monitors, end = decoder.raw_decode(text)
        if text[end:].strip() or not isinstance(clients, list) or not isinstance(monitors, list):
            return None
        return clients, monitors
    except ValueError:
        return None


def hyprctl_dispatch(expr, timeout=1.0):
    """Run a single Hyprland dispatcher via .socket.sock (falling back to hyprctl)."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    raw = _hyprland_socket_request(f"/dispatch {expr}", timeout=timeout)
    if raw is not None:
        return raw.strip() in ("ok", "")
    try:
        proc = subprocess.run(
            ["hyprctl", "dispatch", expr],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False



_DEFAULT_HYPRCTL_JSON = hyprctl_json


def bar_settings():
    """Read bar height, visibility and auto-hide from ~/.config/demiarch/bar.json."""
    bar_h = BAR_HEIGHT
    show_top = show_bottom = True
    auto_hide = False
    try:
        cfg_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        with open(os.path.join(cfg_home, "demiarch", "bar.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        if isinstance(cfg, dict):
            bar_h = int(cfg.get("bar_height", BAR_HEIGHT) or BAR_HEIGHT)
            show_top = bool(cfg.get("show_top", True))
            show_bottom = bool(cfg.get("show_bottom", True))
            auto_hide = bool(cfg.get("auto_hide", False))
    except (OSError, ValueError, TypeError):
        pass
    return bar_h, show_top, show_bottom, auto_hide


def monitor_with_bar_reservation(mon):
    """Copy mon, reserving shown bar height when auto-hide leaves reserved at 0."""
    mon = dict(mon)
    reserved = list(mon.get("reserved") or (0, 0, 0, 0))
    while len(reserved) < 4:
        reserved.append(0)
    bar_h, show_top, show_bottom, auto_hide = bar_settings()
    if auto_hide:
        if show_top and int(reserved[1] or 0) == 0:
            reserved[1] = bar_h
        if show_bottom and int(reserved[3] or 0) == 0:
            reserved[3] = bar_h
    mon["reserved"] = reserved
    return mon


def pick_monitor_for_cursor(monitors, cursor=None):
    """Pick the enabled monitor containing cursor (x, y), falling back to focused/closest."""
    enabled = [m for m in (monitors or ()) if isinstance(m, dict) and not m.get("disabled")]
    if not enabled:
        return None
    if cursor is not None:
        cx, cy = float(cursor[0]), float(cursor[1])
        for m in enabled:
            (mx, my, mw, mh), _ = monitor_logical_rect(m)
            if mx <= cx < mx + mw and my <= cy < my + mh:
                return m
        # Fallback to focused before distance so off-edge coords still prefer active screen.
        for m in enabled:
            if m.get("focused"):
                return m
        def _dist2(m):
            (mx, my, mw, mh), _ = monitor_logical_rect(m)
            dx = max(mx - cx, 0.0, cx - (mx + mw))
            dy = max(my - cy, 0.0, cy - (my + mh))
            return dx * dx + dy * dy
        return min(enabled, key=_dist2)
    for m in enabled:
        if m.get("focused"):
            return m
    return enabled[0]


def scale_placement_tolerance(monitor):
    """Logical-px rounding tolerance for fractional-scaled Hyprland monitors (1.0..2.0+)."""
    scale = 1.0
    if isinstance(monitor, dict):
        try:
            scale = float(monitor.get("scale") or 1.0)
        except (TypeError, ValueError):
            scale = 1.0
    if scale <= 0:
        scale = 1.0
    return max(2, int(math.ceil(scale)) + 1)


def compute_panel_geometry(anchor, width, height, monitor,
                           gap=PANEL_CORNER_GAP, border=0, calendar_top_gap=PANEL_CORNER_GAP):
    """Compute logical placement and clamped size for a floating panel on monitor.

    All outputs are in global logical pixels (physical width/height divided by monitor
    scale, with odd transforms rotated), so 4K at 1.5x (2560x1440 logical), 1.25x, 2.0x,
    and 1080p at 1.0x share the exact same coordinate space.
    """
    mon_rect, work_rect = monitor_logical_rect(monitor)
    mx, my, mw, mh = mon_rect
    wx, wy, ww, wh = work_rect
    scale = float(monitor.get("scale") or 1.0) if isinstance(monitor, dict) else 1.0
    if scale <= 0:
        scale = 1.0
    b = max(0, int(round(float(border))))
    req_w = max(1, int(round(float(width))))
    req_h = max(1, int(round(float(height))))
    max_w = max(1, ww - 2 * b)
    max_h = max(1, wh - 2 * b)
    w = min(req_w, max_w)
    h = min(req_h, max_h)
    norm_anchor = normalize_panel_anchor(anchor, default="southeast")
    tx, ty = compute_popup_position(
        norm_anchor, w, h, monitor,
        gap=gap, border=b, calendar_top_gap=calendar_top_gap,
    )
    return {
        "anchor": norm_anchor,
        "scale": scale,
        "monitor_rect": mon_rect,
        "work_area": work_rect,
        "size": (w, h),
        "target": (tx, ty),
        "tolerance": scale_placement_tolerance(monitor),
    }


def compute_popup_position(anchor, width, height, monitor,
                           gap=PANEL_CORNER_GAP, border=0, calendar_top_gap=PANEL_CORNER_GAP):
    """Compute global logical (x, y) for a floating popup on monitor's usable work area."""
    (mx, my, mw, mh), (wx, wy, ww, wh) = monitor_logical_rect(monitor)
    w = max(1, int(round(float(width))))
    h = max(1, int(round(float(height))))
    b = max(0, int(round(float(border))))
    norm = normalize_panel_anchor(anchor, default="southeast")
    if norm == "calendar":
        tx = wx + (ww - w) // 2
        ty = wy + max(0, int(calendar_top_gap)) + b
    elif norm == "center":
        tx = wx + (ww - w) // 2
        ty = wy + (wh - h) // 2
    else:
        edges = norm if norm in ANCHORS else "southeast"
        inset = max(0, int(gap)) + b
        if "west" in edges:
            tx = wx + inset
        elif "east" in edges:
            tx = wx + ww - w - inset
        else:
            tx = wx + (ww - w) // 2
        if "north" in edges:
            ty = wy + inset
        elif "south" in edges:
            ty = wy + wh - h - inset
        else:
            ty = wy + (wh - h) // 2
    min_x = wx + b
    max_x = wx + ww - w - b
    tx = min_x if max_x < min_x else max(min_x, min(tx, max_x))
    min_y = wy + b
    max_y = wy + wh - h - b
    ty = min_y if max_y < min_y else max(min_y, min(ty, max_y))
    # Keep the whole panel inside the monitor's logical rect, not only the work area.
    tx = max(mx, min(tx, mx + mw - w))
    ty = max(my, min(ty, my + mh - h))
    return int(tx), int(ty)


def find_popup_client(clients, wm_class, pid=None):
    """Find our mapped popup window in hyprctl clients JSON."""
    found = _find_popup_client(clients, wm_class, pid)
    panel_debug_log(
        "class-lookup", wm_class=wm_class, pid=pid,
        found=bool(found), client_class=(found or {}).get("class"),
    )
    return found


def _find_popup_client(clients, wm_class, pid=None):
    if not clients or not wm_class:
        return None
    fallback = None
    for c in clients:
        if not isinstance(c, dict) or not c.get("mapped", True):
            continue
        if c.get("class") != wm_class or not c.get("address"):
            continue
        if pid is not None and c.get("pid") == pid:
            return c
        if fallback is None:
            fallback = c
    return fallback



PANEL_EARLY_SIZES = {
    # Network and Bluetooth wait for the first data load before they are mapped, so the
    # fitted content size is known before the first visible frame. A fixed early size
    # cannot match both 4K and 1080p loaded heights.
}


def prepare_corner_placement(anchor, wm_class, gap=PANEL_CORNER_GAP, border=None,
                             calendar_top_gap=PANEL_CORNER_GAP, cursor=None, pid=None, size=None):
    """Register a one-shot window.open handler that places a corner popup before it is shown.

    Same pattern as prepare_settings_placement (#642): hyprctl eval installs hl.on("window.open"),
    and the handler sizes nothing unless the popup is larger than the work area, then moves it
    to the anchored corner of the pointer's monitor. It removes itself after that window.
    """
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    pid = os.getpid() if pid is None else int(pid)
    anchor = normalize_panel_anchor(anchor, default="southeast")
    if border is None:
        border = PANEL_DEFAULT_BORDER
        opt = hyprctl_json(["getoption", "general:border_size"])
        if isinstance(opt, dict) and isinstance(opt.get("int"), (int, float)):
            border = max(0, int(opt["int"]))
    bar_h, show_top, show_bottom, auto_hide = bar_settings()
    cx = cy = "nil"
    if cursor is not None:
        cx, cy = float(cursor[0]), float(cursor[1])
    log_path = ""
    if popup_debug_enabled():
        try:
            log_path = os.path.join(secure_runtime_dir(), "demiarch-popup.log")
        except OSError:
            log_path = ""
    lua = """
local sub
local anchor = %s
local gap = %d
local border = %d
local cal_gap = %d
local bar_h = %d
local show_top = %s
local show_bottom = %s
local auto_hide = %s
local launch_x = %s
local launch_y = %s
local log_path = %s
local placed_x, placed_y, placed_w, placed_h
local function logical(m)
  local mw, mh = m.size.width, m.size.height
  if (m.transform or 0) %% 2 == 1 then mw, mh = mh, mw end
  local scale = m.scale or 1
  if scale <= 0 then scale = 1 end
  mw = math.max(1, math.floor(mw / scale + 0.5))
  mh = math.max(1, math.floor(mh / scale + 0.5))
  return mw, mh
end
local function pick(fallback)
  local cx, cy = launch_x, launch_y
  if cx == nil then
    local cp = hl.get_cursor_pos()
    if cp ~= nil then cx, cy = cp.x, cp.y end
  end
  if cx == nil then return fallback end
  local mons = hl.get_monitors()
  if mons == nil then return fallback end
  for _, cand in ipairs(mons) do
    local cw, ch = logical(cand)
    if cx >= cand.x and cx < cand.x + cw and cy >= cand.y and cy < cand.y + ch then
      return cand
    end
  end
  return fallback
end
local function work(m)
  local mw, mh = logical(m)
  local r = m.reserved or {}
  local left = math.max(0, r.left or 0)
  local top = math.max(0, r.top or 0)
  local right = math.max(0, r.right or 0)
  local bottom = math.max(0, r.bottom or 0)
  if auto_hide then
    if show_top and top == 0 then top = bar_h end
    if show_bottom and bottom == 0 then bottom = bar_h end
  end
  local wx = m.x + left
  local wy = m.y + top
  local ww = math.max(1, mw - left - right)
  local wh = math.max(1, mh - top - bottom)
  return wx, wy, ww, wh
end
local function target(m, w, h)
  local wx, wy, ww, wh = work(m)
  local tx, ty
  if anchor == "calendar" then
    tx = wx + math.floor((ww - w) / 2)
    ty = wy + math.max(0, cal_gap) + border
  elseif anchor == "center" then
    tx = wx + math.floor((ww - w) / 2)
    ty = wy + math.floor((wh - h) / 2)
  else
    local inset = math.max(0, gap) + border
    if string.find(anchor, "west", 1, true) then
      tx = wx + inset
    elseif string.find(anchor, "east", 1, true) then
      tx = wx + ww - w - inset
    else
      tx = wx + math.floor((ww - w) / 2)
    end
    if string.find(anchor, "north", 1, true) then
      ty = wy + inset
    elseif string.find(anchor, "south", 1, true) then
      ty = wy + wh - h - inset
    else
      ty = wy + math.floor((wh - h) / 2)
    end
  end
  local min_x = wx + border
  local max_x = wx + ww - w - border
  if max_x < min_x then tx = min_x else tx = math.max(min_x, math.min(tx, max_x)) end
  local min_y = wy + border
  local max_y = wy + wh - h - border
  if max_y < min_y then ty = min_y else ty = math.max(min_y, math.min(ty, max_y)) end
  local mw, mh = logical(m)
  tx = math.max(m.x, math.min(tx, m.x + mw - w))
  ty = math.max(m.y, math.min(ty, m.y + mh - h))
  return math.floor(tx), math.floor(ty)
end
local function log_target(w, tx, ty, width, height)
  if log_path == "" then return end
  local f = io.open(log_path, "a")
  if f == nil then return end
  f:write(string.format("pid=%%d [placer] compositor_target anchor=%%s class=%%s at=%%d,%%d size=%%dx%%d\\n",
    w.pid or 0, anchor, tostring(w.class), tx, ty, width, height))
  f:close()
end
sub = hl.on("window.open", function(w)
  if w == nil or w.pid ~= %d then return end
  if w.class ~= %s and w.initial_class ~= %s then return end
  sub:remove()
  if w.monitor == nil or not w.floating then return end
  local m = pick(w.monitor)
  if m == nil then return end
  local width = math.max(1, math.floor((w.size and w.size.x or 1) + 0.5))
  local height = math.max(1, math.floor((w.size and w.size.y or 1) + 0.5))
  local want_w = %d
  local want_h = %d
  if want_w > 0 then width = want_w end
  if want_h > 0 then height = want_h end
  local _, _, ww, wh = work(m)
  local max_w = math.max(1, ww - 2 * border)
  local max_h = math.max(1, wh - 2 * border)
  local sel = "address:" .. w.address
  if want_w > 0 or want_h > 0 or width > max_w or height > max_h then
    width = math.min(width, max_w)
    height = math.min(height, max_h)
    if width ~= math.floor((w.size and w.size.x or width) + 0.5) or height ~= math.floor((w.size and w.size.y or height) + 0.5) then
      hl.dispatch(hl.dsp.window.resize({ x = width, y = height, window = sel }))
    end
  end
  hl.dispatch(hl.dsp.window.tag({ tag = "+demiarch-popup-hidden", window = sel }))
  local tx, ty = target(m, width, height)
  hl.dispatch(hl.dsp.window.move({ x = tx, y = ty, window = sel }))
  placed_x, placed_y, placed_w, placed_h = tx, ty, width, height
  log_target(w, tx, ty, width, height)
end)
""" % (
        _lua_string(anchor),
        int(gap),
        int(border),
        int(calendar_top_gap),
        int(bar_h),
        "true" if show_top else "false",
        "true" if show_bottom else "false",
        "true" if auto_hide else "false",
        cx,
        cy,
        _lua_string(log_path),
        pid,
        _lua_string(wm_class),
        _lua_string(wm_class),
        int(size[0]) if size else 0,
        int(size[1]) if size else 0,
    )
    ok = False
    raw = _hyprland_socket_request(f"/eval {lua}", timeout=2.0)
    if raw is not None:
        ok = raw.strip() in ("ok", "")
    else:
        try:
            proc = subprocess.run(["hyprctl", "eval", lua], capture_output=True, text=True, timeout=2)
            ok = proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
    popup_debug_log(
        "placer", "handler_registered",
        anchor=anchor, wm_class=wm_class, pid=pid, border=border,
        gap=gap, auto_hide=auto_hide, bar_height=bar_h, cursor=cursor, ok=ok,
    )
    return ok



POPUP_OPEN_ANIM_MS = 50
POPUP_CLOSE_ANIM_MS = 90
_popup_anim_enabled_cache = None


def _popup_anim_setting_enabled():
    """popup_anim in bar.json, default on."""
    try:
        cfg_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        with open(os.path.join(cfg_home, "demiarch", "bar.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return True
    if not isinstance(cfg, dict) or "popup_anim" not in cfg:
        return True
    value = cfg.get("popup_anim")
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "off", "no", "0")
    return bool(value)


def _hyprland_animations_enabled():
    """Read animations:enabled once. Any failure means animations are off."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    try:
        opt = hyprctl_json(["getoption", "animations:enabled"], timeout=0.3)
    except Exception:
        return False
    if not isinstance(opt, dict):
        return False
    for key in ("int", "float"):
        if key in opt:
            try:
                return float(opt[key]) != 0.0
            except (TypeError, ValueError):
                return False
    if "bool" in opt:
        return bool(opt["bool"])
    return False


_popup_anim_lock = threading.RLock()
_popup_anim_prefetch = None


def popup_animation_enabled():
    """True when popup open/close fades should run. Cached after the first call.

    Never blocks reveal on an in-flight background hyprctl read: if bar.json disables
    popup_anim, returns False synchronously; if bar.json enables it and the background
    Hyprland animations:enabled probe is still running, defaults to fading synchronously.
    """
    global _popup_anim_enabled_cache
    if _popup_anim_enabled_cache is not None:
        return _popup_anim_enabled_cache
    if not _popup_anim_setting_enabled():
        _popup_anim_enabled_cache = False
        return False
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        _popup_anim_enabled_cache = False
        return False
    prefetch = _popup_anim_prefetch
    if prefetch is not None and prefetch.is_alive() and prefetch is not threading.current_thread():
        return True
    with _popup_anim_lock:
        if _popup_anim_enabled_cache is None:
            try:
                _popup_anim_enabled_cache = bool(
                    _popup_anim_setting_enabled() and _hyprland_animations_enabled()
                )
            except Exception:
                _popup_anim_enabled_cache = False
        return _popup_anim_enabled_cache


def prefetch_popup_animation():
    """Start the single startup read of the popup animation settings."""
    global _popup_anim_prefetch
    if _popup_anim_enabled_cache is not None:
        return
    if _popup_anim_prefetch is not None and _popup_anim_prefetch.is_alive():
        return
    try:
        _popup_anim_prefetch = threading.Thread(
            target=popup_animation_enabled, name="demiarch-popup-anim", daemon=True)
        _popup_anim_prefetch.start()
    except RuntimeError:
        _popup_anim_prefetch = None


def _ease_out_cubic(t):
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else float(t)
    return 1.0 - (1.0 - t) ** 3


class PopupOpacityAnimation:
    """Fade one or more GTK widgets by opacity only.

    Window position and size are never changed. Extra widgets or windows, such as a
    later backdrop, can be added with add_target() and follow the same opacity curve.
    """

    def __init__(self, targets=None, clock=None):
        self.targets = []
        self._clock = clock or time.monotonic
        self._source = None
        self._tick_id = None
        self._tick_widget = None
        self.driver = None
        self._start_value = 0.0
        self._end_value = 1.0
        self._duration = POPUP_OPEN_ANIM_MS / 1000.0
        self._started_at = 0.0
        self._on_done = None
        self.running = False
        self.value = 0.0
        self._tick_count = 0
        self._last_applied = None
        if targets:
            for target in targets:
                self.add_target(target)

    def add_target(self, widget):
        if widget is not None and widget not in self.targets:
            self.targets.append(widget)

    def _apply(self, value):
        val = float(value)
        self.value = val
        if (self._last_applied is not None
                and val not in (0.0, 1.0)
                and abs(val - self._last_applied) < 1e-4):
            return
        self._last_applied = val
        for widget in list(self.targets):
            try:
                widget.set_opacity(val)
            except Exception:
                pass

    def start(self, start, end, duration_ms, on_done=None):
        self.stop(apply_end=False)
        self._start_value = float(start)
        self._end_value = float(end)
        self._duration = max(0.001, float(duration_ms) / 1000.0)
        self._on_done = on_done
        self._started_at = self._clock()
        self._tick_count = 0
        self._last_applied = None
        self.running = True
        self.driver = None
        self._apply(self._start_value)
        # Drive the fade from the widget's frame clock so every display refresh gets
        # its own opacity step. A GLib timer is only the fallback when no realized
        # widget (or no frame clock) is available, e.g. headless tests.
        widget = self._frame_clock_widget()
        if widget is not None:
            try:
                self._tick_id = widget.add_tick_callback(self._on_frame_tick)
                self._tick_widget = widget
                self.driver = "frame-clock"
            except Exception:
                self._tick_id = None
        if self.driver is None:
            self._source = GLib.timeout_add(16, self._tick)
            self.driver = "timer"
        return self

    def _frame_clock_widget(self):
        if self._clock is not time.monotonic:
            return None
        for widget in self.targets:
            try:
                if (hasattr(widget, "add_tick_callback") and hasattr(widget, "get_realized")
                        and widget.get_realized() and widget.get_frame_clock() is not None):
                    return widget
            except Exception:
                continue
        return None

    def _on_frame_tick(self, _widget, _frame_clock):
        if self._tick():
            return True
        self._tick_id = None
        return False

    def stop(self, apply_end=False):
        if self._source is not None:
            try:
                GLib.source_remove(self._source)
            except Exception:
                pass
            self._source = None
        tick_id = getattr(self, "_tick_id", None)
        if tick_id is not None:
            widget = getattr(self, "_tick_widget", None)
            try:
                if widget is not None:
                    widget.remove_tick_callback(tick_id)
            except Exception:
                pass
            self._tick_id = None
        self.running = False
        if apply_end:
            self._apply(self._end_value)

    def _tick(self):
        if not self.running:
            self._source = None
            return False
        now = self._clock()
        elapsed = now - self._started_at
        # Progress follows the real clock from the moment the fade starts, so a slow
        # first paint never stretches the fade past its duration.
        self._tick_count += 1
        t = elapsed / self._duration
        if t >= 1.0:
            self._apply(self._end_value)
            self.running = False
            self._source = None
            if self._end_value >= 1.0:
                trace = getattr(self, "_panel_trace", None)
                if trace is not None:
                    if not trace["opacity_done"]:
                        trace["opacity_done"] = True
                        _panel_trace_write(trace, "opacity_90", driver=self.driver)
                    _panel_trace_write(trace, "fade_done", ticks=self._tick_count, driver=self.driver)
                panel_timing_log(getattr(self, "_panel_name", "panel"), "fade_done", ticks=self._tick_count, driver=self.driver)
            done = self._on_done
            self._on_done = None
            if done is not None:
                done()
            return False
        eased = _ease_out_cubic(t)
        value = self._start_value + (self._end_value - self._start_value) * eased
        self._apply(value)
        trace = getattr(self, "_panel_trace", None)
        if trace is not None and not trace["opacity_done"] and value >= 0.9:
            trace["opacity_done"] = True
            _panel_trace_write(trace, "opacity_90", driver=self.driver)
        return True


def start_popup_open_animation(window, start_opacity=0.0):
    """Fade a revealed popup (and its pre-mapped dim backdrop) from 0 to 1. No geometry change."""
    if window is None:
        return None
    targets = [window]
    dim = getattr(window, "_popup_dim_window", None)
    if dim is not None:
        targets.append(dim)
    if not popup_animation_enabled():
        panel_name = getattr(window, "_panel_class", None) or window.get_title() or "panel"
        panel_timing_log(panel_name, "first_visible_frame", driver="instant", duration_ms=0)
        if _panel_trace_on():
            trace = getattr(window, "_panel_trace", None)
            if isinstance(trace, dict):
                _panel_trace_write(trace, "first_visible_frame", driver="instant", duration_ms=0)
                _panel_trace_write(trace, "opacity_90", driver="instant")
                _panel_trace_write(trace, "fade_done", ticks=0, driver="instant")
        for target in targets:
            try:
                target.set_opacity(1.0)
            except Exception:
                pass
        return None
    anim = PopupOpacityAnimation(targets)
    anim._panel_name = getattr(window, "_panel_class", None) or window.get_title() or "panel"
    window._popup_opacity_anim = anim
    if _panel_trace_on():
        trace = getattr(window, "_panel_trace", None)
        if isinstance(trace, dict):
            anim._panel_trace = trace
            _panel_trace_write(trace, "first_visible_frame", driver="starting", duration_ms=POPUP_OPEN_ANIM_MS)
    panel_timing_log(anim._panel_name, "first_visible_frame", driver="starting", duration_ms=POPUP_OPEN_ANIM_MS)
    anim.start(float(start_opacity), 1.0, POPUP_OPEN_ANIM_MS)
    return anim


def popup_close_should_fade(window, placer):
    if window is None:
        return False
    if placer is not None and (not placer._active or placer._hidden_for_placement):
        return False
    if not popup_animation_enabled():
        return False
    try:
        if not window.get_mapped():
            return False
        if float(window.get_opacity()) <= 0.01:
            return False
    except Exception:
        return False
    return True


def start_popup_close_animation(window, on_done):
    anim = getattr(window, "_popup_opacity_anim", None)
    if anim is not None:
        anim.stop(apply_end=False)
    try:
        current = float(window.get_opacity())
    except Exception:
        current = 1.0
    targets = [window]
    dim = getattr(window, "_popup_dim_window", None)
    if dim is not None:
        targets.append(dim)
    anim = PopupOpacityAnimation(targets)
    window._popup_opacity_anim = anim
    anim.start(current, 0.0, POPUP_CLOSE_ANIM_MS, on_done=on_done)
    return anim



POPUP_SIGNAL_EXIT_FALLBACK_SEC = 0.25
POPUP_SHUTDOWN_DEFERRED = object()
_popup_signal_fallback_timer = None


def arm_popup_signal_fallback(signum=15):
    """Force the process to exit if a fade after a termination signal never completes."""
    global _popup_signal_fallback_timer
    if _popup_signal_fallback_timer is not None:
        return _popup_signal_fallback_timer

    def _exit():
        try:
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(128 + int(signum))

    timer = threading.Timer(POPUP_SIGNAL_EXIT_FALLBACK_SEC, _exit)
    timer.daemon = True
    timer.name = "demiarch-popup-exit"
    _popup_signal_fallback_timer = timer
    timer.start()
    return timer


def popup_signal_fade(window, placer=None):
    """Defer a termination signal only for a revealed popup in a running main loop."""
    try:
        if window is None or Gtk.main_level() <= 0:
            return False
        if placer is None:
            placer = getattr(window, "_placer", None)
        if getattr(window, "_popup_fading_out", False):
            return True
        return popup_close_should_fade(window, placer)
    except Exception:
        return False


def handle_corner_popup_signal(window, signum):
    """Fade a revealed corner popup out; otherwise destroy it synchronously and exit."""
    placer = getattr(window, "_placer", None)
    if popup_signal_fade(window, placer):
        arm_popup_signal_fallback(signum)
        try:
            if not getattr(window, "_close_fading", False):
                # Gtk.Window.close() queues the request; start the fade synchronously.
                window._on_delete_event()
            if getattr(window, "_close_fading", False):
                return
        except Exception:
            pass
    anim = getattr(window, "_popup_opacity_anim", None)
    if anim is not None:
        try:
            anim.stop()
        except Exception:
            pass
    if placer is not None:
        try:
            placer.stop()
        except Exception:
            pass
    for action in (window.hide, window.destroy, Gdk.flush):
        try:
            action()
        except Exception:
            pass
    raise SystemExit(128 + int(signum))


def install_popup_sigterm_fade(window):
    """Handle the bar toggle's SIGTERM for a floating corner popup."""
    import signal as _signal

    def _handler(signum, _frame):
        handle_corner_popup_signal(window, signum)

    try:
        _signal.signal(_signal.SIGTERM, _handler)
    except (OSError, ValueError):
        pass


class FloatingPopupPlacer:
    """Keep a floating popup anchored on the cursor's monitor without blocking GTK (#536).

    Hyprland's static move rules run once on first map on the focused monitor and do not
    re-anchor when async content resizes the popup. This controller runs hyprctl queries
    and moves in a background thread: it places the popup in the cursor monitor's usable
    work area (accounting for scale, rotation, negative offsets, reserved bar zones and
    border size), moves it across monitors if needed, and re-anchors on resize until the
    user drags the window.
    """

    def __init__(self, window, anchor, wm_class, gap=PANEL_CORNER_GAP,
                 calendar_top_gap=PANEL_CORNER_GAP, on_guard=None, hypr_query=None,
                 hypr_dispatch=None, pid=None, early_size=None):
        self.window = window
        self.anchor = anchor
        self.wm_class = wm_class
        self.gap = gap
        self.calendar_top_gap = calendar_top_gap
        self._on_guard = on_guard
        self._hypr_query = hypr_query or hyprctl_json
        self._hypr_dispatch = hypr_dispatch or hyprctl_dispatch
        self._pid = os.getpid() if pid is None else pid
        self._active = True
        self._user_dragged = False
        self._placed_once = False
        self._pre_place_pos = None
        self._compositor_placed = False
        self._hidden_for_placement = False
        self._content_ready = True
        self._reveal_deadline = None
        self._seen_size = None
        self._early_size = early_size
        self._own_target = None
        self._own_dispatch_at = 0.0
        self._last_placed_pos = None
        self._last_placed_size = None
        self._target_monitor_name = None
        self._launch_cursor = None
        self._border_size = None
        self._last_alloc = None
        self._fitted_size = None
        self._fit_pending = False
        self._resize_source = None
        self._first_idle_source = None
        self._initial_poll_source = None
        self._initial_poll_attempts = 0
        self._slide_defer_count = 0
        self._settle_source = None
        self._last_reserved = None
        self._lock = threading.Lock()
        self._running = False
        self._pending = False
        self._last_trigger = "init"
        self._reveal_callbacks = []
        self._trace = None
        if window is not None and _panel_trace_on():
            _panel_trace_attach(self)
        self._capture_launch_cursor()
        popup_debug_log(
            "placer", "init",
            anchor=anchor, wm_class=wm_class,
            hyprland=self._hyprland_available(),
        )
        # All anchored floating panels create a placer once, when they open.
        if (window is not None and self._hypr_query is hyprctl_json
                and not getattr(window, "_cancelled", False)):
            close_notification_center()
        # Register before the window is shown so the compositor places it on open.
        # Hyprland rules set border_size = 0, no_shadow, no_blur, so GTK opacity 0.0
        # hides both content and border completely until reveal.
        self._register_compositor_placement()
        if window is not None and self._hyprland_available():
            self._hidden_for_placement = True
            panel_debug_log("hide-for-placement", wm_class=wm_class, where="placer-init")
            self._reveal_deadline = time.monotonic()
            try:
                window.set_opacity(0.0)
                window.set_accept_focus(False)
            except Exception:
                pass
            GLib.timeout_add(250, self._safety_reveal)
        if window is not None:
            panel_timing_log(wm_class, "window_built", anchor=anchor)
            window.connect("size-allocate", self._on_size_allocate)
            window.connect("destroy", self._on_destroy)
            if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
                prefetch_popup_animation()

    def _geometry_batch(self):
        if self._hypr_query is _DEFAULT_HYPRCTL_JSON and hyprctl_json is _DEFAULT_HYPRCTL_JSON:
            return hyprctl_clients_monitors()
        return None

    def _hyprland_available(self):
        if self._hypr_query is not hyprctl_json:
            return True
        return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))

    def _capture_launch_cursor(self):
        if not self._hyprland_available():
            return
        if self._hypr_query is not hyprctl_json:
            pos = self._hypr_query(["cursorpos"])
            if isinstance(pos, dict) and "x" in pos and "y" in pos:
                self._launch_cursor = (pos["x"], pos["y"])
            return
        def _grab():
            pos = self._hypr_query(["cursorpos"])
            if isinstance(pos, dict) and "x" in pos and "y" in pos:
                self._launch_cursor = (pos["x"], pos["y"])
        threading.Thread(target=_grab, daemon=True).start()

    def _get_border_size(self):
        # Corner popups and Calendar set border_size = 0 in rules.lua and draw their
        # border in GTK CSS (#697), so Hyprland's compositor border around them is 0.
        if self._border_size is None:
            self._border_size = 0
        return self._border_size


    def _register_compositor_placement(self):
        """Install the one-shot window.open handler before this popup is shown."""
        if not self._hyprland_available() and self._hypr_query is hyprctl_json:
            return
        cursor = self._launch_cursor
        if cursor is None and self._hypr_query is not hyprctl_json:
            pos = self._hypr_query(["cursorpos"])
            if isinstance(pos, dict) and "x" in pos and "y" in pos:
                cursor = (pos["x"], pos["y"])
        border = self._get_border_size()
        early = getattr(self, "_early_size", None)
        self._compositor_placed = prepare_corner_placement(
            self.anchor, self.wm_class, gap=self.gap, border=border,
            calendar_top_gap=self.calendar_top_gap, cursor=cursor, pid=self._pid,
            size=early,
        )

    def _on_size_allocate(self, _widget, alloc):
        if not self._active or self._user_dragged:
            return
        if not self.window.get_mapped():
            return
        size = (int(alloc.width), int(alloc.height))
        if size[0] <= 1 or size[1] <= 1 or size == self._last_alloc:
            return
        previous = self._last_alloc
        self._last_alloc = size
        if previous is None:
            panel_timing_log(self.wm_class, "mapped", anchor=self.anchor, size=size)
        popup_debug_log("placer", "signal", signal="size-allocate", wm_class=self.wm_class,
                        alloc=size, placed_once=self._placed_once)
        # The open handler already placed the first size. Later growth is re-anchored once.
        # If compositor placement did not register, schedule an initial placement now.
        if previous is None or previous == size:
            if self._seen_size is None:
                self._seen_size = size
            if not self._compositor_placed and not self._placed_once:
                self._last_trigger = "size-allocate-fallback"
                self.schedule(initial=True)
            return
        if self._resize_source is not None:
            GLib.source_remove(self._resize_source)
        self._resize_source = GLib.timeout_add(40, self._on_resize_timeout)

    def set_fitted_size(self, width, height, mapped):
        """Apply the size requested by _fit_height. Only corner panels call this."""
        size = (int(width), int(height))
        if size == self._fitted_size:
            return
        initial = self._fitted_size is None
        self._fitted_size = size
        self._fit_pending = True
        will_schedule = bool(mapped or not initial)
        popup_debug_log(
            "placer", "signal", signal="set-fitted-size", wm_class=self.wm_class,
            size=size, mapped=mapped, initial=initial, will_schedule=will_schedule,
        )
        # A fit requested before the window is mapped is the size the open handler sees.
        if will_schedule and mapped and not initial:
            self._last_trigger = "set-fitted-size"
            self.schedule(initial=False)
        elif will_schedule and mapped and initial and self._fitted_size != self._seen_size:
            self._last_trigger = "set-fitted-size"
            self.schedule(initial=False)

    def _on_resize_timeout(self):
        self._resize_source = None
        self._last_trigger = "size-allocate-timeout"
        self.schedule(initial=False)
        return False

    def _on_destroy(self, *_):
        self.stop()

    def mark_content_ready(self):
        self._content_ready = True
        if self._hidden_for_placement:
            self.schedule(initial=True)

    def _set_input_passthrough(self, passthrough):
        win = self.window
        if win is None:
            return
        try:
            win.set_accept_focus(not passthrough)
        except Exception:
            pass
        try:
            gdk_win = win.get_window()
            if gdk_win is not None and hasattr(gdk_win, 'set_pass_through'):
                gdk_win.set_pass_through(bool(passthrough))
        except Exception:
            pass

    def _reveal_window(self, force=False):
        if not self._active or not self._hidden_for_placement or self.window is None:
            return False
        if not force and not self._placement_confirmed():
            return False
        self._hidden_for_placement = False
        trace = getattr(self, "_trace", None)
        if trace is not None and not trace["confirmed"]:
            # The worker passes force=True only after confirming, and logs it first.
            _panel_trace_slide(trace, force=True)
            _panel_trace_write(trace, "placement_confirmed" if not force else "placement_unconfirmed",
                               socket_ms=round(trace["socket_ms"], 2),
                               socket_calls=trace["socket_calls"])
        panel_debug_log("reveal", wm_class=self.wm_class, force=bool(force))
        if getattr(self, "_compositor_placed", False):
            try:
                address = getattr(self, "_client_address", None)
                if not address:
                    client = find_popup_client(self._hypr_query(["clients"]), self.wm_class, pid=self._pid)
                    if client and client.get("address"):
                        address = client.get("address")
                if address:
                    sel = f"window = 'address:{address}'"
                    expr = f"hl.dsp.window.tag({{ tag = '-demiarch-popup-hidden', {sel} }})"
                    if self._hypr_dispatch is hyprctl_dispatch:
                        # The tag only disables blur, so dropping it must not hold up the
                        # GTK fade: run the real hyprctl call off the GTK thread.
                        threading.Thread(
                            target=self._hypr_dispatch, args=(expr,), daemon=True,
                        ).start()
                    else:
                        self._hypr_dispatch(expr)
            except Exception:
                pass
        # Unmask the pre-mapped dim backdrop before starting the joint open fade (#691).
        callbacks = list(getattr(self, "_reveal_callbacks", []))
        self._reveal_callbacks = []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass
        try:
            # Fade content, GTK CSS border, and pre-mapped dim backdrop together.
            start_popup_open_animation(self.window)
        except Exception:
            for target in (self.window, getattr(self.window, "_popup_dim_window", None)):
                if target is not None:
                    try:
                        target.set_opacity(1.0)
                    except Exception:
                        pass
        self._set_input_passthrough(False)
        self._schedule_settle_check()
        return False

    def _schedule_settle_check(self):
        if (not self._active or self._user_dragged
                or self._hypr_query is not hyprctl_json
                or self._settle_source is not None):
            return
        def _run_settle():
            self._settle_source = None
            if self._active and not self._user_dragged:
                threading.Thread(target=self.settle_check, daemon=True).start()
            return False
        self._settle_source = GLib.timeout_add(180, _run_settle)

    def settle_check(self):
        """Re-verify final logical position after fade/hyprfocus settle using fresh monitor geometry."""
        trace = getattr(self, "_trace", None)
        if trace is None:
            return self._settle_check()
        started = time.monotonic()
        try:
            return self._settle_check()
        finally:
            _panel_trace_write(trace, "settle_check",
                               duration_ms=round((time.monotonic() - started) * 1000.0, 2))

    def _settle_check(self):
        """Re-verify final logical position after fade/hyprfocus settle using fresh monitor geometry."""
        if not self._active or self._user_dragged or self._hidden_for_placement:
            return False
        self._last_query_snapshot = None
        batch = self._geometry_batch()
        clients = batch[0] if batch is not None else self._hypr_query(["clients"])
        client = find_popup_client(clients, self.wm_class, pid=self._pid)
        if client is None or not client.get("address"):
            return False
        monitors = batch[1] if batch is not None else self._hypr_query(["monitors"])
        if not isinstance(monitors, list) or not monitors:
            return False
        target_mon = None
        if self._target_monitor_name:
            target_mon = next(
                (m for m in monitors
                 if isinstance(m, dict) and not m.get("disabled")
                 and m.get("name") == self._target_monitor_name),
                None,
            )
        at = client.get("at") or [0, 0]
        cx, cy = int(round(float(at[0]))), int(round(float(at[1])))
        if target_mon is None:
            target_mon = pick_monitor_for_cursor(monitors, (cx, cy))
        if target_mon is None:
            return False
        target_mon = monitor_with_bar_reservation(target_mon)
        border = self._get_border_size()
        tol = scale_placement_tolerance(target_mon)
        csize = client.get("size") or [0, 0]
        w, h = int(round(float(csize[0]))), int(round(float(csize[1])))
        if w <= 1 or h <= 1:
            return False
        tx, ty = compute_popup_position(
            self.anchor, w, h, target_mon,
            gap=self.gap, border=border, calendar_top_gap=self.calendar_top_gap,
        )
        dx, dy = abs(cx - tx), abs(cy - ty)
        if dx <= tol and dy <= tol:
            return False
        if dx > PANEL_DRAG_THRESHOLD or dy > PANEL_DRAG_THRESHOLD:
            return False
        addr = str(client["address"])
        sel = f"window = 'address:{addr}'"
        move_ok = self._hypr_dispatch(f"hl.dsp.window.move({{ x = {tx}, y = {ty}, {sel} }})")
        self._own_target = (int(tx), int(ty))
        self._last_placed_pos = (int(tx), int(ty))
        self._last_placed_size = (w, h)
        self._last_reserved = tuple(target_mon.get("reserved") or (0, 0, 0, 0))
        popup_debug_log(
            "placer", "settle_move",
            before_at=(cx, cy), target=(tx, ty), move_ok=move_ok,
        )
        return bool(move_ok)

    def add_reveal_callback(self, callback):
        """Run callback when this popup is revealed, or now if it is already visible."""
        if callback is None or not self._active:
            return
        if not self._hidden_for_placement:
            callback()
            return
        callbacks = getattr(self, "_reveal_callbacks", None)
        if callbacks is None:
            self._reveal_callbacks = callbacks = []
        if callback not in callbacks:
            callbacks.append(callback)

    def _safety_reveal(self):
        # 250 ms is only a safety net. Do not reveal while async content is still loading
        # or the window is not yet at its final clamped position, unless 2 s have passed.
        panel_debug_log(
            "safety-reveal", wm_class=self.wm_class,
            active=self._active, hidden=self._hidden_for_placement,
        )
        if not self._active or not self._hidden_for_placement:
            return False
        if self._content_ready and self._placement_confirmed():
            return self._reveal_window()
        started = self._reveal_deadline
        if started is not None and time.monotonic() - started >= 2.0:
            return self._reveal_window(force=True)
        self.schedule(initial=True)
        GLib.timeout_add(250, self._safety_reveal)
        return False

    def _placement_confirmed(self, client=None, monitors=None):
        if not self._content_ready or self.window is None:
            return False
        dim = getattr(self.window, "_popup_dim_window", None)
        if (dim is not None and hasattr(dim, "get_mapped")
                and hasattr(self.window, "get_mapped")
                and self.window.get_mapped() and not dim.get_mapped()):
            return False
        if client is None:
            try:
                batch = self._geometry_batch()
                if batch is not None:
                    clients = batch[0]
                    if monitors is None:
                        monitors = batch[1]
                else:
                    clients = self._hypr_query(['clients'])
                client = find_popup_client(clients, self.wm_class, pid=self._pid)
            except Exception:
                return False
        if client is None:
            return False
        if client.get("address"):
            # Remembered so reveal can drop the hidden tag without querying clients again.
            self._client_address = client.get("address")
        at = client.get('at') or [0, 0]
        size = client.get('size') or [0, 0]
        cx, cy = int(round(float(at[0]))), int(round(float(at[1])))
        w, h = int(round(float(size[0]))), int(round(float(size[1])))
        if w <= 1 or h <= 1:
            return False
        fitted = self._fitted_size
        if monitors is None:
            try:
                monitors = self._hypr_query(['monitors'])
            except Exception:
                return False
        if not isinstance(monitors, list):
            return False
        mon = None
        for m in monitors:
            if isinstance(m, dict) and m.get('name') == self._target_monitor_name:
                mon = m
                break
        if mon is None:
            mon = pick_monitor_for_cursor(monitors, (cx, cy))
        if mon is None:
            return False
        mon = monitor_with_bar_reservation(mon)
        border = self._get_border_size()
        tol = scale_placement_tolerance(mon)
        _, (_wx, _wy, ww, wh) = monitor_logical_rect(mon)
        if fitted is not None:
            want_w = min(int(fitted[0]), max(1, ww - 2 * border))
            want_h = min(int(fitted[1]), max(1, wh - 2 * border))
            if w + tol < want_w or h + tol < want_h:
                return False
        tx, ty = compute_popup_position(
            self.anchor, w, h, mon,
            gap=self.gap, border=border, calendar_top_gap=self.calendar_top_gap,
        )
        _, (wx, wy, ww, wh) = monitor_logical_rect(mon)
        edge_tol = max(1, tol - 1)
        inside = (
            cx >= wx + border - edge_tol and cy >= wy + border - edge_tol
            and cx + w <= wx + ww - border + edge_tol
            and cy + h <= wy + wh - border + edge_tol
        )
        return inside and abs(cx - tx) <= tol and abs(cy - ty) <= tol

    def stop(self):
        self._active = False
        self._reveal_callbacks = []
        self._reveal_window()
        for attr in ("_resize_source", "_initial_poll_source", "_settle_source"):
            src = getattr(self, attr, None)
            if src is not None:
                try:
                    GLib.source_remove(src)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _idle_after_drag(self):
        return self._user_dragged and not self._fit_pending

    def schedule(self, initial=False):
        if not self._active:
            popup_debug_log("placer", "skip", reason="inactive", trigger=self._last_trigger)
            return
        if self._idle_after_drag():
            popup_debug_log("placer", "skip", reason="idle_after_drag", trigger=self._last_trigger)
            return
        if not self._hyprland_available():
            popup_debug_log("placer", "skip", reason="no_hyprland", trigger=self._last_trigger)
            return
        with self._lock:
            if self._running:
                self._pending = True
                popup_debug_log("placer", "queued", trigger=self._last_trigger, initial=initial)
                return
            self._running = True
        threading.Thread(target=self._worker, args=(initial,), daemon=True).start()

    def _worker(self, initial):
        poll = initial or not self._placed_once
        while self._active and not self._idle_after_drag():
            try:
                self.place_once(poll=poll)
            except Exception as exc:  # noqa: BLE001 - placement is best effort
                popup_debug_log("placer", "exception", error=repr(exc), trigger=self._last_trigger)
            cached = getattr(self, "_last_query_snapshot", None)
            c_client, c_monitors = cached if isinstance(cached, tuple) else (None, None)
            if self._hidden_for_placement and self._content_ready:
                if self._placement_confirmed(client=c_client, monitors=c_monitors):
                    panel_timing_log(self.wm_class, "placed", anchor=self.anchor)
                    trace = getattr(self, "_trace", None)
                    if trace is not None and not trace["confirmed"]:
                        trace["confirmed"] = True
                        _panel_trace_slide(trace, force=True)
                        _panel_trace_write(trace, "placement_confirmed",
                                           socket_ms=round(trace["socket_ms"], 2),
                                           socket_calls=trace["socket_calls"])
                    GLib.idle_add(self._reveal_window, True)
                elif (self._active and self._hypr_query is hyprctl_json
                      and self._initial_poll_attempts < 20
                      and self._initial_poll_source is None):
                    self._initial_poll_attempts += 1
                    def _retry_confirm():
                        self._initial_poll_source = None
                        if self._active and self._hidden_for_placement:
                            self.schedule(initial=True)
                        return False
                    self._initial_poll_source = GLib.timeout_add(8, _retry_confirm)
            poll = False
            with self._lock:
                if self._pending and self._active and not self._idle_after_drag():
                    self._pending = False
                    continue
                self._running = False
                break

    def place_once(self, poll=False):
        """Query Hyprland once (with bounded polling on initial map) and place popup."""
        if not self._active or self._idle_after_drag():
            popup_debug_log("placer", "skip", reason="inactive_or_dragged",
                            active=self._active, dragged=self._user_dragged,
                            fit_pending=self._fit_pending)
            return False
        client = None
        used_attempt = 1
        if not self._active or self._idle_after_drag():
            return False
        trace = getattr(self, "_trace", None)
        if trace is not None and not trace["placement_started"]:
            trace["placement_started"] = True
            _panel_trace_write(trace, "placement_start", trigger=self._last_trigger)
        batch = self._geometry_batch()
        clients = batch[0] if batch is not None else self._hypr_query(["clients"])
        cand = find_popup_client(clients, self.wm_class, pid=self._pid)
        if cand is not None:
            client = cand
        if client is None:
            popup_debug_log("placer", "skip", reason="client_not_found",
                            wm_class=self.wm_class, pid=self._pid,
                            poll=poll, attempts=used_attempt, trigger=self._last_trigger)
            if (poll and self._active and self._hidden_for_placement
                    and self._hypr_query is hyprctl_json
                    and self._initial_poll_attempts < 20):
                self._initial_poll_attempts += 1
                def _retry_initial():
                    self._initial_poll_source = None
                    if self._active and self._hidden_for_placement:
                        self.schedule(initial=True)
                    return False
                if self._initial_poll_source is None:
                    self._initial_poll_source = GLib.timeout_add(8, _retry_initial)
            return False

        monitors = batch[1] if batch is not None else self._hypr_query(["monitors"])
        if not isinstance(monitors, list) or not monitors:
            popup_debug_log("placer", "skip", reason="no_monitors", trigger=self._last_trigger)
            return False
        self._last_query_snapshot = (client, monitors)

        cursor = self._launch_cursor
        target_mon = None
        if self._target_monitor_name:
            target_mon = next(
                (m for m in monitors
                 if isinstance(m, dict) and not m.get("disabled")
                 and m.get("name") == self._target_monitor_name),
                None,
            )
        if target_mon is None:
            if cursor is None:
                pos = self._hypr_query(["cursorpos"])
                if isinstance(pos, dict) and "x" in pos and "y" in pos:
                    cursor = (pos["x"], pos["y"])
            target_mon = pick_monitor_for_cursor(monitors, cursor)
            if target_mon is None:
                popup_debug_log("placer", "skip", reason="no_target_monitor", cursor=cursor)
                return False
            self._target_monitor_name = target_mon.get("name")

        border = self._get_border_size()
        raw_reserved = list(target_mon.get("reserved") or (0, 0, 0, 0))
        _, _, _, auto_hide = bar_settings()
        target_mon = monitor_with_bar_reservation(target_mon)
        reserved_key = tuple(target_mon.get("reserved") or (0, 0, 0, 0))
        if self._last_reserved is not None and reserved_key != self._last_reserved and not self._user_dragged:
            self._last_placed_pos = None
            self._last_placed_size = None
            self._own_target = None
        self._last_reserved = reserved_key
        logical_rect, work_area = monitor_logical_rect(target_mon)
        wx, wy, ww, wh = work_area

        at = client.get("at") or [0, 0]
        cx, cy = int(round(float(at[0]))), int(round(float(at[1])))
        csize = client.get("size") or [0, 0]
        w, h = int(round(float(csize[0]))), int(round(float(csize[1])))

        out_of_work_area = (
            w > 1 and h > 1 and (
                cx < wx + border
                or cy < wy + border
                or cx + w > wx + ww - border
                or cy + h > wy + wh - border
            )
        )

        # The compositor placed the popup on open. A later resize re-anchors once, unless
        # the user has dragged it away from that corner or from a centred resize of it.
        # Consider both _early_size (what window.open resized to) and _seen_size (GTK's
        # first size-allocate), and never mark an unplaced or off-screen popup as dragged.
        was_placed_once = self._placed_once
        initial_candidates = []
        if (self._last_placed_pos is None and self._seen_size is not None
                and not self._user_dragged and w > 1 and h > 1):
            for cand_size in (self._early_size, self._seen_size, (w, h)):
                if cand_size is not None and cand_size not in initial_candidates:
                    initial_candidates.append(cand_size)
            prev_w, prev_h = initial_candidates[0]
            px, py = compute_popup_position(
                self.anchor, prev_w, prev_h, target_mon,
                gap=self.gap, border=border, calendar_top_gap=self.calendar_top_gap,
            )
            self._last_placed_pos = (px, py)
            self._last_placed_size = (prev_w, prev_h)
            if self._compositor_placed and not out_of_work_area:
                self._placed_once = True

        if trace is not None and initial_candidates and not trace.get("candidates_logged"):
            trace["candidates_logged"] = True
            _panel_trace_write(trace, "initial_candidates", sizes=[list(v) for v in initial_candidates])

        # Always force the computed corner on the first placement per open; only check
        # for user drags after we have successfully placed the window at least once.
        if self._placed_once and not self._user_dragged and self._last_placed_pos is not None:
            basis = [(self._last_placed_pos, self._last_placed_size)]
            for cand_size in initial_candidates[1:]:
                cpx, cpy = compute_popup_position(
                    self.anchor, cand_size[0], cand_size[1], target_mon,
                    gap=self.gap, border=border, calendar_top_gap=self.calendar_top_gap,
                )
                basis.append(((cpx, cpy), cand_size))
            expected = []
            for (lx, ly), lsize in basis:
                expected.append((lx, ly))
                if lsize is not None and w > 1 and h > 1:
                    lw, lh = lsize
                    # Hyprland grows or shrinks a floating window around its centre
                    # (CWindowTarget::clampWindowSize and resizeTarget shift at by -delta/2)
                    # and may also clamp the grown box into the monitor's work area.
                    centred = (lx - (w - lw) / 2.0, ly - (h - lh) / 2.0)
                    expected.append(centred)
                    min_x, max_x = wx + border, wx + ww - w - border
                    min_y, max_y = wy + border, wy + wh - h - border
                    for ex, ey in ((lx, ly), centred):
                        clx = min_x if max_x < min_x else max(min_x, min(ex, max_x))
                        cly = min_y if max_y < min_y else max(min_y, min(ey, max_y))
                        expected.append((clx, cly))
            matched = any(abs(cx - ex) <= PANEL_DRAG_THRESHOLD and abs(cy - ey) <= PANEL_DRAG_THRESHOLD
                          for ex, ey in expected)
            if not matched and self._own_target is not None:
                ox, oy = self._own_target
                if abs(cx - ox) <= PANEL_DRAG_THRESHOLD and abs(cy - oy) <= PANEL_DRAG_THRESHOLD:
                    matched = True
            # A resize that lands just after our move shifts the window by half the
            # growth from the size it opened at. That shifted spot is still ours.
            if not matched and self._own_target is not None:
                for ref_size in (self._seen_size, self._early_size):
                    if ref_size is None:
                        continue
                    sw, sh = ref_size
                    sx = self._own_target[0] - (w - sw) / 2.0
                    sy = self._own_target[1] - (h - sh) / 2.0
                    if abs(cx - sx) <= PANEL_DRAG_THRESHOLD and abs(cy - sy) <= PANEL_DRAG_THRESHOLD:
                        matched = True
                        popup_debug_log(
                            "placer", "own_move_shift",
                            before_at=(cx, cy), before_size=(w, h),
                            own_target=self._own_target, opened_size=ref_size,
                        )
                        break
            if not matched:
                self._user_dragged = True
                popup_debug_log(
                    "placer", "user_dragged",
                    before_at=(cx, cy), before_size=(w, h),
                    last_pos=self._last_placed_pos, last_size=self._last_placed_size,
                    expected=expected, fit_pending=self._fit_pending,
                )
                if not self._fit_pending:
                    return False
        if (w <= 1 or h <= 1) and self._last_alloc:
            w, h = self._last_alloc
        if w <= 1 or h <= 1:
            popup_debug_log("placer", "skip", reason="invalid_size",
                            before_at=(cx, cy), before_size=(w, h), alloc=self._last_alloc)
            return False

        # GTK's resize() neither shrinks a mapped Wayland window nor reliably reports
        # the size to the compositor. Use the content-fitted size from _fit_height,
        # clamped to the monitor's usable work area, then read back Hyprland's actual
        # geometry so min-size clamping is reflected when anchoring inside the monitor.
        max_w = max(1, ww - 2 * border)
        max_h = max(1, wh - 2 * border)
        resized = False
        if self._fit_pending and self._fitted_size is not None:
            self._fit_pending = False
            fw, fh = self._fitted_size
            fw = max(1, min(int(fw), max_w))
            fh = max(1, min(int(fh), max_h))
            if abs(w - fw) > 1 or abs(h - fh) > 1:
                old_w, old_h = w, h
                addr = str(client["address"])
                result = self._hypr_dispatch(
                    f"hl.dsp.window.resize({{ x = {fw}, y = {fh}, window = 'address:{addr}' }})"
                )
                if result is not False:
                    resized = True
                    refreshed = find_popup_client(
                        self._hypr_query(["clients"]), self.wm_class, pid=self._pid
                    )
                    if refreshed is not None:
                        rat = refreshed.get("at") or [cx, cy]
                        rsize = refreshed.get("size") or [0, 0]
                        rw = int(round(float(rsize[0])))
                        rh = int(round(float(rsize[1])))
                        # If Hyprland has not yet applied a growth to clients, use (fw, fh)
                        # so window.move still re-anchors; on a shrink, keep Hyprland's
                        # actual clamped size (e.g. GTK min-width).
                        growing = fw > old_w or fh > old_h
                        if rw > 1 and rh > 1 and (not growing or rw != old_w or rh != old_h):
                            cx, cy = int(round(float(rat[0]))), int(round(float(rat[1])))
                            w, h = rw, rh
                        else:
                            cx = int(round(cx - (fw - old_w) / 2.0))
                            cy = int(round(cy - (fh - old_h) / 2.0))
                            w, h = fw, fh
                    else:
                        cx = int(round(cx - (fw - old_w) / 2.0))
                        cy = int(round(cy - (fh - old_h) / 2.0))
                        w, h = fw, fh
                popup_debug_log(
                    "placer", "resize",
                    fitted=(fw, fh), ok=result, post_at=(cx, cy), post_size=(w, h),
                )
        elif w > max_w or h > max_h:
            fw = min(w, max_w)
            fh = min(h, max_h)
            addr = str(client["address"])
            result = self._hypr_dispatch(
                f"hl.dsp.window.resize({{ x = {fw}, y = {fh}, window = 'address:{addr}' }})"
            )
            if result is not False:
                resized = True
                cx = int(round(cx - (fw - w) / 2.0))
                cy = int(round(cy - (fh - h) / 2.0))
                w, h = fw, fh
        if self._user_dragged:
            # Even after a user drag, an async resize must never leave the popup sticking
            # outside the monitor's work area.
            if resized:
                min_x, max_x = wx + border, wx + ww - w - border
                min_y, max_y = wy + border, wy + wh - h - border
                clx = min_x if max_x < min_x else max(min_x, min(cx, max_x))
                cly = min_y if max_y < min_y else max(min_y, min(cy, max_y))
                if abs(clx - cx) > 1 or abs(cly - cy) > 1:
                    addr = str(client["address"])
                    self._hypr_dispatch(
                        f"hl.dsp.window.move({{ x = {int(clx)}, y = {int(cly)}, window = 'address:{addr}' }})"
                    )
            popup_debug_log("placer", "skip", reason="user_dragged_after_resize", resized=resized)
            return resized

        tx, ty = compute_popup_position(
            self.anchor, w, h, target_mon,
            gap=self.gap, border=border, calendar_top_gap=self.calendar_top_gap,
        )
        # Pinned floating windows are drawn and hit-tested on every monitor, so a
        # coordinate move onto the cursor's monitor is enough. Do not move the window
        # to another workspace: follow=false hands focus to another window.
        if abs(tx - cx) <= 1 and abs(ty - cy) <= 1:
            if trace is not None:
                _panel_trace_slide(trace)
            self._placed_once = True
            self._last_placed_pos = (cx, cy)
            self._last_placed_size = (w, h)
            popup_debug_log(
                "placer", "already_at_target",
                trigger=self._last_trigger, monitor=target_mon.get("name"),
                logical_rect=logical_rect, work_area=work_area,
                raw_reserved=raw_reserved, effective_reserved=target_mon.get("reserved"),
                auto_hide=auto_hide, border=border,
                before_at=(cx, cy), before_size=(w, h), target=(tx, ty),
            )
            return resized

        tol = scale_placement_tolerance(target_mon)
        if (self._compositor_placed and not was_placed_once and not resized
                and abs(tx - cx) <= tol and 0 < abs(ty - cy) <= 8
                and self._slide_defer_count < 8):
            self._slide_defer_count += 1
            if trace is not None:
                trace["slide_count"] += 1
                if trace["slide_started"] is None:
                    trace["slide_started"] = time.monotonic()
            self._placed_once = False
            self._last_placed_pos = None
            self._last_placed_size = None
            popup_debug_log(
                "placer", "defer_slide",
                trigger=self._last_trigger, attempt=self._slide_defer_count,
                before_at=(cx, cy), target=(tx, ty),
            )
            if (self._active and self._hidden_for_placement
                    and self._hypr_query is hyprctl_json
                    and self._initial_poll_source is None):
                def _retry_slide():
                    self._initial_poll_source = None
                    if self._active:
                        self.schedule(initial=True)
                    return False
                self._initial_poll_source = GLib.timeout_add(8, _retry_slide)
            return False

        if trace is not None:
            _panel_trace_slide(trace)
        if callable(self._on_guard):
            self._on_guard()
        addr = str(client["address"])
        sel = f"window = 'address:{addr}'"
        move_ok = self._hypr_dispatch(f"hl.dsp.window.move({{ x = {tx}, y = {ty}, {sel} }})")
        self._last_query_snapshot = None
        self._own_target = (int(tx), int(ty))
        self._own_dispatch_at = time.monotonic()
        self._placed_once = True
        if self._pre_place_pos is None:
            self._pre_place_pos = (cx, cy)
        self._last_placed_pos = (tx, ty)
        self._last_placed_size = (w, h)
        if popup_debug_enabled():
            after_at = after_size = None
            after = find_popup_client(
                self._hypr_query(["clients"]), self.wm_class, pid=self._pid
            )
            if after is not None:
                after_at = after.get("at")
                after_size = after.get("size")
            popup_debug_log(
                "placer", "move",
                trigger=self._last_trigger, attempts=used_attempt,
                monitor=target_mon.get("name"),
                logical_rect=logical_rect, work_area=work_area,
                raw_reserved=raw_reserved, effective_reserved=target_mon.get("reserved"),
                auto_hide=auto_hide, border=border, cursor=cursor,
                before_at=(cx, cy), before_size=(w, h),
                target=(tx, ty), move_ok=move_ok,
                after_at=after_at, after_size=after_size,
            )
        return True


def panel_window_class(anchor, allow_center=False):
    """WM class / Wayland app id of a bar/corner popup opened at anchor (#536).

    rules.lua matches "^org[.]demiarch[.]panel([.][a-z0-9_-]+)?$" in one shared rule to
    float, pin, blur, and size every panel; demiarch-bar keeps every org.demiarch.panel*
    class out of the taskbar. Accepts aliases such as "bottom-center" (-> "south") and
    "calendar" (-> "org.demiarch.panel.calendar").
    """
    norm = normalize_panel_anchor(anchor, default="southeast")
    if norm == "center" and not allow_center:
        norm = "southeast"
    return f"{PANEL_CLASS}.{norm}"


def set_window_class(wm_class):
    """Set the Wayland app id (GLib prgname) and the X11 WM_CLASS for windows mapped next."""
    GLib.set_prgname(wm_class)
    Gdk.set_program_class(wm_class)


class CornerPanelWindow(Gtk.Window):
    """Shared floating Hyprland-window panel for bar, tray and corner popups (#536).

    Every unified panel opens as an ordinary floating window with class
    'org.demiarch.panel.<anchor>', matched by the single 'bar-corner-panel' rule in
    'rules.lua' (float, pin, blur enabled, GTK-drawn border, no wobble). Placement runs
    in logical pixels across all scales (1.0, 1.25, 1.5, 2.0) via FloatingPopupPlacer.

    Closes on Escape, focus-out, click outside (_PanelBackdrop), or cursor leave after
    the pointer has entered (when close_on_leave=True). Call set_hold_open(True) while
    the user is typing so focus/pointer changes do not dismiss the panel.

    Reuse (e.g. local assistant anchored bottom-center):

        win = dg.CornerPanelWindow(
            "Assistant", width=460, height=560,
            anchor="bottom-center",  # normalized to "south" -> org.demiarch.panel.south
            app_id="assistant",
            show_header=True,        # False for headerless cards like Calendar
            close_on_leave=False,    # optional: keep open while cursor leaves during chat
        )
    """

    _available_height = None

    def __init__(self, title, width=420, height=560, subtitle=None,
                 anchor="southeast", app_id="panel", show_header=True,
                 close_on_leave=True, header_in_content=False):
        super().__init__(title=title)
        self.hold_open = False
        self.close_on_leave = bool(close_on_leave)
        self._pointer_inside = False
        self._pointer_entered = False
        self._leave_close_source = None
        norm = normalize_panel_anchor(anchor, default="southeast")
        self.anchor = "southeast" if norm == "center" else norm
        self.app_id = app_id
        self.window_class = panel_window_class(self.anchor)
        # Before the window is realized, so Hyprland sees this class when it maps.
        set_window_class(self.window_class)
        outer_w = width + 2 * popup_outer_pad()
        self.set_default_size(outer_w, height)
        self._panel_width = outer_w
        self._fit_pending = False
        self._fitting = False
        self._fitted_height = None
        self._watched_scrolls = set()
        # The scrolled body asks for only its minimum height, so without an explicit
        # request the panel collapses to a short strip (#225). Keep the width request, and
        # set the height request from the content in _fit_height: compact when the content
        # is short, growing up to the active monitor's available height, then scrolling
        # (#247).
        self.set_size_request(width, -1)
        self.set_decorated(False)
        self.set_decorated(False)
        _enable_rgba_visual(self)
        style(self, "demiarch-panel", "demiarch-settings")
        self._placed = False
        self._placement_guard_until = 0.0
        self._backdrop = None

        if show_header:
            header = Gtk.HeaderBar(title=title, show_close_button=True)
            if subtitle:
                header.set_subtitle(subtitle)
            if not header_in_content:
                self.set_titlebar(header)
            self.header = header
        else:
            self.header = None

        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        style(frame, "demiarch-panel-frame", self.anchor)
        self.add(frame)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.pack_start(root, True, True, 0)
        # Undecorated panels do not draw a titlebar; optionally show the header inside the frame.
        if header_in_content and self.header is not None:
            frame.pack_start(self.header, False, False, 0)
            frame.reorder_child(self.header, 0)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.content.set_border_width(12)
        root.pack_start(self.content, True, True, 0)
        self.status = Gtk.Label(label="", xalign=0)
        self.status.set_ellipsize(3)
        style(self.status, "demiarch-status")
        self.status_box = Gtk.Box()
        self.status_box.pack_start(self.status, True, True, 0)
        root.pack_start(self.status_box, False, False, 0)

        self.connect("destroy", self._on_destroy)
        self.connect("delete-event", self._on_delete_event)
        install_popup_sigterm_fade(self)
        self._close_fading = False
        self.connect("key-press-event", self.on_key_press)
        install_window_scroll_guards(self)
        self.connect("realize", self._panel_debug_realize)
        self.connect("map-event", self._panel_debug_map)
        self.connect("unmap", self._panel_debug_unmap)
        self.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("enter-notify-event", self._on_pointer_enter)
        self.connect("leave-notify-event", self._on_pointer_leave)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("check-resize", self._on_check_resize)
        self._cancelled = False
        if os.environ.get("DEMIARCH_BAR_PANEL_CLAIMED") == "1" and not is_panel_owner(app_id):
            self._cancelled = True
        else:
            write_panel_pid(app_id)
        popup_debug_log(
            "panel", "init",
            path="floating", app_id=app_id, anchor=self.anchor,
            wm_class=self.window_class,
            layer_shell_imported=_layer_shell() is not None,
            ld_preload=os.environ.get("LD_PRELOAD", ""),
        )
        self._early_size = PANEL_EARLY_SIZES.get(app_id)
        self._placer = FloatingPopupPlacer(
            self, self.anchor, self.window_class,
            gap=PANEL_CORNER_GAP, on_guard=self._guard_placement,
            early_size=self._early_size,
        )
        self._defer_map = False
        self._map_deferred = False
        if self.app_id in ('network-manager', 'bluetooth') and self._placer._hyprland_available():
            self._placer._content_ready = False
            self._defer_map = True
        self._place()
        # Notifications in the same corner move clear of this panel while it is open (#384).
        track_panel_clearance(self, lambda: self.anchor, offset=self._clearance_offset)

    def _panel_debug_realize(self, *_):
        panel_debug_log("realize", app_id=self.app_id, wm_class=self.window_class)

    def _panel_debug_map(self, *_):
        panel_debug_log("map", app_id=self.app_id, wm_class=self.window_class)
        return False

    def _panel_debug_unmap(self, *_):
        panel_debug_log("unmap", app_id=self.app_id, wm_class=self.window_class)

    def _still_owns_panel(self):
        if getattr(self, "_cancelled", False):
            return False
        if os.environ.get("DEMIARCH_BAR_PANEL_CLAIMED") == "1":
            if not is_panel_owner(self.app_id):
                self._cancelled = True
                return False
        return True

    def mark_content_ready(self):
        if not self._still_owns_panel():
            self._defer_map = False
            self._map_deferred = False
            return
        placer = getattr(self, '_placer', None)
        if placer is not None:
            placer.mark_content_ready()
        self._defer_map = False
        if getattr(self, '_map_deferred', False) and not self.get_mapped():
            self._map_deferred = False
            self.show_all()

    def _guard_placement(self):
        self._placement_guard_until = time.monotonic() + PANEL_PLACEMENT_GUARD_SEC
        GLib.timeout_add(int(PANEL_PLACEMENT_GUARD_SEC * 1000) + 20, self._close_if_still_unfocused)

    def _clearance_offset(self):
        """Shift from the flush anchor to the floating popup, PANEL_CORNER_GAP inside (#536)."""
        gap = PANEL_CORNER_GAP
        edges = self.anchor
        dx = gap if "west" in edges else (-gap if "east" in edges else 0)
        dy = gap if "north" in edges else (-gap if "south" in edges else 0)
        return dx, dy

    def _show_descendants(self, widget):

        """Show every child without mapping the panel itself."""
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                child.show_all()
        titlebar = self.get_titlebar() if widget is self else None
        if titlebar is not None:
            titlebar.show_all()

    def _scrolled_windows(self, widget, found):
        return _scrolled_windows_in(widget, found)

    def available_height(self):
        """Usable work-area height minus corner gaps and the window border.

        Auto-hide bars reserve no space, so their height is subtracted here when the
        matching bar is shown. Otherwise the popup would grow under the revealed bar.
        Queried once per opening, so refitting does not repeat hyprctl calls on the GTK thread.
        """
        if self._available_height is not None:
            return self._available_height
        monitor, _ = _monitor_for_pointer()
        geom = monitor.get_geometry() if monitor is not None else None
        width = geom.width if geom is not None else 0
        height = geom.height if geom is not None else 0
        if height <= 0 or width <= 0:
            screen = self.get_screen() or Gdk.Screen.get_default()
            if screen is not None:
                if width <= 0:
                    width = screen.get_width()
                if height <= 0:
                    height = screen.get_height()
        if width <= 0:
            width = 1280
        if height <= 0:
            self._available_width = max(1, int(width) - 2 * PANEL_CORNER_GAP)
            return 640
        reserved_top = reserved_bottom = 0
        bar_h, show_top, show_bottom, auto_hide = bar_settings()
        # Corner popups use border_size = 0 in Hyprland and draw their border inside GTK CSS.
        border = 0
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            monitors = hyprctl_json(["monitors"])
            cursor = hyprctl_json(["cursorpos"])
            point = None
            if isinstance(cursor, dict) and "x" in cursor and "y" in cursor:
                point = (cursor["x"], cursor["y"])
            mon = pick_monitor_for_cursor(monitors, point) if isinstance(monitors, list) else None
            if mon is not None:
                self._dim_source_monitor = mon
                _, (_, _, ww, wh) = monitor_logical_rect(mon)
                width = ww
                height = wh
                reserved = list(mon.get("reserved") or (0, 0, 0, 0))
                if len(reserved) >= 4:
                    reserved_top = int(round(float(reserved[1] or 0)))
                    reserved_bottom = int(round(float(reserved[3] or 0)))
        if auto_hide or (reserved_top == 0 and reserved_bottom == 0):
            if show_top and reserved_top == 0:
                height -= bar_h
            if show_bottom and reserved_bottom == 0:
                height -= bar_h
        self._available_width = max(1, int(width) - 2 * PANEL_CORNER_GAP - 2 * border)
        self._available_height = max(1, int(height) - 2 * PANEL_CORNER_GAP - 2 * border)
        return self._available_height

    def available_width(self):
        if self._available_width is None:
            self.available_height()
        return self._available_width or 1280

    def _fit_height(self):
        """Size the panel to its content, capped at the active monitor's available height.

        The scrolled areas propagate their natural height, so the panel's natural height
        follows its content. The size request is set to that height (never above the
        available monitor height), which keeps the layer surface from collapsing (#225)
        without forcing the old fixed height. Taller content is capped and scrolls.

        Properties are only changed when the fitted result differs, so fitting does not
        queue another resize and refit in a loop while the panel is open.
        """
        if self._fitting:
            return
        self._fitting = True
        try:
            req_width = self._panel_width
            scrolls = self._scrolled_windows(self, [])
            for scroll in scrolls:
                if not scroll.get_propagate_natural_height():
                    scroll.set_propagate_natural_height(True)
            # The window's own preferred height is at least its height size request, so
            # it cannot report a shrink. The child box follows the content instead.
            child = self.get_child()
            if child is None:
                return
            min_w = child.get_preferred_width()[0]
            titlebar = self.get_titlebar()
            if titlebar is not None:
                min_w = max(min_w, titlebar.get_preferred_width()[0])
            avail = self.available_height()
            # List-style corner popups stop at 720 logical px and scroll past that.
            # Computed before map so the first visible frame is already the capped size.
            if self.app_id in ("network-manager", "bluetooth", "sound"):
                avail = min(int(avail), PANEL_LIST_MAX_HEIGHT)
            avail_w = self.available_width()
            req_width = min(req_width, avail_w)
            width = min(max(req_width, int(min_w)), avail_w)
            natural = child.get_preferred_height()[1]
            if natural <= 0:
                return
            # A capped scrolled area reports the capped height; add back what its
            # content still needs so the unconstrained height is known.
            unconstrained = {}
            for scroll in scrolls:
                inner = scroll.get_child()
                inner_nat = inner.get_preferred_height()[1] if inner is not None else 0
                scroll_nat = scroll.get_preferred_height()[1]
                unconstrained[scroll] = max(scroll_nat, inner_nat)
                natural += max(0, inner_nat - scroll_nat)
            if natural <= avail:
                # Content fits: let the scrolled areas ask for their full height again.
                for scroll in scrolls:
                    if scroll.get_max_content_height() != -1:
                        scroll.set_max_content_height(-1)
            elif scrolls:
                overflow = natural - avail
                for scroll in scrolls:
                    wanted = max(1, unconstrained[scroll] - overflow)
                    if scroll.get_max_content_height() != wanted:
                        scroll.set_max_content_height(wanted)
                natural = child.get_preferred_height()[1]
                for scroll in scrolls:
                    inner = scroll.get_child()
                    inner_nat = inner.get_preferred_height()[1] if inner is not None else 0
                    natural += max(0, inner_nat - scroll.get_preferred_height()[1])
            target = max(1, min(natural, avail))
            early = getattr(self, "_early_size", None)
            if early and not getattr(self, "_early_size_reached", False):
                early_w = min(int(early[0]), avail_w)
                early_h = min(int(early[1]), avail)
                if width >= early_w and target >= early_h:
                    self._early_size_reached = True
                else:
                    width = max(width, early_w)
                    target = max(target, early_h)
                    req_width = max(req_width, width)
            if tuple(self.get_size_request()) != (req_width, target):
                self.set_size_request(req_width, target)
            if self._fitted_height != target:
                self._fitted_height = target
                self.set_default_size(width, target)
            mapped = self.get_mapped()
            if mapped and tuple(self.get_size()) != (width, target):
                self.resize(width, target)
            placer = getattr(self, "_placer", None)
            if placer is not None:
                placer.set_fitted_size(width, target, mapped)
        finally:
            self._fitting = False

    def _schedule_refit(self):
        placer = getattr(self, '_placer', None)
        if (placer is not None and placer._hyprland_available()
                and not placer._hidden_for_placement and self.get_mapped()):
            # Size is final once the Hyprland floating popup has been revealed.
            # Later content scrolls inside without resizing or shifting the corner.
            return
        if self._fitting or self._fit_pending:
            return
        self._fit_pending = True
        GLib.idle_add(self._refit)

    def _on_check_resize(self, *_):
        if not self.get_mapped():
            return
        self._schedule_refit()

    def _on_content_changed(self, *_):
        """Refit when a scrolled area's content grows or shrinks after opening.

        Rows added with Gtk.Box.pack_start change the scrolled window's adjustment
        without necessarily resizing the panel, so the adjustment change is the
        reliable signal for content that arrives asynchronously (#247).
        """
        if not self.get_mapped():
            return
        self._schedule_refit()

    def _watch_scroll(self, scroll):
        if scroll in self._watched_scrolls:
            return
        self._watched_scrolls.add(scroll)
        scroll.get_vadjustment().connect("changed", self._on_content_changed)
        scroll.connect("check-resize", self._on_content_changed)

    def _watch_scrolls(self):
        for scroll in self._scrolled_windows(self, []):
            self._watch_scroll(scroll)

    def _refit(self):
        self._fit_pending = False
        if self.get_mapped():
            self._watch_scrolls()
            self._fit_height()
        return False

    def set_hold_open(self, hold):
        """Keep the panel open while a typing step is showing."""
        self.hold_open = bool(hold)
        if self.hold_open:
            if hasattr(self, "_cancel_leave_close"):
                self._cancel_leave_close()
            if self._backdrop is not None:
                self._backdrop.hide()
            return
        if not self.get_mapped():
            return
        placer = getattr(self, "_placer", None)
        if (placer is not None and getattr(placer, "_active", False) is True
                and getattr(placer, "_hidden_for_placement", False) is True):
            # Still waiting for the final placement: show the backdrop with the reveal.
            placer.add_reveal_callback(self._show_backdrop)
            return
        if self._backdrop is not None:
            self._backdrop.show()
        else:
            self._show_backdrop()

    def on_key_press(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            if self.hold_open:
                return False
            self.close()
            return True
        return False

    def add_header_button(self, label, callback, suggested=False, at_start=False):
        button = Gtk.Button(label=label)
        if suggested:
            style(button, "suggested-action")
        button.connect("clicked", callback)
        if at_start:
            self.header.pack_start(button)
        else:
            self.header.pack_end(button)
        return button

    def set_status(self, text, error=False):
        self.status.set_text(text)
        ctx = self.status.get_style_context()
        if error:
            ctx.add_class("error")
        else:
            ctx.remove_class("error")


    def _apply_early_size(self):
        """Open at the known final size so the compositor places the final corner."""
        early = getattr(self, "_early_size", None)
        if not early:
            return
        width, height = int(early[0]), int(early[1])
        avail = self.available_height()
        if avail:
            height = min(height, int(avail))
        width = max(width, int(self._panel_width))
        self._panel_width = width
        self.set_size_request(width, height)
        self.set_default_size(width, height)
        placer = getattr(self, "_placer", None)
        if placer is not None:
            placer._early_size = (width, height)
            placer._fitted_size = (width, height)

    def _map_after_content_timeout(self):
        # Cap the wait for the first data load at about 300 ms, then map hidden.
        if not self.get_mapped():
            self._defer_map = False
            self._map_deferred = False
            self.show_all()
        return False

    def show_all(self):
        if not self._still_owns_panel():
            return
        if getattr(self, '_defer_map', False) and not self.get_mapped():
            placer = getattr(self, '_placer', None)
            if placer is None or not placer._content_ready:
                if not getattr(self, '_map_deferred', False):
                    self._map_deferred = True
                    GLib.timeout_add(300, self._map_after_content_timeout)
                return
        if not self.get_mapped():
            # Measure before the window is mapped so it opens at the fitted height.
            self._available_width = None
            self._available_height = None
            self._show_descendants(self)
            self._watch_scrolls()
            self._fit_height()
            self._apply_early_size()
        placer = getattr(self, "_placer", None)
        hidden = False
        if placer is not None and placer._hyprland_available() and not self.get_mapped():
            placer._hidden_for_placement = True
            panel_debug_log("hide-for-placement", wm_class=self.window_class, where="show")
            placer._reveal_deadline = time.monotonic()
            self.set_opacity(0.0)
            placer._set_input_passthrough(True)
            GLib.timeout_add(250, placer._safety_reveal)
            hidden = getattr(placer, "_active", False) is True
        if not self.hold_open and hidden:
            # Pre-map the dim backdrop at opacity 0 before the popup maps so both
            # Wayland surfaces are configured and reveal in the same frame (#691).
            self._show_backdrop(hidden=True)
            placer.add_reveal_callback(self._reveal_backdrop)
        super().show_all()
        self._place()
        if placer is not None and placer._hidden_for_placement:
            placer._last_trigger = 'show'
            placer.schedule(initial=True)
        if not self.hold_open and not hidden:
            self._show_backdrop(hidden=False)

    def _show_backdrop(self, hidden=False):
        """Catch clicks on empty desktop, which do not move keyboard focus."""
        placer = getattr(self, "_placer", None)
        if placer is not None and getattr(placer, "_active", True) is False:
            return
        if self._backdrop is None:
            if isinstance(self, CornerPanelWindow):
                self._backdrop = _PanelBackdrop(
                    self._outside_click, floating=True,
                    source=getattr(self, "_dim_source_monitor", None),
                    placer=getattr(self, "_placer", None), owner=self,
                )
            else:
                self._backdrop = _PanelBackdrop(self._outside_click, floating=True)
        popup_debug_log(
            "backdrop", "show",
            app_id=self.app_id, windows=len(self._backdrop.windows),
            layer_shell_imported=_layer_shell() is not None,
            hidden=bool(hidden),
        )
        self._backdrop.show(hidden=hidden)

    def _reveal_backdrop(self):
        if self._backdrop is not None:
            self._backdrop.reveal()

    def _outside_click(self):
        if self.hold_open:
            return
        self.close()

    def _cancel_leave_close(self):
        src = getattr(self, "_leave_close_source", None)
        if src is not None:
            try:
                GLib.source_remove(src)
            except Exception:
                pass
            self._leave_close_source = None

    def _on_pointer_enter(self, _widget, event):
        detail = getattr(event, "detail", None)
        if detail == Gdk.NotifyType.INFERIOR:
            return False
        self._pointer_inside = True
        self._pointer_entered = True
        self._cancel_leave_close()
        return False

    def _on_pointer_leave(self, _widget, event):
        detail = getattr(event, "detail", None)
        if detail == Gdk.NotifyType.INFERIOR:
            return False
        self._pointer_inside = False
        if not self.close_on_leave or not self._pointer_entered or self.hold_open:
            return False
        if time.monotonic() < self._placement_guard_until:
            return False
        self._cancel_leave_close()
        self._leave_close_source = GLib.timeout_add(
            PANEL_LEAVE_CLOSE_MS, self._close_if_pointer_left
        )
        return False

    def _close_if_pointer_left(self):
        self._leave_close_source = None
        if not self.close_on_leave or self.hold_open or self._pointer_inside:
            return False
        if time.monotonic() < self._placement_guard_until:
            return False
        if not self.get_mapped():
            return False
        popup_debug_log("panel", "pointer_leave_close", app_id=self.app_id)
        record_panel_focus_close(self.app_id)
        self.close()
        return False

    def _on_focus_out(self, *_):
        if self.hold_open:
            return False
        if time.monotonic() < self._placement_guard_until:
            return False
        # A click elsewhere moves focus away, which closes the popup like a click outside.
        GLib.timeout_add(120, self._close_if_still_unfocused)
        return False

    def _close_if_still_unfocused(self):
        if self.hold_open:
            return False
        if time.monotonic() < self._placement_guard_until:
            return False
        if not self.get_mapped():
            return False
        if not self.has_toplevel_focus():
            popup_debug_log("panel", "focus_out_close", app_id=self.app_id)
            record_panel_focus_close(self.app_id)
            self.close()
        return False

    def _place(self):
        """Ask for the corner position; Hyprland's window rules place it on Wayland.

        A Wayland client cannot position its own toplevel, so rules.lua ("bar-corner-panel")
        moves the window to its corner by class. On X11 the request below is honoured.
        """
        if self._placed:
            return
        self._placed = True
        display = Gdk.Display.get_default()
        monitor, _ = _monitor_for_pointer()
        if monitor is None and display is not None:
            monitor = display.get_primary_monitor()
        if monitor is None:
            return
        geom = monitor.get_geometry()
        width, height = self.get_size()
        gap = PANEL_CORNER_GAP
        edges = self.anchor
        if "west" in edges:
            x = geom.x + gap
        elif "east" in edges:
            x = geom.x + geom.width - width - gap
        else:
            x = geom.x + (geom.width - width) // 2
        if "north" in edges:
            y = geom.y + gap
        elif "south" in edges:
            y = geom.y + geom.height - height - gap
        else:
            y = geom.y + (geom.height - height) // 2
        self.move(x, y)

    def _on_delete_event(self, *_):
        """Fade out briefly, then destroy. Skip the fade if the popup was never revealed."""
        if getattr(self, "_close_fading", False):
            return True
        if not popup_close_should_fade(self, getattr(self, "_placer", None)):
            return False
        self._close_fading = True
        self._popup_fading_out = True

        def _finish():
            self._close_fading = False
            self._popup_fading_out = False
            try:
                self.destroy()
            except Exception:
                pass

        start_popup_close_animation(self, _finish)
        return True

    def _on_destroy(self, *_):
        self._cancel_leave_close()
        anim = getattr(self, "_popup_opacity_anim", None)
        if anim is not None:
            anim.stop()
        if getattr(self, "_placer", None) is not None:
            self._placer.stop()
        if self._backdrop is not None:
            self._backdrop.destroy()
            self._backdrop = None
        clear_panel_pid(self.app_id)
        Gtk.main_quit()


class _HeaderRow(Gtk.FlowBox):
    """The action row of an embedded page. Panels pack header controls with the
    Gtk.HeaderBar signature, pack_start(child) or pack_end(child). Wraps onto a
    second line on narrow monitors (e.g. 1024x768)."""

    def __init__(self):
        super().__init__()
        self.set_selection_mode(Gtk.SelectionMode.NONE)
        self.set_homogeneous(False)
        self.set_column_spacing(6)
        self.set_row_spacing(6)
        self.set_min_children_per_line(1)
        self.set_max_children_per_line(12)
        self.set_valign(Gtk.Align.CENTER)
        self._start_count = 0

    def _wrap(self, child):
        item = Gtk.FlowBoxChild()
        item.set_can_focus(False)
        item.add(child)
        return item

    def pack_start(self, child, _expand=False, _fill=False, _padding=0):
        self.insert(self._wrap(child), self._start_count)
        self._start_count += 1

    def pack_end(self, child, _expand=False, _fill=False, _padding=0):
        self.insert(self._wrap(child), self._start_count)

    def set_subtitle(self, _subtitle):
        # Sound, Network and Bluetooth set the header subtitle; the page title stays fixed.
        pass


class AdvancedSection(Gtk.Expander):
    """The collapsed Advanced section at the bottom of a combined Settings page (#661, part 5).

    Rare or risky settings and the page's reset button go into ``body``. The section stays
    collapsed until it is opened, and hidden while ``body`` is empty. Part 6's search calls
    ``reveal_child(widget)`` to open the section and scroll to a setting inside it.
    """

    def __init__(self, label="Advanced"):
        super().__init__(label=label)
        self.set_expanded(False)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.body.set_border_width(8)
        self.add(self.body)
        self.body.connect("add", lambda *_: self.sync_visibility())
        self.body.connect("remove", lambda *_: self.sync_visibility())

    def add_item(self, widget):
        self.body.pack_start(widget, False, False, 0)
        self.sync_visibility()
        return widget

    def is_empty(self):
        child = self.get_child()
        if child is None:
            return True
        if isinstance(child, Gtk.Container):
            return not child.get_children()
        return False

    def sync_visibility(self):
        if self.is_empty():
            self.hide()
        else:
            self.show()
            self.get_child().show_all()

    def reveal_child(self, child=None):
        """Expand the section and scroll child (or the section) into view."""
        self.sync_visibility()
        self.set_expanded(True)
        target = child if child is not None else self
        scroll = scrolled_ancestor(target)
        if scroll is None:
            return False

        def scroll_later():
            coords = target.translate_coordinates(scroll, 0, 0)
            if coords is None:
                return False
            top = coords[1]
            height = target.get_allocation().height
            adj = scroll.get_vadjustment()
            if top < 0:
                adj.set_value(adj.get_value() + top)
            elif top + height > adj.get_page_size():
                adj.set_value(adj.get_value() + top + height - adj.get_page_size())
            return False

        GLib.idle_add(scroll_later)
        return True


# ── Settings option rows (#743) ─────────────────────────────────────────────

_setting_indicators = weakref.WeakSet()


def settings_animations_enabled():
    """Whether a Settings indicator may fade in (Reduced Effects and GTK both apply)."""
    settings = Gtk.Settings.get_default()
    if settings is not None and not settings.get_property("gtk-enable-animations"):
        return False
    path = os.path.join(config_home(), "demiarch", "reduced-effects.json")
    try:
        if os.path.islink(path):
            return True
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return not (isinstance(data, dict) and data.get("enabled") is True)
    except (OSError, ValueError):
        return True


def finish_setting_animations():
    for indicator in list(_setting_indicators):
        indicator.finish_animation()


class ModifiedIndicator(Gtk.EventBox):
    """A 3px accent mark drawn on the card's right border, beside a modified row."""

    def __init__(self, row, control, label):
        super().__init__()
        self.row = row
        self.control = control
        self.timer = None
        self.started = 0.0
        self.modified = False
        self.original_description = ""
        accessible = control.get_accessible()
        if accessible is not None:
            self.original_description = accessible.get_description() or ""
        style(self, "demiarch-modified-indicator")
        self.set_visible_window(True)
        self.set_can_focus(False)
        self.set_no_show_all(True)
        self.set_tooltip_text("Changed from default. Use Reset to restore the default.")
        accessible = self.get_accessible()
        if accessible is not None:
            accessible.set_name(label + ": changed from default")
            accessible.set_description("This setting differs from its default. Use Reset to restore it.")
        _setting_indicators.add(self)

    def finish_animation(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        self.set_opacity(1.0)

    def update(self, modified, animate=False):
        modified = bool(modified)
        previous = self.modified
        self.modified = modified
        accessible = self.control.get_accessible()
        if accessible is not None:
            description = self.original_description
            if modified:
                note = "Changed from default."
                description = (description + " " + note).strip()
            accessible.set_description(description)
        if not modified:
            self.finish_animation()
            self.hide()
        elif previous and self.get_visible():
            return
        else:
            self.finish_animation()
            if animate and settings_animations_enabled() and self.row.get_mapped():
                self.started = time.monotonic()
                self.set_opacity(0.0)
                self.timer = GLib.timeout_add(16, self._tick)
            self.show()
        parent = self.get_parent()
        if parent is not None:
            parent.queue_allocate()
            parent.queue_draw()

    def _tick(self):
        elapsed = time.monotonic() - self.started
        if elapsed >= 0.150 or not settings_animations_enabled():
            self.timer = None
            self.set_opacity(1.0)
            return False
        self.set_opacity(max(0.0, elapsed / 0.150))
        return True

    def do_destroy(self):
        if getattr(self, "timer", None) is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        Gtk.EventBox.do_destroy(self)


class SettingsCard(Gtk.Overlay):
    """A settings card whose row indicators extend across its padding to the right border."""

    def __init__(self, orientation=Gtk.Orientation.VERTICAL, spacing=0, **kwargs):
        super().__init__(**kwargs)
        self._body = Gtk.Box(orientation=orientation, spacing=spacing)
        super().add(self._body)
        self._indicators = []
        self.connect("get-child-position", self._on_child_position)

    def pack_start(self, child, expand=True, fill=True, padding=0):
        self._body.pack_start(child, expand, fill, padding)

    def pack_end(self, child, expand=True, fill=True, padding=0):
        self._body.pack_end(child, expand, fill, padding)

    def set_spacing(self, spacing):
        self._body.set_spacing(spacing)

    def get_spacing(self):
        return self._body.get_spacing()

    def get_children(self):
        return self._body.get_children()

    def add_indicator(self, indicator):
        if indicator.get_parent() is self:
            return
        self.remove_indicator(indicator)
        self._indicators.append(indicator)
        self.add_overlay(indicator)
        self.queue_allocate()

    def remove_indicator(self, indicator):
        parent = indicator.get_parent()
        if isinstance(parent, SettingsCard):
            if indicator in parent._indicators:
                parent._indicators.remove(indicator)
            parent.remove(indicator)

    def _on_child_position(self, _overlay, widget, allocation):
        if not isinstance(widget, ModifiedIndicator):
            return False
        row = widget.row
        pos = row.translate_coordinates(self, 0, 0)
        if pos is None:
            return False
        height = row.get_allocated_height()
        inset = min(6, max(0, (height - 1) // 2))
        width = self.get_allocated_width()
        allocation.x = 0 if self.get_direction() == Gtk.TextDirection.RTL else max(0, width - 3)
        allocation.y = pos[1] + inset
        allocation.width = 3
        allocation.height = max(1, height - 2 * inset)
        return True

def _attach_setting_indicator(row, *_args):
    indicator = row.modified_indicator
    card = row.get_parent()
    while card is not None and not isinstance(card, SettingsCard):
        card = card.get_parent()
    parent = indicator.get_parent()
    if card is parent:
        return
    if parent is not None:
        parent.remove_indicator(indicator)
    if card is not None:
        card.add_indicator(indicator)


def make_setting_source_label(source):
    """Small, quiet source tag ('demiArch' or 'Hyprland'), never a pill."""
    lbl = Gtk.Label(label=source, xalign=0)
    lbl.set_valign(Gtk.Align.CENTER)
    style(lbl, "dim-label", "demiarch-setting-source")
    return lbl


def style_setting_text(dg_texts, title, descriptions):
    dg_texts.set_spacing(4)
    style(title, "demiarch-setting-title")
    for description in descriptions:
        style(description, "demiarch-setting-description")


class ResetSlot(Gtk.Overlay):
    """Keeps the Reset button's full width whether or not the button is shown."""

    def __init__(self, button):
        super().__init__()
        self.button = button
        self.set_valign(Gtk.Align.CENTER)
        style(self, "demiarch-reset-slot")
        # A transparent, inert copy reserves exactly the button's rendered size.
        self.placeholder = Gtk.Button(label=button.get_label())
        self.placeholder.set_opacity(0.0)
        self.placeholder.set_sensitive(False)
        self.placeholder.set_can_focus(False)
        accessible = self.placeholder.get_accessible()
        if accessible is not None:
            accessible.set_name("")
            accessible.set_description("")
        self.add(self.placeholder)
        self.add_overlay(button)
        button.set_no_show_all(True)
        button.hide()

    def show_button(self, shown):
        self.button.set_can_focus(bool(shown))
        self.button.set_sensitive(bool(shown))
        self.button.set_visible(bool(shown))


def pack_setting_controls(row, control, reset):
    """Place Reset immediately left of the control, in a permanently reserved slot."""
    right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    right.set_valign(Gtk.Align.CENTER)
    slot = ResetSlot(reset)
    right.pack_start(slot, False, False, 0)
    right.pack_start(control, False, False, 0)
    row.pack_end(right, False, False, 0)
    row.reset_slot = slot
    row.setting_control = control
    return right


def setup_setting_row(row, texts, title, description, control, reset):
    style(row, "demiarch-setting-row")
    style_setting_text(texts, title, [] if description is None else [description])
    pack_setting_controls(row, control, reset)
    indicator = ModifiedIndicator(row, control, title.get_text())
    row.modified_indicator = indicator

    def hierarchy_changed(widget, _previous=None):
        if widget.in_destruction():
            return
        _attach_setting_indicator(widget)

    row.connect("hierarchy-changed", hierarchy_changed)

    def row_destroyed(_widget):
        parent = indicator.get_parent()
        if isinstance(parent, SettingsCard) and not parent.in_destruction():
            parent.remove_indicator(indicator)
        if not indicator.in_destruction():
            indicator.destroy()

    row.connect("destroy", row_destroyed)
    return indicator


def build_panel_setting_row(title, control, reset, description=None, row=None):
    """Build a dedicated demiArch setting row with the shared Reset slot and accent bar."""
    if row is None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    texts.set_valign(Gtk.Align.CENTER)
    title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    label = Gtk.Label(label=title, xalign=0)
    label.set_line_wrap(True)
    title_line.pack_start(label, False, False, 0)
    source = make_setting_source_label("demiArch")
    title_line.pack_start(source, False, False, 0)
    texts.pack_start(title_line, False, False, 0)
    desc = None
    if description:
        desc = Gtk.Label(label=description, xalign=0)
        desc.set_line_wrap(True)
        style(desc, "demiarch-empty")
        texts.pack_start(desc, False, False, 0)
    row.pack_start(texts, True, True, 0)
    row.source_label = source
    row.setting_source = "demiArch"
    row.setting_title = label
    row.reset_button = reset
    setup_setting_row(row, texts, label, desc, control, reset)
    return row


def panel_settings_store():
    """Load hyprland-settings.py for dedicated panels that share its modified comparison."""
    for name in ("hyprland_settings_store", "demiarch_panel_settings_store"):
        if name in sys.modules:
            return sys.modules[name]
    import importlib.machinery
    import importlib.util
    name = "demiarch_panel_settings_store"
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "hyprland-settings.py")
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def set_setting_row_modified(row, indicator, reset, modified, animate=False):
    modified = bool(modified)
    if not modified and reset.has_focus():
        control = row.setting_control
        control.grab_focus()
    row.reset_slot.show_button(modified)
    indicator.update(modified, animate=animate)


_SETTING_CONTROLS = (
    Gtk.Switch, Gtk.ComboBox, Gtk.Entry, Gtk.Range, Gtk.CheckButton, Gtk.RadioButton,
)


def _setting_walk(widget):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from _setting_walk(child)


def _has_setting_control(widget):
    if isinstance(widget, _SETTING_CONTROLS):
        return True
    if isinstance(widget, Gtk.Container):
        return any(_has_setting_control(child) for child in widget.get_children())
    return False


def _inside_settings_card(widget):
    parent = widget.get_parent()
    while parent is not None:
        if isinstance(parent, Gtk.Button):
            return False
        if parent.get_style_context().has_class("demiarch-card") or isinstance(parent, AdvancedSection):
            return True
        parent = parent.get_parent()
    return False


def decorate_settings_rows(root):
    """Apply the same title, description and separation to dedicated panel rows."""
    for widget in list(_setting_walk(root)):
        if isinstance(widget, Gtk.Grid) and _inside_settings_card(widget):
            for child in widget.get_children():
                if isinstance(child, Gtk.Label) and not getattr(child, "_setting_grid_label", False):
                    # Display grids place a label directly before each setting control.
                    top = widget.child_get_property(child, "top-attach")
                    left = widget.child_get_property(child, "left-attach")
                    neighbor = widget.get_child_at(left + 1, top)
                    if left in (0, 2) and neighbor is not None and _has_setting_control(neighbor):
                        style(child, "demiarch-setting-title")
                        child._setting_grid_label = True
            continue

        if not isinstance(widget, Gtk.Box) or widget.get_orientation() != Gtk.Orientation.HORIZONTAL:
            continue
        ctx = widget.get_style_context()
        if not ctx.has_class("demiarch-setting-row"):
            children = widget.get_children()
            if not children:
                continue
            first = children[0]
            title = None
            texts = None
            descriptions = []
            if isinstance(first, Gtk.Label):
                title = first
            elif isinstance(first, Gtk.Box) and first.get_orientation() == Gtk.Orientation.VERTICAL:
                parts = first.get_children()
                if parts and isinstance(parts[0], Gtk.Label):
                    title = parts[0]
                    texts = first
                    descriptions = [
                        p for p in parts[1:]
                        if isinstance(p, Gtk.Label)
                        and p.get_style_context().has_class("demiarch-empty")
                    ]
            if title is None:
                continue
            controls = any(_has_setting_control(child) for child in children[1:])
            if texts is not None:
                controls = controls or any(_has_setting_control(p) for p in texts.get_children()[1:])
            if not controls or not _inside_settings_card(widget):
                continue
            style(widget, "demiarch-setting-row", "demiarch-panel-setting-row")
            style(title, "demiarch-setting-title")
            if texts is not None:
                texts.set_spacing(4)
            for description in descriptions:
                style(description, "demiarch-setting-description")
            if not getattr(widget, "setting_source", None):
                src_lbl = make_setting_source_label("demiArch")
                src_lbl.set_margin_end(6)
                widget.pack_start(src_lbl, False, False, 0)
                widget.reorder_child(src_lbl, 1)
                src_lbl.show()
                widget.source_label = src_lbl
                widget.setting_source = "demiArch"

        parent = widget.get_parent()
        if not isinstance(parent, Gtk.Box) or parent.get_orientation() != Gtk.Orientation.VERTICAL:
            continue
        siblings = parent.get_children()
        previous = None
        for sibling in siblings:
            if sibling is widget:
                break
            if sibling.get_visible() or sibling.get_no_show_all() is False and not sibling.get_realized():
                previous = sibling
        # Row removal can change which row is first.
        divided = (
            previous is not None
            and previous.get_style_context().has_class("demiarch-setting-row")
        )
        if divided:
            ctx.add_class("demiarch-setting-divided")
        else:
            ctx.remove_class("demiarch-setting-divided")

    # Dedicated panels may put a card title and its description in separate children.
    for widget in _setting_walk(root):
        if not isinstance(widget, Gtk.Box) or widget.get_orientation() != Gtk.Orientation.VERTICAL:
            continue
        if not widget.get_style_context().has_class("demiarch-card"):
            continue
        if isinstance(widget.get_parent(), Gtk.Button):
            continue
        children = widget.get_children()
        title = None
        for index, child in enumerate(children):
            if index == 0 and isinstance(child, Gtk.Label):
                title = child
            elif index == 0 and isinstance(child, Gtk.Box) and child.get_orientation() == Gtk.Orientation.HORIZONTAL:
                named = [
                    c for c in child.get_children()
                    if isinstance(c, Gtk.Label) and c.get_style_context().has_class("name")
                ]
                if named:
                    title = named[0]
            elif index > 0 and title is not None:
                if isinstance(child, Gtk.Label) and child.get_style_context().has_class("demiarch-empty"):
                    style(child, "demiarch-setting-description")
                break
        if title is not None:
            style(title, "demiarch-setting-title")


def install_settings_row_styles(root):
    """Decorate a Settings page now and whenever its panel adds or removes content."""
    if getattr(root, "_settings_row_styles", False):
        decorate_settings_rows(root)
        return
    root._settings_row_styles = True
    state = {"pending": None, "destroyed": False}

    def run():
        state["pending"] = None
        if not state["destroyed"]:
            track(root)
            decorate_settings_rows(root)
        return False

    def schedule(*_args):
        if state["pending"] is None and not state["destroyed"]:
            state["pending"] = GLib.idle_add(run)

    def track(widget):
        for item in _setting_walk(widget):
            if isinstance(item, Gtk.Box) and not getattr(item, "_settings_row_tracking", False):
                item._settings_row_tracking = True
                item.connect("add", lambda _c, _w: schedule())
                item.connect("remove", lambda _c, _w: schedule())

    def destroyed(*_args):
        state["destroyed"] = True
        if state["pending"] is not None:
            GLib.source_remove(state["pending"])
            state["pending"] = None

    root.connect("destroy", destroyed)
    track(root)
    decorate_settings_rows(root)


class EmbeddedSettingsPage(Gtk.Box):
    """Host for an existing settings panel shown as a page of the combined Settings window (#661).

    A panel builds its widgets against ``self.win``. Passing this host instead of a
    SettingsWindow keeps the panel's own code: its content goes into ``content``, its
    header buttons and switches into an action row at the top of the page, and its status
    messages into a line at the bottom. The page is destroyed together with the outer
    window, so a panel's "destroy" cleanup still runs when the combined window closes. Dialogs use
    ``transient_for`` with the outer window, available as ``window``.
    """

    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.window = window
        self.set_border_width(12)
        top = Gtk.Box(spacing=8)
        self.title = Gtk.Label(label="", xalign=0)
        self.title.set_valign(Gtk.Align.CENTER)
        style(self.title, "name")
        top.pack_start(self.title, False, False, 0)
        self.header = _HeaderRow()
        top.pack_start(self.header, True, True, 0)
        self.pack_start(top, False, False, 0)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.content, True, True, 0)
        self.status = Gtk.Label(label="", xalign=0)
        self.status.set_ellipsize(3)  # Pango.EllipsizeMode.END
        style(self.status, "demiarch-status")
        self.pack_start(self.status, False, False, 0)

    def set_page_title(self, title):
        self.title.set_text(title)

    def add_header_button(self, label, callback, suggested=False, at_start=False):
        button = Gtk.Button(label=label)
        if suggested:
            style(button, "suggested-action")
        button.connect("clicked", callback)
        if at_start:
            self.header.pack_start(button, False, False, 0)
        else:
            self.header.pack_end(button, False, False, 0)
        return button

    def set_status(self, text, error=False):
        self.status.set_text(text)
        ctx = self.status.get_style_context()
        if error:
            ctx.add_class("error")
        else:
            ctx.remove_class("error")


def open_settings_window(title, width, height, subtitle=None, anchor=None, app_id="settings"):
    """A floating SettingsWindow, or a corner panel when opened from the bar."""
    if anchor:
        # Height is fitted to the content up to the monitor height (#247); the passed
        # height is only the initial default before the panel is shown.
        return CornerPanelWindow(title, width=min(width, 460), height=height,
                                 subtitle=subtitle, anchor=anchor, app_id=app_id)
    return SettingsWindow(title, width, height, subtitle=subtitle)


# ── Shared pieces of the GTK3 settings apps ──────────────────────────────────────────────
#
# Small widget builders that the Sound, Bluetooth, Network Manager and Displays apps used to
# repeat. Each one builds exactly the widgets the apps built inline, so the look is unchanged.


def add_extra_css(css_text):
    """Load app-specific CSS above the shared demiArch stylesheet. Returns the provider."""
    provider = Gtk.CssProvider()
    provider.load_from_data(css_text.encode("utf-8"))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    return provider


def scrolled_card_list(win, spacing=10, margin_bottom=0):
    """A vertical list box inside a vertically scrolling viewport, packed into win.content.

    Returns (scroll, body); the app fills body with its section titles and cards.
    """
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    if margin_bottom:
        body.set_margin_bottom(margin_bottom)
    scroll.add(body)
    win.content.pack_start(scroll, True, True, 0)
    return scroll, body


def add_section_title(body, title, css_class="nm-section-title"):
    """Append a left-aligned section title to a card list. css_class=None leaves it unstyled."""
    lbl = Gtk.Label(label=title, xalign=0)
    if css_class:
        style(lbl, css_class)
    body.pack_start(lbl, False, False, 0)
    return lbl


def header_switch(label, callback, label_class=None):
    """A label and a switch for a settings header bar. Returns (box, switch); the caller packs
    the box into the header."""
    box = Gtk.Box(spacing=6)
    lbl = Gtk.Label(label=label)
    if label_class:
        style(lbl, label_class)
    switch = Gtk.Switch()
    switch.set_valign(Gtk.Align.CENTER)
    switch.connect("state-set", callback)
    box.pack_start(lbl, False, False, 0)
    box.pack_start(switch, False, False, 0)
    return box, switch


# ── Scroll position across control updates (#549) ───────────────────────────────────────
#
# Gtk.Viewport scrolls its focus adjustment whenever a descendant becomes the focus child.
# A programmatic focus change (the inline password prompt in Login Screen grabs focus on an
# entry at the top, a rebuilt row drops focus) therefore jumps the view, often back to the
# top. Pointing the viewport's focus adjustments at private dummy adjustments stops that,
# and keyboard focus movement (Tab, Shift+Tab, arrow keys) scrolls the focused widget into
# view itself, so keyboard navigation still follows focus.
#
# Rebuilding the children of a scrolled area can also drop the scroll position to 0 when the
# emptied content is laid out before the new rows are added. preserve_scroll() keeps the
# saved position across that rebuild and the layout passes that follow it.

_KEYBOARD_FOCUS_KEYS = None


def _keyboard_focus_keys():
    global _KEYBOARD_FOCUS_KEYS
    if _KEYBOARD_FOCUS_KEYS is None:
        _KEYBOARD_FOCUS_KEYS = {
            Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_KP_Tab,
            Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Left, Gdk.KEY_Right,
            Gdk.KEY_KP_Up, Gdk.KEY_KP_Down, Gdk.KEY_KP_Left, Gdk.KEY_KP_Right,
        }
    return _KEYBOARD_FOCUS_KEYS


def _dummy_adjustment():
    return Gtk.Adjustment(value=0, lower=0, upper=1e9, step_increment=1,
                          page_increment=10, page_size=1)


def install_scroll_guard(scroll):
    """Stop programmatic focus changes from scrolling a Gtk.ScrolledWindow.

    Wheel, scrollbar, and keyboard scrolling are unchanged. Returns the scrolled window.
    """
    if getattr(scroll, "_demiarch_scroll_guard", False):
        return scroll
    child = scroll.get_child()
    if not isinstance(child, Gtk.Viewport):
        return scroll
    scroll._demiarch_scroll_guard = True
    # Keep references so the dummy adjustments live as long as the viewport.
    scroll._demiarch_dummy_vadj = _dummy_adjustment()
    scroll._demiarch_dummy_hadj = _dummy_adjustment()
    child.set_focus_vadjustment(scroll._demiarch_dummy_vadj)
    child.set_focus_hadjustment(scroll._demiarch_dummy_hadj)
    return scroll


def _scrolled_windows_in(widget, found):
    seen = set()
    stack = [widget]
    while stack:
        current = stack.pop()
        if current is None:
            continue
        key = id(current)
        if key in seen:
            continue
        seen.add(key)
        if isinstance(current, Gtk.ScrolledWindow):
            found.append(current)
        if isinstance(current, Gtk.Container):
            for child in reversed(current.get_children()):
                if child is not None and id(child) not in seen:
                    stack.append(child)
    return found


def _scroll_focus_into_view(window):
    window._demiarch_scroll_idle = None
    if getattr(window, "_demiarch_destroyed", False) or not window.get_realized():
        return False
    focus = window.get_focus()
    if focus is None or not focus.get_realized() or not focus.get_mapped():
        return False
    for scroll in _scrolled_windows_in(window, []):
        if not scroll.get_realized() or not focus.is_ancestor(scroll):
            continue
        child = scroll.get_child()
        content = child.get_child() if isinstance(child, Gtk.Viewport) else child
        if content is None or not content.get_realized():
            continue
        pos = focus.translate_coordinates(content, 0, 0)
        if not pos:
            continue
        alloc = focus.get_allocation()
        x, y = pos
        scroll.get_vadjustment().clamp_page(y, y + alloc.height)
        scroll.get_hadjustment().clamp_page(x, x + alloc.width)
    return False


def install_window_scroll_guards(window):
    """Guard every scrolled area in a settings window and keep keyboard focus in view."""
    for scroll in _scrolled_windows_in(window, []):
        install_scroll_guard(scroll)
    if getattr(window, "_demiarch_scroll_keys", False):
        return
    window._demiarch_scroll_keys = True
    window._demiarch_scroll_idle = None
    window._demiarch_destroyed = False

    def on_key(_widget, event):
        if not window._demiarch_destroyed and event.keyval in _keyboard_focus_keys():
            if window._demiarch_scroll_idle is None:
                window._demiarch_scroll_idle = GLib.idle_add(_scroll_focus_into_view, window)
        return False

    def on_map(_widget, *_args):
        # Defer the scroll-guard walk and run it once per map. A map that arrives
        # while that work is queued or running does not queue it again.
        if window._demiarch_destroyed:
            return False
        panel_debug_log("map-handler", window=type(window).__name__, handler="scroll-guards")
        if getattr(window, "_demiarch_scroll_map_pending", False):
            return False
        window._demiarch_scroll_map_pending = True

        def _deferred_scroll_guards():
            try:
                if not window._demiarch_destroyed:
                    for scroll in _scrolled_windows_in(window, []):
                        install_scroll_guard(scroll)
            finally:
                window._demiarch_scroll_map_pending = False
            return False

        GLib.idle_add(_deferred_scroll_guards)
        return False

    def on_destroy(_widget):
        window._demiarch_destroyed = True
        src = window._demiarch_scroll_idle
        window._demiarch_scroll_idle = None
        if src is not None:
            GLib.source_remove(src)

    window.connect("key-press-event", on_key)
    window.connect("map", on_map)
    window.connect("map-event", on_map)
    window.connect("destroy", on_destroy)


def _clamp_adjustment(adj, value):
    lower = adj.get_lower()
    upper = max(lower, adj.get_upper() - adj.get_page_size())
    return min(max(value, lower), upper)


class preserve_scroll:
    """Keep a Gtk.ScrolledWindow's scroll position across a rebuild or refresh.

    Usage:
        with dg.preserve_scroll(scroll):
            rebuild()

    The position saved on entry is restored after the block and again on the following
    layout passes, clamped to the valid range. A wheel, scrollbar, or button scroll by the
    user during those passes ends the restore so it never fights the user.
    """

    def __init__(self, scroll):
        self.scroll = scroll
        self.saved_v = 0.0
        self.saved_h = 0.0
        self.active = False
        self.handlers = []
        self.user_moved = False

    def __enter__(self):
        if self.scroll is None:
            return self
        vadj = self.scroll.get_vadjustment()
        hadj = self.scroll.get_hadjustment()
        self.saved_v = vadj.get_value()
        self.saved_h = hadj.get_value()
        self.active = True
        self.handlers.append((vadj, vadj.connect("value-changed", self._on_value_changed)))
        self.handlers.append((vadj, vadj.connect("changed", self._on_changed)))
        self.handlers.append((self.scroll, self.scroll.connect("scroll-event", self._on_user)))
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.scroll is None or not self.active:
            return False
        self._restore()
        GLib.idle_add(self._restore_idle)
        GLib.timeout_add(50, self._finish)
        return False

    def _on_user(self, *_args):
        self.user_moved = True
        return False

    def _on_value_changed(self, _adj):
        if self.active and not self.user_moved:
            self._restore()

    def _on_changed(self, _adj):
        if self.active and not self.user_moved:
            self._restore()

    def _restore(self):
        if not self.active or self.user_moved or self.scroll is None:
            return
        vadj = self.scroll.get_vadjustment()
        hadj = self.scroll.get_hadjustment()
        if vadj is not None:
            target_v = _clamp_adjustment(vadj, self.saved_v)
            if abs(vadj.get_value() - target_v) > 0.01:
                vadj.set_value(target_v)
        if hadj is not None:
            target_h = _clamp_adjustment(hadj, self.saved_h)
            if abs(hadj.get_value() - target_h) > 0.01:
                hadj.set_value(target_h)

    def _restore_idle(self):
        self._restore()
        return False

    def _finish(self):
        self._restore()
        self.active = False
        for obj, hid in self.handlers:
            try:
                obj.disconnect(hid)
            except Exception:
                pass
        self.handlers = []
        return False



def scrolled_ancestor(widget):
    """The Gtk.ScrolledWindow that contains widget, or None."""
    parent = widget.get_parent() if widget is not None else None
    while parent is not None:
        if isinstance(parent, Gtk.ScrolledWindow):
            return parent
        parent = parent.get_parent()
    return None


# ───────────────────────────────────────────── Pointer cursor on clickable controls (#533) ──
#
# GTK3 has no CSS cursor property, so the pointer (hand) cursor is set on the GdkWindow under
# the pointer while it is over a clickable control, and cleared again elsewhere. One motion /
# crossing handler per toplevel hit-tests the widget tree, so controls added later (rebuilt
# rows, tray items, taskbar cards) are covered without wiring each one. Text entries and
# text views keep their own text window cursor, insensitive controls and plain areas keep
# the default cursor. Custom click targets (bar taskbar cards, tray items, the Displays
# canvas) opt in with set_pointer_cursor(widget).

POINTER_CURSOR_CLASS = "demiarch-pointer"
_pointer_cursors = {}
_pointer_watch_installed = False


def set_pointer_cursor(widget, enabled=True):
    """Mark a custom click target (EventBox, DrawingArea, row) so it shows the pointer cursor."""
    if widget is None:
        return widget
    ctx = widget.get_style_context()
    if enabled:
        ctx.add_class(POINTER_CURSOR_CLASS)
    else:
        ctx.remove_class(POINTER_CURSOR_CLASS)
    return widget


def _pointer_cursor(display, name="pointer"):
    key = (id(display), name)
    cursor = _pointer_cursors.get(key)
    if cursor is None:
        try:
            cursor = Gdk.Cursor.new_from_name(display, name)
        except Exception:
            cursor = None
        if cursor is None and name == "pointer":
            try:
                cursor = Gdk.Cursor.new_for_display(display, Gdk.CursorType.HAND2)
            except Exception:
                cursor = None
        _pointer_cursors[key] = cursor
    return cursor


def _is_text_widget(widget):
    return isinstance(widget, (Gtk.Entry, Gtk.TextView))


def _widget_is_clickable(widget):
    """True when widget itself (not an ancestor) is a clickable control."""
    if isinstance(widget, Gtk.Button):  # also Toggle, Check, Radio, Link, MenuButton
        return True
    if isinstance(widget, (Gtk.Switch, Gtk.ComboBox, Gtk.MenuItem)):
        return True
    model_button = getattr(Gtk, "ModelButton", None)
    if model_button is not None and isinstance(widget, model_button):
        return True
    if isinstance(widget, Gtk.ListBoxRow):
        return bool(widget.get_activatable() or widget.get_selectable())
    try:
        if widget.get_style_context().has_class(POINTER_CURSOR_CLASS):
            return True
    except Exception:
        pass
    return False


def pointer_cursor_target(widget):
    """Decide the cursor for the widget under the pointer.

    Returns "pointer" over a sensitive clickable control, "text" over editable text, and
    None for the default cursor. A clickable ancestor wins over plain children (a label in
    a button), but editable text keeps the text cursor even inside a clickable row.
    """
    if widget is None:
        return None
    chain = []
    cur = widget
    while cur is not None:
        chain.append(cur)
        if isinstance(cur, Gtk.Window):
            break
        cur = cur.get_parent()
    for item in chain:
        if _is_text_widget(item):
            # Buttons inside a text widget do not exist; spin buttons keep the text cursor
            # over their entry. Still allow a clickable ancestor only if it is not the text.
            return "text"
        if isinstance(item, Gtk.Label):
            try:
                if item.get_current_uri():
                    return "pointer"
            except Exception:
                pass
        if _widget_is_clickable(item):
            if item.is_sensitive():
                return "pointer"
            # An insensitive control is not clickable; keep looking at ancestors only if
            # the control does not swallow the area. Insensitive widgets pass events on,
            # so an enclosing clickable row still counts.
            continue
    return None


def _toplevel_point(toplevel, event):
    window = getattr(event, "window", None)
    top_window = toplevel.get_window()
    x = float(getattr(event, "x", 0.0) or 0.0)
    y = float(getattr(event, "y", 0.0) or 0.0)
    guard = 0
    if top_window is None or top_window.is_destroyed():
        return x, y
    while window is not None and window != top_window and guard < 32:
        if window.is_destroyed():
            break
        px, py = window.get_position()
        x += px
        y += py
        window = window.get_parent()
        guard += 1
    return x, y


def _widget_contains(toplevel, widget, x, y):
    if not widget.get_visible() or not widget.get_child_visible():
        return False
    translated = widget.translate_coordinates(toplevel, 0, 0)
    if translated is None:
        return False
    alloc = widget.get_allocation()
    wx, wy = translated
    return wx <= x < wx + alloc.width and wy <= y < wy + alloc.height


def widget_at_point(toplevel, x, y):
    """Deepest visible widget of toplevel under (x, y) in toplevel coordinates."""
    best = toplevel

    def visit(widget):
        nonlocal best
        children = []
        if isinstance(widget, Gtk.Container):
            children = list(widget.get_children())
        # Later children and overlay children are drawn on top; check them first.
        for child in reversed(children):
            if _widget_contains(toplevel, child, x, y):
                best = child
                visit(child)
                return

    visit(toplevel)
    return best


def _apply_pointer_cursor(toplevel, _event, desired):
    """Set or clear the pointer cursor on the toplevel's GdkWindow.

    Child GdkWindows inherit the toplevel cursor unless they set their own, and text
    entries give their text window the text cursor, so only the toplevel is changed.
    """
    top_window = toplevel.get_window()
    if top_window is None or top_window.is_destroyed():
        return
    pointer = _pointer_cursor(toplevel.get_display(), "pointer")
    if pointer is None:
        return
    current = top_window.get_cursor()
    if desired == "pointer":
        if current != pointer:
            top_window.set_cursor(pointer)
    elif current == pointer:
        top_window.set_cursor(None)


def _on_pointer_cursor_motion(toplevel, event):
    try:
        if getattr(event, "type", None) == Gdk.EventType.LEAVE_NOTIFY:
            detail = getattr(event, "detail", None)
            if detail != Gdk.NotifyType.INFERIOR:
                _apply_pointer_cursor(toplevel, event, None)
            return False
        mode = getattr(event, "mode", None)
        if mode in (Gdk.CrossingMode.GRAB, Gdk.CrossingMode.UNGRAB):
            return False
        x, y = _toplevel_point(toplevel, event)
        target = widget_at_point(toplevel, x, y)
        desired = pointer_cursor_target(target)
        _apply_pointer_cursor(toplevel, event, "pointer" if desired == "pointer" else None)
    except Exception:
        pass
    return False


def install_pointer_cursor_window(window):
    """Track the pointer on one toplevel and switch the cursor over clickable controls."""
    if window is None or getattr(window, "_demiarch_pointer_cursor_installed", False):
        return window
    window._demiarch_pointer_cursor_installed = True
    window.add_events(
        Gdk.EventMask.POINTER_MOTION_MASK
        | Gdk.EventMask.ENTER_NOTIFY_MASK
        | Gdk.EventMask.LEAVE_NOTIFY_MASK
    )
    window.connect("motion-notify-event", _on_pointer_cursor_motion)
    window.connect("enter-notify-event", _on_pointer_cursor_motion)
    window.connect("leave-notify-event", _on_pointer_cursor_motion)
    return window


def _on_widget_realize_for_pointer(widget):
    try:
        if isinstance(widget, Gtk.Window):
            install_pointer_cursor_window(widget)
    except Exception:
        pass
    return True


def install_pointer_cursors():
    """Install the pointer-cursor tracking for every toplevel, including ones created later."""
    global _pointer_watch_installed
    if _pointer_watch_installed:
        return
    _pointer_watch_installed = True
    try:
        from gi.repository import GObject
        GObject.add_emission_hook(Gtk.Widget, "realize", _on_widget_realize_for_pointer)
    except Exception:
        pass
    try:
        for win in Gtk.Window.list_toplevels():
            if win.get_realized():
                install_pointer_cursor_window(win)
    except Exception:
        pass


install_pointer_cursors()


# ───────────────────────────────────────────── SIGTERM / SIGINT shutdown (#561) ──

def install_shutdown_signals(
    on_shutdown=None, grace_seconds=1.5, signals=None, quit_loop=True
):
    """Exit promptly on SIGTERM/SIGINT, idle in Gtk.main() or with the main thread blocked.

    A caught SIGTERM must never leave a GTK3 process alive until systemd's 90 s stop timeout
    (#561). Two cases matter:
    - Idle in Gtk.main(): PyGObject wakes the loop when a signal arrives, so a Python
      signal handler runs and can shut down gracefully.
    - Main thread blocked outside the loop (subprocess, D-Bus, Wayland, sleep): neither a
      handler that only calls Gtk.main_quit() nor GLib.unix_signal_add() ends the process,
      because both need the loop (or the blocking call) to finish first.

    The handler writes the signal number to a non-blocking pipe and then runs the graceful
    shutdown: on_shutdown, and Gtk.main_quit() when quit_loop is true. A daemon watcher thread
    reads the pipe and waits grace_seconds for the graceful shutdown to start. If it
    starts, the watcher allows a bounded extra time for it to finish. If the process is still
    alive after that, or the graceful shutdown never started because the main thread is
    blocked, the watcher calls os._exit(128 + signum).

    signal.set_wakeup_fd() is not used: PyGObject installs its own wakeup fd while a GLib loop
    runs and would replace it. Other signals (SIGUSR1, SIGUSR2, SIGHUP, realtime signals) keep
    their own handlers and never reach this pipe.

    Returns the watcher thread, or None when the handlers could not be installed.
    """
    import signal as _signal
    import threading as _threading
    import time as _time

    if signals is None:
        signals = (_signal.SIGTERM, _signal.SIGINT)
    signals = tuple(int(s) for s in signals)
    try:
        read_fd, write_fd = os.pipe()
    except OSError:
        return None
    os.set_blocking(read_fd, False)
    os.set_blocking(write_fd, False)
    try:
        os.set_inheritable(read_fd, False)
        os.set_inheritable(write_fd, False)
    except (AttributeError, OSError):
        pass

    def _graceful():
        started.set()
        try:
            deferred = False
            if on_shutdown is not None:
                deferred = on_shutdown() is POPUP_SHUTDOWN_DEFERRED
            if quit_loop and not deferred and Gtk.main_level() > 0:
                Gtk.main_quit()
        except Exception:
            pass
        return False

    def _notify(signum, _frame):
        # Arm the forced-exit fallback first, so a graceful shutdown that blocks cannot
        # keep the process alive.
        try:
            os.write(write_fd, bytes([int(signum) & 0xFF]))
        except OSError:
            pass
        # Run the graceful shutdown here, as the previous handlers did, so it also happens
        # when the caller invokes the handler directly and when no loop iteration follows.
        _graceful()

    installed = False
    for sig in signals:
        try:
            _signal.signal(sig, _notify)
            installed = True
        except (OSError, ValueError):
            pass
    if not installed:
        os.close(read_fd)
        os.close(write_fd)
        return None

    started = _threading.Event()

    def _watch():
        import select as _select

        signum = None
        while signum is None:
            try:
                ready, _, _ = _select.select([read_fd], [], [], None)
            except (InterruptedError, OSError):
                continue
            if not ready:
                continue
            try:
                data = os.read(read_fd, 64)
            except BlockingIOError:
                continue
            except OSError:
                return
            for byte in data:
                if byte in signals:
                    signum = byte
                    break
        grace = max(0.0, float(grace_seconds))
        if started.wait(grace):
            # Graceful shutdown began on the main loop; give it a bounded time to finish.
            _time.sleep(max(grace, 3.0))
        os._exit(128 + int(signum))

    watcher = _threading.Thread(target=_watch, name="demiarch-shutdown", daemon=True)
    watcher.start()
    return watcher


# ───────────────────────────────────────────── Unix signals on the GLib loop (#565) ──

_glib_signal_pipes = []


def install_glib_signal(signum, callback):
    """Call callback() on the GLib main loop whenever signum arrives.

    Uses only signal.signal() and a self-pipe watched with GLib.io_add_watch(), so it does
    not depend on GLib.unix_signal_add() or GLibUnix.signal_add*(), which differ between
    PyGObject and GLib versions (#565). The Python handler only writes one byte to a
    non-blocking, close-on-exec pipe; the IO watch drains the pipe and calls callback()
    once per batch on the main thread. callback()'s return value is ignored, so a callback
    written for GLib sources (returning True) cannot make it repeat.

    Returns the watch id, or None when the signal could not be installed.
    """
    import signal as _signal

    try:
        read_fd, write_fd = os.pipe()
    except OSError:
        return None
    for fd in (read_fd, write_fd):
        os.set_blocking(fd, False)
        try:
            os.set_inheritable(fd, False)
        except (AttributeError, OSError):
            pass

    def _notify(_signum, _frame):
        try:
            os.write(write_fd, b"\x01")
        except OSError:
            pass

    def _on_readable(_fd, _condition):
        got = False
        while True:
            try:
                chunk = os.read(read_fd, 64)
            except BlockingIOError:
                break
            except OSError:
                break
            if not chunk:
                break
            got = True
        if got:
            try:
                callback()
            except Exception as err:  # keep the watch and the process alive
                print(f"demiarch_gtk: signal {int(signum)} callback failed: {err}",
                      file=sys.stderr)
        return True

    try:
        _signal.signal(int(signum), _notify)
    except (OSError, ValueError):
        os.close(read_fd)
        os.close(write_fd)
        return None
    watch_id = GLib.io_add_watch(read_fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN, _on_readable)
    _glib_signal_pipes.append((read_fd, write_fd, _notify, _on_readable))
    return watch_id


