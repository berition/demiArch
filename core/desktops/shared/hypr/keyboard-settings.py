#!/usr/bin/env python3
"""Keyboard settings: a native GTK3 window (demiArch #388).

Swap Caps Lock and Super (Windows) keys. Every change goes through keyboard.sh so the window
and the command line behave the same.

  keyboard-settings.py          the settings window
  keyboard-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "keyboard.sh")


def run_script(args):
    return subprocess.run(
        ["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30
    )


def read_settings():
    res = run_script(["status"])
    data = {"swap_caps_super": "off", "last": "none", "default": "off"}
    for raw in (res.stdout or "").splitlines():
        line = raw.strip()
        if line.startswith("Swap Caps Lock and Super:"):
            val = line.split(":", 1)[1].strip()
            if val in ("on", "off"):
                data["swap_caps_super"] = val
        elif line.startswith("last:"):
            data["last"] = line.split(":", 1)[1].strip() or "none"
    return data


class KeyboardSettings:
    def __init__(self, dg, Gtk):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        self.win = dg.SettingsWindow(
            "Keyboard",
            640,
            360,
            subtitle="Caps Lock and the Super (Windows) keys",
        )
        self.win.add_header_button("Reset to defaults", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.win.content.pack_start(box, True, True, 0)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        dg.style(card, "demiarch-card")
        box.pack_start(card, False, False, 0)

        row = Gtk.Box(spacing=8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = Gtk.Label(label="Swap Caps Lock and Super", xalign=0)
        dg.style(title, "name")
        texts.pack_start(title, False, False, 0)
        sub = Gtk.Label(
            label="The Caps Lock key acts as Super, and both Super (Windows) keys act as "
                  "Caps Lock. Off by default. Applies right away and stays across updates.",
            xalign=0,
        )
        sub.set_line_wrap(True)
        dg.style(sub, "demiarch-empty")
        texts.pack_start(sub, False, False, 0)
        row.pack_start(texts, True, True, 0)
        self.badge = Gtk.Label(label="")
        dg.style(self.badge, "demiarch-badge")
        row.pack_end(self.badge, False, False, 0)
        self.switch = Gtk.Switch()
        self.switch.set_valign(Gtk.Align.CENTER)
        self.switch.connect("state-set", self.on_switch)
        row.pack_end(self.switch, False, False, 0)
        card.pack_start(row, False, False, 0)

        self.reload()

    def reload(self):
        self.loading = True
        s = read_settings()
        self.switch.set_active(s["swap_caps_super"] == "on")
        self.badge.set_text(s["swap_caps_super"])
        self.loading = False

    def apply(self, value):
        res = run_script(["set", value])
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(
                msg.replace("keyboard.sh: ", "").replace("caps-super-swap: ", ""),
                                error=True)
        else:
            self.win.set_status("Swap Caps Lock and Super: %s (Hyprland reloaded)" % value)
        self.reload()

    def on_switch(self, _switch, state):
        if self.loading:
            return False
        self.apply("on" if state else "off")
        return False

    def on_reset(self, _btn=None):
        self.apply("off")
        if read_settings()["swap_caps_super"] == "off":
            self.win.set_status("Back to defaults (Swap Caps Lock and Super: off)")


def main(argv):
    if "--dump" in argv[1:]:
        print(json.dumps(read_settings(), indent=2))
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import Gtk
    except (ImportError, ValueError) as err:
        print(
            "keyboard-settings.py: GTK3 is not available (%s); use keyboard.sh instead" % err,
            file=sys.stderr,
        )
        return 1
    dg.init()
    app = KeyboardSettings(dg, Gtk)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
