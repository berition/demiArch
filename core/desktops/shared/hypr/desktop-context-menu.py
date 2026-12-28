#!/usr/bin/env python3
"""Right-click context menu on empty desktop space (demiArch #502).

A transparent gtk-layer-shell surface on the BOTTOM layer covers each monitor, one per
monitor. Hyprland 0.57 routes the pointer in this order: overlay and top layers (the bar,
the dock, panels and menus), then windows (tiled, floating and fullscreen), then BOTTOM
layers, then BACKGROUND layers (the swaybg / mpvpaper wallpaper). So the catcher only gets
pointer events on empty desktop space: a right-click there opens the menu at the pointer,
while right-clicks on windows, the bar, the dock and fullscreen windows never reach it.
The wallpaper is on BACKGROUND, below BOTTOM, and shows through the transparent catcher.
demiarch-bar is on BOTTOM as well, and surfaces of one layer stack in map order, so a layer
rule in rules.lua gives the catcher order 1 and keeps it below the bar strips whatever the
start or restart order (#555).
Left and middle clicks on empty desktop space do nothing on demiArch (there are no desktop
icons and no drag selection), so passing them to the catcher changes nothing visible.

The menu is an OVERLAY layer-shell popup placed at the pointer and kept inside the monitor.
A transparent backdrop on the TOP layer covers every monitor while it is open, so a click
anywhere outside closes it; Escape and losing keyboard focus close it too.

  desktop-context-menu.py daemon          run the catcher (single instance per runtime dir)
  desktop-context-menu.py status [--json] show whether the daemon runs and the menu entries
  desktop-context-menu.py show            open the menu at the pointer (asks the daemon)
  desktop-context-menu.py show X Y [MON]  open the menu at global coordinates X, Y
  desktop-context-menu.py --open X Y [MON]  same as "show X Y [MON]"
  desktop-context-menu.py close           close the open menu
  desktop-context-menu.py stop            stop the daemon
  desktop-context-menu.py entries [--json] print the menu entries and their launch commands

Right-clicks on visible empty desktop beside windows (#548) are caught by
desktop-context-menu-trigger.lua inside Hyprland, because Hyprland hit-tests tiled windows
against their whole layout slot and the border grab area covers the outer gaps. The trigger
writes the global pointer position to demiarch-desktop-menu.<uid>.open in the runtime
directory and sends SIGUSR1 to the daemon, which opens the menu there.

Highlighting (#547): no row is highlighted when the menu opens. The row under the pointer
is highlighted, or, after Up, Down or Tab, the keyboard row (.kb-focus) only. GTK's own
selection and focus of the first row are not drawn.

Menu entries start the same settings apps as the Settings Hub, through
"settings.sh launch ID" (Wallpaper Manager, Displays, Advanced) or "settings.sh" (the hub).
"""
import fcntl
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import threading

_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

CATCHER_NAMESPACE = "demiarch-desktop-menu-catcher"
MENU_NAMESPACE = "demiarch-desktop-menu"
BACKDROP_NAMESPACE = "demiarch-desktop-menu-backdrop"
APP_CLASS = "org.demiarch.desktop-menu"
MENU_WIDTH = 220
EDGE_GAP = 4  # keep the menu this far from the monitor edges

RIGHT_BUTTON = 3

# (label, settings app id or None for the Settings Hub, icon). Order as in issue #502.
MENU_ENTRIES = (
    ("Wallpaper", "wallpaper-manager", "preferences-desktop-wallpaper"),
    ("Displays", "display-settings", "preferences-desktop-display"),
    ("Settings", None, "preferences-system"),
    ("Advanced", "hyprland", "applications-system"),
)


def settings_script():
    return os.path.join(_HERE, "settings.sh")


def entry_command(app_id, script=None):
    """The Settings Hub launch path for an entry (None = the hub itself)."""
    script = script or settings_script()
    if app_id is None:
        return ["bash", script]
    return ["bash", script, "launch", app_id]


def menu_entries(script=None):
    return [
        {"label": label, "id": app_id or "settings", "icon": icon,
         "command": entry_command(app_id, script)}
        for label, app_id, icon in MENU_ENTRIES
    ]


