#!/usr/bin/env python3
"""Wallpaper Manager: a native GTK3 thumbnail gallery (demiArch #46).

Shows every wallpaper in ~/Pictures/Wallpapers and ~/Pictures/Wallpapers/enabled as a card
(pictures, and a cached ffmpeg frame for .mp4/.mov/.webm/.mkv videos). Click a card or its
"Set Now" button to show it right away; the "In Rotation" switch moves it between enabled/
and the library folder; "Add Wallpaper" opens the library in the file manager, and files
dropped onto the window are imported; "Next in Rotation" advances.

#461: folder cards show a preview grid of up to four wallpapers inside the folder instead of
the generic folder icon, which remains only for empty folders.

#458: a search entry filters the cards by name; Ctrl+Click and Shift+Click select several
cards for bulk rotation, move, and delete; dragging a card onto a folder (or the Library
button) moves it there, together with the rest of the selection when it is selected.

The library actions go through wallpaper-manager.sh (list, toggle, apply, next, thumb), so the
command line and the window behave the same.

#574: a Color Scheme dropdown picks the matugen color scheme (Expressive by default). Choosing
one runs wallpaper.sh scheme NAME, which saves it and re-themes the active wallpaper.

  wallpaper-manager.py [DIR]          the gallery window
  wallpaper-manager.py --dump [DIR]   print the gallery model (tests, no display needed)
  wallpaper-manager.py --import FILE... [via WALLPAPER_DIR]
"""
import os
import shutil
import subprocess
import sys
import threading
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.realpath(__file__))
MANAGER = os.path.join(HERE, "wallpaper-manager.sh")
WALLPAPER = os.path.join(HERE, "wallpaper.sh")
# matugen color schemes (#574): (scheme name, label), in the order wallpaper.sh schemes lists.
COLOR_SCHEMES = (
    ("scheme-fruit-salad", "Fruit Salad"),
    ("scheme-tonal-spot", "Tonal Spot"),
    ("scheme-vibrant", "Vibrant"),
    ("scheme-expressive", "Expressive"),
    ("scheme-rainbow", "Rainbow"),
    ("scheme-fidelity", "Fidelity"),
    ("scheme-content", "Content"),
    ("scheme-neutral", "Neutral"),
    ("scheme-monochrome", "Monochrome"),
)
DEFAULT_COLOR_SCHEME = "scheme-expressive"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv")
CARD_W, CARD_H = 300, 170
# Wallpapers shown in a folder card's preview grid (#461).
FOLDER_PREVIEW_MAX = 4
# Neutral outside link (#198): the button shows the site's domain and nothing else.
MOTIONBGS_URL = "https://motionbgs.com"
DROP_TARGET_URI_LIST = 0
DROP_TARGET_INTERNAL = 1
INTERNAL_DND_TARGET = "application/x-demiarch-wallpaper"


def library_dir(arg=None):
    if arg:
        return arg.rstrip("/") or "/"
    env = os.environ.get("WALLPAPER_DIR")
    if env:
        return env.rstrip("/") or "/"
    pics = os.environ.get("XDG_PICTURES_DIR") or os.path.expanduser("~/Pictures")
    return os.path.join(pics, "Wallpapers")


# Seconds a thumbnail lookup may take before the card falls back to a generic icon, so one
# bad video cannot hang window startup (wallpaper-manager.sh also stops ffmpeg after 5 s).
THUMB_TIMEOUT = 10


def run_manager(args, folder, timeout=None, detach=False):
    env = dict(os.environ, WALLPAPER_DIR=folder)
    return subprocess.run([MANAGER] + args, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=timeout,
                          start_new_session=detach)


def gallery(folder):
    """List of dicts: status (enabled/disabled), kind, active, name, path, thumb."""
    out = run_manager(["list"], folder).stdout
    items = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 5:
            continue
        status, kind, active, name, path = parts
        try:
            thumb = run_manager(["thumb", path], folder, timeout=THUMB_TIMEOUT).stdout.strip()
        except subprocess.TimeoutExpired:
            thumb = "video-x-generic" if kind == "video" else ""
        items.append({"status": status, "kind": kind, "active": active == "active",
                      "name": name, "path": path, "thumb": thumb})
    return items


def gallery_all(folder):
    """Every library wallpaper, including subfolders (#415). Each dict also has folder:
    "." for the library root, otherwise the subfolder name."""
    out = run_manager(["list-all"], folder).stdout
    items = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 6:
            continue
        status, kind, active, name, path, where = parts
        try:
            thumb = run_manager(["thumb", path], folder, timeout=THUMB_TIMEOUT).stdout.strip()
        except subprocess.TimeoutExpired:
            thumb = "video-x-generic" if kind == "video" else ""
        items.append({"status": status, "kind": kind, "active": active == "active",
                      "name": name, "path": path, "thumb": thumb, "folder": where})
    return items


def folders(folder):
    """Library subfolders as dicts: name, count, path."""
    out = run_manager(["folders"], folder).stdout
    found = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            found.append({"name": parts[0], "count": parts[1], "path": parts[2]})
    return found


def current_mode(folder):
    mode = run_manager(["mode"], folder).stdout.strip()
    return mode if mode in ("on", "custom", "off") else "custom"


