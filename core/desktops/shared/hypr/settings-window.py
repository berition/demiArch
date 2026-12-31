#!/usr/bin/env python3
"""The combined Settings window (demiArch #661, part 1 of 7).

One centered GTK3 window with a sidebar of five categories and their pages, in a fixed
order. Notifications, Bar, Keyboard, Cursor, Windows, Wallpaper, Screensaver, Login Screen,
Startup, Date & Time, Sound, Network, Bluetooth and Apps are embedded through
demiarch_gtk.EmbeddedSettingsPage; Shortcuts also opens the cheatsheet. Sound, Network and Bluetooth keep their own
windows and corner popups.
Pages are built the first time they are shown and kept afterwards.

  settings-window.py [ID]        open the window, optionally on the page for settings app ID
  settings-window.py [ID] --setting KEY   open the window on one setting and highlight it
  settings-window.py --pages     print CATEGORY, PAGE, TITLE and the settings app IDs (tests)

The bar's dA button, Super+Ctrl+Space, the launcher's Settings entry, "settings.sh" and
"settings.sh launch ID" open this window.
"""
import fcntl
import json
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
        ("apps", "Apps", ("apps", "assistant"), ()),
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
                data = client.recv(1024).decode("utf-8", "replace").strip()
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
        self.layouts = {}  # page id -> PageLayout (Hyprland options and Advanced)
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
        self.stack.set_homogeneous(False)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack_scroll = Gtk.ScrolledWindow()
        self.stack_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.stack_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        self.stack_scroll.add(self.stack)
        split.pack_start(self.stack_scroll, True, True, 0)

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

        # The search index is built before any page, from static data only (#661, part 6).
        self._search_module = search_module()
        self.search_index = self._search_module.build_index(sys.modules[__name__])
        self.search = self._search_module.SearchUI(self, sys.modules[__name__], split, side)

        self.show_page(start_page or CATEGORIES[0][1][0][0])
        self.win.connect("delete-event", self.on_delete_event)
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

        if page in ("effects", "system"):
            # These pages are only Hyprland options, laid out by PageLayout.
            host = dg.EmbeddedSettingsPage(self.win)
            host.set_page_title(page_title(page))
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            scroll.add(body)
            host.content.pack_start(scroll, True, True, 0)
            return host, None

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        title = Gtk.Label(label=page_title(page), xalign=0)
        dg.style(title, "name")
        box.pack_start(title, False, False, 0)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        dg.style(card, "demiarch-card")
        note = Gtk.Label(label="This page still opens in its own window.", xalign=0)
        note.set_line_wrap(True)
        dg.style(note, "demiarch-empty")
        card.pack_start(note, False, False, 0)
        buttons = Gtk.Box(spacing=8)
        for ident in launch_ids(page):
            button = Gtk.Button(label="Open " + launch_name(ident))
            button.connect("clicked", self.on_open_existing, ident)
            buttons.pack_start(button, False, False, 0)
        card.pack_start(buttons, False, False, 0)
        box.pack_start(card, False, False, 0)
        scroll.add(box)
        return scroll, None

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
            layout = PageLayout(self, page, widget, controller)
            layout.build()
            self.layouts[page] = layout
            self._search_module.bind_panel(self, sys.modules[__name__], page)
            self.dg.install_settings_row_styles(widget)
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
        self.raise_window()
        self.record_present()

    def record_present(self):
        path = os.environ.get("DEMIARCH_SETTINGS_WINDOW_PRESENT_FILE")
        if not path:
            return
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("present\n")
        except OSError:
            pass

    def raise_window(self):
        """Bring the existing Settings window forward, including from another workspace or minimized."""
        win = self.win
        try:
            win.deiconify()
        except Exception:
            pass
        try:
            win.show()
        except Exception:
            pass
        try:
            from gi.repository import Gdk
            win.present_with_time(Gdk.CURRENT_TIME)
        except Exception:
            win.present()
        self.focus_in_hyprland()

    def focus_in_hyprland(self):
        """Focus this process's Settings window by address. focus switches workspace."""
        try:
            listed = subprocess.run(
                ["hyprctl", "clients", "-j"],
                capture_output=True, text=True, timeout=2,
            )
            clients = json.loads(listed.stdout or "[]")
        except (OSError, subprocess.SubprocessError, ValueError):
            return
        if not isinstance(clients, list):
            return
        pid = os.getpid()
        title = self.win.get_title() or "Settings"
        match = None
        for client in clients:
            if not isinstance(client, dict):
                continue
            if client.get("pid") != pid:
                continue
            if (client.get("title") or "") != title:
                continue
            match = client
            break
        if match is None:
            return
        address = str(match.get("address") or "")
        if not address:
            return
        tags = match.get("tags") or []
        tag_names = {str(tag).rstrip("*") for tag in tags} if isinstance(tags, list) else set()
        workspace = match.get("workspace") or {}
        ws_name = workspace.get("name") if isinstance(workspace, dict) else ""
        minimized = bool(tag_names & {"demiarch-minimized", "demiarch-revealed"}) or ws_name == "special:minimized"
        if minimized:
            script = os.path.join(HERE, "minimize.sh")
            if os.path.isfile(script):
                try:
                    subprocess.run(
                        ["bash", script, "restore", address],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=8,
                    )
                    return
                except (OSError, subprocess.SubprocessError):
                    pass
        try:
            subprocess.run(
                ["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{address}" }})'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            pass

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

    def jump_to_setting(self, key):
        entry = self._search_module.resolve(self.search_index, key)
        if entry is None:
            self.win.set_status(f"There is no setting called {key}", error=True)
            return False
        return self.search.jump(entry)

    def on_delete_event(self, *_args):
        # Closing while a page holds an unconfirmed preview (Displays) reverts it immediately.
        self.revert_pending()
        return False

    def on_destroy(self, *_args):
        # Embedded panels run their own "destroy" cleanup through the host.
        if getattr(self, "stack", None) is not None:
            self.stack.destroy()
        self.cleaned = True
        self.search.cleanup()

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



