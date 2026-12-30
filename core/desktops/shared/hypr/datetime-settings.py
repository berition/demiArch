#!/usr/bin/env python3
"""Date & Time page of the combined Settings window (demiArch #663).

Sets the bar clock's hour format, seconds, date style and, under Advanced, a custom strftime
format for each card. Every change goes through "demiarch clock format set", which saves
~/.config/demiarch/clock.json and asks the running bar to reload. The preview uses the same
formatter as the bar and updates every second while the page is shown.

  datetime-settings.py --dump   print the current settings and preview as JSON (tests)
"""
import datetime
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clock_format as cf  # noqa: E402

HOUR_CHOICES = (("auto", "Automatic (24-hour)"), ("12", "12-hour"), ("24", "24-hour"))
DATE_CHOICES = (
    ("auto", "Automatic (Friday, December 25th, 2026)"),
    ("locale", "Locale (short, ordered by the system locale)"),
    ("long", "Long (Friday, December 25th, 2026)"),
    ("day_first", "Day first (Fri 25 Dec 2026)"),
    ("month_first", "Month first (Fri, Dec 25, 2026)"),
    ("iso", "ISO (Fri 2026-12-25)"),
)


def cli_path():
    override = os.environ.get("DEMIARCH_CLOCK_CLI")
    if override:
        return override
    # ~/.config/hypr -> the toolbox is not there; the repo checkout is found from the link.
    real = os.path.realpath(__file__)
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(real)))),
                        "tools", "clock")


def clock_command(args):
    res = subprocess.run(["bash", cli_path(), *args], capture_output=True,
                         text=True, timeout=15)
    if res.returncode != 0:
        lines = res.stderr.strip().splitlines() or res.stdout.strip().splitlines()
        raise RuntimeError((lines or ["could not change the clock format"])[-1]
                           .replace("clock: ", ""))
    return res.stdout