def current_color_scheme():
    """The saved matugen color scheme (#574), read through wallpaper.sh scheme so the default
    and the fallback for an invalid value match the command line."""
    try:
        out = subprocess.run(["bash", WALLPAPER, "scheme"], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    return out if out in dict(COLOR_SCHEMES) else DEFAULT_COLOR_SCHEME


def set_color_scheme(name):
    """Save a color scheme and re-theme the active wallpaper (wallpaper.sh scheme NAME)."""
    return subprocess.run(["bash", WALLPAPER, "scheme", name], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, start_new_session=True)


def supported(name):
    return name.lower().endswith(IMAGE_EXT + VIDEO_EXT)


def import_files(folder, files, into=None):
    """Copy files into the library folder (out of rotation until switched on). Returns
    (imported paths, error messages). Never overwrites: a used name gets " (2)", " (3)", ...
    into names a library subfolder to import into instead of the library root (#415)."""
    dest_dir = folder if not into or into == "." else os.path.join(folder, into)
    os.makedirs(dest_dir, exist_ok=True)
    done, errors = [], []
    enabled = os.path.join(folder, "enabled")
    for src in files:
        name = os.path.basename(src)
        if os.path.islink(src):
            errors.append(f"{name}: symlink, not imported")
            continue
        if not os.path.isfile(src):
            errors.append(f"{name}: not a file")
            continue
        if not supported(name):
            errors.append(f"{name}: not a supported picture or video")
            continue
        stem, ext = os.path.splitext(name)
        dest, n = os.path.join(dest_dir, name), 2
        while os.path.exists(dest) or (dest_dir == folder and os.path.exists(os.path.join(enabled, name))):
            if os.path.realpath(src) in (os.path.realpath(dest),
                                         os.path.realpath(os.path.join(enabled, name))):
                break
            name = f"{stem} ({n}){ext}"
            dest, n = os.path.join(dest_dir, name), n + 1
        if os.path.exists(dest) or os.path.realpath(os.path.dirname(src)) in (
                os.path.realpath(dest_dir), os.path.realpath(folder), os.path.realpath(enabled)):
            done.append(src)  # already in the library
            continue
        try:
            shutil.copy2(src, dest)
            done.append(dest)
        except OSError as exc:
            errors.append(f"{name}: {exc.strerror or exc}")
    return done, errors


def open_url(url):
    """Open url in the default browser without waiting for it. Returns True if a launcher
    started. WALLPAPER_URL_OPENER overrides the launcher (tests point it at a mock)."""
    opener = os.environ.get("WALLPAPER_URL_OPENER") or "xdg-open"
    try:
        subprocess.Popen([opener, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def open_in_files(folder):
    """Open folder in the file manager (GNOME Files when installed, otherwise the default
    file manager through xdg-open) without waiting for it (#458). Returns True if a file
    manager started. WALLPAPER_FILES_OPENER overrides the file manager (tests mock it)."""
    override = os.environ.get("WALLPAPER_FILES_OPENER")
    if override:
        candidates = [[override, folder]]
    else:
        candidates = []
        if shutil.which("nautilus"):
            candidates.append(["nautilus", "--new-window", folder])
        candidates.append(["xdg-open", folder])
    for cmd in candidates:
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        except OSError:
            continue
    return False


def paths_from_uris(uris):
    """Local file paths from dropped URIs (#198). Returns (paths, skipped URIs): only file://
    URIs on this machine are kept, percent-escapes decoded; http(s) links, remote file hosts
    and anything else are skipped."""
    paths, skipped = [], []
    for uri in uris or []:
        uri = (uri or "").strip()
        if not uri or uri.startswith("#"):
            continue
        parsed = urlparse(uri)
        if parsed.scheme.lower() != "file" or parsed.netloc.lower() not in ("", "localhost"):
            skipped.append(uri)
            continue
        path = unquote(parsed.path)
        if not path:
            skipped.append(uri)
            continue
        paths.append(path)
    return paths, skipped


def main(argv):
    args = argv[1:]
    if args and args[0] == "--dump-all":
        for it in gallery_all(library_dir(args[1] if len(args) > 1 else None)):
            print("\t".join([it["status"], it["kind"], "active" if it["active"] else "-",
                             it["name"], it["path"], it["folder"]]))
        return 0
    if args and args[0] == "--dump":
        for it in gallery(library_dir(args[1] if len(args) > 1 else None)):
            print("\t".join([it["status"], it["kind"], "active" if it["active"] else "-",
                             it["name"], it["path"], it["thumb"]]))
        return 0
    if args and args[0] == "--import":
        done, errors = import_files(library_dir(), args[1:])
        for e in errors:
            print(e, file=sys.stderr)
        print("\n".join(done))
        return 1 if errors else 0
    folder = library_dir(args[0] if args else None)
    try:
        import demiarch_gtk as dg
        from gi.repository import GdkPixbuf, GLib, Gtk
    except (ImportError, ValueError):
        print("wallpaper-manager: GTK3 (python-gobject, gtk3) is not available",
              file=sys.stderr)
        return 1
    _provider = dg.init()
    app = Gallery(dg, Gtk, GLib, GdkPixbuf, folder)
    app.show_all()
    Gtk.main()
    return 0


class Gallery:
    def __init__(self, dg, Gtk, GLib, GdkPixbuf, folder, host=None):
        self.dg, self.Gtk, self.GLib, self.GdkPixbuf = dg, Gtk, GLib, GdkPixbuf
        self.folder = folder
        self.busy = False
        self._destroyed = False
        self._thumb_cache = {}
        self.view = "."          # "." is the library root, otherwise a subfolder name
        self.query = ""          # search text (#458)
        self.selected = set()    # paths of multi-selected wallpapers (#458)
        self.anchor = None       # path where a Shift+Click range starts
        self.visible = []        # wallpaper paths shown in the grid, in order
        self.items = []
        self.drag_paths = []
        self._scroll_key = None     # (view, search) the grid was last built for (#462)
        self._scroll_restore = None  # pending scroll restore after an in-place refresh
        self.mode = "custom"
        self._mode_sync = False
        self.color_scheme = DEFAULT_COLOR_SCHEME
        self._scheme_sync = False
        self._scheme_pending = None  # scheme chosen while an earlier change is still running
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow("Wallpaper Manager", 1000, 700,
                                     subtitle=folder.replace(os.path.expanduser("~"), "~", 1))
        self.win.connect("destroy", self._on_destroy)
        self.win.add_header_button("Add Wallpaper", self.on_add, at_start=True)
        self.link_button = self.win.add_header_button("motionbgs.com", self.on_open_motionbgs,
                                                      at_start=True)
        self.link_button.set_tooltip_text(f"Open {MOTIONBGS_URL} in the default browser")
        self.win.add_header_button("Next in Rotation", self.on_next, suggested=True)
        # Global on / custom / off (#415), in the top bar.
        mode_box = Gtk.Box(spacing=0)
        self.dg.style(mode_box, "linked")
        self.mode_buttons = {}
        group = None
        for key, label, tip in (
                ("on", "On", "Rotate every wallpaper, including the ones in folders"),
                ("custom", "Custom", "Rotate only the wallpapers switched on with In Rotation"),
                ("off", "Off", "Show the demiArch default wallpaper and stop rotation")):
            btn = Gtk.RadioButton.new_with_label_from_widget(group, label)
            group = group or btn
            btn.set_mode(False)  # look like a button, not a radio dot
            btn.set_tooltip_text(tip)
            btn.connect("toggled", self.on_mode, key)
            mode_box.pack_start(btn, False, False, 0)
            self.mode_buttons[key] = btn
        self.win.header.pack_end(mode_box)
        # Folder bar (#415): the library, its folders, and folder management.
        self.folder_bar = Gtk.Box(spacing=6)
        self.win.content.pack_start(self.folder_bar, False, False, 0)
        # Color scheme (#574): a dropdown in its own row under the folder bar. It is not a
        # switch, so it never sits next to the In Rotation switches on the cards below.
        self.scheme_combo = Gtk.ComboBoxText()
        for key, label in COLOR_SCHEMES:
            self.scheme_combo.append(key, label)
        self.scheme_combo.set_tooltip_text(
            "How matugen builds the desktop colors from the wallpaper")
        self.scheme_combo.connect("changed", self.on_color_scheme)
        self.scheme_reset = Gtk.Button(label="Reset")
        self.scheme_reset.set_tooltip_text("Reset Color Scheme to default (Expressive)")
        self.scheme_reset.connect("clicked", self.on_reset_color_scheme)
        scheme_bar = self.dg.build_panel_setting_row(
            "Color Scheme", self.scheme_combo, self.scheme_reset)
        scheme_bar.setting_title.set_mnemonic_widget(self.scheme_combo)
        self.scheme_modified = scheme_bar.modified_indicator
        scheme_card = self.dg.SettingsCard(spacing=0)
        scheme_card.pack_start(scheme_bar, False, False, 0)
        self.win.content.pack_start(scheme_card, False, False, 0)
        self.scheme_bar = scheme_bar
        self.dg.set_setting_row_modified(scheme_bar, self.scheme_modified, self.scheme_reset, False)
        # Search (#458): filters the cards in the current folder by name.
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search wallpapers")
        self.search.connect("changed", self.on_search)
        self.win.content.pack_start(self.search, False, False, 0)
        # Bulk actions for a multi-selection (#458), shown only while something is selected.
        self.sel_bar = Gtk.Box(spacing=6)
        self.sel_label = Gtk.Label(label="", xalign=0)
        self.sel_bar.pack_start(self.sel_label, False, False, 0)
        self.sel_rotate = Gtk.Button(label="Toggle Rotation")
        self.sel_rotate.set_tooltip_text("Switch the selected wallpapers in or out of rotation")
        self.sel_rotate.connect("clicked", self.on_bulk_rotation)
        self.sel_bar.pack_start(self.sel_rotate, False, False, 0)
        self.sel_move = Gtk.MenuButton(label="Move to Folder")
        self.sel_move.set_tooltip_text("Move the selected wallpapers to a folder")
        self.sel_bar.pack_start(self.sel_move, False, False, 0)
        self.sel_delete = Gtk.Button(label="Delete")
        self.sel_delete.set_tooltip_text("Delete the selected wallpapers")
        self.sel_delete.connect("clicked", self.on_bulk_delete)
        self.sel_bar.pack_start(self.sel_delete, False, False, 0)
        clear = Gtk.Button(label="Clear Selection")
        clear.connect("clicked", self.on_clear_selection)
        self.sel_bar.pack_end(clear, False, False, 0)
        select_all = Gtk.Button(label="Select All")
        select_all.set_tooltip_text("Select every wallpaper shown")
        select_all.connect("clicked", self.on_select_all)
        self.sel_bar.pack_end(select_all, False, False, 0)
        self.win.content.pack_start(self.sel_bar, False, False, 0)
        self.sel_bar.set_no_show_all(True)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.win.content.pack_start(self.scroll, True, True, 0)
        self._setup_drop()
        self.reload()

    def _on_destroy(self, _win=None):
        self._destroyed = True
        self.cancel_scroll_restore()

    def show_all(self):
        self.win.show_all()
        self.update_selection_bar()

    # ---------------------------------------------------------------- model -> widgets
    def reload(self, items=None):
        if self._destroyed:
            return
        if items is None:
            items = gallery_all(self.folder)
        self.items = items
        self.mode = current_mode(self.folder)
        self.sync_mode_buttons()
        if self._scheme_pending is None:
            self.sync_color_scheme()
        self.populate(items)

    def sync_color_scheme(self, scheme=None):
        """Show scheme (or the saved one) in the dropdown without treating it as a choice."""
        self.color_scheme = scheme or current_color_scheme()
        self._scheme_sync = True
        self.scheme_combo.set_active_id(self.color_scheme)
        self._scheme_sync = False
        # Compare with the shipped default directly. The gallery can run without
        # hyprland-settings.py beside it, and a scheme name is a plain string.
        scheme = self.color_scheme.strip() if isinstance(self.color_scheme, str) else self.color_scheme
        modified = scheme != DEFAULT_COLOR_SCHEME
        self.dg.set_setting_row_modified(
            self.scheme_bar, self.scheme_modified, self.scheme_reset, modified)

    def sync_mode_buttons(self):
        self._mode_sync = True
        for key, btn in self.mode_buttons.items():
            btn.set_active(key == self.mode)
        self._mode_sync = False

    def rebuild_folder_bar(self, dirs):
        Gtk = self.Gtk
        for child in self.folder_bar.get_children():
            self.folder_bar.remove(child)
            child.destroy()
        names = ["."] + [d["name"] for d in dirs]
        if self.view not in names:
            self.view = "."
        lib = Gtk.Button(label="Library")
        if self.view == ".":
            self.dg.style(lib, "suggested-action")
        lib.connect("clicked", lambda _b: self.open_folder("."))
        self.folder_bar.pack_start(lib, False, False, 0)
        for d in dirs:
            label = d["name"] + " (" + d["count"] + ")"
            btn = Gtk.Button(label=label)
            if self.view == d["name"]:
                self.dg.style(btn, "suggested-action")
            btn.set_tooltip_text("Show the wallpapers in " + d["name"])
            btn.connect("clicked", lambda _b, n=d["name"]: self.open_folder(n))
            self.make_folder_drop_target(btn, d["name"])
            self.folder_bar.pack_start(btn, False, False, 0)
        self.make_folder_drop_target(lib, ".")
        new = Gtk.Button(label="New Folder")
        new.connect("clicked", self.on_new_folder)
        self.folder_bar.pack_end(new, False, False, 0)
        if self.view != ".":
            delete = Gtk.Button(label="Delete Folder")
            delete.set_tooltip_text("Move this folder's wallpapers back to the library and remove the folder")
            delete.connect("clicked", self.on_delete_folder)
            self.folder_bar.pack_end(delete, False, False, 0)
            rename = Gtk.Button(label="Rename Folder")
            rename.connect("clicked", self.on_rename_folder)
            self.folder_bar.pack_end(rename, False, False, 0)
        self.folder_bar.show_all()

    def open_folder(self, name):
        self.view = name
        self.selected.clear()
        self.anchor = None
        self.reload()

    def on_search(self, entry):
        self.query = entry.get_text().strip().lower()
        self.populate(self.items)

    def matches(self, it):
        return not self.query or self.query in it["name"].lower()

    # ---------------------------------------------------------------- scroll position (#462)
    def cancel_scroll_restore(self):
        pending, self._scroll_restore = self._scroll_restore, None
        if pending is None:
            return
        for obj, handler in pending["handlers"]:
            if obj.handler_is_connected(handler):
                obj.disconnect(handler)

    def restore_scroll(self, value):
        """Put the grid back at value once the rebuilt grid has been laid out. The rebuilt
        content is only as tall as the viewport until then, so setting the value right away
        would clamp it to 0. Gives up as soon as the user scrolls or the view changes."""
        self.cancel_scroll_restore()
        adj = self.scroll.get_vadjustment()
        pending = {"value": value, "handlers": [], "done": False}
        self._scroll_restore = pending

        def apply(*_args):
            if self._scroll_restore is not pending or self._destroyed:
                return False
            target = self.scroll_target(value)
            if target is None:
                return False
            pending["done"] = True
            adj.set_value(target)
            self.cancel_scroll_restore()
            return False

        def on_value_changed(*_args):
            # Before the restore lands, only GTK's own reset to the top is expected.
            if not pending["done"] and adj.get_value() != 0:
                self.cancel_scroll_restore()

        pending["handlers"].append((self.scroll, self.scroll.connect("size-allocate", apply)))
        pending["handlers"].append((adj, adj.connect("changed", apply)))
        pending["handlers"].append((adj, adj.connect("value-changed", on_value_changed)))
        # Fallback for when no allocation follows (the grid kept its size).
        self.GLib.idle_add(apply)

    def scroll_target(self, value):
        """value clamped to the laid-out scroll range, or None while the new grid has not
        been laid out yet."""
        child = self.scroll.get_child()
        if child is None or not child.get_mapped():
            return None
        inner = child.get_child() if isinstance(child, self.Gtk.Viewport) else child
        if inner is not None and inner.get_allocated_height() <= 1:
            return None
        adj = self.scroll.get_vadjustment()
        lower = adj.get_lower()
        top = max(lower, adj.get_upper() - adj.get_page_size())
        return min(max(value, lower), top)

    def populate(self, items):
        if self._destroyed:
            return
        Gtk = self.Gtk
        dirs = folders(self.folder)
        self.rebuild_folder_bar(dirs)  # may fall back to the library if the folder is gone
        key = (self.view, self.query)
        keep = None
        if self._scroll_key == key:
            pending = self._scroll_restore
            # An earlier refresh may not have put the scroll back yet.
            keep = pending["value"] if pending is not None \
                else self.scroll.get_vadjustment().get_value()
        self.cancel_scroll_restore()
        self._scroll_key = key
        child = self.scroll.get_child()
        if child is not None:
            self.scroll.remove(child)
            child.destroy()
        here = [it for it in items if it.get("folder", ".") == self.view]
        if self.query and self.view == ".":
            # Searching in the library looks through its folders too (#458).
            here = list(items)
        shown = [it for it in here if self.matches(it)]
        # A selection only holds wallpapers that still exist.
        alive = {it["path"] for it in items}
        self.selected &= alive
        if self.anchor not in alive:
            self.anchor = None
        self.visible = [it["path"] for it in shown]
        show_folders = self.view == "." and dirs and not self.query
        if not shown and not show_folders:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_valign(Gtk.Align.CENTER)
            if self.query and here:
                text = "No wallpapers match \"" + self.search.get_text().strip() + "\"."
            elif self.view == ".":
                text = ("No wallpapers yet.\nUse \"Add Wallpaper\" to open the folder in"
                        " Files, or drop pictures or videos here (.png, .jpg, .webp,"
                        " .mp4, .mov, .webm, .mkv).")
            else:
                text = ("No wallpapers in " + self.view + ".\nUse \"Add Wallpaper\" or Move"
                        " to put some here, or drag wallpapers onto this folder.")
            label = Gtk.Label(label=text, justify=Gtk.Justification.CENTER)
            label.set_line_wrap(True)
            label.set_max_width_chars(56)
            self.dg.style(label, "demiarch-empty")
            box.pack_start(label, False, False, 0)
            if not (self.query and here):
                add = Gtk.Button(label="Add Wallpaper")
                add.set_halign(Gtk.Align.CENTER)
                self.dg.style(add, "suggested-action")
                add.connect("clicked", self.on_add)
                box.pack_start(add, False, False, 0)
            self.scroll.add(box)
        else:
            flow = Gtk.FlowBox()
            flow.set_valign(Gtk.Align.START)
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_homogeneous(True)
            flow.set_min_children_per_line(1)
            flow.set_max_children_per_line(6)
            flow.set_column_spacing(8)
            flow.set_row_spacing(8)
            if show_folders:
                for d in dirs:
                    flow.add(self.folder_card(d, items))
            for it in shown:
                flow.add(self.card(it))
            # Labels and padding inside a card have no input window, so presses there
            # land on the grid itself; pick the card under the pointer (#485).
            flow.add_events(self.Gdk.EventMask.BUTTON_PRESS_MASK)
            flow.connect("button-press-event", self.on_grid_press)
            self.scroll.add(flow)
        self.win.set_status(self.status_text(items, len(shown)))
        self.update_selection_bar()
        self.scroll.show_all()
        if keep:
            self.restore_scroll(keep)
        elif keep is None:
            self.scroll.get_vadjustment().set_value(0)

    def status_text(self, items, shown=None):
        mode = self.mode
        if mode == "on":
            on = len(items)
        elif mode == "off":
            on = 0
        else:
            on = sum(1 for it in items if it["status"] == "enabled")
        active = next((it["name"] for it in items if it["active"]), None)
        where = "" if self.view == "." else " · folder " + self.view
        if self.query and shown is not None:
            where += " · " + str(shown) + " matching"
        if self.selected:
            where += " · " + str(len(self.selected)) + " selected"
        return (mode + " · " + str(on) + " in rotation · " + str(len(items)) + " total" + where
                + (" · showing " + active if active else
                   " · showing the demiArch default or another picture"))

    def folder_card(self, d, items):
        """A folder tile. It has no In Rotation switch, so it never puts a switch next to
        the switch at the bottom of a neighboring wallpaper card. The folder icon is
        replaced by a 2x2 preview of the wallpapers inside (#461), and stays only when the
        folder is empty."""
        Gtk = self.Gtk
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(frame, "demiarch-card")
        inside = [it for it in items if it.get("folder", ".") == d["name"]]
        preview = self.folder_preview(inside[:FOLDER_PREVIEW_MAX]) if inside else None
        if preview is None:
            preview = Gtk.Image.new_from_icon_name("folder", Gtk.IconSize.DIALOG)
            frame.folder_preview = []
        else:
            frame.folder_preview = [it["path"] for it in inside[:FOLDER_PREVIEW_MAX]]
        preview.set_size_request(CARD_W, CARD_H)
        button = Gtk.Button()
        self.dg.style(button, "flat")
        button.add(preview)
        button.set_tooltip_text("Open " + d["name"])
        button.connect("clicked", lambda _b, n=d["name"]: self.open_folder(n))
        self.make_folder_drop_target(button, d["name"])
        self.make_folder_drop_target(frame, d["name"])
        frame.pack_start(button, True, True, 0)
        name = Gtk.Label(label=d["name"], xalign=0)
        name.set_ellipsize(3)
        self.dg.style(name, "name")
        frame.pack_start(name, False, False, 0)
        count = Gtk.Label(label=d["count"] + " wallpaper(s)", xalign=0)
        frame.pack_start(count, False, False, 0)
        return frame

    def thumb_pixbuf(self, it):
        """The cached, scaled thumbnail pixbuf for a wallpaper, or None when it cannot be
        shown (missing, unreadable, or a generic icon name instead of a file)."""
        GdkPixbuf = self.GdkPixbuf
        thumb = it["thumb"]
        if thumb and os.path.isfile(thumb):
            try:
                st = os.stat(thumb)
                key = (thumb, st.st_mtime_ns, st.st_size)
                pb = self._thumb_cache.get(key)
                if pb is None:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(thumb, CARD_W, CARD_H, True)
                    self._thumb_cache[key] = pb
                return pb
            except (GLibError, OSError):
                pass
        return None

    def folder_preview(self, picks):
        """A CARD_W x CARD_H image built from up to four wallpapers of a folder (#461):
        one fills the tile, two sit side by side, three or four form a 2x2 grid. A wallpaper
        whose thumbnail cannot be loaded shows its generic picture or video icon instead."""
        Gtk, GdkPixbuf = self.Gtk, self.GdkPixbuf
        canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, CARD_W, CARD_H)
        canvas.fill(0x00000000)
        gap = 4
        n = len(picks)
        if n == 1:
            cells = [(0, 0, CARD_W, CARD_H)]
        elif n == 2:
            half = (CARD_W - gap) // 2
            cells = [(0, 0, half, CARD_H), (half + gap, 0, CARD_W - half - gap, CARD_H)]
        else:
            cw, ch = (CARD_W - gap) // 2, (CARD_H - gap) // 2
            cells = [(0, 0, cw, ch), (cw + gap, 0, CARD_W - cw - gap, ch),
                     (0, ch + gap, cw, CARD_H - ch - gap),
                     (cw + gap, ch + gap, CARD_W - cw - gap, CARD_H - ch - gap)]
        for it, (x, y, w, h) in zip(picks, cells):
            pb = self.thumb_pixbuf(it)
            if pb is not None and pb.get_width() > 0 and pb.get_height() > 0:
                self.paint_cover(canvas, pb, x, y, w, h)
            else:
                self.paint_placeholder(canvas, it, x, y, w, h)
        return Gtk.Image.new_from_pixbuf(canvas)

    def paint_cover(self, canvas, pb, x, y, w, h):
        """Scale pb to cover the cell and crop it centered, so cells have no empty bands."""
        GdkPixbuf = self.GdkPixbuf
        scale = max(w / pb.get_width(), h / pb.get_height())
        sw = max(w, int(round(pb.get_width() * scale)))
        sh = max(h, int(round(pb.get_height() * scale)))
        scaled = pb.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR)
        if scaled is None:
            return
        ox, oy = (sw - w) // 2, (sh - h) // 2
        scaled.copy_area(ox, oy, w, h, canvas, x, y)

    def paint_placeholder(self, canvas, it, x, y, w, h):
        Gtk = self.Gtk
        canvas_cell = self.GdkPixbuf.Pixbuf.new(self.GdkPixbuf.Colorspace.RGB, True, 8, w, h)
        canvas_cell.fill(0x80808040)
        canvas_cell.copy_area(0, 0, w, h, canvas, x, y)
        icon = "video-x-generic" if it["kind"] == "video" else "image-x-generic"
        try:
            size = max(16, min(w, h) // 2)
            pb = Gtk.IconTheme.get_default().load_icon(icon, size, 0)
        except GLibError:
            pb = None
        if pb is None:
            return
        pw, ph = min(pb.get_width(), w), min(pb.get_height(), h)
        pb.copy_area(0, 0, pw, ph, canvas, x + (w - pw) // 2, y + (h - ph) // 2)

    def thumbnail(self, it):
        Gtk = self.Gtk
        pb = self.thumb_pixbuf(it)
        if pb is not None:
            return Gtk.Image.new_from_pixbuf(pb)
        icon = "video-x-generic" if it["kind"] == "video" else "image-x-generic"
        img = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DIALOG)
        img.set_size_request(CARD_W, CARD_H)
        return img

    def card(self, it):
        Gtk = self.Gtk
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        extra = ["active"] if it["active"] else []
        if it["path"] in self.selected:
            extra.append("wallpaper-selected")
        self.dg.style(frame, "demiarch-card", *extra)
        frame.wallpaper_path = it["path"]
        overlay = Gtk.Overlay()
        button = Gtk.Button()
        self.dg.style(button, "flat")
        button.add(self.thumbnail(it))
        if it["active"]:
            button.set_tooltip_text("Currently showing")
            # Kept sensitive so Ctrl/Shift+Click and drags still reach it (#485);
            # it has no clicked handler, so a plain click does nothing. The thumbnail
            # is dimmed the way an insensitive button would dim it.
            button.set_can_focus(False)
            button.get_child().set_sensitive(False)
        else:
            button.set_tooltip_text("Set this wallpaper now")
            button.connect("clicked", lambda _b, p=it["path"]: self.on_apply(p))
        overlay.add(button)
        if it["active"]:
            badge = Gtk.Label(label="Active")
            self.dg.style(badge, "demiarch-badge")
            badge.set_halign(Gtk.Align.START)
            badge.set_valign(Gtk.Align.START)
            badge.set_margin_start(6)
            badge.set_margin_top(6)
            overlay.add_overlay(badge)
        if it["kind"] == "video":
            vb = Gtk.Label(label="Video")
            self.dg.style(vb, "demiarch-badge")
            vb.set_halign(Gtk.Align.END)
            vb.set_valign(Gtk.Align.START)
            vb.set_margin_end(6)
            vb.set_margin_top(6)
            overlay.add_overlay(vb)
        frame.pack_start(overlay, True, True, 0)
        name = Gtk.Label(label=it["name"], xalign=0)
        name.set_ellipsize(3)
        name.set_max_width_chars(28)
        self.dg.style(name, "name")
        frame.pack_start(name, False, False, 0)
        row = Gtk.Box(spacing=8)
        rot = Gtk.Label(label="In Rotation")
        row.pack_start(rot, False, False, 0)
        switch = Gtk.Switch()
        if self.mode == "on":
            switch.set_active(True)
        elif self.mode == "off":
            switch.set_active(False)
        else:
            switch.set_active(it["status"] == "enabled")
        switch.connect("state-set", self.on_toggle, it["path"])
        row.pack_start(switch, False, False, 0)
        setnow = Gtk.Button(label="Set Now")
        if it["active"]:
            setnow.set_label("Showing")
            # Kept sensitive so Ctrl/Shift+Click and drags still reach it (#485);
            # it has no clicked handler, so a plain click does nothing.
            setnow.set_can_focus(False)
        else:
            self.dg.style(setnow, "suggested-action")
            setnow.connect("clicked", lambda _b, p=it["path"]: self.on_apply(p))
        row.pack_end(setnow, False, False, 0)
        move = Gtk.MenuButton(label="Move")
        move.set_tooltip_text("Move this wallpaper to a folder")
        move.set_popup(self.move_menu(it))
        row.pack_end(move, False, False, 0)
        frame.pack_start(row, False, False, 0)
        self.make_card_draggable(frame, it["path"])
        self.watch_selection_clicks(frame, it["path"])
        return frame

    # ---------------------------------------------------------------- multi-select (#458)
    def watch_selection_clicks(self, widget, path):
        """Ctrl+Click or Shift+Click anywhere on a card selects it instead of acting."""
        Gtk = self.Gtk
        widget.add_events(self.Gdk.EventMask.BUTTON_PRESS_MASK)
        widget.connect("button-press-event", self.on_card_press, path)
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                self.watch_selection_clicks(child, path)

    def on_card_press(self, _widget, event, path):
        if event.button != 1:
            return False
        state = event.state
        ctrl = bool(state & (self.Gdk.ModifierType.CONTROL_MASK))
        shift = bool(state & (self.Gdk.ModifierType.SHIFT_MASK))
        if not ctrl and not shift:
            return False
        if shift and self.anchor in self.visible and path in self.visible:
            a, b = self.visible.index(self.anchor), self.visible.index(path)
            lo, hi = min(a, b), max(a, b)
            if not ctrl:
                self.selected = set()
            self.selected.update(self.visible[lo:hi + 1])
        else:
            if path in self.selected:
                self.selected.discard(path)
            else:
                self.selected.add(path)
            self.anchor = path
        self.refresh_selection()
        return True

    def on_grid_press(self, flow, event):
        """Ctrl+Click or Shift+Click on a card's labels or padding selects that card."""
        if event.button != 1:
            return False
        if not event.state & (self.Gdk.ModifierType.CONTROL_MASK
                              | self.Gdk.ModifierType.SHIFT_MASK):
            return False
        # get_child_at_pos is None in the spacing between cards, so a click in a gap
        # does not select a neighbor.
        fb = flow.get_child_at_pos(int(event.x), int(event.y))
        card = fb.get_child() if fb is not None else None
        path = getattr(card, "wallpaper_path", None)
        if path is None:
            return False
        return self.on_card_press(flow, event, path)

    def refresh_selection(self):
        """Update card highlights, the bulk action bar and the status without rebuilding."""
        child = self.scroll.get_child()
        if isinstance(child, self.Gtk.Viewport):
            child = child.get_child()
        if isinstance(child, self.Gtk.FlowBox):
            for fb in child.get_children():
                card = fb.get_child()
                path = getattr(card, "wallpaper_path", None)
                if path is None:
                    continue
                ctx = card.get_style_context()
                if path in self.selected:
                    ctx.add_class("wallpaper-selected")
                else:
                    ctx.remove_class("wallpaper-selected")
        self.update_selection_bar()
        self.win.set_status(self.status_text(self.items, len(self.visible)))

    def update_selection_bar(self):
        n = len(self.selected)
        self.sel_label.set_text(str(n) + " selected")
        if n:
            self.sel_move.set_popup(self.bulk_move_menu())
            self.sel_bar.set_no_show_all(False)
            self.sel_bar.show_all()
        else:
            self.sel_bar.hide()
            self.sel_bar.set_no_show_all(True)

    def on_clear_selection(self, _b=None):
        self.selected.clear()
        self.anchor = None
        self.refresh_selection()

    def on_select_all(self, _b=None):
        self.selected = set(self.visible)
        self.refresh_selection()

    def selected_items(self):
        return [it for it in self.items if it["path"] in self.selected]

    def in_rotation(self, it):
        if self.mode == "on":
            return True
        if self.mode == "off":
            return False
        return it["status"] == "enabled"

    def locate(self, name, where):
        for it in gallery_all(self.folder):
            if it["name"] == name and it.get("folder", ".") == where:
                return it
        return None

    def on_bulk_rotation(self, _b=None):
        chosen = self.selected_items()
        if not chosen:
            return
        # All in rotation: switch them off. Otherwise switch every selected one on.
        action = "disable" if all(self.in_rotation(it) for it in chosen) else "enable"
        keys = [(it["name"], it.get("folder", ".")) for it in chosen]
        errors = []
        for name, where in keys:
            it = self.locate(name, where)
            if it is None:
                errors.append(name + ": not found")
                continue
            res = run_manager([action, it["path"]], self.folder)
            if res.returncode != 0:
                errors.append((res.stderr.strip().splitlines() or ["failed"])[-1]
                              .replace("wallpaper-manager.sh: ", ""))
        self.selected.clear()
        self.reload()
        verb = "out of" if action == "disable" else "in"
        if errors:
            self.win.set_status("Could not switch some wallpapers: " + "; ".join(errors),
                                error=True)
        else:
            self.win.set_status(f"Switched {len(keys)} wallpaper(s) {verb} rotation")

    def bulk_move_menu(self):
        Gtk = self.Gtk
        menu = Gtk.Menu()
        for key, label in [(".", "Library")] + [(d["name"], d["name"]) for d in folders(self.folder)]:
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _i, k=key: self.move_paths(list(self.selected), k))
            menu.append(item)
        menu.show_all()
        return menu

    def move_paths(self, paths, dest):
        by_path = {it["path"]: it for it in self.items}
        keys = [(by_path[p]["name"], by_path[p].get("folder", ".")) for p in paths if p in by_path]
        moved, errors = 0, []
        for name, where in keys:
            if where == dest:
                continue
            it = self.locate(name, where)
            if it is None:
                errors.append(name + ": not found")
                continue
            res = run_manager(["move", it["path"], dest], self.folder)
            if res.returncode != 0:
                errors.append((res.stderr.strip().splitlines() or ["failed"])[-1]
                              .replace("wallpaper-manager.sh: ", ""))
            else:
                moved += 1
        self.selected.clear()
        self.anchor = None
        self.reload()
        target = "the library" if dest == "." else dest
        if errors:
            self.win.set_status("Could not move some wallpapers: " + "; ".join(errors), error=True)
        elif moved:
            self.win.set_status(f"Moved {moved} wallpaper(s) to {target}")
        else:
            self.win.set_status("Already in " + target)
        return moved

    def confirm_delete(self, names):
        Gtk = self.Gtk
        if len(names) == 1:
            text = "Delete " + names[0] + "?"
        else:
            text = f"Delete {len(names)} wallpapers?"
        dlg = Gtk.MessageDialog(transient_for=getattr(self.win, "window", self.win), modal=True,
                                message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.OK_CANCEL, text=text)
        dlg.format_secondary_text("The files are removed from the wallpaper library.")
        ok = dlg.run() == Gtk.ResponseType.OK
        dlg.destroy()
        return ok

    def on_bulk_delete(self, _b=None):
        chosen = self.selected_items()
        if not chosen or not self.confirm_delete([it["name"] for it in chosen]):
            return
        keys = [(it["name"], it.get("folder", ".")) for it in chosen]
        deleted, errors = 0, []
        for name, where in keys:
            it = self.locate(name, where)
            if it is None:
                errors.append(name + ": not found")
                continue
            res = run_manager(["delete", it["path"]], self.folder)
            if res.returncode != 0:
                errors.append((res.stderr.strip().splitlines() or ["failed"])[-1]
                              .replace("wallpaper-manager.sh: ", ""))
            else:
                deleted += 1
        self.selected.clear()
        self.anchor = None
        self.reload()
        if errors:
            self.win.set_status("Could not delete some wallpapers: " + "; ".join(errors),
                                error=True)
        else:
            self.win.set_status(f"Deleted {deleted} wallpaper(s)")

    def move_menu(self, it):
        Gtk = self.Gtk
        menu = Gtk.Menu()
        here = it.get("folder", ".")
        choices = [(".", "Library")] + [(d["name"], d["name"]) for d in folders(self.folder)]
        for key, label in choices:
            item = Gtk.MenuItem(label=label)
            if key == here:
                item.set_sensitive(False)
            else:
                item.connect("activate", lambda _i, p=it["path"], k=key: self.on_move(p, k))
            menu.append(item)
        menu.show_all()
        return menu

    # ------------------------------------------------- dragging cards between folders (#458)
    def make_card_draggable(self, card, path):
        Gtk = self.Gtk
        targets = [Gtk.TargetEntry.new(INTERNAL_DND_TARGET, Gtk.TargetFlags.SAME_APP,
                                       DROP_TARGET_INTERNAL)]
        card.drag_source_set(self.Gdk.ModifierType.BUTTON1_MASK, targets, self.Gdk.DragAction.MOVE)
        card.connect("drag-begin", self.on_card_drag_begin, path)
        card.connect("drag-data-get", self.on_card_drag_data_get)
        # Buttons and overlays inside the card have their own windows and take the pointer
        # events, so they start the same drag too.
        def add_children(widget):
            if not isinstance(widget, Gtk.Container):
                return
            for child in widget.get_children():
                if isinstance(child, (Gtk.Button, Gtk.EventBox, Gtk.Overlay)) or child.get_has_window():
                    child.drag_source_set(self.Gdk.ModifierType.BUTTON1_MASK, targets,
                                          self.Gdk.DragAction.MOVE)
                    child.connect("drag-begin", self.on_card_drag_begin, path)
                    child.connect("drag-data-get", self.on_card_drag_data_get)
                add_children(child)
        add_children(card)

    def on_card_drag_begin(self, _card, _context, path):
        if path in self.selected and len(self.selected) > 1:
            self.drag_paths = [p for p in self.visible if p in self.selected]
            self.drag_paths += [p for p in self.selected if p not in self.drag_paths]
        else:
            self.drag_paths = [path]

    def on_card_drag_data_get(self, _card, _context, data, _info, _time):
        text = "\n".join(self.drag_paths)
        data.set(self.Gdk.Atom.intern(INTERNAL_DND_TARGET, False), 8, text.encode("utf-8"))

    def make_folder_drop_target(self, widget, dest):
        """A folder tile or folder button accepts dragged cards, and dropped files, for dest."""
        Gtk = self.Gtk
        targets = [
            Gtk.TargetEntry.new(INTERNAL_DND_TARGET, Gtk.TargetFlags.SAME_APP, DROP_TARGET_INTERNAL),
            Gtk.TargetEntry.new("text/uri-list", 0, DROP_TARGET_URI_LIST),
        ]
        # Without DestDefaults.DROP, so the drop is finished by hand in on_folder_drop.
        widget.drag_dest_set(Gtk.DestDefaults.MOTION | Gtk.DestDefaults.HIGHLIGHT, targets,
                             self.Gdk.DragAction.MOVE | self.Gdk.DragAction.COPY)
        widget.folder_dest = dest
        widget.connect("drag-drop", self.on_drag_drop)
        widget.connect("drag-data-received", self.on_folder_drop)

    def on_folder_drop(self, widget, context, _x, _y, data, info, time):
        dest = getattr(widget, "folder_dest", ".")
        if info == DROP_TARGET_INTERNAL:
            raw = bytes(data.get_data() or b"").decode("utf-8", "replace")
            paths = [p for p in raw.split("\n") if p]
            moved = self.move_paths(paths, dest) if paths else 0
            self.Gtk.drag_finish(context, bool(moved), False, time)
            return
        uris = list(data.get_uris() or [])
        if not uris and data.get_data():
            uris = data.get_data().decode("utf-8", "replace").splitlines()
        imported = self.import_dropped(uris, into=dest)
        self.Gtk.drag_finish(context, imported, False, time)

    # ---------------------------------------------------------------- drag and drop (#198)
    def _setup_drop(self):
        Gtk = self.Gtk
        from gi.repository import Gdk
        self.Gdk = Gdk
        # DestDefaults.MOTION | HIGHLIGHT, without DROP: the drop is finished by hand below.
        flags = Gtk.DestDefaults.MOTION | Gtk.DestDefaults.HIGHLIGHT
        self.drop_targets = [Gtk.TargetEntry.new("text/uri-list", 0, DROP_TARGET_URI_LIST)]
        self.drop_class = "wallpaper-drop-page" if hasattr(self.win, "window") else "wallpaper-drop"
        for widget in (self.win, self.scroll):
            widget.drag_dest_set(flags, self.drop_targets, Gdk.DragAction.COPY)
            widget.connect("drag-drop", self.on_drag_drop)
            widget.connect("drag-data-received", self.on_drop)
            widget.connect("drag-motion", self.on_drag_motion)
            widget.connect("drag-leave", self.on_drag_leave)
        provider = Gtk.CssProvider()
        provider.load_from_data(b".wallpaper-drop-page,"
                                b"window.demiarch-settings.wallpaper-drop,"
                                b" window.demiarch-settings.wallpaper-drop scrolledwindow {"
                                b" border: 2px dashed alpha(currentColor, 0.6); }"
                                b" .demiarch-card.wallpaper-selected {"
                                b" border-style: dashed; border-width: 3px; }")
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)

    def on_drag_motion(self, _widget, context, _x, _y, time):
        self.Gdk.drag_status(context, self.Gdk.DragAction.COPY, time)
        self.dg.style(self.win, self.drop_class)
        return True

    def on_drag_leave(self, _widget, _context, _time):
        self.win.get_style_context().remove_class(self.drop_class)

    def on_drag_drop(self, widget, context, _x, _y, time):
        target = widget.drag_dest_find_target(context, None)
        if target is None:
            self.Gtk.drag_finish(context, False, False, time)
            return True
        widget.drag_get_data(context, target, time)
        return True

    def on_drop(self, _widget, context, _x, _y, data, _info, time):
        self.win.get_style_context().remove_class(self.drop_class)
        uris = list(data.get_uris() or [])
        if not uris and data.get_data():
            uris = data.get_data().decode("utf-8", "replace").splitlines()
        imported = self.import_dropped(uris)
        self.Gtk.drag_finish(context, imported, False, time)

    def import_dropped(self, uris, into=None):
        """Import dropped URIs like before (#198). into names a folder the files were dropped
        on (#458); otherwise they go into the folder being viewed. Returns True if anything
        was imported."""
        if self._destroyed:
            return False
        paths, skipped = paths_from_uris(uris)
        if into is None:
            into = None if self.view == "." else self.view
        elif into == ".":
            into = None
        done, errors = import_files(self.folder, paths, into) if paths else ([], [])
        errors += [f"{u}: not a local file" for u in skipped]
        self.reload()
        if errors:
            prefix = f"Added {len(done)} wallpaper(s). " if done else ""
            self.win.set_status(prefix + "Could not add: " + "; ".join(errors), error=True)
        elif done:
            self.win.set_status(f"Added {len(done)} wallpaper(s). Switch on \"In Rotation\" to"
                                " rotate them.")
        else:
            self.win.set_status("Nothing dropped to add.", error=True)
        return bool(done)

    # ---------------------------------------------------------------- actions
    def ask_name(self, title, initial=""):
        Gtk = self.Gtk
        dlg = Gtk.Dialog(title=title, transient_for=getattr(self.win, "window", self.win), modal=True)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_OK", Gtk.ResponseType.ACCEPT)
        entry = Gtk.Entry()
        entry.set_text(initial)
        entry.set_activates_default(True)
        dlg.set_default_response(Gtk.ResponseType.ACCEPT)
        box = dlg.get_content_area()
        box.set_border_width(12)
        box.add(entry)
        dlg.show_all()
        name = entry.get_text().strip() if dlg.run() == Gtk.ResponseType.ACCEPT else None
        dlg.destroy()
        return name or None

    def run_folder_command(self, args, ok_view=None):
        res = run_manager(args, self.folder)
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not change folders"])[-1]
            self.reload()
            self.win.set_status(msg.replace("wallpaper-manager.sh: ", ""), error=True)
            return False
        if ok_view is not None:
            self.view = ok_view
        self.reload()
        return True

    def on_new_folder(self, _b=None):
        name = self.ask_name("New Folder")
        if name and self.run_folder_command(["folder-create", name], ok_view=name):
            self.win.set_status("Created folder " + name)

    def on_rename_folder(self, _b=None):
        if self.view == ".":
            return
        name = self.ask_name("Rename Folder", self.view)
        if name and name != self.view and self.run_folder_command(
                ["folder-rename", self.view, name], ok_view=name):
            self.win.set_status("Renamed folder to " + name)

    def on_delete_folder(self, _b=None):
        if self.view == ".":
            return
        Gtk = self.Gtk
        dlg = Gtk.MessageDialog(transient_for=getattr(self.win, "window", self.win), modal=True,
                                message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.OK_CANCEL,
                                text="Delete folder " + self.view + "?")
        dlg.format_secondary_text("Its wallpapers move back to the library. Nothing is deleted.")
        ok = dlg.run() == Gtk.ResponseType.OK
        dlg.destroy()
        if ok and self.run_folder_command(["folder-delete", self.view], ok_view="."):
            self.win.set_status("Folder removed; its wallpapers are back in the library")

    def on_move(self, path, dest):
        if self.run_folder_command(["move", path, dest]):
            self.win.set_status("Moved " + os.path.basename(path) + " to "
                                + ("the library" if dest == "." else dest))

    def on_mode(self, button, key):
        if self._mode_sync or not button.get_active() or key == self.mode:
            return
        res = run_manager(["mode", key], self.folder, detach=True)
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not change the mode"])[-1]
            self.reload()
            self.win.set_status(msg.replace("wallpaper-manager.sh: ", ""), error=True)
            return
        self.reload()

    def on_color_scheme(self, combo):
        if self._scheme_sync or self._destroyed:
            return
        name = combo.get_active_id()
        if not name or name == self.color_scheme:
            return
        if self.busy:
            # Another wallpaper action is running: apply this choice when it finishes.
            self._scheme_pending = name
            return
        self.apply_color_scheme(name)

    def on_reset_color_scheme(self, _button=None):
        if self._destroyed:
            return
        if self.busy:
            self._scheme_pending = DEFAULT_COLOR_SCHEME
            return
        if self.color_scheme != DEFAULT_COLOR_SCHEME:
            self.apply_color_scheme(DEFAULT_COLOR_SCHEME)

    def apply_color_scheme(self, name):
        label = dict(COLOR_SCHEMES).get(name, name)
        self.win.set_status(f"Applying the {label} color scheme…")

        def work():
            # The grid is not rebuilt afterwards, so the scroll position stays where it is.
            return set_color_scheme(name), None

        def done(payload):
            res, _items = payload
            if res.returncode != 0:
                msg = (res.stderr.strip().splitlines() or ["could not change the color scheme"])[-1]
                self.sync_color_scheme()
                self.win.set_status("Could not change the color scheme: "
                                    + msg.replace("wallpaper.sh: ", ""), error=True)
            else:
                self.sync_color_scheme(name)
                self.win.set_status(f"Color scheme: {label}")
        if not self.background(work, done):
            self._scheme_pending = name

    def on_open_motionbgs(self, _b=None):
        if not open_url(MOTIONBGS_URL):
            self.win.set_status(f"Could not open {MOTIONBGS_URL}: no URL opener found",
                                error=True)
    def background(self, work, done):
        if self.busy or self._destroyed:
            return False
        self.busy = True

        def run():
            try:
                result = work()
            except Exception as exc:
                result = (subprocess.CompletedProcess([], 1, "", str(exc)), None)
            self.GLib.idle_add(finish, result)

        def finish(result):
            self.busy = False
            if self._destroyed:
                return False
            done(result)
            # A color scheme chosen while this action ran (#574).
            pending, self._scheme_pending = self._scheme_pending, None
            if pending and pending != self.color_scheme and not self.busy:
                self.sync_color_scheme(pending)
                self.apply_color_scheme(pending)
            return False
        threading.Thread(target=run, daemon=True).start()
        return True

    def on_apply(self, path):
        if self.busy or self._destroyed:
            return
        self.win.set_status(f"Setting {os.path.basename(path)}…")

        def work():
            res = run_manager(["apply", path], self.folder, detach=True)
            return res, gallery_all(self.folder)

        def done(payload):
            res, items = payload
            self.reload(items)
            if res.returncode != 0:
                msg = (res.stderr.strip().splitlines() or ["could not show it"])[-1]
                self.win.set_status(f"Could not set {os.path.basename(path)}: {msg}", error=True)
            else:
                self.win.set_status(f"Showing {os.path.basename(path)}")
        self.background(work, done)

    def on_next(self, _b=None):
        if self.busy or self._destroyed:
            return
        self.win.set_status("Switching to the next wallpaper in rotation…")

        def work():
            res = run_manager(["next"], self.folder, detach=True)
            return res, gallery_all(self.folder)

        def done(payload):
            res, items = payload
            self.reload(items)
            if res.returncode != 0:
                self.win.set_status("Could not switch to the next wallpaper", error=True)
        self.background(work, done)

    def on_toggle(self, switch, state, path):
        # enable/disable rather than toggle, so the switch position is what gets applied
        # even when the global mode shows every switch on or off (#415).
        res = run_manager(["enable" if state else "disable", path], self.folder)
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not move it"])[-1]
            self.GLib.idle_add(self.reload_with_error, msg)
            return True
        self.GLib.idle_add(self.reload)
        return True

    def reload_with_error(self, msg):
        if self._destroyed:
            return False
        self.reload()
        self.win.set_status(msg.replace("wallpaper-manager.sh: ", ""), error=True)
        return False

    def on_add(self, _b=None):
        """Open the wallpaper library in the file manager (#458) instead of a chooser dialog,
        so wallpapers can be browsed with full previews and dragged onto this window."""
        try:
            os.makedirs(self.folder, exist_ok=True)
        except OSError as exc:
            self.win.set_status("Could not open the wallpapers folder: " + (exc.strerror or str(exc)),
                                error=True)
            return
        target = self.folder
        if self.view != ".":
            sub = os.path.join(self.folder, self.view)
            if os.path.isdir(sub) and not os.path.islink(sub):
                target = sub
        if open_in_files(target):
            self.win.set_status("Opened " + target.replace(os.path.expanduser("~"), "~", 1)
                                + " in Files. Drop pictures or videos here to add them.")
        else:
            self.win.set_status("Could not open Files: no file manager found", error=True)


try:
    from gi.repository import GLib
    GLibError = GLib.GError
except (ImportError, ValueError):
    GLibError = Exception


if __name__ == "__main__":
    sys.exit(main(sys.argv))