# ─────────────────────────────────────────────── Part 5: Hyprland options and Advanced ──

# Schema options a dedicated panel already edits in the same override store
# (common-settings.py, cursor-settings.py). The page shows only the panel's control.
DUPLICATE_HYPRLAND_KEYS = frozenset({
    # Windows: borders and spacing, animations, wobbly windows
    "general:border_size", "decoration:rounding", "general:gaps_in", "general:gaps_out",
    "animations:enabled", "decoration:wobble:enabled",
    # Keyboard & Mouse: pointer speed, acceleration, touchpad, Num Lock
    "input:sensitivity", "input:accel_profile", "input:touchpad:scroll_factor",
    "input:touchpad:natural_scroll", "input:touchpad:tap-to-click", "input:numlock_by_default",
    # Displays: automatic HDR
    "render:cm_auto_hdr",
    # The layout options edited by the tiling layout card are added below from its CARD_KEYS.
}) | load_module("tiling-layout.py").CARD_KEYS

# Cursor rows of the Hyprland window that are not schema options: the demiarch-cursor plugin
# and the cursor theme, all edited by the Cursor panel.
DUPLICATE_CURSOR_ROWS = frozenset({
    "plugin:demiarch_cursor:morph_ms", "plugin:demiarch_cursor:morph_style",
    "plugin:demiarch_cursor:enabled", "plugin:demiarch_cursor:size",
    "plugin:demiarch_cursor:pack", "demiarch:cursor:theme", "demiarch:cursor:theme_size",
})

