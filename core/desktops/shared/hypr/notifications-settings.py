#!/usr/bin/env python3
"""Notifications settings: a native GTK3 window (demiArch #326, #287).

Choose which screen edge or corner swaync notification popups appear in, view where the
control center opens, and send a live test notification. Every change goes through
notifications.sh so the window and the command line behave the same.

  notifications-settings.py          the settings window
  notifications-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "notifications.sh")

POSITIONS = (
    ("top-left", "Top left", "Top left corner", 0, 0),
    ("top-center", "Top center", "Centred at the top", 1, 0),
    ("top-right", "Top right", "Top right corner", 2, 0),
    ("bottom-left", "Bottom left", "Bottom left corner", 0, 1),
    ("bottom-center", "Bottom center", "Centred at the bottom", 1, 1),
    ("bottom-right", "Bottom right", "Bottom right corner (default)", 2, 1),
)
DEFAULT_POSITION = "bottom-right"
VALID_POSITIONS = {pos for pos, *_ in POSITIONS}


def run_script(args):
    return subprocess.run(
        ["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30
    )


def parse_status(output):
    data = {
        "position": DEFAULT_POSITION,
        "positionX": "right",
        "positionY": "bottom",
        "control_center": "right bottom",
    }
    for raw in (output or "").splitlines():
        line = raw.strip()
        if line.startswith("Notification position:"):
            val = line.split(":", 1)[1].strip()
            if val in VALID_POSITIONS:
                data["position"] = val
        elif line.startswith("positionX:"):
            data["positionX"] = line.split(":", 1)[1].strip() or data["positionX"]
        elif line.startswith("positionY:"):
            data["positionY"] = line.split(":", 1)[1].strip() or data["positionY"]
        elif line.startswith("Control center:"):
            data["control_center"] = line.split(":", 1)[1].strip() or data["control_center"]
    return data


def read_settings():
    res = run_script(["status"])
    data = parse_status(res.stdout)
    data["default"] = DEFAULT_POSITION
    data["positions"] = [
        {"id": pos, "label": label, "description": desc, "current": pos == data["position"]}
        for pos, label, desc, _col, _row in POSITIONS
    ]
    return data


class NotificationsSettings:
    def __init__(self, dg, Gtk, Pango, host=None):
        self.dg, self.Gtk, self.Pango = dg, Gtk, Pango
        self.loading = True
        self.current_position = DEFAULT_POSITION
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow(
            "Notifications",
            660,
            540,
            subtitle="Where notification popups appear on screen",
        )
        self.win.add_header_button("Send test", self.on_test, suggested=True)
        self.win.add_header_button("Reset to default", self.on_reset)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(box)
        self.win.content.pack_start(scroll, True, True, 0)

        # Popup position card with 2x3 screen layout grid
        pos_card = self.card(box)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Popup position", xalign=0)
        dg.style(title, "name")
        head.pack_start(title, True, True, 0)
        self.current_badge = Gtk.Label(label="")
        dg.style(self.current_badge, "demiarch-badge")
        head.pack_end(self.current_badge, False, False, 0)
        pos_card.pack_start(head, False, False, 0)

        hint = Gtk.Label(
            label="Pick the screen corner or edge where swaync notification popups appear. "
                  "Changes apply immediately to running notifications.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        pos_card.pack_start(hint, False, False, 0)

        grid = Gtk.Grid()
        grid.set_row_spacing(10)
        grid.set_column_spacing(10)
        grid.set_row_homogeneous(True)
        grid.set_column_homogeneous(True)
        grid.set_margin_top(6)

        self.position_buttons = {}
        self.position_badges = {}
        for pos, label, desc, col, row in POSITIONS:
            btn = Gtk.Button()
            btn.set_hexpand(True)
            btn.set_vexpand(True)
            dg.style(btn, "demiarch-card")

            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            inner.set_margin_top(6)
            inner.set_margin_bottom(6)
            inner.set_margin_start(6)
            inner.set_margin_end(6)

            top_row = Gtk.Box(spacing=6)
            lbl = Gtk.Label(label=label, xalign=0)
            lbl.set_line_wrap(True)
            dg.style(lbl, "name")
            top_row.pack_start(lbl, True, True, 0)
            badge = Gtk.Label(label="Current")
            dg.style(badge, "demiarch-badge")
            badge.set_no_show_all(True)
            top_row.pack_end(badge, False, False, 0)
            inner.pack_start(top_row, False, False, 0)

            sub = Gtk.Label(label=desc, xalign=0)
            sub.set_line_wrap(True)
            sub.set_max_width_chars(16)
            dg.style(sub, "demiarch-empty")
            inner.pack_start(sub, False, False, 0)

            btn.add(inner)
            btn.connect("clicked", self.on_pick, pos)
            grid.attach(btn, col, row, 1, 1)
            self.position_buttons[pos] = btn
            self.position_badges[pos] = badge

        pos_card.pack_start(grid, False, False, 0)

        # Control center info card
        info_card = self.card(box)
        info_head = Gtk.Box(spacing=8)
        info_title = Gtk.Label(label="Control center", xalign=0)
        dg.style(info_title, "name")
        info_head.pack_start(info_title, True, True, 0)
        self.cc_badge = Gtk.Label(label="")
        dg.style(self.cc_badge, "demiarch-badge")
        info_head.pack_end(self.cc_badge, False, False, 0)
        info_card.pack_start(info_head, False, False, 0)

        info_hint = Gtk.Label(
            label="The swaync notification center keeps its own anchored corner in the bar, "
                  "independent of where incoming popups appear.",
            xalign=0,
        )
        info_hint.set_line_wrap(True)
        dg.style(info_hint, "demiarch-empty")
        info_card.pack_start(info_hint, False, False, 0)

        self.reload()

    def card(self, parent):
        card = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=8)
        self.dg.style(card, "demiarch-card")
        parent.pack_start(card, False, False, 0)
        return card

    def reload(self):
        self.loading = True
        data = read_settings()
        pos = data["position"]
        self.current_position = pos
        self.current_badge.set_text(pos)
        self.cc_badge.set_text(data["control_center"])
        for item_pos, btn in self.position_buttons.items():
            ctx = btn.get_style_context()
            badge = self.position_badges[item_pos]
            if item_pos == pos:
                ctx.add_class("active")
                badge.show()
            else:
                ctx.remove_class("active")
                badge.hide()
        self.loading = False

    def apply_position(self, pos):
        res = run_script(["set", pos])
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("notifications.sh: ", ""), error=True)
        else:
            desc = next((d for p, _l, d, *_ in POSITIONS if p == pos), pos)
            self.win.set_status(f"Notification position set to {pos} ({desc})")
        self.reload()

    def on_pick(self, _btn, pos):
        if self.loading:
            return
        if pos == self.current_position:
            self.win.set_status(f"Notification position is already {pos}")
            return
        self.apply_position(pos)

    def on_test(self, _btn=None):
        if not shutil.which("notify-send"):
            self.win.set_status("notify-send is not installed", error=True)
            return
        desc = next((d for p, _l, d, *_ in POSITIONS if p == self.current_position), self.current_position)
        subprocess.Popen([
            "notify-send",
            "-a",
            "demiArch",
            "Notifications",
            f"Test notification at {self.current_position} ({desc})",
        ])
        self.win.set_status(f"Sent a test notification ({self.current_position})")

    def on_reset(self, _btn=None):
        if self.current_position == DEFAULT_POSITION:
            self.win.set_status(f"Already using default ({DEFAULT_POSITION})")
            return
        self.apply_position(DEFAULT_POSITION)


def main(argv):
    if "--dump" in argv[1:]:
        print(json.dumps(read_settings(), indent=2))
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import Gtk, Pango
    except (ImportError, ValueError) as err:
        print(
            f"notifications-settings.py: GTK3 is not available ({err}); use notifications.sh instead",
            file=sys.stderr,
        )
        return 1
    dg.init()
    app = NotificationsSettings(dg, Gtk, Pango)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