def _reap_child(proc):
    """Wait for a launched app in a background thread so it never stays a zombie.

    The daemon keeps running after the app it started exits, and nothing else waits for
    that child, so without this every closed settings app would stay as a zombie process.
    A thread per launch keeps the GTK main loop responsive and leaves SIGCHLD alone, so
    any subprocess.run elsewhere still collects its own children.
    """
    def reap():
        try:
            proc.wait()
        except Exception:
            pass
    threading.Thread(target=reap, name="desktop-menu-reaper", daemon=True).start()


def launch_entry(entry, popen=subprocess.Popen):
    """Start an entry's settings app detached from this process."""
    try:
        proc = popen(list(entry["command"]), shell=False, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    except OSError as err:
        print(f"desktop-context-menu: cannot start {entry['label']}: {err}", file=sys.stderr)
        return False
    if proc is not None and callable(getattr(proc, "wait", None)):
        _reap_child(proc)
    return True


# Papirus draws preferences-desktop-display as a dark gray monitor, which nearly disappears
# on the dark menu, while the other entries use light or colorful icons. Its symbolic
# version is recolored by GTK to the row's text color, so it has the same contrast.
SYMBOLIC_MENU_ICONS = {"preferences-desktop-display": "preferences-desktop-display-symbolic"}


def menu_icon_name(icon, has_icon=None):
    """The icon to show for a menu entry, preferring a symbolic variant when one exists."""
    symbolic = SYMBOLIC_MENU_ICONS.get(icon)
    if not symbolic:
        return icon
    if has_icon is None:
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gtk
            theme = Gtk.IconTheme.get_default()
            has_icon = theme.has_icon if theme is not None else None
        except (ImportError, ValueError):
            has_icon = None
    if has_icon is None:
        return symbolic
    try:
        return symbolic if has_icon(symbolic) else icon
    except Exception:
        return symbolic


def clamp_menu_position(x, y, menu_w, menu_h, mon_w, mon_h, gap=EDGE_GAP):
    """Top-left of a menu opened at (x, y), in monitor-local coordinates, kept on screen.

    The menu opens down and to the right of the pointer. Near the right or bottom edge it
    flips to the other side of the pointer, and it is clamped inside the monitor with a
    small gap. A menu larger than the monitor starts at the gap.
    """
    x, y = int(round(x)), int(round(y))
    if x + menu_w > mon_w - gap:
        x = x - menu_w
    if y + menu_h > mon_h - gap:
        y = y - menu_h
    x = max(gap, min(x, mon_w - menu_w - gap))
    y = max(gap, min(y, mon_h - menu_h - gap))
    return x, y


def monitor_local(gx, gy, geom):
    """Global pointer coordinates as coordinates inside the monitor geometry geom."""
    return gx - geom[0], gy - geom[1]


def should_open(button):
    """Only the right mouse button opens the desktop menu."""
    return int(button) == RIGHT_BUTTON


def is_escape(keyval):
    return keyval in (0xFF1B,)  # Gdk.KEY_Escape


# ─────────────────────────────────────────────────────────── runtime files ──

def secure_runtime_dir(environ=None):
    """XDG_RUNTIME_DIR, or demiarch_gtk's user-private 0700 fallback in /tmp."""
    env = os.environ if environ is None else environ
    xdg = env.get("XDG_RUNTIME_DIR")
    if xdg:
        return xdg
    try:
        import demiarch_gtk
        return demiarch_gtk.secure_runtime_dir(env)
    except ImportError:
        pass
    uid = os.getuid()
    fallback = f"/tmp/demiarch-runtime-{uid}"
    try:
        os.mkdir(fallback, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(fallback)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o777) != 0o700:
        raise RuntimeError(f"unsafe runtime fallback directory {fallback!r}")
    return fallback


def lock_path():
    return os.path.join(secure_runtime_dir(), f"demiarch-desktop-menu.{os.getuid()}.lock")


def socket_path():
    return os.path.join(secure_runtime_dir(), f"demiarch-desktop-menu.{os.getuid()}.sock")


def pid_path():
    return os.path.join(secure_runtime_dir(), f"demiarch-desktop-menu.{os.getuid()}.pid")


def open_request_path():
    """Coordinate file written by desktop-context-menu-trigger.lua before SIGUSR1."""
    return os.path.join(secure_runtime_dir(), f"demiarch-desktop-menu.{os.getuid()}.open")


def parse_open_request(text):
    """Parse "X Y [MONITOR]" (global coordinates). Returns (x, y, monitor or None) or None."""
    parts = (text or "").split()
    if len(parts) < 2 or len(parts) > 3:
        return None
    try:
        x, y = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if x != x or y != y or abs(x) == float("inf") or abs(y) == float("inf"):
        return None
    monitor = parts[2] if len(parts) == 3 else None
    return x, y, monitor


def read_open_request(path=None):
    """Read and remove the trigger's coordinate file. None when missing or malformed."""
    path = path or open_request_path()
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read(256)
    except OSError:
        return None
    try:
        os.unlink(path)
    except OSError:
        pass
    return parse_open_request(text)


def pick_monitor_index(geoms, gx, gy, name=None, names=None):
    """Index of the monitor for global (gx, gy).

    geoms is a list of (x, y, width, height). The monitor containing the point wins; a
    named monitor is used when the point is on none; otherwise the nearest monitor.
    """
    if not geoms:
        return None
    for i, (x, y, w, h) in enumerate(geoms):
        if x <= gx < x + w and y <= gy < y + h:
            return i
    if name and names:
        for i, n in enumerate(names):
            if n == name:
                return i

    def dist(g):
        x, y, w, h = g
        dx = max(x - gx, 0, gx - (x + w - 1))
        dy = max(y - gy, 0, gy - (y + h - 1))
        return dx * dx + dy * dy

    return min(range(len(geoms)), key=lambda i: dist(geoms[i]))


def acquire_lock():
    """Take the single-instance lock. Returns the open file, or None when held elsewhere."""
    try:
        fd = os.open(lock_path(), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as err:
        print(f"desktop-context-menu: cannot open lock {lock_path()}: {err}", file=sys.stderr)
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return os.fdopen(fd, "r+")


def daemon_running():
    """True when another process holds the single-instance lock."""
    try:
        fd = os.open(lock_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def daemon_pid():
    try:
        with open(pid_path(), encoding="utf-8") as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        return None
    return pid


def send_request(command, timeout_s=2.0):
    """Send one command to the daemon; returns its reply, or None when it is not running."""
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout_s)
    try:
        client.connect(socket_path())
        client.sendall((command + "\n").encode("utf-8"))
        return client.recv(4096).decode("utf-8", "replace").strip()
    except OSError:
        return None
    finally:
        client.close()


# ───────────────────────────────────────────────────────────────── styling ──

MENU_CSS = """
window.demiarch-desktop-menu {{
  background-color: transparent;
  background-image: none;
}}
.demiarch-desktop-menu-frame {{
  background-color: alpha({surface}, {surface_alpha});
  color: {text};
  padding: 6px;
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-size: 11pt;
}}
.demiarch-desktop-menu-list, .demiarch-desktop-menu-list row {{
  background-color: transparent;
}}
.demiarch-desktop-menu-list row {{
  border: 1px solid transparent;
  border-radius: 7px;
  padding: 6px 10px;
  margin: 1px 0;
  transition: background-color 80ms ease, border-color 80ms ease;
}}
.demiarch-desktop-menu-list row:selected,
.demiarch-desktop-menu-list row:focus,
.demiarch-desktop-menu-list row:checked {{
  background-color: transparent;
  border-color: transparent;
  outline-style: none;
  outline-width: 0;
  box-shadow: none;
}}
.demiarch-desktop-menu-list:not(.kb-nav) row:hover {{
  background-color: alpha({primary}, 0.22);
  border-color: {primary};
}}
.demiarch-desktop-menu-list.kb-nav row.kb-focus {{
  background-color: alpha({primary}, 0.22);
  border-color: {primary};
}}
.demiarch-desktop-menu-list row label {{
  color: {text};
}}
.demiarch-desktop-menu-list row image {{
  color: {text};
}}
.demiarch-desktop-menu-catcher, .demiarch-desktop-menu-backdrop {{
  background-color: transparent;
  background-image: none;
}}
"""


# Background opacity of the menu frame: the same 0.88 the bar uses for its pill surfaces,
# so the desktop-menu-blur rule (ignore_alpha 0.3) blurs what is behind the menu.
MENU_SURFACE_ALPHA = 0.88


def build_css(dg=None):
    """Menu CSS from the matugen palette, with the chosen border width, radius and color."""
    if dg is None:
        import demiarch_gtk as dg
    pal = dict(dg.palette())
    pal["surface_alpha"] = f"{MENU_SURFACE_ALPHA:g}"
    css = MENU_CSS.format(**pal)
    css += dg.tooltip_border_css(primary=pal["primary"], selectors=(".demiarch-desktop-menu-frame",))
    return css


# ───────────────────────────────────────────────────────────────────── GTK ──

class DesktopMenu:
    """Daemon state: catchers per monitor, the open menu and its backdrop."""

    def __init__(self):
        import demiarch_gtk as dg
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
        self.dg, self.Gdk, self.GLib, self.Gtk = dg, Gdk, GLib, Gtk
        self.LayerShell = dg._layer_shell()
        self.catchers = {}
        self.menu = None
        self.backdrops = []
        self.provider = None

    # styling
    def install_css(self):
        Gtk, Gdk = self.Gtk, self.Gdk
        self.dg.init(APP_CLASS)
        self.provider = Gtk.CssProvider()
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.reload_css()
        self._watch_theme()

    def _watch_theme(self):
        """Reload the menu CSS when the matugen colors or the border settings change.

        demiarch_gtk.watch_colors() is not used: it reloads demiarch_gtk's own stylesheet
        into the provider, which would replace the menu CSS.
        """
        Gio = self.dg.Gio
        self._monitors = []
        self._pending = None
        cfg = self.dg.config_home()
        targets = [
            (os.path.dirname(self.dg.colors_path()), os.path.basename(self.dg.colors_path())),
            (os.path.dirname(self.dg.hyprland_settings_overrides_path()), "hyprland-settings.json"),
            (os.path.join(cfg, "hypr"), "visuals.lua"),
        ]
        for directory, name in targets:
            while not os.path.isdir(directory) and os.path.dirname(directory) != directory:
                directory = os.path.dirname(directory)
            try:
                mon = Gio.File.new_for_path(directory).monitor_directory(
                    Gio.FileMonitorFlags.WATCH_MOVES, None)
            except self.GLib.Error:
                continue

            def changed(_m, file, other, _event, _name=name):
                names = [f.get_basename() for f in (file, other) if f is not None]
                if _name not in names:
                    return
                if self._pending is not None:
                    self.GLib.source_remove(self._pending)
                self._pending = self.GLib.timeout_add(80, self._reload_later)

            mon.connect("changed", changed)
            self._monitors.append(mon)

    def _reload_later(self):
        self._pending = None
        self.reload_css()
        return False

    def reload_css(self):
        try:
            self.provider.load_from_data(build_css(self.dg).encode("utf-8"))
        except self.GLib.Error:
            pass

    def _transparent(self, win, css_class):
        win.set_app_paintable(True)
        visual = win.get_screen().get_rgba_visual()
        if visual:
            win.set_visual(visual)
        win.get_style_context().add_class(css_class)

    def _layer(self, win, namespace, layer, keyboard, monitor=None):
        ls = self.LayerShell
        ls.init_for_window(win)
        ls.set_namespace(win, namespace)
        ls.set_layer(win, layer)
        ls.set_exclusive_zone(win, -1)
        ls.set_keyboard_mode(win, keyboard)
        if monitor is not None:
            ls.set_monitor(win, monitor)
        return ls

    # catchers
    def rebuild_catchers(self, *_):
        display = self.Gdk.Display.get_default()
        if display is None:
            return
        monitors = [display.get_monitor(i) for i in range(display.get_n_monitors())]
        for mon in list(self.catchers):
            if mon not in monitors:
                self.catchers.pop(mon).destroy()
        for mon in monitors:
            if mon is not None and mon not in self.catchers:
                self.catchers[mon] = self._make_catcher(mon)

    def _make_catcher(self, monitor):
        Gtk, Gdk, ls = self.Gtk, self.Gdk, self.LayerShell
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self._transparent(win, "demiarch-desktop-menu-catcher")
        if ls is not None and ls.is_supported():
            self._layer(win, CATCHER_NAMESPACE, ls.Layer.BOTTOM, ls.KeyboardMode.NONE, monitor)
            for edge in (ls.Edge.TOP, ls.Edge.BOTTOM, ls.Edge.LEFT, ls.Edge.RIGHT):
                ls.set_anchor(win, edge, True)
        win.add(Gtk.DrawingArea())
        win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        win.connect("button-press-event", self._catcher_clicked, monitor)
        win.connect("delete-event", lambda *_: True)
        win.show_all()
        return win

    def _catcher_clicked(self, _win, event, monitor):
        if not should_open(event.button):
            return False
        self.open_menu(monitor, event.x, event.y)
        return True

    # menu
    def open_menu(self, monitor, x, y):
        self.close_menu()
        Gtk, Gdk = self.Gtk, self.Gdk
        geom = monitor.get_geometry() if monitor is not None else None
        self._show_backdrops()

        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_title("Desktop")
        win.set_decorated(False)
        win.set_resizable(False)
        self._transparent(win, "demiarch-desktop-menu")
        ls = self.LayerShell
        if ls is not None and ls.is_supported():
            self._layer(win, MENU_NAMESPACE, ls.Layer.OVERLAY, ls.KeyboardMode.EXCLUSIVE, monitor)
            ls.set_anchor(win, ls.Edge.TOP, True)
            ls.set_anchor(win, ls.Edge.LEFT, True)

        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        frame.get_style_context().add_class("demiarch-desktop-menu-frame")
        frame.set_size_request(MENU_WIDTH, -1)
        win.add(frame)
        box = Gtk.ListBox()
        # No GTK selection (#547): GTK selects and focuses the first row when the list is
        # shown, which drew its highlight next to the hovered row. Highlighting is done
        # with :hover and the .kb-focus class instead.
        box.set_selection_mode(Gtk.SelectionMode.NONE)
        box.set_can_focus(False)
        box.get_style_context().add_class("demiarch-desktop-menu-list")
        box.set_activate_on_single_click(True)
        frame.pack_start(box, True, True, 0)
        entries = menu_entries()
        for entry in entries:
            row = Gtk.ListBoxRow()
            row.entry = entry
            row.set_can_focus(False)
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            image = Gtk.Image.new_from_icon_name(menu_icon_name(entry["icon"]), Gtk.IconSize.MENU)
            line.pack_start(image, False, False, 0)
            line.pack_start(Gtk.Label(label=entry["label"], xalign=0), True, True, 0)
            row.add(line)
            box.add(row)
        box.connect("row-activated", self._row_activated)
        box.unselect_all()
        self.menu_box = box
        self.kb_index = None

        # Pointer motion back to hover (#547): Gtk.ListBoxRow is a NO_WINDOW widget in
        # GTK3, so real enter and motion events never reach a row. They are delivered to
        # the widget owning the GdkWindow under the pointer: the Gtk.ListBox over the
        # rows, the menu window over the frame padding. Listen on both.
        pointer_mask = Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.POINTER_MOTION_MASK
        self._pointer_pos = None
        for target in (win, box):
            target.add_events(pointer_mask)
            target.connect("enter-notify-event", self._menu_pointer)
            target.connect("motion-notify-event", self._menu_pointer)
        win.add_events(Gdk.EventMask.KEY_PRESS_MASK)
        win.connect("key-press-event", self._menu_key)
        win.connect("focus-out-event", self._menu_focus_out)
        win.connect("delete-event", lambda *_: True)
        win.show_all()

        _min, natural = win.get_preferred_size()
        mw, mh = max(natural.width, MENU_WIDTH), natural.height
        if geom is not None:
            mx, my = clamp_menu_position(x, y, mw, mh, geom.width, geom.height)
            if ls is not None and ls.is_supported():
                ls.set_margin(win, ls.Edge.TOP, my)
                ls.set_margin(win, ls.Edge.LEFT, mx)
            else:
                win.move(geom.x + mx, geom.y + my)
        self.menu = win
        win.present()
        box.unselect_all()
        focused = win.get_focus()
        if focused is not None and focused is not win:
            win.set_focus(None)
        return win

    def _row_activated(self, _box, row):
        entry = getattr(row, "entry", None)
        self.close_menu()
        if entry is not None:
            launch_entry(entry)

    # highlighting (#547)
    def _rows(self):
        box = getattr(self, "menu_box", None)
        return list(box.get_children()) if box is not None else []

    def clear_keyboard_highlight(self):
        box = getattr(self, "menu_box", None)
        if box is None:
            return
        box.get_style_context().remove_class("kb-nav")
        for row in box.get_children():
            row.get_style_context().remove_class("kb-focus")
        box.unselect_all()
        self.kb_index = None

    def _menu_pointer(self, _widget, event):
        # Real pointer enter or motion over the open menu takes over from keyboard
        # navigation. Motion reported at an unchanged pointer position (for example a
        # synthetic event after a key press or a redraw) does not count as movement.
        if self.menu is None or getattr(self, "menu_box", None) is None:
            return False
        if event.type not in (self.Gdk.EventType.MOTION_NOTIFY, self.Gdk.EventType.ENTER_NOTIFY):
            return False
        pos = (getattr(event, "x_root", None), getattr(event, "y_root", None))
        last = getattr(self, "_pointer_pos", None)
        if pos != (None, None):
            self._pointer_pos = pos
        if event.type == self.Gdk.EventType.MOTION_NOTIFY and last is not None and last == pos:
            return False
        return self._row_pointer(None, event, self.menu_box)

    def _row_pointer(self, _row, event, box):
        # Pointer movement takes over from keyboard navigation: only the hovered row shows.
        if box is getattr(self, "menu_box", None) and \
                event.type in (self.Gdk.EventType.MOTION_NOTIFY, self.Gdk.EventType.ENTER_NOTIFY):
            if "kb-nav" in box.get_style_context().list_classes():
                self.clear_keyboard_highlight()
        return False

    def move_keyboard_focus(self, step):
        rows = self._rows()
        if not rows:
            return None
        box = self.menu_box
        if self.kb_index is None:
            index = 0 if step > 0 else len(rows) - 1
        else:
            index = (self.kb_index + step) % len(rows)
        box.get_style_context().add_class("kb-nav")
        for i, row in enumerate(rows):
            ctx = row.get_style_context()
            if i == index:
                ctx.add_class("kb-focus")
            else:
                ctx.remove_class("kb-focus")
        box.unselect_all()
        self.kb_index = index
        return index

    def activate_keyboard_focus(self):
        rows = self._rows()
        if self.kb_index is None or not (0 <= self.kb_index < len(rows)):
            return False
        self._row_activated(self.menu_box, rows[self.kb_index])
        return True

    def _menu_key(self, _win, event):
        key = event.keyval
        Gdk = self.Gdk
        if is_escape(key):
            self.close_menu()
            return True
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        if key in (Gdk.KEY_Down, Gdk.KEY_KP_Down) or (key in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab) and not shift):
            self.move_keyboard_focus(1)
            return True
        if key in (Gdk.KEY_Up, Gdk.KEY_KP_Up) or key == Gdk.KEY_ISO_Left_Tab \
                or (key in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab) and shift):
            self.move_keyboard_focus(-1)
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter, Gdk.KEY_space):
            return self.activate_keyboard_focus()
        return False

    def _menu_focus_out(self, *_):
        self.GLib.timeout_add(120, self._close_if_unfocused)
        return False

    def _close_if_unfocused(self):
        if self.menu is not None and not self.menu.is_active():
            self.close_menu()
        return False

    def close_menu(self):
        self.menu_box = None
        self.kb_index = None
        if self.menu is not None:
            self.menu.destroy()
            self.menu = None
        for win in self.backdrops:
            win.destroy()
        self.backdrops = []

    def _show_backdrops(self):
        Gtk, Gdk, ls = self.Gtk, self.Gdk, self.LayerShell
        display = Gdk.Display.get_default()
        if display is None:
            return
        for index in range(display.get_n_monitors()):
            win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            self._transparent(win, "demiarch-desktop-menu-backdrop")
            if ls is not None and ls.is_supported():
                self._layer(win, BACKDROP_NAMESPACE, ls.Layer.TOP, ls.KeyboardMode.NONE,
                            display.get_monitor(index))
                for edge in (ls.Edge.TOP, ls.Edge.BOTTOM, ls.Edge.LEFT, ls.Edge.RIGHT):
                    ls.set_anchor(win, edge, True)
            win.add(Gtk.DrawingArea())
            win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            win.connect("button-press-event", self._backdrop_clicked)
            win.connect("delete-event", lambda *_: True)
            win.show_all()
            self.backdrops.append(win)

    def _backdrop_clicked(self, *_):
        self.close_menu()
        return True

    def pointer_target(self):
        """(monitor, local x, local y) under the pointer."""
        display = self.Gdk.Display.get_default()
        seat = display.get_default_seat() if display is not None else None
        pointer = seat.get_pointer() if seat is not None else None
        if pointer is None:
            return None, 0, 0
        _screen, gx, gy = pointer.get_position()
        monitor = display.get_monitor_at_point(gx, gy)
        if monitor is None:
            return None, 0, 0
        geom = monitor.get_geometry()
        return monitor, gx - geom.x, gy - geom.y

    def monitor_for_global(self, gx, gy, name=None):
        """(monitor, names) for global coordinates; names are unknown to GTK3, so None."""
        display = self.Gdk.Display.get_default()
        if display is None or display.get_n_monitors() == 0:
            return None
        monitors = [display.get_monitor(i) for i in range(display.get_n_monitors())]
        geoms = []
        for mon in monitors:
            g = mon.get_geometry()
            geoms.append((g.x, g.y, g.width, g.height))
        index = pick_monitor_index(geoms, gx, gy, name, None)
        return monitors[index] if index is not None else None

    def open_at_global(self, gx, gy, monitor_name=None):
        """Open the menu at global compositor coordinates (gx, gy) (#548)."""
        monitor = self.monitor_for_global(gx, gy, monitor_name)
        if monitor is None:
            return False
        geom = monitor.get_geometry()
        mx, my = monitor_local(gx, gy, (geom.x, geom.y, geom.width, geom.height))
        self.open_menu(monitor, mx, my)
        return True

    def open_from_request_file(self):
        req = read_open_request()
        if req is None:
            return False
        return self.open_at_global(*req)

    def handle(self, command):
        parts = command.split()
        if parts and parts[0] == "show":
            if len(parts) == 1:
                monitor, x, y = self.pointer_target()
                if monitor is None:
                    return "error no monitor"
                self.open_menu(monitor, x, y)
                return "ok"
            req = parse_open_request(" ".join(parts[1:]))
            if req is None:
                return "error bad coordinates"
            return "ok" if self.open_at_global(*req) else "error no monitor"
        if command == "show":
            return "error bad coordinates"
        if command == "close":
            self.close_menu()
            return "ok"
        if command == "status":
            return json.dumps(status_dict(running=True, menu_open=self.menu is not None))
        if command == "stop":
            self.GLib.idle_add(self.Gtk.main_quit)
            return "ok"
        return "error unknown command"