# Each page's Advanced section, in the order its entries are shown. Entries are Hyprland
# schema keys or panel row ids (widget.demiarch_row_id). "reset" is the page's own reset
# button, moved here from the header. Pages missing here have no Advanced section.
# Part 6's search reads this table.
ADVANCED = {
    "bar": ("rounding_power", "outer_border_ring", "reset"),
    "effects": (
        # blur render tuning
        "decoration:blur:passes", "decoration:blur:ignore_opacity",
        "decoration:blur:new_optimizations", "decoration:blur:xray", "decoration:blur:proportional",
        # blur physics (the per-variant blur styles)
        "decoration:blur:glass:refraction", "decoration:blur:glass:size",
        "decoration:blur:glass:roughness", "decoration:blur:acrylic:refraction",
        "decoration:blur:acrylic:bulb", "decoration:blur:acrylic:clarity",
        "decoration:blur:acrylic:aberration", "decoration:blur:acrylic:tint",
        "decoration:blur:drops:speed", "decoration:blur:heat_shimmer:speed",
        "decoration:blur:aurora:speed", "decoration:blur:aurora:intensity",
        "decoration:blur:aurora:color1", "decoration:blur:aurora:color2",
        "decoration:blur:haze:intensity", "decoration:blur:haze:iridescence",
        "decoration:blur:ripple:strength", "decoration:blur:ripple:radius",
        "decoration:blur:ripple:width", "decoration:blur:ripple:duration",
        "decoration:blur:water:strength", "decoration:blur:water:radius",
        "decoration:blur:water:speed", "decoration:blur:water:damping",
        "decoration:blur:water:duration", "decoration:blur:fluid_jar:color",
        "decoration:blur:fluid_jar:speed", "decoration:blur:fluid_jar:fill_amount",
        "decoration:blur:fluid_jar:mass", "decoration:blur:fluid_jar:precision",
        "decoration:blur:fluid_jar:turbulence", "decoration:blur:fluid_jar:distortion",
        "decoration:motion_blur:samples",
        # shadow render power
        "decoration:shadow:render_power",
        # wobble physics
        "decoration:wobble:mesh", "decoration:wobble:stiffness", "decoration:wobble:damping",
        "decoration:wobble:mass", "decoration:wobble:intensity",
        "decoration:wobble:value_epsilon", "decoration:wobble:velocity_epsilon",
        "decoration:screen_shader",
    ),
    "notifications": ("reset",),
    "displays": (
        # render internals
        "render:direct_scanout", "render:expand_undersized_textures", "render:xp_mode",
        "render:ctm_animation", "render:cm_enabled", "render:send_content_type",
        "render:new_render_scheduling", "render:async_commit", "render:non_shader_cm",
        "render:cm_sdr_eotf", "render:commit_timing_enabled", "render:icc_vcgt_enabled",
        "render:use_shader_blur_blend", "render:use_fp16", "render:keep_unmodified_copy",
        "render:non_shader_cm_interop", "render:fp16_sdr_tf", "render:not_shown_fifo_lock",
        # opengl, experimental, quirks
        "opengl:nvidia_anti_flicker", "experimental:wp_cm_1_2",
        "quirks:prefer_hdr", "quirks:skip_non_kms_dmabuf_formats",
        # XWayland socket and filtering
        "xwayland:use_nearest_neighbor", "xwayland:create_abstract_socket",
        # panel rows: bit depth, manual X/Y position
        "displays-bitdepth", "displays-position",
    ),
    "windows": (
        "general:allow_tearing",
        # group bar colors
        "group:col.border_active", "group:col.border_inactive",
        "group:col.border_locked_active", "group:col.border_locked_inactive",
        "group:groupbar:text_color", "group:groupbar:text_color_inactive",
        "group:groupbar:text_color_locked_active", "group:groupbar:text_color_locked_inactive",
        "group:groupbar:col.active", "group:groupbar:col.inactive",
        "group:groupbar:col.locked_active", "group:groupbar:col.locked_inactive",
        # fine focus and snapping details
        "general:no_focus_fallback", "general:snap:window_gap", "general:snap:monitor_gap",
        "general:snap:border_overlap", "general:snap:respect_gaps",
        "reset",
    ),
    "keyboard": (
        "input:kb_rules", "input:kb_file",
        "input:touchdevice:transform", "input:touchdevice:output", "input:touchdevice:enabled",
        "input:tablet:transform", "input:tablet:output", "input:tablet:region_position",
        "input:tablet:absolute_region_position", "input:tablet:region_size",
        "input:tablet:relative_input", "input:tablet:left_handed",
        "input:tablet:active_area_size", "input:tablet:active_area_position",
        "input:tablettool:eraser_button_mode", "input:tablettool:eraser_button_override",
        "input:tablettool:pressure_range_min", "input:tablettool:pressure_range_max",
        "input:virtualkeyboard:share_states", "input:virtualkeyboard:release_pressed_on_close",
        "input-capture:capture_modifiers", "input-capture:enforce_barriers",
        "reset",
    ),
    "shortcuts": (
        "binds:disable_keybind_grabbing",
        "binds:workspace_back_and_forth", "binds:hide_special_on_workspace_change",
        "binds:allow_workspace_cycles", "binds:workspace_center_on",
        "binds:focus_preferred_method", "binds:movefocus_cycles_fullscreen",
        "binds:movefocus_cycles_groupfirst",
    ),
    "cursor": (
        "cursor:invisible",
        "cursor:no_hardware_cursors", "cursor:use_cpu_buffer",
        "cursor:no_warps", "cursor:persistent_warps", "cursor:warp_on_change_workspace",
        "cursor:warp_on_monitor_change", "cursor:warp_on_toggle_special",
        "cursor:warp_back_after_non_mouse_input",
        "cursor:zoom_factor", "cursor:zoom_rigid", "cursor:zoom_disable_aa",
        "cursor:zoom_detached_camera",
    ),
    "network": ("network-profile-edit",),
    "apps": ("apps-sync", "apps-assistant-uninstall"),
    "startup": ("startup-commands", "reset"),
    "screensaver": ("reset",),
    "login": (
        "animation_frame_delay", "animation_timeout_sec", "clock", "error_bg", "error_fg",
        "reset",
    ),
    "updates": ("updates-channel", "ecosystem:enforce_permissions"),
    "system": (
        # debug and layers
        "layers:allow_new_top_layers_over_existing_fullscreen",
        "layers:layers_hog_keyboard_focus",
        "debug:overlay",
        "debug:damage_blink",
        "debug:gl_debugging",
        "debug:disable_logs",
        "debug:disable_time",
        "debug:damage_tracking",
        "debug:enable_stdout_logs",
        "debug:manual_crash",
        "debug:suppress_errors",
        "debug:disable_scale_checks",
        "debug:error_limit",
        "debug:error_position",
        "debug:colored_stdout_logs",
        "debug:log_damage",
        "debug:pass",
        "debug:full_cm_proto",
        "debug:ds_handle_same_buffer",
        "debug:ds_handle_same_buffer_fifo",
        "debug:render_solitary_wo_damage",
        "debug:vfr",
        "debug:invalidate_buffers",
        "debug:invalidate_fp16",
        "misc:disable_autoreload",
        "misc:allow_session_lock_restore", "misc:session_lock_xray", "misc:session_lock_blur",
        "misc:disable_watchdog_warning", "misc:lockdead_screen_delay",
    ),
    # Date & Time builds its own Advanced section with the custom formats.
    "datetime": ("custom_date", "custom_time", "reset"),
}

