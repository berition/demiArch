#!/usr/bin/env python3
"""Wallpaper Manager: a native GTK3 thumbnail gallery (demiArch #46).

Shows every wallpaper in ~/Pictures/wallpapers and ~/Pictures/wallpapers/enabled as a card
(pictures, and a cached ffmpeg frame for .mp4/.mov/.webm/.mkv videos). Click a card or its
"Set Now" button to show it right away; the "In Rotation" switch moves it between enabled/
and the library folder; "Add Wallpaper" imports files; "Next in Rotation" advances.

The library actions go through wallpaper-manager.sh (list, toggle, apply, next, thumb), so the
command line and the window behave the same.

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
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv")
CARD_W, CARD_H = 300, 170
# Neutral outside link (#198): the button shows the site's domain and nothing else.
MOTIONBGS_URL = "https://motionbgs.com"
DROP_TARGET_URI_LIST = 0


def library_dir(arg=None):
    if arg:
        return arg.rstrip("/") or "/"
    env = os.environ.get("WALLPAPER_DIR")
    if env:
        return env.rstrip("/") or "/"
    pics = os.environ.get("XDG_PICTURES_DIR") or os.path.expanduser("~/Pictures")
    return os.path.join(pics, "wallpapers")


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
    def __init__(self, dg, Gtk, GLib, GdkPixbuf, folder):
        self.dg, self.Gtk, self.GLib, self.GdkPixbuf = dg, Gtk, GLib, GdkPixbuf
        self.folder = folder
        self.busy = False
        self._destroyed = False
        self._thumb_cache = {}
        self.view = "."          # "." is the library root, otherwise a subfolder name
        self.mode = "custom"
        self._mode_sync = False
        self.win = dg.SettingsWindow("Wallpaper Manager", 1000, 700,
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
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.win.content.pack_start(self.scroll, True, True, 0)
        self._setup_drop()
        self.reload()

    def _on_destroy(self, _win=None):
        self._destroyed = True

    def show_all(self):
        self.win.show_all()

    # ---------------------------------------------------------------- model -> widgets
    def reload(self, items=None):
        if self._destroyed:
            return
        if items is None:
            items = gallery_all(self.folder)
        self.mode = current_mode(self.folder)
        self.sync_mode_buttons()
        self.populate(items)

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
            self.folder_bar.pack_start(btn, False, False, 0)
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
        self.reload()

    def populate(self, items):
        if self._destroyed:
            return
        Gtk = self.Gtk
        dirs = folders(self.folder)
        self.rebuild_folder_bar(dirs)
        child = self.scroll.get_child()
        if child is not None:
            self.scroll.remove(child)
            child.destroy()
        shown = [it for it in items if it.get("folder", ".") == self.view]
        if not shown and not (self.view == "." and dirs):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_valign(Gtk.Align.CENTER)
            if self.view == ".":
                text = ("No wallpapers yet.\nUse \"Add Wallpaper\" or drop pictures"
                        " or videos here (.png, .jpg, .webp, .mp4, .mov, .webm,"
                        " .mkv).")
            else:
                text = "No wallpapers in " + self.view + ".\nUse \"Add Wallpaper\" or Move to put some here."
            label = Gtk.Label(label=text, justify=Gtk.Justification.CENTER)
            self.dg.style(label, "demiarch-empty")
            box.pack_start(label, False, False, 0)
            add = Gtk.Button(label="Add Wallpaper")
            add.set_halign(Gtk.Align.CENTER)
            self.dg.style(add, "suggested-action")
            add.connect("clicked", self.on_add)
            box.pack_start(add, False, False, 0)
            self.scroll.add(box)
            self.win.set_status(self.status_text(items))
        else:
            flow = Gtk.FlowBox()
            flow.set_valign(Gtk.Align.START)
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_homogeneous(True)
            flow.set_min_children_per_line(1)
            flow.set_max_children_per_line(6)
            flow.set_column_spacing(8)
            flow.set_row_spacing(8)
            if self.view == ".":
                for d in dirs:
                    flow.add(self.folder_card(d, items))
            for it in shown:
                flow.add(self.card(it))
            self.scroll.add(flow)
            self.win.set_status(self.status_text(items))
        self.scroll.show_all()

    def status_text(self, items):
        mode = self.mode
        if mode == "on":
            on = len(items)
        elif mode == "off":
            on = 0
        else:
            on = sum(1 for it in items if it["status"] == "enabled")
        active = next((it["name"] for it in items if it["active"]), None)
        where = "" if self.view == "." else " · folder " + self.view
        return (mode + " · " + str(on) + " in rotation · " + str(len(items)) + " total" + where
                + (" · showing " + active if active else
                   " · showing the demiArch default or another picture"))

    def folder_card(self, d, items):
        """A folder tile. It has no In Rotation switch, so it never puts a switch next to
        the switch at the bottom of a neighboring wallpaper card."""
        Gtk = self.Gtk
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(frame, "demiarch-card")
        icon = Gtk.Image.new_from_icon_name("folder", Gtk.IconSize.DIALOG)
        icon.set_size_request(CARD_W, CARD_H)
        button = Gtk.Button()
        self.dg.style(button, "flat")
        button.add(icon)
        button.set_tooltip_text("Open " + d["name"])
        button.connect("clicked", lambda _b, n=d["name"]: self.open_folder(n))
        frame.pack_start(button, True, True, 0)
        name = Gtk.Label(label=d["name"], xalign=0)
        name.set_ellipsize(3)
        self.dg.style(name, "name")
        frame.pack_start(name, False, False, 0)
        count = Gtk.Label(label=d["count"] + " wallpaper(s)", xalign=0)
        frame.pack_start(count, False, False, 0)
        return frame

    def thumbnail(self, it):
        Gtk, GdkPixbuf = self.Gtk, self.GdkPixbuf
        thumb = it["thumb"]
        if thumb and os.path.isfile(thumb):
            try:
                st = os.stat(thumb)
                key = (thumb, st.st_mtime_ns, st.st_size)
                pb = self._thumb_cache.get(key)
                if pb is None:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(thumb, CARD_W, CARD_H, True)
                    self._thumb_cache[key] = pb
                return Gtk.Image.new_from_pixbuf(pb)
            except (GLibError, OSError):
                pass
        icon = "video-x-generic" if it["kind"] == "video" else "image-x-generic"
        img = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DIALOG)
        img.set_size_request(CARD_W, CARD_H)
        return img

    def card(self, it):
        Gtk = self.Gtk
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(frame, "demiarch-card", *(["active"] if it["active"] else []))
        overlay = Gtk.Overlay()
        button = Gtk.Button()
        self.dg.style(button, "flat")
        button.add(self.thumbnail(it))
        if it["active"]:
            button.set_tooltip_text("Currently showing")
            button.set_sensitive(False)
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
            setnow.set_sensitive(False)
        else:
            self.dg.style(setnow, "suggested-action")
        setnow.connect("clicked", lambda _b, p=it["path"]: self.on_apply(p))
        row.pack_end(setnow, False, False, 0)
        move = Gtk.MenuButton(label="Move")
        move.set_tooltip_text("Move this wallpaper to a folder")
        move.set_popup(self.move_menu(it))
        row.pack_end(move, False, False, 0)
        frame.pack_start(row, False, False, 0)
        return frame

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

    # ---------------------------------------------------------------- drag and drop (#198)
    def _setup_drop(self):
        Gtk = self.Gtk
        from gi.repository import Gdk
        self.Gdk = Gdk
        # DestDefaults.MOTION | HIGHLIGHT, without DROP: the drop is finished by hand below.
        flags = Gtk.DestDefaults.MOTION | Gtk.DestDefaults.HIGHLIGHT
        self.drop_targets = [Gtk.TargetEntry.new("text/uri-list", 0, DROP_TARGET_URI_LIST)]
        for widget in (self.win, self.scroll):
            widget.drag_dest_set(flags, self.drop_targets, Gdk.DragAction.COPY)
            widget.connect("drag-drop", self.on_drag_drop)
            widget.connect("drag-data-received", self.on_drop)
            widget.connect("drag-motion", self.on_drag_motion)
            widget.connect("drag-leave", self.on_drag_leave)
        provider = Gtk.CssProvider()
        provider.load_from_data(b"window.demiarch-settings.wallpaper-drop,"
                                b" window.demiarch-settings.wallpaper-drop scrolledwindow {"
                                b" border: 2px dashed alpha(currentColor, 0.6); }")
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)

    def on_drag_motion(self, _widget, context, _x, _y, time):
        self.Gdk.drag_status(context, self.Gdk.DragAction.COPY, time)
        self.dg.style(self.win, "wallpaper-drop")
        return True

    def on_drag_leave(self, _widget, _context, _time):
        self.win.get_style_context().remove_class("wallpaper-drop")

    def on_drag_drop(self, widget, context, _x, _y, time):
        target = widget.drag_dest_find_target(context, None)
        if target is None:
            self.Gtk.drag_finish(context, False, False, time)
            return True
        widget.drag_get_data(context, target, time)
        return True

    def on_drop(self, _widget, context, _x, _y, data, _info, time):
        self.win.get_style_context().remove_class("wallpaper-drop")
        uris = list(data.get_uris() or [])
        if not uris and data.get_data():
            uris = data.get_data().decode("utf-8", "replace").splitlines()
        imported = self.import_dropped(uris)
        self.Gtk.drag_finish(context, imported, False, time)

    def import_dropped(self, uris):
        """Import dropped URIs exactly like "Add Wallpaper". Returns True if anything was
        imported."""
        if self._destroyed:
            return False
        paths, skipped = paths_from_uris(uris)
        done, errors = import_files(self.folder, paths, None if self.view == "." else self.view) if paths else ([], [])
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
        dlg = Gtk.Dialog(title=title, transient_for=self.win, modal=True)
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
        dlg = Gtk.MessageDialog(transient_for=self.win, modal=True,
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
        Gtk = self.Gtk
        dlg = Gtk.FileChooserDialog(title="Add Wallpaper", transient_for=self.win,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Add", Gtk.ResponseType.ACCEPT)
        dlg.set_select_multiple(True)
        flt = Gtk.FileFilter()
        flt.set_name("Pictures and videos")
        for ext in IMAGE_EXT + VIDEO_EXT:
            flt.add_pattern("*" + ext)
            flt.add_pattern("*" + ext.upper())
        dlg.add_filter(flt)
        pics = Gtk.FileFilter()
        pics.set_name("Pictures")
        pics.add_pixbuf_formats()
        dlg.add_filter(pics)
        files = dlg.get_filenames() if dlg.run() == Gtk.ResponseType.ACCEPT else []
        dlg.destroy()
        if not files:
            return
        done, errors = import_files(self.folder, files, None if self.view == "." else self.view)
        self.reload()
        if errors:
            self.win.set_status("Could not add: " + "; ".join(errors), error=True)
        else:
            self.win.set_status(f"Added {len(done)} wallpaper(s). Switch on \"In Rotation\" to"
                                " rotate them.")


try:
    from gi.repository import GLib
    GLibError = GLib.GError
except (ImportError, ValueError):
    GLibError = Exception


if __name__ == "__main__":
    sys.exit(main(sys.argv))
