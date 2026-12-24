"""Shared look and helpers for demiArch's native settings apps (Python + GTK3).

Settings apps are GTK3 windows, while the Settings Hub and the Everything Launcher stay rofi
(demiArch #46). This module gives every settings app the same window setup, the demiArch dark
palette (the wallpaper colors matugen writes for Waybar, PSY's berition palette until then),
the rounded cards, buttons and switches of the bar, and a WM_CLASS of org.demiarch.float so
Hyprland floats and centers the window (rules.lua, "utilities-float").

    import demiarch_gtk as dg
    dg.init("org.demiarch.float")          # before the first window
    win = dg.SettingsWindow("Wallpaper Manager", 980, 680)
    win.content.pack_start(..., True, True, 0)
    win.show_all(); Gtk.main()

Without GTK3 / python-gobject the import raises ImportError; callers fall back gracefully.
"""
import os
import re

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

APP_CLASS = "org.demiarch.float"

# PSY's berition palette, the same defaults as waybar/colors.css.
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
.demiarch-settings scrolledwindow, .demiarch-settings viewport, .demiarch-settings flowbox,
.demiarch-settings flowboxchild {{ background-color: transparent; }}
.demiarch-settings flowboxchild {{ padding: 4px; border-radius: 10px; }}
.demiarch-settings flowboxchild:selected {{ background-color: alpha({primary}, 0.12); }}
window.demiarch-calendar-overlay {{
  background-color: transparent;
}}
.demiarch-calendar {{
  background-color: {surface};
  color: {text};
  border: 3px solid {primary};
  border-radius: 7px;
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


def stylesheet(colors=None, path=None):
    return CSS.format(**(colors or palette(path)))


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
    return monitor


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
    return provider


def style(widget, *classes):
    ctx = widget.get_style_context()
    for name in classes:
        ctx.add_class(name)
    return widget


class SettingsWindow(Gtk.Window):
    """A demiArch settings window: header bar with title, a content box, a status line."""

    def __init__(self, title, width=900, height=640, subtitle=None):
        super().__init__(title=title)
        self.set_default_size(width, height)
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

    def on_key_press(self, _widget, event):
        """Esc closes the window, like the other demiArch settings menus."""
        if event.keyval == Gdk.KEY_Escape:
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