NO_ADVANCED_PAGES = ("wallpaper", "sound", "bluetooth")

# Panel row ids that Advanced entries may name.
PANEL_ROW_IDS = frozenset({
    "rounding_power", "outer_border_ring", "displays-bitdepth", "displays-position",
    "network-profile-edit", "apps-sync", "apps-assistant-uninstall", "startup-commands",
    "animation_frame_delay", "animation_timeout_sec", "clock", "error_bg", "error_fg",
    "custom_date", "custom_time", "reset", "updates-channel",
})


def schema_categories(page):
    for _category, (pid, _title, _ids, schema) in pages():
        if pid == page:
            return tuple(schema)
    return ()


def page_hyprland_keys(page, schema_options):
    """(visible keys, advanced keys) of a page's Hyprland options, each in schema order."""
    cats = schema_categories(page)
    advanced = set(ADVANCED.get(page, ()))
    visible, hidden = [], []
    for opt in schema_options:
        if opt["category"] not in cats or opt["key"] in DUPLICATE_HYPRLAND_KEYS:
            continue
        (hidden if opt["key"] in advanced else visible).append(opt["key"])
    return visible, hidden


def _walk(widget, Gtk):
    yield widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from _walk(child, Gtk)


def _detach(widget):
    parent = widget.get_parent()
    if parent is not None:
        parent.remove(widget)
    return widget


