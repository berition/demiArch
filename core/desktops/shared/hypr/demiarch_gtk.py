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
import ctypes
import os
import re
import stat
import sys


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
ANCHORS = (
    "center", "north", "south", "east", "west",
    "northwest", "northeast", "southwest", "southeast",
)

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
window.demiarch-panel, .demiarch-panel {{
  background-color: {surface};
  color: {text};
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-panel headerbar {{
  background-color: {container};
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
.demiarch-panel-frame {{
  background-color: {surface};
  border-style: solid;
  border-color: alpha({primary}, 0.55);
}}
.demiarch-panel-frame.southeast {{
  border-radius: 7px 0 0 0;
  border-width: 3px 0 0 3px;
}}
.demiarch-panel-frame.southwest {{
  border-radius: 0 7px 0 0;
  border-width: 3px 3px 0 0;
}}
.demiarch-panel-frame.northeast {{
  border-radius: 0 0 0 7px;
  border-width: 0 0 3px 3px;
}}
.demiarch-panel-frame.northwest {{
  border-radius: 0 0 7px 0;
  border-width: 0 3px 3px 0;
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


def track_panel_clearance(window, anchor, widget=None, enabled=True):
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
            _clearance_module.track(window, anchor, widget=widget, enabled=enabled)
    except Exception:  # noqa: BLE001 - clearance is best effort
        pass


def panel_pidfile():
    runtime = secure_runtime_dir()
    return os.path.join(runtime, f"demiarch-bar-panel.{os.getuid()}")


def write_panel_pid(app_id):
    path = panel_pidfile()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"{app_id} {os.getpid()}\n")
    return path


def clear_panel_pid(app_id=None):
    path = panel_pidfile()
    try:
        with open(path, encoding="utf-8") as fh:
            line = fh.read().strip()
    except OSError:
        return
    parts = line.split()
    if len(parts) != 2:
        return
    stored_app, stored_pid = parts
    if app_id and stored_app != app_id:
        return
    if stored_pid != str(os.getpid()):
        return
    try:
        os.remove(path)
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


class _PanelBackdrop:
    """Transparent layer covering the screen so a click outside the panel can close it."""

    def __init__(self, on_click):
        self.on_click = on_click
        self.windows = []
        LayerShell = _layer_shell()
        display = Gdk.Display.get_default()
        if LayerShell is None or display is None or not LayerShell.is_supported():
            return
        for index in range(display.get_n_monitors()):
            window = Gtk.Window()
            window.set_app_paintable(True)
            visual = window.get_screen().get_rgba_visual()
            if visual:
                window.set_visual(visual)
            LayerShell.init_for_window(window)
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
            window.add(Gtk.DrawingArea())
            window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            window.connect("button-press-event", self._clicked)
            window.connect("delete-event", lambda *_: True)
            self.windows.append(window)

    def _clicked(self, *_):
        self.on_click()
        return True

    def show(self):
        for window in self.windows:
            window.show_all()

    def hide(self):
        for window in self.windows:
            window.hide()

    def destroy(self):
        for window in self.windows:
            window.destroy()
        self.windows = []


class CornerPanelWindow(Gtk.Window):
    """A bar panel flush in a screen corner, with the edge-anchored pill look.

    Opened with --anchor from a Waybar button. A quick view closes on a click outside or
    Esc. Call set_hold_open(True) while a step needs typing so a stray click does not
    discard what was entered.
    """

    def __init__(self, title, width=420, height=560, subtitle=None,
                 anchor="southeast", app_id="panel"):
        super().__init__(title=title)
        self.hold_open = False
        self.anchor = anchor if anchor in ANCHORS else "southeast"
        self.app_id = app_id
        self.set_default_size(width, height)
        self._panel_width = width
        self._fit_pending = False
        self._fitting = False
        self._fitted_height = None
        self._watched_scrolls = set()
        # gtk-layer-shell sizes the layer surface from the window's allocation, which
        # follows the size request rather than set_default_size. The scrolled body asks
        # for only its minimum height, so without an explicit request the anchored panel
        # collapses to a short strip (#225). Keep the width request, and set the height
        # request from the content in _fit_height: compact when the content is short,
        # growing up to the active monitor's available height, then scrolling (#247).
        self.set_size_request(width, -1)
        self.set_decorated(False)
        style(self, "demiarch-panel", "demiarch-settings")
        self._backdrop = None
        self._placed = False

        header = Gtk.HeaderBar(title=title, show_close_button=True)
        if subtitle:
            header.set_subtitle(subtitle)
        self.set_titlebar(header)
        self.header = header

        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        style(frame, "demiarch-panel-frame", self.anchor)
        self.add(frame)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.pack_start(root, True, True, 0)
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
        self.connect("key-press-event", self.on_key_press)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("check-resize", self._on_check_resize)
        write_panel_pid(app_id)
        # gtk-layer-shell requires init before the window is realized.
        self._place()
        # Notifications in the same corner move clear of this panel while it is open (#384).
        track_panel_clearance(self, lambda: self.anchor)

    def _show_descendants(self, widget):
        """Show every child without mapping the panel itself."""
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                child.show_all()
        titlebar = self.get_titlebar() if widget is self else None
        if titlebar is not None:
            titlebar.show_all()

    def _scrolled_windows(self, widget, found):
        if isinstance(widget, Gtk.ScrolledWindow):
            found.append(widget)
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                self._scrolled_windows(child, found)
        return found

    def available_height(self):
        """Active monitor height minus the bar on the opposite edge."""
        monitor, _ = _monitor_for_pointer()
        height = monitor.get_geometry().height if monitor is not None else 0
        if height <= 0:
            screen = self.get_screen() or Gdk.Screen.get_default()
            height = screen.get_height() if screen is not None else 0
        if height <= 0:
            return 640
        return max(1, height - BAR_HEIGHT)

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
            width = self._panel_width
            scrolls = self._scrolled_windows(self, [])
            for scroll in scrolls:
                if not scroll.get_propagate_natural_height():
                    scroll.set_propagate_natural_height(True)
            # The window's own preferred height is at least its height size request, so
            # it cannot report a shrink. The child box follows the content instead.
            child = self.get_child()
            if child is None:
                return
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
            avail = self.available_height()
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
            if tuple(self.get_size_request()) != (width, target):
                self.set_size_request(width, target)
            if self._fitted_height != target:
                self._fitted_height = target
                self.set_default_size(width, target)
            if self.get_mapped() and self.get_size()[1] != target:
                self.resize(width, target)
        finally:
            self._fitting = False

    def _schedule_refit(self):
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
        if self._backdrop is not None:
            if self.hold_open:
                self._backdrop.hide()
            else:
                self._backdrop.show()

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

    def show_all(self):
        if not self.get_mapped():
            # Measure before the window is mapped so it opens at the fitted height.
            self._show_descendants(self)
            self._watch_scrolls()
            self._fit_height()
        super().show_all()
        self._place()
        if self._backdrop is None:
            self._backdrop = _PanelBackdrop(self._outside_click)
        if not self.hold_open:
            self._backdrop.show()
        # Keep the clicked bar button visible above the corner panel (#354).
        show_bar_button_overlay(self, self.anchor, self.close)

    def _outside_click(self):
        if self.hold_open:
            return
        self.close()

    def _on_focus_out(self, *_):
        if self.hold_open:
            return False
        # Layer-shell panels also close from the backdrop; this covers the fallback window.
        GLib.timeout_add(120, self._close_if_still_unfocused)
        return False

    def _close_if_still_unfocused(self):
        if self.hold_open:
            return False
        if not self.has_toplevel_focus():
            self.close()
        return False

    def _place(self):
        if self._placed:
            return
        LayerShell = _layer_shell()
        if LayerShell is not None and LayerShell.is_supported():
            LayerShell.init_for_window(self)
            LayerShell.set_namespace(self, PANEL_NAMESPACE)
            LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
            LayerShell.set_exclusive_zone(self, -1)
            LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.ON_DEMAND)
            anchors = {
                "southeast": (LayerShell.Edge.BOTTOM, LayerShell.Edge.RIGHT),
                "southwest": (LayerShell.Edge.BOTTOM, LayerShell.Edge.LEFT),
                "northeast": (LayerShell.Edge.TOP, LayerShell.Edge.RIGHT),
                "northwest": (LayerShell.Edge.TOP, LayerShell.Edge.LEFT),
                "south": (LayerShell.Edge.BOTTOM,),
                "north": (LayerShell.Edge.TOP,),
                "east": (LayerShell.Edge.RIGHT,),
                "west": (LayerShell.Edge.LEFT,),
            }
            for edge in anchors.get(self.anchor, anchors["southeast"]):
                LayerShell.set_anchor(self, edge, True)
            monitor, _ = _monitor_for_pointer()
            if monitor is not None:
                LayerShell.set_monitor(self, monitor)
            self._placed = True
            return
        # Fallback when layer-shell is unavailable: a floating window in the corner.
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() if display is not None else None
        if monitor is not None:
            geom = monitor.get_geometry()
            width, height = self.get_size()
            x = geom.x + geom.width - width
            y = geom.y + geom.height - height
            if "west" in self.anchor or self.anchor == "west":
                x = geom.x
            if "north" in self.anchor or self.anchor == "north":
                y = geom.y
            self.move(x, y)
        self._placed = True

    def _on_destroy(self, *_):
        if self._backdrop is not None:
            self._backdrop.destroy()
            self._backdrop = None
        hide_bar_button_overlay(self)
        clear_panel_pid(self.app_id)
        Gtk.main_quit()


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


# ── Clicked bar button kept visible over corner menus (#354) ─────────────────────────────
#
# Corner menus and panels sit flush in the screen corner on the overlay layer, above the
# blurred backdrop, so they cover the bar button that opened them. demiarch-bar saves a
# picture of that button's pill and its screen rectangle before it starts the menu. The menu
# reads it back and shows the picture on a small overlay surface placed exactly over the
# pill, above the menu, so the clicked button stays crisp while everything else is blurred.
#
# The bar marks the record with the time it was written and the corner it opens. A menu
# started from the bar carries the record path in DEMIARCH_BAR_MENU_SOURCE and trusts it for
# as long as that menu (and any submenu it execs) lives. The app launcher daemon does not
# inherit that variable, so without it a record only counts for a few seconds after the
# click. Centred menus opened by keybind never show the button.

BAR_MENU_SOURCE_ENV = "DEMIARCH_BAR_MENU_SOURCE"
BAR_MENU_SOURCE_MAX_AGE = 5.0
BAR_BUTTON_OVERLAY_NAMESPACE = "demiarch-bar-button-overlay"
CORNER_MENU_ANCHORS = ("northwest", "northeast", "southwest", "southeast")


def bar_menu_source_path(environ=None):
    runtime = secure_runtime_dir(environ=environ)
    return os.path.join(runtime, "demiarch-bar", "menu-source.json")


def bar_menu_source_image_path(environ=None):
    return os.path.splitext(bar_menu_source_path(environ))[0] + ".png"


def read_bar_menu_source(anchor, environ=None, now=None, max_age=BAR_MENU_SOURCE_MAX_AGE):
    """The clicked bar button record for a corner menu, or None when there is none.

    Returns a dict with x, y, width, height (screen coordinates), monitor_x, monitor_y,
    scale and image. None for centred menus, a missing or malformed record, a record for
    another corner, or a stale record when the menu was not started with the record path.
    """
    import json
    import time

    env = os.environ if environ is None else environ
    anchor = str(anchor or "center").strip().lower()
    # "calendar" is the clock panel, opened from the top-centre date/time cards.
    if anchor not in CORNER_MENU_ANCHORS and anchor != "calendar":
        return None
    from_bar = bool(env.get(BAR_MENU_SOURCE_ENV))
    path = env.get(BAR_MENU_SOURCE_ENV) or bar_menu_source_path(env)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if str(data.get("anchor", "")).strip().lower() != anchor:
        return None
    try:
        record = {
            "x": int(data["x"]),
            "y": int(data["y"]),
            "width": int(data["width"]),
            "height": int(data["height"]),
            "monitor_x": int(data.get("monitor_x", 0)),
            "monitor_y": int(data.get("monitor_y", 0)),
            "scale": max(1, int(data.get("scale", 1))),
            "written_at": float(data["written_at"]),
        }
    except (KeyError, TypeError, ValueError):
        return None
    if record["width"] <= 0 or record["height"] <= 0:
        return None
    if not from_bar:
        current = time.time() if now is None else float(now)
        age = current - record["written_at"]
        if age < -max_age or age > max_age:
            return None
    image = data.get("image") or os.path.splitext(path)[0] + ".png"
    if not os.path.isabs(image):
        image = os.path.join(os.path.dirname(path), image)
    if not os.path.isfile(image):
        return None
    record["image"] = image
    record["button"] = str(data.get("button", ""))
    record["monitor"] = str(data.get("monitor", ""))
    return record


def bar_button_overlay_margins(record):
    """Top and left margins for an overlay anchored to the monitor's top-left corner."""
    return (
        max(0, int(record["y"]) - int(record.get("monitor_y", 0))),
        max(0, int(record["x"]) - int(record.get("monitor_x", 0))),
    )


class BarButtonOverlay:
    """Shows the clicked bar button's picture above a corner menu (#354).

    A click on the picture calls on_click, which closes the menu, so clicking the visible
    button toggles the menu the same way a click on the blurred backdrop does.
    """

    def __init__(self, anchor, on_click):
        self.anchor = anchor
        self.on_click = on_click
        self.window = None
        self.record = None

    def show(self):
        record = read_bar_menu_source(self.anchor)
        if record is None:
            self.hide()
            return False
        if self.window is not None and self.record == record:
            self.window.show_all()
            return True
        self.hide()
        LayerShell = _layer_shell()
        if LayerShell is None or not LayerShell.is_supported():
            return False
        try:
            import cairo
            surface = cairo.ImageSurface.create_from_png(record["image"])
        except Exception:
            return False
        scale = record["scale"]
        window = Gtk.Window()
        window.set_app_paintable(True)
        visual = window.get_screen().get_rgba_visual()
        if visual is not None:
            window.set_visual(visual)
        provider = Gtk.CssProvider()
        provider.load_from_data(
            b"window.demiarch-bar-button-overlay { background-color: transparent;"
            b" background-image: none; }"
        )
        window.get_style_context().add_class("demiarch-bar-button-overlay")
        window.get_style_context().add_provider(
            provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        LayerShell.init_for_window(window)
        LayerShell.set_namespace(window, BAR_BUTTON_OVERLAY_NAMESPACE)
        LayerShell.set_layer(window, LayerShell.Layer.OVERLAY)
        LayerShell.set_exclusive_zone(window, -1)
        LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.NONE)
        LayerShell.set_anchor(window, LayerShell.Edge.TOP, True)
        LayerShell.set_anchor(window, LayerShell.Edge.LEFT, True)
        top, left = bar_button_overlay_margins(record)
        LayerShell.set_margin(window, LayerShell.Edge.TOP, top)
        LayerShell.set_margin(window, LayerShell.Edge.LEFT, left)
        monitor = _monitor_at_origin(record["monitor_x"], record["monitor_y"])
        if monitor is not None:
            LayerShell.set_monitor(window, monitor)
        window.set_size_request(record["width"], record["height"])
        area = Gtk.DrawingArea()
        area.set_size_request(record["width"], record["height"])

        def _draw(_widget, cr):
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.scale(1.0 / scale, 1.0 / scale)
            cr.set_source_surface(surface, 0, 0)
            cr.paint()
            return False

        area.connect("draw", _draw)
        window.add(area)
        window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        window.connect("button-press-event", self._clicked)
        window.connect("delete-event", lambda *_: True)
        window.show_all()
        self.window = window
        self.record = record
        return True

    def _clicked(self, *_):
        if self.on_click is not None:
            self.on_click()
        return True

    def hide(self):
        if self.window is not None:
            self.window.destroy()
            self.window = None
        self.record = None

    destroy = hide


def _monitor_at_origin(x, y):
    display = Gdk.Display.get_default()
    if display is None:
        return None
    for index in range(display.get_n_monitors()):
        monitor = display.get_monitor(index)
        if monitor is None:
            continue
        geom = monitor.get_geometry()
        if geom.x == x and geom.y == y:
            return monitor
    return None


def show_bar_button_overlay(owner, anchor, on_click, attr="_bar_button_overlay"):
    """Show (or refresh) the clicked-button overlay owned by a menu or panel."""
    overlay = getattr(owner, attr, None)
    if overlay is None:
        overlay = BarButtonOverlay(anchor, on_click)
        setattr(owner, attr, overlay)
    overlay.anchor = anchor
    try:
        overlay.show()
    except Exception:
        pass
    return overlay


def hide_bar_button_overlay(owner, attr="_bar_button_overlay"):
    overlay = getattr(owner, attr, None)
    if overlay is not None:
        try:
            overlay.hide()
        except Exception:
            pass
        setattr(owner, attr, None)
