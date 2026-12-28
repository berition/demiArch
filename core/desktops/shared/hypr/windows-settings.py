#!/usr/bin/env python3
"""Windows settings: a native GTK3 window (demiArch #326, #274).

Configure per-mode window behavior for Floating and Tiling modes:
  - Title bars (hyprbars): which desktop modes display window title bars
  - Focus on hover (Hyprland input:follow_mouse): which desktop modes focus on pointer hover
  - Follow dragged window (demiarch-bar follow_dragged_window): whether dragging a taskbar
    window card to another workspace switches to that workspace (#339)
  - Tiling layout (#386): dwindle (default), master, scrolling, or monocle, and every layout
    option Hyprland 0.57.2 offers for them (tiling-layout.py)
  - Borders and spacing (#501): border size, corner rounding, gaps, animations, and wobbly
    windows. These read and write the same ~/.config/demiarch/hyprland-settings.json overrides
    as Settings -> Advanced (common-settings.py), so a change in either place shows in both.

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
LAYOUT_SCRIPT = os.path.join(HERE, "tiling-layout.py")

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


def _common_ui():
    import importlib.machinery
    import importlib.util

    if "common_settings_ui" in sys.modules:
        return sys.modules["common_settings_ui"]
    path = os.path.join(HERE, "common-settings.py")
    loader = importlib.machinery.SourceFileLoader("common_settings_ui", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["common_settings_ui"] = mod
    loader.exec_module(mod)
    return mod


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
    data["layout"] = read_layout()
    data["common"] = read_common()
    return data


def read_common():
    """Effective borders/spacing values from the Advanced store (#501)."""
    try:
        ui = _common_ui()
        store = ui.load_store(HERE)
        return store.read_settings([key for key, _l, _d, _c in ui.WINDOWS_SETTINGS])
    except (ImportError, OSError, ValueError):
        return {}


def run_layout(args):
    return subprocess.run(
        [sys.executable, LAYOUT_SCRIPT, *args], capture_output=True, text=True, timeout=30
    )


def read_layout():
    try:
        res = run_layout(["dump"])
        return json.loads(res.stdout)
    except (OSError, ValueError):
        return {"layout": "dwindle", "layouts": ["dwindle", "master", "scrolling", "monocle"],
                "layout_descriptions": {}, "default_layout": "dwindle", "options": []}


class WindowsSettings:
    def __init__(self, dg, Gtk):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        self.state = {}
        self.win = dg.SettingsWindow(
            "Windows",
            700,
            720,
            subtitle="Title bars, focus behavior, workspace follow, and the tiling layout",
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

        # Reduced Effects / Low-Power card (#531). It sits between "Follow dragged window",
        # which ends in radio buttons, and "Borders and spacing", which starts with number
        # controls, and its switch is in the header row, so no two neighboring cards have
        # switches or radios on their facing edges.
        self.build_reduced_effects_card(box)

        # Borders and spacing card (#501). It starts with number controls and ends with the
        # Animations and Wobbly windows switches; the Tiling layout card below starts with a
        # drop-down, so no two switches sit at the facing edges of neighboring cards.
        self.build_common_card(box)

        # Tiling layout card (#386). It starts with a drop-down, not the radio grid the card
        # above ends with, so controls from the two cards do not look grouped together.
        self.build_layout_card(box)

        self.reload()

    def build_reduced_effects_card(self, parent):
        Gtk, dg = self.Gtk, self.dg
        card = self.card(parent)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Reduced Effects / Low-Power", xalign=0)
        dg.style(title, "name")
        head.pack_start(title, True, True, 0)
        self.reduced_switch = Gtk.Switch()
        self.reduced_switch.set_valign(Gtk.Align.CENTER)
        self.reduced_switch.set_tooltip_text("Turn Reduced Effects / Low-Power on or off")
        self.reduced_switch.connect("state-set", self.on_reduced_effects)
        head.pack_end(self.reduced_switch, False, False, 0)
        card.pack_start(head, False, False, 0)

        hint = Gtk.Label(
            label="For low-power integrated graphics. Turns off blur, shadows, wobbly windows, "
                  "animations, the rotating border gradient, and the bar's border rotation "
                  "together. Your own settings are kept and come back when this is turned off.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)

    def reduced_store(self):
        return _common_ui().load_store(HERE)

    def on_reduced_effects(self, _widget, state):
        if self.loading:
            return False
        try:
            store = self.reduced_store()
            _enabled, changed, reloaded = store.set_reduced_effects(bool(state))
        except (ImportError, ValueError, OSError) as err:
            self.win.set_status(str(err), error=True)
            self.reload()
            return False
        if changed:
            applied = "Hyprland reloaded" if reloaded else "applies on the next Hyprland reload"
            self.win.set_status(
                "Reduced Effects / Low-Power " + ("on" if state else "off") + f" ({applied})"
            )
        self.reload()
        return False

    def refresh_reduced_effects(self):
        try:
            enabled = self.reduced_store().reduced_effects_enabled()
        except (ImportError, OSError, ValueError):
            enabled = False
        self.reduced_switch.set_active(bool(enabled))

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

    def build_common_card(self, parent):
        Gtk, dg = self.Gtk, self.dg
        ui = _common_ui()

        card = self.card(parent)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Borders and spacing", xalign=0)
        dg.style(title, "name")
        head.pack_start(title, True, True, 0)
        card.pack_start(head, False, False, 0)

        hint = Gtk.Label(
            label="Window borders, corner rounding, gaps, animations, and wobbly windows. "
                  "These are the same settings as Settings -> Advanced, and changes apply "
                  "right away.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)

        store = ui.load_store(HERE)
        self.common = ui.CommonSettingsSection(
            store, dg, Gtk, ui.WINDOWS_SETTINGS, self.common_status
        )
        self.common.build(card)

    def common_status(self, message, error=False):
        self.win.set_status(message, error=error)

    def build_layout_card(self, parent):
        Gtk, dg = self.Gtk, self.dg
        card = self.card(parent)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label="Tiling layout", xalign=0)
        dg.style(title, "name")
        head.pack_start(title, True, True, 0)
        self.layout_badge = Gtk.Label(label="")
        dg.style(self.layout_badge, "demiarch-badge")
        head.pack_end(self.layout_badge, False, False, 0)
        card.pack_start(head, False, False, 0)

        hint = Gtk.Label(
            label="Choose how tiled windows are arranged, and adjust the options of each layout. "
                  "Changes apply right away and stay across updates.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        dg.style(hint, "demiarch-empty")
        card.pack_start(hint, False, False, 0)

        row = Gtk.Box(spacing=10)
        row.set_margin_top(4)
        lbl = Gtk.Label(label="Layout", xalign=0)
        dg.style(lbl, "name")
        row.pack_start(lbl, True, True, 0)
        self.layout_combo = Gtk.ComboBoxText()
        data = read_layout()
        for name in data.get("layouts", []):
            self.layout_combo.append(name, name)
        self.layout_combo.connect("changed", self.on_layout_changed)
        row.pack_end(self.layout_combo, False, False, 0)
        card.pack_start(row, False, False, 0)

        self.layout_desc = Gtk.Label(label="", xalign=0)
        dg.style(self.layout_desc, "demiarch-empty")
        card.pack_start(self.layout_desc, False, False, 0)

        shared = Gtk.Label(label="All layouts", xalign=0)
        dg.style(shared, "name")
        shared.set_margin_top(6)
        card.pack_start(shared, False, False, 0)
        self.shared_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.pack_start(self.shared_box, False, False, 0)

        self.layout_options_title = Gtk.Label(label="", xalign=0)
        dg.style(self.layout_options_title, "name")
        self.layout_options_title.set_margin_top(6)
        card.pack_start(self.layout_options_title, False, False, 0)
        self.options_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.pack_start(self.options_box, False, False, 0)
        self.option_widgets = {}

    def option_row(self, option):
        Gtk, dg = self.Gtk, self.dg
        row = Gtk.Box(spacing=10)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name = Gtk.Label(label=option["label"], xalign=0)
        dg.style(name, "name")
        texts.pack_start(name, False, False, 0)
        sub = Gtk.Label(label=f"{option['key']}: {option['desc']}", xalign=0)
        sub.set_line_wrap(True)
        dg.style(sub, "demiarch-empty")
        texts.pack_start(sub, False, False, 0)
        row.pack_start(texts, True, True, 0)

        kind = option["kind"]
        key = option["key"]
        if kind == "bool":
            widget = Gtk.Switch()
            widget.set_valign(Gtk.Align.CENTER)
            widget.connect("state-set", self.on_switch, key)
        elif kind == "enum":
            widget = Gtk.ComboBoxText()
            for choice in option["choices"]:
                widget.append(choice, choice)
            widget.connect("changed", self.on_enum, key)
        else:
            widget = Gtk.Entry()
            widget.set_width_chars(18)
            widget.connect("activate", self.on_entry, key)
            widget.connect("focus-out-event", self.on_entry_focus, key)
        row.pack_end(widget, False, False, 0)
        self.option_widgets[key] = (kind, widget)
        return row

    def fill_options(self, data):
        with self.dg.preserve_scroll(self.dg.scrolled_ancestor(self.options_box)):
            layout = data["layout"]
            for box in (self.shared_box, self.options_box):
                for child in box.get_children():
                    box.remove(child)
            self.option_widgets = {}
            count = 0
            for option in data["options"]:
                if option["group"] == "layout":
                    self.shared_box.pack_start(self.option_row(option), False, False, 0)
                elif option["group"] == layout:
                    self.options_box.pack_start(self.option_row(option), False, False, 0)
                    count += 1
            title = f"{layout} options"
            if count == 0:
                title = f"{layout} has no layout options"
            self.layout_options_title.set_text(title)
            self.shared_box.show_all()
            self.options_box.show_all()

    def show_option_values(self, data):
        for option in data["options"]:
            entry = self.option_widgets.get(option["key"])
            if entry is None:
                continue
            kind, widget = entry
            value = option["value"]
            if kind == "bool":
                widget.set_active(value == "true")
            elif kind == "enum":
                widget.set_active_id(value)
            else:
                widget.set_text(value)

    def save_option(self, key, value):
        res = run_script(["layout", "set", key, value])
        if res.returncode != 0:
            msg = (res.stderr.strip().splitlines() or ["could not save"])[-1]
            self.win.set_status(msg.replace("tiling-layout: ", ""), error=True)
        else:
            self.win.set_status(f"{key} set to {value.strip()} (Hyprland reloaded)")
        self.reload()

    def on_layout_changed(self, combo):
        if self.loading:
            return
        value = combo.get_active_id()
        if not value or value == self.state.get("layout", {}).get("layout"):
            return
        self.save_option("layout", value)

    def on_switch(self, _switch, state, key):
        if self.loading:
            return False
        self.save_option(key, "true" if state else "false")
        return False

    def on_enum(self, combo, key):
        if self.loading:
            return
        value = combo.get_active_id()
        if value:
            self.save_option(key, value)

    def on_entry(self, entry, key):
        if self.loading:
            return
        self.save_option(key, entry.get_text())

    def on_entry_focus(self, entry, _event, key):
        if not self.loading and entry.get_text().strip() != self.option_value(key):
            self.save_option(key, entry.get_text())
        return False

    def option_value(self, key):
        for option in self.state.get("layout", {}).get("options", []):
            if option["key"] == key:
                return option["value"]
        return ""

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

        layout = s["layout"]
        self.layout_badge.set_text(layout["layout"])
        self.layout_combo.set_active_id(layout["layout"])
        self.layout_desc.set_text(layout.get("layout_descriptions", {}).get(layout["layout"], ""))
        shown = getattr(self, "shown_layout", None)
        if shown != layout["layout"] or not self.option_widgets:
            self.fill_options(layout)
            self.shown_layout = layout["layout"]
        self.show_option_values(layout)

        self.common.refresh()
        self.refresh_reduced_effects()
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
        layout_res = run_script(["layout", "reset"])
        if layout_res.returncode != 0:
            errors.append("could not reset the tiling layout")
        errors.extend(self.common.reset_all())
        try:
            self.reduced_store().set_reduced_effects(False)
        except (ImportError, ValueError, OSError) as err:
            errors.append(str(err))
        if errors:
            self.win.set_status("; ".join(errors), error=True)
        else:
            self.win.set_status(
                "Back to defaults (Title bars: floating, Focus on hover: tiling, "
                "Follow dragged window: never, Tiling layout: dwindle, borders and spacing)"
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