class PageLayout:
    """Adds a page's Hyprland options and its Advanced section (#661, part 5).

    Order on the page: the dedicated panel, the related Hyprland options in schema order,
    then one collapsed Advanced section. Panel rows and the page reset button named in
    ADVANCED move into that section. Panels that rebuild their content (Apps, Network)
    get the move applied again after each rebuild.
    """

    def __init__(self, shell, page, widget, controller):
        self.shell = shell
        self.dg, self.Gtk = shell.dg, shell.Gtk
        self.page = page
        self.widget = widget
        self.controller = controller
        self.host = widget if isinstance(widget, self.dg.EmbeddedSettingsPage) else None
        self.hypr = []
        self.advanced = None
        self.advanced_rows = {}
        self.entries = tuple(ADVANCED.get(page, ()))

    def build(self):
        Gtk, dg = self.Gtk, self.dg
        if self.page == "datetime":
            self._datetime()
            return
        target = self._content_box()
        cats = schema_categories(self.page)
        if cats:
            store = load_module("hyprland-settings.py")
            visible, hidden = page_hyprland_keys(self.page, store.OPTIONS)
            skip = set(DUPLICATE_HYPRLAND_KEYS) | set(DUPLICATE_CURSOR_ROWS)
            if visible:
                ctl, _gtk = store.create_window(
                    categories=cats, keys=visible, exclude_keys=skip, host=self.host)
                target.pack_start(ctl.widget, False, False, 0)
                self.hypr.append(ctl)
            self.advanced_keys = hidden
        else:
            self.advanced_keys = []
        if self.page in ADVANCED:
            self.advanced = dg.AdvancedSection()
            target.pack_start(self.advanced, False, False, 0)
            if self.advanced_keys:
                ctl, _gtk = store.create_window(
                    categories=cats, keys=self.advanced_keys, host=self.host)
                self.advanced.add_item(ctl.widget)
                self.hypr.append(ctl)
                self.advanced_rows.update(ctl.option_rows)
            self.apply_panel_moves()
            self._watch_rebuilds()
            self.advanced.sync_visibility()
        target.show_all()
        if self.advanced is not None:
            self.advanced.sync_visibility()

    def _datetime(self):
        ctl = self.controller
        self.advanced = getattr(ctl, "advanced", None)
        if self.advanced is None:
            return
        self._move_reset(self.advanced.get_child())
        self.advanced.sync_visibility()

    def _content_box(self):
        """The vertical box that holds the panel's cards, so the additions scroll with it."""
        Gtk = self.Gtk
        root = self.host.content if self.host is not None else self.widget
        for scroll in _walk(root, Gtk):
            if isinstance(scroll, Gtk.ScrolledWindow):
                child = scroll.get_child()
                if isinstance(child, Gtk.Viewport):
                    child = child.get_child()
                if isinstance(child, Gtk.Box) and child.get_orientation() == Gtk.Orientation.VERTICAL:
                    return child
        return root

    def _header_buttons(self):
        if self.host is None:
            return []
        return [w for w in _walk(self.host.header, self.Gtk) if isinstance(w, self.Gtk.Button)]

    def _move_reset(self, box):
        if box is None:
            return
        for button in self._header_buttons():
            label = button.get_label() or ""
            if label.startswith("Reset") and button.get_parent() is not box:
                _detach(button)
                button.demiarch_row_id = "reset"
                box.pack_start(button, False, False, 0)
                self.advanced_rows["reset"] = button

    def apply_panel_moves(self):
        if self.advanced is None:
            return
        Gtk = self.Gtk
        wanted = [e for e in self.entries if e != "reset" and e in PANEL_ROW_IDS]
        if wanted:
            found = {}
            for w in _walk(self.widget, Gtk):
                rid = getattr(w, "demiarch_row_id", None)
                if rid in wanted and not self._inside_advanced(w):
                    found.setdefault(rid, []).append(w)
            for rid in wanted:
                for w in found.get(rid, []):
                    self._move_panel_widget(rid, w)
        self._move_reset(self.advanced.body)
        self.advanced.sync_visibility()

    def _inside_advanced(self, widget):
        parent = widget.get_parent()
        while parent is not None:
            if parent is self.advanced:
                return True
            parent = parent.get_parent()
        return False

    def _holder(self, rid):
        holder = self.advanced_rows.get(rid)
        if holder is None or not isinstance(holder, self.Gtk.Box) \
                or getattr(holder, "demiarch_holder", None) != rid:
            holder = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=6)
            holder.demiarch_holder = rid
            holder.demiarch_row_id = rid
            self.advanced.add_item(holder)
            self.advanced_rows[rid] = holder
        return holder

    def _move_panel_widget(self, rid, widget):
        Gtk = self.Gtk
        if isinstance(widget, Gtk.Button) or rid in ("startup-commands", "updates-channel"):
            # Buttons that belong to a rebuilt card move into a holder with their own label.
            holder = self._holder(rid)
            if isinstance(widget, Gtk.Button):
                line = Gtk.Box(spacing=8)
                text = {"apps-sync": "Sync an app's config with the bundled one",
                        "apps-assistant-uninstall": "Uninstall the local AI assistant",
                        "network-profile-edit": "Edit a saved network profile"}.get(rid, rid)
                line.pack_start(Gtk.Label(label=text, xalign=0), True, True, 0)
                _detach(widget)
                widget.set_no_show_all(False)
                line.pack_end(widget, False, False, 0)
                holder.pack_start(line, False, False, 0)
                line.show_all()
            else:
                _detach(widget)
                holder.pack_start(widget, False, False, 0)
                widget.show_all()
            return
        parent = widget.get_parent()
        if isinstance(parent, Gtk.Grid):
            # Displays grid: the control and its label share a row id.
            holder = self._holder(rid)
            line = None
            for child in holder.get_children():
                if getattr(child, "demiarch_grid_line", False) and len(child.get_children()) < 2:
                    line = child
            if line is None:
                line = Gtk.Box(spacing=8)
                line.demiarch_grid_line = True
                holder.pack_start(line, False, False, 0)
            _detach(widget)
            if isinstance(widget, Gtk.Label):
                line.pack_start(widget, True, True, 0)
            else:
                line.pack_end(widget, False, False, 0)
            line.show_all()
            return
        _detach(widget)
        if self.page == "login" and getattr(widget, "modified_indicator", None) is not None:
            holder = self.dg.SettingsCard(spacing=0)
            holder.pack_start(widget, False, False, 0)
            self.advanced.add_item(holder)
            holder.show_all()
            return
        self.advanced.add_item(widget)
        widget.show_all()

    def _watch_rebuilds(self):
        ctl = self.controller
        if ctl is None:
            return
        for name in ("reload", "render"):
            original = getattr(ctl, name, None)
            if original is None or not callable(original):
                continue
            if self.page not in ("apps", "network"):
                continue
            if self.page == "network" and name != "render":
                continue
            if self.page == "apps" and name != "reload":
                continue

            def wrapped(*args, _original=original, **kwargs):
                result = _original(*args, **kwargs)
                self._clear_button_holders()
                self._reattach()
                self.apply_panel_moves()
                return result

            setattr(ctl, name, wrapped)

    def _clear_button_holders(self):
        for rid in ("apps-sync", "apps-assistant-uninstall", "network-profile-edit"):
            holder = self.advanced_rows.get(rid)
            if holder is not None and getattr(holder, "demiarch_holder", None) == rid:
                for child in holder.get_children():
                    holder.remove(child)

    def _reattach(self):
        """Put the Advanced section back when a panel rebuilt and dropped it (Network)."""
        target = self._content_box()
        if self.advanced is not None and self.advanced.get_parent() is None:
            target.pack_start(self.advanced, False, False, 0)
            self.advanced.show()

    def reveal(self, entry):
        """Open Advanced and scroll to one of its entries (for part 6's search)."""
        if self.advanced is None:
            return False
        child = self.advanced_rows.get(entry)
        if entry in ("custom_date", "custom_time") and child is None:
            child = getattr(self.controller, "custom", {}).get(entry)
        return self.advanced.reveal_child(child)

