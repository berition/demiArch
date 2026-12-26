#!/usr/bin/env python3
"""Windows settings: a native GTK3 window (demiArch #326, #274).

Configure per-mode window behavior for Floating and Tiling modes:
  - Title bars (hyprbars): which desktop modes display window title bars
  - Focus on hover (Hyprland input:follow_mouse): which desktop modes focus on pointer hover
  - Follow dragged window (demiarch-bar follow_dragged_window): whether dragging a taskbar
    window card to another workspace switches to that workspace (#339)

Every change goes through windows.sh so the window and the command line behave the same.

  windows-settings.py          the settings window
  windows-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "windows.sh")

TITLE_BAR_CHOICES = (
    ("floating", "Floating only", "Floating mode only (default)"),
    ("tiling", "Tiling only", "Tiling mode only"),
    ("both", "Both modes", "Both Floating and Tiling modes"),
    ("never", "Never", "Never show title bars"),
)

FOCUS_CHOICES = (
    ("tiling", "Tiling only", "Hover-focus in Tiling mode, click-to-focus in Floating mode (default)"),
    ("floating", "Floating only", "Hover-focus in Floating mode, click-to-focus in Tiling mode"),
    ("both", "Both modes", "Hover-focus in both Floating and Tiling modes"),
    ("never", "Never", "Click-to-focus in both Floating and Tiling modes"),
)

FOLLOW_CHOICES = (
    ("never", "Never", "Stay on the current workspace when dragging a window away (default)"),
    ("empty", "When workspace is left empty", "Follow only when the workspace is left empty"),
    ("always", "Always", "Always switch to the destination workspace when dragging a window"),
)

DEFAULTS = {
    "title-bars": "floating",
    "focus-on-hover": "tiling",
    "follow-dragged-window": "never",
}
VALID_VALUES = {"floating", "tiling", "both", "never"}
FOLLOW_VALUES = {"never", "empty", "always"}
SETTING_LABELS = {
    "title-bars": "Title bars",
    "focus-on-hover": "Focus on hover",
    "follow-dragged-window": "Follow dragged window",
}
STATE_KEYS = {
    "title-bars": "title_bars",
    "focus-on-hover": "focus_on_hover",
    "follow-dragged-window": "follow_dragged_window",
}


def run_script(args):
    return subprocess.run(
        ["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30
    )


def parse_status(output):
    data = {
        "title_bars": DEFAULTS["title-bars"],
        "focus_on_hover": DEFAULTS["focus-on-hover"],
        "follow_dragged_window": DEFAULTS["follow-dragged-window"],
        "mode": "floating",
        "follow_mouse": 2,
    }
    for raw in (output or "").splitlines():
        line = raw.strip()
        if line.startswith("Title bars:"):
            val = line.split(":", 1)[1].strip()
            if val in VALID_VALUES:
                data["title_bars"] = val
        elif line.startswith("Focus on hover:"):
            val = line.split(":", 1)[1].strip()
            if val in VALID_VALUES:
                data["focus_on_hover"] = val
        elif line.startswith("Follow dragged window:"):
            val = line.split(":", 1)[1].strip()
            if val in FOLLOW_VALUES:
                data["follow_dragged_window"] = val
        elif line.startswith("Mode:"):
            val = line.split(":", 1)[1].strip()
            if val in ("floating", "tiling"):
                data["mode"] = val
        elif line.startswith("follow_mouse:"):
            val = line.split(":", 1)[1].strip()
            if val.isdigit():
                data["follow_mouse"] = int(val)
    data["title_bars_active"] = data["title_bars"] in ("both", data["mode"])
    data["focus_on_hover_active"] = data["focus_on_hover"] in ("both", data["mode"])
    return data


def read_settings():
    res = run_script(["status"])
    data = parse_status(res.stdout)
    data["defaults"] = dict(DEFAULTS)
    return data


class WindowsSettings:
    def __init__(self, dg, Gtk):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        self.state = {}
        self.win = dg.SettingsWindow(
            "Windows",
            700,
            720,
            subtitle="Title bars, focus behavior, and workspace follow for dragged taskbar windows",
        )
        self.win.add_header_button("Reset to defaults", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        # Current session summary card
        summary = self.card(box)
        s_head = Gtk.Box(spacing=8)
        s_title = Gtk.Label(label="Current desktop mode", xalign=0)
        dg.style(s_title, "name")
        s_head.pack_start(s_title, True, True, 0)
        self.mode_badge = Gtk.Label(label="")
        dg.style(self.mode_badge, "demiarch-badge")
        s_head.pack_end(self.mode_badge, False, False, 0)
        summary.pack_start(s_head, False, False, 0)

        self.summary_label = Gtk.Label(label="", xalign=0)
        self.summary_label.set_line_wrap(True)
        dg.style(self.summary_label, "demiarch-empty")
        summary.pack_start(self.summary_label, False, False, 0)

        # Title bars card
        self.tb_badge, self.tb_radios, self.tb_rows = self.choice_section(
            box,
            "title-bars",
            "Title bars",
            "Choose which desktop modes show hyprbars window title bars.",
            TITLE_BAR_CHOICES,
        )

        # Focus on hover card
        self.fh_badge, self.fh_radios, self.fh_rows = self.choice_section(
            box,
            "focus-on-hover",
            "Focus on hover",
            "Choose which desktop modes focus a window when the pointer moves over it.",
            FOCUS_CHOICES,
        )

        # Follow dragged window card (#339)
        self.fd_badge, self.fd_radios, self.fd_rows = self.choice_section(
            box,
            "follow-dragged-window",
            "Follow dragged window",
            "Choose whether dragging a taskbar window card to another workspace switches to it.",
            FOLLOW_CHOICES,
        )

        self.reload()

    def card(self, parent):
        card = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=8)
        self.dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        return card

    def choice_section(self, parent, setting, title_text, subtitle_text, choices):
        Gtk, dg = self.Gtk, self.dg
        card = self.card(parent)

        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label=title_text, xalign=0)
        dg.style(title, "name")
        head.pack_start(title, True, True, 0)
        badge = Gtk.Label(label="")
        dg.style(badge, "demiarch-badge")
        head.pack_end(badge, False, False, 0)
        card.pack_start(head, False, False, 0)

        hint = Gtk.Label(label=subtitle_text, xalign=0)
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)

        grid = Gtk.Grid()
        grid.set_row_spacing(8)
        grid.set_column_spacing(8)
        grid.set_row_homogeneous(True)
        grid.set_column_homogeneous(True)
        grid.set_margin_top(4)

        radios = {}
        rows = {}
        group = None
        for idx, (val, label, desc) in enumerate(choices):
            row_btn = Gtk.Button()
            row_btn.set_hexpand(True)
            row_btn.set_vexpand(True)
            dg.style(row_btn, "demiarch-card")
            row_box = Gtk.Box(spacing=10)
            row_box.set_margin_top(2)
            row_box.set_margin_bottom(2)

            radio = Gtk.RadioButton.new_from_widget(group)
            if group is None:
                group = radio
            radio.set_valign(Gtk.Align.START)
            radio.set_margin_top(2)
            radio.set_can_focus(False)
            row_box.pack_start(radio, False, False, 0)

            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl = Gtk.Label(label=label, xalign=0)
            dg.style(lbl, "name")
            texts.pack_start(lbl, False, False, 0)
            sub = Gtk.Label(label=desc, xalign=0)
            sub.set_line_wrap(True)
            sub.set_max_width_chars(28)
            dg.style(sub, "demiarch-empty")
            texts.pack_start(sub, False, False, 0)
            row_box.pack_start(texts, True, True, 0)

            row_btn.add(row_box)
            row_btn.connect("clicked", self.on_pick, setting, val)
            radio.connect("toggled", self.on_radio_toggled, setting, val)
            grid.attach(row_btn, idx % 2, idx // 2, 1, 1)
            radios[val] = radio
            rows[val] = row_btn

        card.pack_start(grid, False, False, 0)

        return badge, radios, rows

    def reload(self):
        self.loading = True
        s = read_settings()
        self.state = s

        mode_name = "Floating" if s["mode"] == "floating" else "Tiling"
        self.mode_badge.set_text(mode_name)
        tb_now = "shown" if s["title_bars_active"] else "hidden"
        focus_now = (
            "hover-focus (follow_mouse 1)"
            if s["follow_mouse"] == 1
            else "click-to-focus (follow_mouse 2)"
        )
        self.summary_label.set_text(
            f"In {mode_name} mode right now: title bars are {tb_now}, "
            f"window focus uses {focus_now}."
        )

        self.tb_badge.set_text(s["title_bars"])
        for val, radio in self.tb_radios.items():
            active = val == s["title_bars"]
            radio.set_active(active)
            ctx = self.tb_rows[val].get_style_context()
            if active:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")

        self.fh_badge.set_text(s["focus_on_hover"])
        for val, radio in self.fh_radios.items():
            active = val == s["focus_on_hover"]
            radio.set_active(active)
            ctx = self.fh_rows[val].get_style_context()
            if active:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")

        self.fd_badge.set_text(s["follow_dragged_window"])
        for val, radio in self.fd_radios.items():
            active = val == s["follow_dragged_window"]
            radio.set_active(active)
            ctx = self.fd_rows[val].get_style_context()
            if active:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")

        self.loading = False

    def apply(self, setting, value):
        res = run_script(["set", setting, value])
        label = SETTING_LABELS.get(setting, setting)
        applied = "demiarch-bar reloaded" if setting == "follow-dragged-window" else "Hyprland reloaded"
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("windows.sh: ", ""), error=True)
        else:
            self.win.set_status(f"{label} set to {value} ({applied})")
        self.reload()

    def on_pick(self, _btn, setting, value):
        if self.loading:
            return
        cur = self.state.get(STATE_KEYS.get(setting, setting))
        if cur == value:
            label = SETTING_LABELS.get(setting, setting)
            self.win.set_status(f"{label} is already set to {value}")
            return
        self.apply(setting, value)

    def on_radio_toggled(self, radio, setting, value):
        if self.loading or not radio.get_active():
            return
        self.on_pick(radio, setting, value)

    def on_reset(self, _btn=None):
        errors = []
        for setting, default_val in DEFAULTS.items():
            res = run_script(["set", setting, default_val])
            if res.returncode != 0:
                msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
                errors.append(msg.replace("windows.sh: ", ""))
        if errors:
            self.win.set_status("; ".join(errors), error=True)
        else:
            self.win.set_status(
                "Back to defaults (Title bars: floating, Focus on hover: tiling, "
                "Follow dragged window: never)"
            )
        self.reload()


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
            f"windows-settings.py: GTK3 is not available ({err}); use windows.sh instead",
            file=sys.stderr,
        )
        return 1
    dg.init()
    app = WindowsSettings(dg, Gtk)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
