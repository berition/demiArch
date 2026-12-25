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


def supported(name):
    return name.lower().endswith(IMAGE_EXT + VIDEO_EXT)


def import_files(folder, files):
    """Copy files into the library folder (out of rotation until switched on). Returns
    (imported paths, error messages). Never overwrites: a used name gets " (2)", " (3)", ..."""
    os.makedirs(folder, exist_ok=True)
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
        dest, n = os.path.join(folder, name), 2
        while os.path.exists(dest) or os.path.exists(os.path.join(enabled, name)):
            if os.path.realpath(src) in (os.path.realpath(dest),
                                         os.path.realpath(os.path.join(enabled, name))):
                break
            name = f"{stem} ({n}){ext}"
            dest, n = os.path.join(folder, name), n + 1
        if os.path.exists(dest) or os.path.realpath(os.path.dirname(src)) in (
                os.path.realpath(folder), os.path.realpath(enabled)):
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
        self.win = dg.SettingsWindow("Wallpaper Manager", 1000, 700,
                                     subtitle=folder.replace(os.path.expanduser("~"), "~", 1))
        self.win.connect("destroy", self._on_destroy)
        self.win.add_header_button("Add Wallpaper", self.on_add, at_start=True)
        self.link_button = self.win.add_header_button("motionbgs.com", self.on_open_motionbgs,
                                                      at_start=True)
        self.link_button.set_tooltip_text(f"Open {MOTIONBGS_URL} in the default browser")
        self.win.add_header_button("Next in Rotation", self.on_next, suggested=True)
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
            items = gallery(self.folder)
        self.populate(items)

    def populate(self, items):
        if self._destroyed:
            return
        Gtk = self.Gtk
        child = self.scroll.get_child()
        if child is not None:
            self.scroll.remove(child)
            child.destroy()
        if not items:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_valign(Gtk.Align.CENTER)
            label = Gtk.Label(label="No wallpapers yet.\nUse \"Add Wallpaper\" or drop pictures"
                                    " or videos here (.png, .jpg, .webp, .mp4, .mov, .webm,"
                                    " .mkv).",
                              justify=Gtk.Justification.CENTER)
            self.dg.style(label, "demiarch-empty")
            box.pack_start(label, False, False, 0)
            add = Gtk.Button(label="Add Wallpaper")
            add.set_halign(Gtk.Align.CENTER)
            self.dg.style(add, "suggested-action")
            add.connect("clicked", self.on_add)
            box.pack_start(add, False, False, 0)
            self.scroll.add(box)
            self.win.set_status("The demiArch default wallpaper is shown while the library is"
                                " empty.")
        else:
            flow = Gtk.FlowBox()
            flow.set_valign(Gtk.Align.START)
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_homogeneous(True)
            flow.set_min_children_per_line(1)
            flow.set_max_children_per_line(6)
            flow.set_column_spacing(8)
            flow.set_row_spacing(8)
            for it in items:
                flow.add(self.card(it))
            self.scroll.add(flow)
            on = sum(1 for it in items if it["status"] == "enabled")
            active = next((it["name"] for it in items if it["active"]), None)
            self.win.set_status(f"{on} in rotation · {len(items)} total"
                                + (f" · showing {active}" if active else
                                   " · showing the demiArch default or another picture"))
        self.scroll.show_all()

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
        frame.pack_start(row, False, False, 0)
        return frame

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
        done, errors = import_files(self.folder, paths) if paths else ([], [])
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
            return res, gallery(self.folder)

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
            return res, gallery(self.folder)

        def done(payload):
            res, items = payload
            self.reload(items)
            if res.returncode != 0:
                self.win.set_status("Could not switch to the next wallpaper", error=True)
        self.background(work, done)

    def on_toggle(self, switch, state, path):
        res = run_manager(["toggle", path], self.folder)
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
        done, errors = import_files(self.folder, files)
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
