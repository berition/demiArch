#!/usr/bin/env python3
"""Update channel settings: a native GTK3 window (demiArch #326, #42).

Choose which demiArch release channel the system follows when updating (main for stable
releases, staging for upcoming changes). Every change goes through channel.sh so the
window and the command line behave the same.

  channel-settings.py          the settings window
  channel-settings.py --dump   print the current channel info as JSON (tests, no display needed)
"""
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "channel.sh")


def run_script(args, timeout=30):
    return subprocess.run(
        ["bash", SCRIPT, *args], capture_output=True, text=True, timeout=timeout
    )


def channel_title(name):
    if name == "main":
        return "Stable (main)"
    if name == "staging":
        return "Staging"
    return name


def channel_description(name):
    if name == "main":
        return "Follows the latest stable demiArch release. Recommended for everyday use."
    if name == "staging":
        return "Follows the staging branch with upcoming fixes and features before release."
    return f"Follows the {name} branch."


def channel_follows(name):
    if name == "main":
        return "latest stable release"
    return f"{name} branch"


def state_path():
    if os.environ.get("DEMIARCH_STATE_FILE"):
        return os.environ["DEMIARCH_STATE_FILE"]
    destdir = os.environ.get("DEMIARCH_DESTDIR", "")
    return f"{destdir}/etc/demiarch/state.conf"


def can_write_state(path=None):
    target = path or state_path()
    if os.geteuid() == 0:
        return True
    if os.path.exists(target):
        return os.access(target, os.W_OK)
    parent = os.path.dirname(target)
    while parent and not os.path.isdir(parent):
        nxt = os.path.dirname(parent)
        if nxt == parent:
            break
        parent = nxt
    return bool(parent and os.access(parent, os.W_OK))


def read_settings():
    res = run_script(["current"])
    cur = (res.stdout or "").strip() or "main"
    names = ["main", "staging"]
    if cur not in names:
        names.append(cur)
    path = state_path()
    return {
        "current": cur,
        "state_path": path,
        "can_write": can_write_state(path),
        "channels": [
            {
                "id": name,
                "title": channel_title(name),
                "follows": channel_follows(name),
                "description": channel_description(name),
                "current": name == cur,
            }
            for name in names
        ],
    }


class ChannelSettings:
    def __init__(self, dg, Gtk, GLib):
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.busy = False
        self.win = dg.SettingsWindow(
            "Update channel",
            620,
            470,
            subtitle="Choose which demiArch branch updates follow",
        )
        self.refresh_btn = self.win.add_header_button("Refresh", self.on_refresh)

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.box)
        self.win.content.pack_start(scroll, True, True, 0)

        self.channels_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.box.pack_start(self.channels_box, False, False, 0)

        # Info card
        info_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        dg.style(info_card, "demiarch-card")
        info_title = Gtk.Label(label="How channel switching works", xalign=0)
        dg.style(info_title, "name")
        info_card.pack_start(info_title, False, False, 0)
        self.info_label = Gtk.Label(label="", xalign=0)
        self.info_label.set_line_wrap(True)
        dg.style(self.info_label, "demiarch-empty")
        info_card.pack_start(self.info_label, False, False, 0)
        self.box.pack_start(info_card, False, False, 0)

        self.switch_buttons = []
        self.reload()

    def reload(self):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.channels_box)):
            Gtk, dg = self.Gtk, self.dg
            data = read_settings()
            self.current = data["current"]

            for child in list(self.channels_box.get_children()):
                self.channels_box.remove(child)
            self.switch_buttons = []

            for ch in data["channels"]:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                dg.style(card, "demiarch-card")
                if ch["current"]:
                    dg.style(card, "active")

                row = Gtk.Box(spacing=12)
                texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

                title_row = Gtk.Box(spacing=8)
                title = Gtk.Label(label=ch["title"], xalign=0)
                dg.style(title, "name")
                title_row.pack_start(title, False, False, 0)
                follows = Gtk.Label(label=ch["follows"], xalign=0)
                dg.style(follows, "demiarch-empty")
                title_row.pack_start(follows, False, False, 0)
                texts.pack_start(title_row, False, False, 0)

                desc = Gtk.Label(label=ch["description"], xalign=0)
                desc.set_line_wrap(True)
                dg.style(desc, "demiarch-empty")
                texts.pack_start(desc, False, False, 0)

                row.pack_start(texts, True, True, 0)

                if ch["current"]:
                    badge = Gtk.Label(label="Current")
                    badge.set_valign(Gtk.Align.CENTER)
                    dg.style(badge, "demiarch-badge")
                    row.pack_end(badge, False, False, 0)
                else:
                    btn = Gtk.Button(label=f"Switch to {ch['id']}")
                    btn.set_valign(Gtk.Align.CENTER)
                    dg.style(btn, "suggested-action")
                    btn.set_sensitive(not self.busy)
                    btn.connect("clicked", self.on_switch, ch["id"])
                    row.pack_end(btn, False, False, 0)
                    self.switch_buttons.append(btn)

                card.pack_start(row, False, False, 0)
                self.channels_box.pack_start(card, False, False, 0)

            self.channels_box.show_all()

            if data["can_write"]:
                note = (
                    f"Saved in {data['state_path']}. Changes take effect on the next "
                    "demiArch update."
                )
            else:
                note = (
                    f"Saved in {data['state_path']}. Switching channels requires administrator "
                    "privileges and may open a password prompt."
                )
            self.info_label.set_text(note)

    def set_busy(self, busy):
        self.busy = busy
        self.refresh_btn.set_sensitive(not busy)
        for btn in self.switch_buttons:
            btn.set_sensitive(not busy)

    def on_refresh(self, _btn=None):
        self.reload()
        self.win.set_status(f"Current update channel: {self.current}")

    def on_switch(self, _btn, target):
        if self.busy or target == self.current:
            return
        self.set_busy(True)
        self.win.set_status(f"Switching update channel to {target}…")

        def worker():
            try:
                res = run_script(["set", target], timeout=300)
                ok = res.returncode == 0
                err = (res.stderr.strip().splitlines() or res.stdout.strip().splitlines() or [""])[-1]
            except Exception as exc:
                ok = False
                err = str(exc)
            self.GLib.idle_add(self._finish_switch, target, ok, err)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_switch(self, target, ok, err):
        self.set_busy(False)
        self.reload()
        if ok and self.current == target:
            self.win.set_status(f"Update channel switched to {target} ({channel_follows(target)})")
        elif ok:
            self.win.set_status("The update channel was not changed", error=True)
        else:
            detail = f": {err}" if err else ""
            self.win.set_status(f"Could not switch update channel{detail}", error=True)
        return False


def main(argv):
    if "--dump" in argv[1:]:
        print(json.dumps(read_settings(), indent=2))
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError) as err:
        print(
            f"channel-settings.py: GTK3 is not available ({err}); use channel.sh instead",
            file=sys.stderr,
        )
        return 1
    dg.init()
    app = ChannelSettings(dg, Gtk, GLib)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
