#!/usr/bin/env python3
"""The combined Settings window (demiArch #661, part 1 of 7).

One centered GTK3 window with a sidebar of five categories and their pages, in a fixed
order. Notifications, Bar, Keyboard, Cursor, Windows, Wallpaper, Screensaver, Login Screen,
Startup, Date & Time, Sound, Network, Bluetooth and Apps are embedded through
demiarch_gtk.EmbeddedSettingsPage; every other page shows a placeholder that opens the
existing panel with "settings.sh launch ID". Sound, Network and Bluetooth keep their own
windows and corner popups.
Pages are built the first time they are shown and kept afterwards.

  settings-window.py [ID]        open the window, optionally on the page for settings app ID
  settings-window.py --pages     print CATEGORY, PAGE, TITLE and the settings app IDs (tests)

The Settings Hub, Super+Ctrl+Space and "settings.sh launch ID" keep their current behavior
until the last part; "settings.sh window [ID]" opens this window for testing.
"""
import fcntl
import importlib.machinery
import importlib.util
import os
import socket
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))

# (category, ((page, title, (settings app IDs,), (Hyprland schema categories,)), ...))
# Every registered settings app ID belongs to exactly one page. The old "hyprland" entry
# (Settings -> Advanced) opens Windows, where its first group, general, lives.
CATEGORIES = (
    ("Appearance", (
        ("wallpaper", "Wallpaper & Theme", ("wallpaper-manager",), ()),
        ("bar", "Bar", ("bar",), ()),
        ("datetime", "Date & Time", (), ()),
        ("effects", "Effects", (), ("decoration", "animations")),
        ("notifications", "Notifications", ("notifications",), ()),
    )),
    ("Displays & Windows", (
        ("displays", "Displays", ("display-settings",),
         ("render", "opengl", "xwayland", "experimental", "quirks")),
        ("windows", "Windows", ("windows", "hyprland"),
         ("general", "group", "layout", "dwindle", "master", "scrolling")),
    )),
    ("Input", (
        ("keyboard", "Keyboard & Mouse", ("keyboard",), ("input", "gestures", "input-capture")),
        ("shortcuts", "Shortcuts", ("keys",), ("binds",)),
        ("cursor", "Cursor", ("cursor",), ("cursor",)),
    )),
    ("Sound & Connections", (
        ("sound", "Sound", ("sound",), ()),
        ("network", "Network", ("network-manager",), ()),
        ("bluetooth", "Bluetooth", ("bluetooth",), ()),
    )),
    ("Apps & System", (
        ("apps", "Apps", ("apps",), ()),
        ("startup", "Startup", ("startup",), ()),
        ("screensaver", "Screensaver", ("screensaver",), ()),
        ("login", "Login Screen", ("ly-settings",), ()),
        ("updates", "Updates", ("update",), ("ecosystem",)),
        ("system", "System", (), ("misc", "layers", "debug")),
    )),
)

# Pages built from the existing panel, and the panel module that builds them.
# page: (module, class, constructor arguments besides dg and host). "Gtk", "Gdk", "GLib",
# "Pango" and "GdkPixbuf" name gi modules; anything else is passed as it is.
EMBEDDED = {
    "notifications": ("notifications-settings.py", "NotificationsSettings", ("Gtk", "Pango")),
    "bar": ("bar-settings.py", "BarSettings", ("Gtk",)),
    "keyboard": ("keyboard-settings.py", "KeyboardSettings", ("Gtk",)),
    "windows": ("windows-settings.py", "WindowsSettings", ("Gtk",)),
    "screensaver": ("screensaver-settings.py", "ScreensaverSettings", ("Gtk",)),
    "startup": ("startup-settings.py", "StartupSettings", ("Gtk",)),
    "login": ("ly-settings.py", "LoginScreenSettings", ("Gtk", "Gdk", "GLib", "ly-config")),
    "wallpaper": ("wallpaper-manager.py", "Gallery", ("Gtk", "GLib", "GdkPixbuf", "wallpapers")),
    "cursor": ("cursor-settings.py", None, ()),
    "sound": ("sound.py", "SoundWindow", ("Gtk", "Gdk")),
    "network": ("network-manager.py", "NetworkManagerWindow", ("Gtk", "Gdk", "GLib")),
    "bluetooth": ("bluetooth.py", "BluetoothWindow", ("Gtk", "GLib")),
    "apps": ("apps-settings.py", "AppsSettings", ("Gtk", "GLib")),
    "displays": ("displays.py", None, ()),
}

# Where a page without its own settings app sends "Open": the old Advanced window.
FALLBACK_LAUNCH = {"effects": "hyprland", "system": "hyprland"}


def pages():
    for category, items in CATEGORIES:
        for page in items:
            yield category, page


# Names that are not registered settings apps but open a page: the Update channel panel.
PAGE_ALIASES = {"channel": "updates"}


def page_for_id(ident):
    """The page that shows settings app ID, or None."""
    if ident in PAGE_ALIASES:
        return PAGE_ALIASES[ident]
    for _category, (page, _title, ids, _schema) in pages():
        if ident in ids:
            return page
    return None