def status_dict(running=None, menu_open=False):
    if running is None:
        running = daemon_running()
    return {
        "running": bool(running),
        "pid": daemon_pid() if running else None,
        "menu_open": bool(menu_open),
        "entries": menu_entries(),
    }


def run_daemon():
    lock = acquire_lock()
    if lock is None:
        return 0
    try:
        app = DesktopMenu()
    except (ImportError, ValueError) as err:
        print(f"desktop-context-menu: GTK3 is not available: {err}", file=sys.stderr)
        return 1
    Gtk, GLib, Gdk = app.Gtk, app.GLib, app.Gdk
    if app.LayerShell is None or not app.LayerShell.is_supported():
        print("desktop-context-menu: gtk-layer-shell is not supported here; not starting",
              file=sys.stderr)
        return 1

    with open(pid_path(), "w", encoding="utf-8") as fh:
        fh.write(f"{os.getpid()}\n")
    try:
        os.unlink(open_request_path())
    except OSError:
        pass

    app.install_css()
    app.rebuild_catchers()
    display = Gdk.Display.get_default()
    display.connect("monitor-added", app.rebuild_catchers)
    display.connect("monitor-removed", app.rebuild_catchers)

    path = socket_path()
    try:
        os.unlink(path)
    except OSError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    os.chmod(path, 0o600)
    server.listen(8)
    server.setblocking(False)

    def on_client(_source, _cond):
        try:
            conn, _addr = server.accept()
        except OSError:
            return True
        try:
            conn.settimeout(1.0)
            data = conn.recv(256).decode("utf-8", "replace").strip()
            conn.sendall((app.handle(data) + "\n").encode("utf-8"))
        except OSError:
            pass
        finally:
            conn.close()
        return True

    GLib.io_add_watch(server.fileno(), GLib.IO_IN, on_client)

    def on_stop(*_):
        Gtk.main_quit()
        return False

    sig_add = getattr(GLib, "unix_signal_add", None)
    try:
        import gi
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        sig_add = GLibUnix.signal_add
    except (ImportError, ValueError):
        pass
    def on_usr1(*_):
        # desktop-context-menu-trigger.lua (#548) wrote the pointer position and signaled.
        try:
            app.open_from_request_file()
        except Exception as err:  # keep the daemon alive on a bad request
            print(f"desktop-context-menu: cannot open at requested position: {err}",
                  file=sys.stderr)
        return True

    if sig_add is not None:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            sig_add(GLib.PRIORITY_HIGH, sig, on_stop)
        sig_add(GLib.PRIORITY_HIGH, signal.SIGUSR1, on_usr1)
    else:
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, lambda *_: GLib.idle_add(Gtk.main_quit))
        signal.signal(signal.SIGUSR1, lambda *_: GLib.idle_add(on_usr1))

    try:
        Gtk.main()
    finally:
        app.close_menu()
        for win in list(app.catchers.values()):
            win.destroy()
        server.close()
        for p in (path, pid_path(), open_request_path()):
            try:
                os.unlink(p)
            except OSError:
                pass
        lock.close()
    return 0