def search_module():
    return load_module("settings_search.py")


def main(argv):
    args = list(argv[1:])
    if args == ["--pages"]:
        print_pages()
        return 0
    setting = None
    setting_page = None
    for i, arg in enumerate(args):
        if arg == "--setting" or arg.startswith("--setting="):
            if arg == "--setting":
                if i + 1 >= len(args) or not args[i + 1]:
                    print("settings-window.py: --setting needs a setting key", file=sys.stderr)
                    return 1
                setting = args[i + 1]
                del args[i:i + 2]
            else:
                setting = arg.split("=", 1)[1]
                del args[i]
            module = search_module()
            found = module.resolve(module.build_index(sys.modules[__name__]), setting)
            if found is None:
                print(f"settings-window.py: there is no setting called {setting}", file=sys.stderr)
                return 1
            setting_page = found["page"]
            break
    if len(args) > 1 or (args and args[0].startswith("-")):
        print("settings-window.py: usage: settings-window.py [ID] | --pages", file=sys.stderr)
        return 1
    start = setting_page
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
        first = instance.acquire("--setting " + setting if setting else start)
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
            if page.startswith("--setting "):
                shell.present(None)
                shell.jump_to_setting(page[len("--setting "):])
            else:
                shell.present(page_for_id(page) or (page if page in shell.rows else None))
        return True

    GLib.io_add_watch(instance.server.fileno(), GLib.IO_IN, on_socket)
    def on_shutdown():
        # SIGTERM/SIGINT quit the loop without destroying the window, so embedded pages
        # that hold an unconfirmed change (Displays) revert it here.
        shell.revert_pending()
        if "bluetooth" in shell.pages:
            shell.pages["bluetooth"][1]._on_destroy()

    dg.install_shutdown_signals(on_shutdown=on_shutdown)
    shell.win.show_all()
    if setting:
        shell.jump_to_setting(setting)
    try:
        Gtk.main()
    finally:
        shell.revert_pending()
        instance.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