def page_title(page):
    for _category, (pid, title, _ids, _schema) in pages():
        if pid == page:
            return title
    return page


def launch_ids(page):
    for _category, (pid, _title, ids, _schema) in pages():
        if pid == page:
            return ids or (FALLBACK_LAUNCH.get(page, "hyprland"),)
    return ()


def load_module(filename):
    name = "demiarch_" + filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HERE, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


class SingleInstance:
    """One Settings window per session; a later start asks it to show a page."""

    def __init__(self):
        import demiarch_gtk as dg
        base = os.path.join(dg.secure_runtime_dir(), f"demiarch-settings-window-{os.getuid()}")
        self.lock_path = base + ".lock"
        self.sock_path = base + ".sock"
        self.fd = None
        self.server = None

    def acquire(self, page):
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            message = f"show {page or ''}\n".encode()
            deadline = time.monotonic() + 2
            while True:
                try:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                        client.settimeout(0.5)
                        client.connect(self.sock_path)
                        client.sendall(message)
                    return False
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("The Settings window is already starting or closing.")
                    time.sleep(0.05)
        except OSError:
            os.close(fd)
            raise
        self.fd = fd
        try:
            try:
                os.unlink(self.sock_path)
            except FileNotFoundError:
                pass
            self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            old_mask = os.umask(0o077)
            try:
                self.server.bind(self.sock_path)
            finally:
                os.umask(old_mask)
            os.chmod(self.sock_path, 0o600)
            self.server.listen(8)
            self.server.setblocking(False)
        except OSError:
            self.close()
            raise
        return True

    def accept(self):
        """The page a later start asked for ("" for none), or None when nothing arrived."""
        try:
            client, _ = self.server.accept()
        except OSError:
            return None
        with client:
            client.settimeout(0.2)
            try:
                data = client.recv(128).decode("utf-8", "replace").strip()
            except OSError:
                return None
        if not data.startswith("show"):
            return None
        return data[4:].strip()

    def close(self):
        try:
            if self.server is not None:
                self.server.close()
                self.server = None
                try:
                    os.unlink(self.sock_path)
                except FileNotFoundError:
                    pass
        finally:
            if self.fd is not None:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
                os.close(self.fd)
                self.fd = None