class DateTimeSettings:
    def __init__(self, dg, Gtk, host=None):
        from gi.repository import GLib
        self.dg, self.Gtk, self.GLib = dg, Gtk, GLib
        self.loading = True
        self.win = host if host is not None else dg.SettingsWindow("Date & Time", 720, 560)
        self.win.add_header_button("Reset to defaults", self.on_reset)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_border_width(4)
        scroll.add(outer)
        self.win.content.pack_start(scroll, True, True, 0)

        preview = self.card(outer, "Preview")
        row = Gtk.Box(spacing=8)
        row.set_halign(Gtk.Align.CENTER)
        self.preview_date = Gtk.Label()
        self.preview_time = Gtk.Label()
        for label, cls in ((self.preview_date, "demiarch-clock-date"),
                           (self.preview_time, "demiarch-clock-time")):
            dg.style(label, "demiarch-grad-card")
            dg.style(label, cls)
            row.pack_start(label, False, False, 0)
        preview.pack_start(row, False, False, 0)

        clock = self.card(outer, "Clock")
        self.hour = self.choice_row(clock, "Time format", "12-hour or 24-hour time.",
                                    HOUR_CHOICES, "hour")
        srow = Gtk.Box(spacing=10)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.pack_start(Gtk.Label(label="Show seconds", xalign=0), False, False, 0)
        srow.pack_start(texts, True, True, 0)
        self.seconds = Gtk.Switch()
        self.seconds.set_valign(Gtk.Align.CENTER)
        self.seconds.connect("notify::active", self.on_seconds)
        srow.pack_end(self.seconds, False, False, 0)
        clock.pack_start(srow, False, False, 0)
        self.date_style = self.choice_row(clock, "Date style", "How the date card is written.",
                                          DATE_CHOICES, "date_style")

        self.advanced = Gtk.Expander(label="Advanced")
        adv = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        adv.set_border_width(8)
        self.advanced.add(adv)
        outer.pack_start(self.advanced, False, False, 0)
        self.custom = {}
        for key, label in (("custom_date", "Custom date format"),
                           ("custom_time", "Custom time format")):
            crow = Gtk.Box(spacing=10)
            crow.pack_start(Gtk.Label(label=label, xalign=0), False, False, 0)
            entry = Gtk.Entry()
            entry.set_placeholder_text("strftime, e.g. %a %d %b")
            entry.set_max_length(cf.MAX_CUSTOM_LENGTH)
            entry.connect("changed", self.on_custom_changed)
            entry.connect("activate", self.on_custom, key)
            entry.connect("focus-out-event", self.on_custom_focus, key)
            crow.pack_end(entry, True, True, 0)
            adv.pack_start(crow, False, False, 0)
            self.custom[key] = entry
        hint = Gtk.Label(
            label="Leave empty to use the choices above. A custom format replaces that card.",
            xalign=0)
        dg.style(hint, "demiarch-empty")
        adv.pack_start(hint, False, False, 0)

        self.win.connect("destroy", self.on_destroy)
        self.reload()
        self.timer = GLib.timeout_add_seconds(1, self.update_preview)

    def card(self, parent, title_text):
        Gtk = self.Gtk
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dg.style(card, "demiarch-card")
        title = Gtk.Label(label=title_text, xalign=0)
        self.dg.style(title, "name")
        card.pack_start(title, False, False, 0)
        parent.pack_start(card, False, False, 0)
        return card

    def choice_row(self, card, label, desc, choices, key):
        Gtk = self.Gtk
        row = Gtk.Box(spacing=10)
        row.pack_start(Gtk.Label(label=label, xalign=0), True, True, 0)
        combo = Gtk.ComboBoxText()
        for value, text in choices:
            combo.append(value, text)
        combo.set_tooltip_text(desc)
        combo.connect("changed", self.on_choice, key)
        row.pack_end(combo, False, False, 0)
        card.pack_start(row, False, False, 0)
        return combo

    def status(self, text, error=False):
        try:
            self.win.set_status(text, error=error)
        except TypeError:
            self.win.set_status(text)

    def reload(self):
        self.loading = True
        self._locale = cf.locale_formats() if not hasattr(self, "_locale") else self._locale
        try:
            self.state = cf.load_settings()
            self.hour.set_active_id(self.state["hour"])
            self.date_style.set_active_id(self.state["date_style"])
            self.seconds.set_active(cf.seconds_on(self.state))
            for key, entry in self.custom.items():
                entry.set_text(self.state[key])
            if self.state["custom_date"] or self.state["custom_time"]:
                self.advanced.set_expanded(True)
        finally:
            self.loading = False
        self.update_preview()

    def apply(self, key, value):
        if self.loading:
            return
        try:
            clock_command(["format", "set", key, value])
        except (RuntimeError, OSError, subprocess.SubprocessError) as err:
            self.status(str(err), error=True)
            self.reload()
            return
        self.state = cf.load_settings()
        self.status("Saved")
        self.update_preview()

    def on_choice(self, combo, key):
        value = combo.get_active_id()
        if value is not None:
            self.apply(key, value)

    def on_seconds(self, switch, _pspec):
        self.apply("seconds", "on" if switch.get_active() else "off")

    def on_custom(self, entry, key):
        text = entry.get_text()
        try:
            cf.validate_custom(text)
        except cf.FormatError as err:
            self.status(str(err), error=True)
            return
        self.apply(key, text)

    def on_custom_changed(self, _entry):
        if not self.loading:
            self.update_preview()

    def on_custom_focus(self, entry, _event, key):
        if entry.get_text().strip() != self.state.get(key, ""):
            self.on_custom(entry, key)
        return False

    def on_reset(self, _button=None):
        try:
            clock_command(["format", "reset"])
        except (RuntimeError, OSError, subprocess.SubprocessError) as err:
            self.status(str(err), error=True)
            return
        self.reload()
        self.status("Reset to defaults")

    def update_preview(self):
        now = datetime.datetime.now()
        override = os.environ.get("DEMIARCH_CLOCK_NOW", "").strip()
        if override:
            try:
                now = datetime.datetime.fromisoformat(override)
            except ValueError:
                pass
        pending = dict(self.state)
        for key, entry in self.custom.items():
            try:
                pending[key] = cf.validate_custom(entry.get_text())
            except cf.FormatError:
                pass  # keep showing the saved value until the text is valid
        date_text, time_text = cf.format_bar_cards(now, pending, locale=lambda: self._locale)
        self.preview_date.set_label(date_text)
        self.preview_time.set_label(time_text)
        return True

    def on_destroy(self, *_args):
        if getattr(self, "timer", None):
            self.GLib.source_remove(self.timer)
            self.timer = None


def dump():
    settings = cf.load_settings()
    now = datetime.datetime.now()
    override = os.environ.get("DEMIARCH_CLOCK_NOW", "").strip()
    if override:
        now = datetime.datetime.fromisoformat(override)
    date_text, time_text = cf.format_bar_cards(now, settings)
    print(json.dumps({"settings": settings, "date": date_text, "time": time_text},
                     sort_keys=True))
    return 0


def main(argv):
    if argv[1:] == ["--dump"]:
        return dump()
    print("datetime-settings.py is a page of the Settings window; use --dump", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
