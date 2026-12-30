#!/usr/bin/env python3
"""Screensaver settings: a native GTK3 window (demiArch #157).

Turn the screensaver on or off, set the idle time before it starts, choose which effects
play (or the random mix), use custom ASCII art instead of the demiArch logo (or switch back),
preview it, optionally turn the screen off a while after it starts, optionally lock when
it starts (off by default), and choose whether moving the mouse ends it (on by default).

Every change goes through screensaver.sh, so the window and the command line behave the same.

  screensaver-settings.py          the settings window
  screensaver-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "screensaver.sh")

UNITS = (("seconds", 1), ("minutes", 60), ("hours", 3600))


def run_script(args):
    return subprocess.run(["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30)


def read_settings():
    """The settings as {key: value}, values as screensaver.sh get prints them."""
    out = {}
    for key in ("enabled", "timeout", "effects", "art", "screen-off", "lock", "mouse-dismiss", "mode"):
        res = run_script(["get", key])
        out[key] = res.stdout.strip()
    return out


def effect_names():
    return run_script(["effects", "--list"]).stdout.split()


def split_seconds(seconds):
    """(amount, unit) that shows SECONDS without a fraction where possible."""
    seconds = int(seconds)
    if seconds % 3600 == 0:
        return seconds // 3600, "hours"
    if seconds % 60 == 0:
        return seconds // 60, "minutes"
    return seconds, "seconds"


def to_seconds(amount, unit):
    factor = dict(UNITS).get(unit, 60)
    return int(round(float(amount) * factor))


class ScreensaverSettings:
    def __init__(self, dg, Gtk, host=None):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow("Screensaver", 620, 640,
                                     subtitle="What happens when the computer is left alone")
        self.win.add_header_button("Preview", self.on_preview, suggested=True)
        self.win.add_header_button("Reset to defaults", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        # On / off and idle time
        card = self.card(box)
        self.enabled = self.switch_row(card, "Screensaver", "Show the screensaver when the computer is idle",
                                       self.on_enabled)
        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label="Start after", xalign=0), True, True, 0)
        self.timeout_amount = Gtk.SpinButton.new_with_range(1, 86400, 1)
        self.timeout_amount.set_digits(0)
        self.timeout_unit = self.unit_combo()
        row.pack_start(self.timeout_amount, False, False, 0)
        row.pack_start(self.timeout_unit, False, False, 0)
        card.pack_start(row, False, False, 0)
        self.timeout_amount.connect("value-changed", self.on_timeout)
        self.timeout_unit.connect("changed", self.on_timeout)

        row = Gtk.Box(spacing=8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(Gtk.Label(label="Mode", xalign=0), False, False, 0)
        mode_hint = Gtk.Label(
            label="Wallpaper slideshow shows the pictures in rotation, changing every 10 seconds. "
                  "With no pictures, the animated logo or ASCII art is shown.",
            xalign=0)
        mode_hint.set_line_wrap(True)
        self.dg.style(mode_hint, "demiarch-empty")
        texts.pack_start(mode_hint, False, False, 0)
        row.pack_start(texts, True, True, 0)
        self.mode = Gtk.ComboBoxText()
        self.mode.set_valign(Gtk.Align.CENTER)
        self.mode.append("logo", "Animated logo / ASCII art")
        self.mode.append("slideshow", "Wallpaper slideshow")
        self.mode.connect("changed", self.on_mode)
        row.pack_end(self.mode, False, False, 0)
        card.pack_start(row, False, False, 0)

        # Effects
        card = self.card(box)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Effects", xalign=0)
        head.pack_start(title, True, True, 0)
        self.random = Gtk.CheckButton(label="Random mix")
        self.random.connect("toggled", self.on_random)
        head.pack_end(self.random, False, False, 0)
        card.pack_start(head, False, False, 0)
        hint = Gtk.Label(label="Or pick the effects to play. With several picked, each is chosen at random.",
                         xalign=0)
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(4)
        flow.set_min_children_per_line(3)
        self.effect_checks = {}
        for name in effect_names():
            check = Gtk.CheckButton(label=name)
            check.connect("toggled", self.on_effect)
            self.effect_checks[name] = check
            flow.add(check)
        card.pack_start(flow, False, False, 0)

        # Art
        card = self.card(box)
        row = Gtk.Box(spacing=8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(Gtk.Label(label="Picture", xalign=0), False, False, 0)
        self.art_label = Gtk.Label(label="", xalign=0)
        self.art_label.set_ellipsize(3)
        dg.style(self.art_label, "demiarch-empty")
        texts.pack_start(self.art_label, False, False, 0)
        row.pack_start(texts, True, True, 0)
        choose = Gtk.Button(label="Choose ASCII art…")
        choose.connect("clicked", self.on_choose_art)
        self.logo_button = Gtk.Button(label="Use demiArch logo")
        self.logo_button.connect("clicked", self.on_logo)
        row.pack_start(choose, False, False, 0)
        row.pack_start(self.logo_button, False, False, 0)
        card.pack_start(row, False, False, 0)

        # Screen off and lock
        card = self.card(box)
        self.screen_off = self.switch_row(card, "Turn the screen off",
                                          "After the screensaver has run for a while", self.on_screen_off)
        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label="Turn off after", xalign=0), True, True, 0)
        self.off_amount = Gtk.SpinButton.new_with_range(1, 86400, 1)
        self.off_unit = self.unit_combo()
        row.pack_start(self.off_amount, False, False, 0)
        row.pack_start(self.off_unit, False, False, 0)
        card.pack_start(row, False, False, 0)
        self.off_amount.connect("value-changed", self.on_off_time)
        self.off_unit.connect("changed", self.on_off_time)

        card = self.card(box)
        self.lock = self.switch_row(card, "Lock when the screensaver starts",
                                    "Off by default: idle does not lock", self.on_lock)

        card = self.card(box)
        self.mouse_dismiss = self.switch_row(card, "End on mouse movement",
                                             "Moving the mouse ends the screensaver (on by default)",
                                             self.on_mouse_dismiss)

        self.reload()

    # ------------------------------------------------------------------ widgets
    def card(self, parent):
        card = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=6)
        self.dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        return card

    def switch_row(self, card, title, subtitle, handler):
        row = self.Gtk.Box(spacing=8)
        texts = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL)
        texts.pack_start(self.Gtk.Label(label=title, xalign=0), False, False, 0)
        sub = self.Gtk.Label(label=subtitle, xalign=0)
        self.dg.style(sub, "demiarch-empty")
        texts.pack_start(sub, False, False, 0)
        row.pack_start(texts, True, True, 0)
        switch = self.Gtk.Switch()
        switch.set_valign(self.Gtk.Align.CENTER)
        switch.connect("state-set", handler)
        row.pack_end(switch, False, False, 0)
        card.pack_start(row, False, False, 0)
        return switch

    def unit_combo(self):
        combo = self.Gtk.ComboBoxText()
        for name, _ in UNITS:
            combo.append(name, name)
        combo.set_active_id("minutes")
        return combo

    # ------------------------------------------------------------------ state
    def reload(self):
        self.loading = True
        s = read_settings()
        self.enabled.set_active(s["enabled"] == "on")
        self.mode.set_active_id(s["mode"])
        amount, unit = split_seconds(s["timeout"] or 300)
        self.timeout_amount.set_value(amount)
        self.timeout_unit.set_active_id(unit)
        effects = s["effects"]
        self.random.set_active(effects == "random")
        chosen = set() if effects == "random" else set(effects.split())
        for name, check in self.effect_checks.items():
            check.set_active(name in chosen)
        art = s["art"]
        self.art_label.set_text("demiArch logo" if art == "logo" else f"Custom ASCII art ({art})")
        self.logo_button.set_sensitive(art != "logo")
        off = s["screen-off"]
        self.screen_off.set_active(off != "off")
        amount, unit = split_seconds(off if off != "off" else 600)
        self.off_amount.set_value(amount)
        self.off_unit.set_active_id(unit)
        self.off_amount.set_sensitive(off != "off")
        self.off_unit.set_sensitive(off != "off")
        self.lock.set_active(s["lock"] == "on")
        self.mouse_dismiss.set_active(s["mouse-dismiss"] == "on")
        self.loading = False

    def apply(self, args, ok_text):
        res = run_script(args)
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("screensaver.sh: ", ""), error=True)
        else:
            self.win.set_status(ok_text)
        self.reload()
        return res.returncode == 0

    # ------------------------------------------------------------------ actions
    def on_enabled(self, _s, state):
        if not self.loading:
            self.apply(["enable" if state else "disable"],
                       "Screensaver on" if state else "Screensaver off")
        return False

    def on_mode(self, combo):
        if self.loading:
            return
        mode = combo.get_active_id()
        if mode in ("logo", "slideshow"):
            self.apply(["mode", mode],
                       "Wallpaper slideshow" if mode == "slideshow" else "Animated logo or ASCII art")

    def on_timeout(self, _w):
        if self.loading:
            return
        secs = to_seconds(self.timeout_amount.get_value(), self.timeout_unit.get_active_id())
        self.apply(["timeout", f"{secs}s"], f"Starts after {secs} seconds of idle time")

    def on_random(self, _c):
        if self.loading:
            return
        if self.random.get_active():
            self.apply(["effects", "random"], "Random mix of effects")
        elif not any(c.get_active() for c in self.effect_checks.values()):
            self.win.set_status("Pick one or more effects below")
            self.reload()

    def on_effect(self, _c):
        if self.loading:
            return
        chosen = [n for n, c in self.effect_checks.items() if c.get_active()]
        if not chosen:
            self.apply(["effects", "random"], "Random mix of effects")
        else:
            self.apply(["effects", *chosen], "Effects: " + ", ".join(chosen))

    def on_choose_art(self, _b):
        Gtk = self.Gtk
        dlg = Gtk.FileChooserDialog(title="Choose ASCII art", transient_for=getattr(self.win, "window", self.win),
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Use", Gtk.ResponseType.ACCEPT)
        flt = Gtk.FileFilter()
        flt.set_name("Text files")
        flt.add_pattern("*.txt")
        flt.add_pattern("*.asc")
        flt.add_pattern("*.ascii")
        dlg.add_filter(flt)
        allt = Gtk.FileFilter()
        allt.set_name("All files")
        allt.add_pattern("*")
        dlg.add_filter(allt)
        path = dlg.get_filename() if dlg.run() == Gtk.ResponseType.ACCEPT else None
        dlg.destroy()
        if path:
            self.apply(["art", path], f"Using {os.path.basename(path)}")

    def on_logo(self, _b):
        self.apply(["art", "logo"], "Using the demiArch logo")

    def on_screen_off(self, _s, state):
        if not self.loading:
            if state:
                secs = to_seconds(self.off_amount.get_value(), self.off_unit.get_active_id())
                self.apply(["screen-off", f"{secs}s"], f"Screen turns off {secs} seconds after the screensaver starts")
            else:
                self.apply(["screen-off", "off"], "Screen stays on")
        return False

    def on_off_time(self, _w):
        if self.loading or not self.screen_off.get_active():
            return
        secs = to_seconds(self.off_amount.get_value(), self.off_unit.get_active_id())
        self.apply(["screen-off", f"{secs}s"], f"Screen turns off {secs} seconds after the screensaver starts")

    def on_lock(self, _s, state):
        if not self.loading:
            self.apply(["lock", "on" if state else "off"],
                       "Locks when the screensaver starts" if state else "Does not lock on idle")
        return False

    def on_mouse_dismiss(self, _s, state):
        if not self.loading:
            self.apply(["mouse-dismiss", "on" if state else "off"],
                       "Moving the mouse ends the screensaver" if state
                       else "Moving the mouse does not end the screensaver")
        return False

    def on_preview(self, _b=None):
        subprocess.Popen(["bash", SCRIPT, "preview"])
        self.win.set_status("Preview started. Press any key or move the mouse to end it.")

    def on_reset(self, _b=None):
        self.apply(["reset"], "Back to the defaults")


def main(argv):
    if "--dump" in argv[1:]:
        data = read_settings()
        data["effect-names"] = effect_names()
        print(json.dumps(data, indent=2))
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import Gtk
    except (ImportError, ValueError) as err:
        print(f"screensaver-settings.py: GTK3 is not available ({err}); use screensaver.sh instead",
              file=sys.stderr)
        return 1
    dg.init()
    app = ScreensaverSettings(dg, Gtk)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
