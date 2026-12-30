#!/usr/bin/env python3
"""Keyboard settings: a native GTK3 window (demiArch #388).

Swap Caps Lock and Super (Windows) keys through keyboard.sh, which the command line also uses.
Num Lock (#589) is the default for starting the desktop and uses the Advanced store.

Mouse and touchpad (#501): pointer speed, acceleration profile, touchpad scroll speed, natural
scrolling, and tap to click. These read and write the same
~/.config/demiarch/hyprland-settings.json overrides as Settings -> Advanced (common-settings.py),
so a change in either place shows in both.

  keyboard-settings.py          the settings window
  keyboard-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "keyboard.sh")
NUMLOCK_KEY = "input:numlock_by_default"


def run_script(args):
    return subprocess.run(
        ["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30
    )


def _common_ui():
    if "common_settings_ui" in sys.modules:
        return sys.modules["common_settings_ui"]
    path = os.path.join(HERE, "common-settings.py")
    loader = importlib.machinery.SourceFileLoader("common_settings_ui", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["common_settings_ui"] = mod
    loader.exec_module(mod)
    return mod


def read_common():
    """Effective mouse and touchpad values from the Advanced store (#501)."""
    try:
        ui = _common_ui()
        store = ui.load_store(HERE)
        keys = [k for k, _l, _d, _c in ui.MOUSE_SETTINGS + ui.TOUCHPAD_SETTINGS]
        return store.read_settings(keys)
    except (ImportError, OSError, ValueError):
        return {}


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
    data["common"] = read_common()
    try:
        data["numlock"] = _common_ui().load_store(HERE).read_setting(NUMLOCK_KEY)
    except (ImportError, OSError, ValueError) as err:
        data["numlock"] = {"key": NUMLOCK_KEY, "error": str(err)}
    return data


class KeyboardSettings:
    def __init__(self, dg, Gtk, host=None):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow(
            "Keyboard",
            640,
            620,
            subtitle="Num Lock, Caps Lock and the Super (Windows) keys, mouse, and touchpad",
        )
        self.win.add_header_button("Reset to defaults", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        dg.style(card, "demiarch-card")
        box.pack_start(card, False, False, 0)

        ui = _common_ui()
        store = ui.load_store(HERE)

        class NumLockSection(ui.CommonSettingsSection):
            def refresh(self):
                super().refresh()
                info = self.rows.get(NUMLOCK_KEY)
                if info is None:
                    return
                try:
                    self.store.load_overrides()
                    readable = True
                except (OSError, ValueError) as err:
                    readable = False
                    self.on_status(f"Could not read the Num Lock setting: {err}", error=True)
                info["widget"].set_sensitive(readable)
                if not readable:
                    info["reset"].set_sensitive(False)

        self.numlock = NumLockSection(store, dg, Gtk, ui.KEYBOARD_SETTINGS, self.common_status)
        self.numlock.build(card)
        card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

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

        # Mouse and touchpad cards (#501). The keyboard card above ends with its switch, so
        # the Mouse card starts with the pointer speed control, and the Touchpad card starts
        # with its scroll speed control. The switches come last in the Touchpad card.
        self.mouse = self.common_card(
            box, ui, store, "Mouse",
            "Pointer speed and acceleration. These are the same settings as "
            "Settings -> Advanced.",
            ui.MOUSE_SETTINGS,
        )
        self.touchpad = self.common_card(
            box, ui, store, "Touchpad",
            "Touchpad scroll speed, scrolling direction, and tap to click. These are the "
            "same settings as Settings -> Advanced.",
            ui.TOUCHPAD_SETTINGS,
        )

        self.reload()

    def common_card(self, parent, ui, store, title_text, hint_text, specs):
        Gtk, dg = self.Gtk, self.dg
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        title = Gtk.Label(label=title_text, xalign=0)
        dg.style(title, "name")
        card.pack_start(title, False, False, 0)
        hint = Gtk.Label(label=hint_text, xalign=0)
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)
        section = ui.CommonSettingsSection(store, dg, Gtk, specs, self.common_status)
        section.build(card)
        return section

    def common_status(self, message, error=False):
        self.win.set_status(message, error=error)

    def reload(self):
        self.loading = True
        s = read_settings()
        self.switch.set_active(s["swap_caps_super"] == "on")
        self.badge.set_text(s["swap_caps_super"])
        self.numlock.refresh()
        self.mouse.refresh()
        self.touchpad.refresh()
        self.loading = False

    def apply(self, value):
        res = run_script(["set", value])
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(
                msg.replace("keyboard.sh: ", "").replace("caps-super-swap: ", ""),
                                error=True)
        else:
            self.win.set_status("Swap Caps Lock and Super: %s" % value)
        self.reload()

    def on_switch(self, _switch, state):
        if self.loading:
            return False
        self.apply("on" if state else "off")
        return False

    def on_reset(self, _btn=None):
        self.apply("off")
        errors = self.numlock.reset_all() + self.mouse.reset_all() + self.touchpad.reset_all()
        if errors:
            self.win.set_status("; ".join(errors), error=True)
        elif read_settings()["swap_caps_super"] == "off":
            self.win.set_status(
                "Back to defaults (Num Lock on at start, Swap Caps Lock and Super: off, "
                "mouse and touchpad)"
            )


def main(argv):
    if "--numlock-status" in argv[1:]:
        try:
            state = _common_ui().load_store(HERE).read_setting(NUMLOCK_KEY)
        except (OSError, ValueError) as err:
            print(f"keyboard.sh: {err}", file=sys.stderr)
            return 1
        if "--json" in argv[1:]:
            print(json.dumps(state, indent=2))
        else:
            value = "on" if state["value"] else "off"
            source = "saved choice" if state["modified"] else "default"
            print(f"Start with Num Lock on: {value} ({source})")
        return 0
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