def usage():
    print(
        "usage: desktop-context-menu.py daemon | status [--json] | show [X Y [MONITOR]] | close | stop\n"
        "       desktop-context-menu.py --open X Y [MONITOR]\n"
        "       desktop-context-menu.py entries [--json]",
        file=sys.stderr,
    )


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else ""
    as_json = "--json" in argv[1:]
    if cmd == "daemon":
        return run_daemon()
    if cmd == "entries":
        entries = menu_entries()
        if as_json:
            print(json.dumps(entries))
        else:
            for e in entries:
                print(f"{e['label']}\t{' '.join(e['command'])}")
        return 0
    if cmd == "status":
        running = daemon_running()
        menu_open = False
        if running:
            reply = send_request("status")
            try:
                menu_open = bool(json.loads(reply or "{}").get("menu_open"))
            except ValueError:
                pass
        info = status_dict(running=running, menu_open=menu_open)
        if as_json:
            print(json.dumps(info))
        else:
            state = "running" if running else "stopped"
            pid = f" (pid {info['pid']})" if info["pid"] else ""
            print(f"desktop context menu: {state}{pid}")
            print(f"menu open: {'yes' if menu_open else 'no'}")
            for e in info["entries"]:
                print(f"  {e['label']}: {' '.join(e['command'])}")
        return 0
    if cmd == "--open":
        if parse_open_request(" ".join(argv[1:])) is None:
            usage()
            return 2
        cmd, argv = "show", ["show"] + argv[1:]
    if cmd in ("show", "close", "stop"):
        request = cmd
        if cmd == "show" and len(argv) > 1:
            if parse_open_request(" ".join(argv[1:])) is None:
                usage()
                return 2
            request = "show " + " ".join(argv[1:])
        reply = send_request(request)
        if reply is None:
            print("desktop-context-menu: the daemon is not running", file=sys.stderr)
            return 1
        return 0 if reply.startswith(("ok", "{")) else 1
    usage()
    return 2


if __name__ == "__main__":
    sys.exit(main())