class SettingsShell:
    def __init__(self, dg, Gtk, GLib, start_page=None):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.win = dg.SettingsWindow("Settings", 1080, 720)
        self.pages = {}  # page id -> (widget, controller or None)
        self.rows = {}
        self.current = None
        self.cleaned = False

        split = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.win.content.pack_start(split, True, True, 0)

        side = Gtk.ScrolledWindow()
        side.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        side.set_size_request(220, -1)
        self.sidebar = Gtk.ListBox()
        self.sidebar.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.sidebar.connect("row-selected", self.on_row_selected)
        side.add(self.sidebar)
        split.pack_start(side, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        split.pack_start(self.stack, True, True, 0)

        for category, items in CATEGORIES:
            head = Gtk.ListBoxRow()
            head.set_selectable(False)
            head.set_activatable(False)
            label = Gtk.Label(label=category, xalign=0)
            label.set_margin_top(8)
            dg.style(label, "demiarch-empty")
            head.add(label)
            self.sidebar.add(head)
            for page, title, _ids, _schema in items:
                row = Gtk.ListBoxRow()
                row.page = page
                text = Gtk.Label(label=title, xalign=0)
                text.set_margin_start(10)
                row.add(text)
                self.sidebar.add(row)
                self.rows[page] = row

        self.show_page(start_page or CATEGORIES[0][1][0][0])
        self.win.connect("destroy", self.on_destroy)

    def build_page(self, page):
        Gtk, dg = self.Gtk, self.dg
        if page == "datetime":
            return self.build_datetime_page()
        if page == "updates":
            return self.build_updates_page()
        if page in EMBEDDED:
            filename, cls, signature = EMBEDDED[page]
            host = dg.EmbeddedSettingsPage(self.win)
            host.set_page_title(page_title(page))
            module = load_module(filename)
            if cls is None:
                # The cursor and displays panels build their own window class inside run_gui.
                return host, module.run_gui(host=host)
            args = [gi_module(name) for name in signature]
            return host, getattr(module, cls)(dg, *args, host=host)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        title = Gtk.Label(label=page_title(page), xalign=0)
        dg.style(title, "name")
        box.pack_start(title, False, False, 0)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        dg.style(card, "demiarch-card")
        note = Gtk.Label(label="This page still opens in its own window.", xalign=0)
        dg.style(note, "demiarch-empty")
        card.pack_start(note, False, False, 0)
        buttons = Gtk.Box(spacing=8)
        for ident in launch_ids(page):
            button = Gtk.Button(label="Open " + launch_name(ident))
            button.connect("clicked", self.on_open_existing, ident)
            buttons.pack_start(button, False, False, 0)
        card.pack_start(buttons, False, False, 0)
        box.pack_start(card, False, False, 0)
        return box, None

    def build_updates_page(self):
        host = self.dg.EmbeddedSettingsPage(self.win)
        host.set_page_title(page_title("updates"))
        controller = load_module("updates-settings.py").UpdatesPage(self.dg, self.Gtk, host)
        return host, controller

    def build_datetime_page(self):
        host = self.dg.EmbeddedSettingsPage(self.win)
        host.set_page_title(page_title("datetime"))
        controller = load_module("datetime-settings.py").DateTimeSettings(
            self.dg, self.Gtk, host=host)
        return host, controller

    def show_page(self, page):
        if page not in self.rows:
            page = CATEGORIES[0][1][0][0]
        if page not in self.pages:
            widget, controller = self.build_page(page)
            self.stack.add_named(widget, page)
            widget.show_all()
            if hasattr(controller, "show_all"):
                controller.show_all()
            self.pages[page] = (widget, controller)
        self.stack.set_visible_child_name(page)
        self.current = page
        self.record_page(page)
        row = self.rows[page]
        if self.sidebar.get_selected_row() is not row:
            self.sidebar.select_row(row)

    def on_row_selected(self, _list, row):
        if row is not None and getattr(row, "page", None) not in (None, self.current):
            self.show_page(row.page)

    def on_open_existing(self, _button, ident):
        try:
            subprocess.Popen(
                ["bash", os.path.join(HERE, "settings.sh"), "launch", ident],
                stdin=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError as err:
            self.win.set_status(f"Could not open {ident}: {err}", error=True)

    def present(self, page=None):
        if page:
            self.show_page(page)
        self.win.present()

    def record_page(self, page):
        # Only when a test asks: the shown page, so forwarding can be checked.
        path = os.environ.get("DEMIARCH_SETTINGS_WINDOW_PAGE_FILE")
        if not path:
            return
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(page + "\n")
        except OSError:
            pass

    def on_destroy(self, *_args):
        # Embedded panels run their own "destroy" cleanup through the host.
        self.cleaned = True

    def revert_pending(self):
        for _widget, controller in list(self.pages.values()):
            revert = getattr(controller, "revert_pending_preview", None)
            if revert is not None:
                try:
                    revert()
                except Exception:
                    pass


def gi_module(name):
    if name == "ly-config":
        return load_module("ly-settings.py").config_path()
    if name == "wallpapers":
        return load_module("wallpaper-manager.py").library_dir()
    import gi
    return getattr(gi.repository, name)


_names = None


def launch_name(ident):
    """The registered name of a settings app, or its ID."""
    global _names
    if _names is None:
        _names = {}
        registry = os.path.join(os.path.dirname(HERE), "settings-apps")
        try:
            files = os.listdir(registry)
        except OSError:
            files = []
        for name in files:
            if not (name.startswith("demiarch-") and name.endswith(".desktop")):
                continue
            try:
                with open(os.path.join(registry, name), encoding="utf-8") as fh:
                    for line in fh:
                        if line.startswith("Name="):
                            _names[name[len("demiarch-"):-len(".desktop")]] = line[5:].strip()
                            break
            except OSError:
                continue
    return _names.get(ident, ident)


def print_pages():
    for category, (page, title, ids, _schema) in pages():
        print("\t".join((category, page, title, ",".join(ids))))


def main(argv):
    args = argv[1:]
    if args == ["--pages"]:
        print_pages()
        return 0
    if len(args) > 1 or (args and args[0].startswith("-")):
        print("settings-window.py: usage: settings-window.py [ID] | --pages", file=sys.stderr)
        return 1
    start = None
    if args:
        start = page_for_id(args[0]) or (args[0] if args[0] in {p for _c, (p, *_r) in pages()} else None)
        if start is None:
            print(f"settings-window.py: there is no settings page called {args[0]}", file=sys.stderr)
            return 1
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError) as err:
        print(f"settings-window.py: GTK3 is not available ({err})", file=sys.stderr)
        return 1

    instance = SingleInstance()
    try:
        first = instance.acquire(start)
    except (OSError, RuntimeError) as err:
        print(f"settings-window.py: {err}", file=sys.stderr)
        return 1
    if not first:
        return 0

    dg.init()
    shell = SettingsShell(dg, Gtk, GLib, start)

    def on_socket(_source, _condition):
        while True:
            page = instance.accept()
            if page is None:
                break
            shell.present(page_for_id(page) or (page if page in shell.rows else None))
        return True

    GLib.io_add_watch(instance.server.fileno(), GLib.IO_IN, on_socket)
    def on_shutdown():
        # SIGTERM/SIGINT quit the loop without destroying the window, so embedded pages
        # that hold an unconfirmed change (Displays) revert it here.
        shell.revert_pending()

    dg.install_shutdown_signals(on_shutdown=on_shutdown)
    shell.win.show_all()
    try:
        Gtk.main()
    finally:
        shell.revert_pending()
        instance.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
