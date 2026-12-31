"""Everyday Hyprland settings shown in top-level Settings panels (#501).

Imported by hyprland-settings.py, which owns the store: overrides live in
~/.config/demiarch/hyprland-settings.json, the generated ~/.config/demiarch/hyprland-settings.lua
is loaded last by user-settings.lua, and every save is followed by the same Hyprland reload
Settings -> Advanced uses. The panels here only call read_settings / set_setting / reset_setting,
so there is no second copy of any value.
"""

# (key, label, description, control)
WINDOWS_SETTINGS = (
    ("general:border_size", "Border size", "Width of window borders, in pixels.", "spin"),
    ("decoration:rounding", "Corner rounding", "How rounded window corners are, in pixels.", "spin"),
    ("general:gaps_in", "Gaps between windows", "Space between neighboring windows, in pixels.", "gap"),
    (
        "general:gaps_out",
        "Gaps around the edges",
        "Space between windows and the screen edges, in pixels.",
        "gap",
    ),
    ("animations:enabled", "Animations", "Animate windows, workspaces, and layers.", "switch"),
    (
        "decoration:wobble:enabled",
        "Wobbly windows",
        "Floating windows wobble while they are moved or resized.",
        "switch",
    ),
)

MOUSE_SETTINGS = (
    (
        "input:sensitivity",
        "Pointer speed",
        "Mouse sensitivity from -1 (slowest) to 1 (fastest). 0 is the default speed.",
        "float",
    ),
    (
        "input:accel_profile",
        "Acceleration profile",
        "Adaptive speeds up with faster movement; flat keeps a constant ratio.",
        "accel",
    ),
)

TOUCHPAD_SETTINGS = (
    (
        "input:touchpad:scroll_factor",
        "Touchpad scroll speed",
        "Multiplier for how far the touchpad scrolls. 1 is the default speed.",
        "float",
    ),
    (
        "input:touchpad:natural_scroll",
        "Natural scrolling",
        "Touchpad content moves with your fingers.",
        "switch",
    ),
    (
        "input:touchpad:tap-to-click",
        "Tap to click",
        "Tapping the touchpad clicks.",
        "switch",
    ),
)

KEYBOARD_SETTINGS = (
    (
        "input:numlock_by_default",
        "Start with Num Lock on",
        "Turn on Num Lock when your desktop starts.",
        "switch",
    ),
)

DISPLAYS_SETTINGS = (
    (
        "render:cm_auto_hdr",
        "Automatic HDR",
        "Switch to HDR when a fullscreen app uses HDR. Off by default.",
        "integer-switch",
    ),
)

ACCEL_CHOICES = (("adaptive", "Adaptive"), ("flat", "Flat"))


def _text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class CommonSettingsSection:
    """Rows for a fixed list of Hyprland options, backed by the Advanced store."""

    def __init__(self, store, dg, Gtk, specs, on_status):
        self.store = store
        self.dg = dg
        self.Gtk = Gtk
        self.specs = specs
        self.on_status = on_status
        self.loading = True
        self.rows = {}

    def keys(self):
        return [spec[0] for spec in self.specs]

    def build(self, card):
        Gtk, dg = self.Gtk, self.dg
        card.set_spacing(0)
        for child in card.get_children():
            if isinstance(child, Gtk.Label):
                child.set_margin_bottom(4)
        for index, (key, label, desc, control) in enumerate(self.specs):
            if index > 0:
                card.pack_start(dg.style(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
                                         "demiarch-setting-divider"), False, False, 0)
            row = Gtk.Box(spacing=12)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            texts.set_valign(Gtk.Align.CENTER)
            title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name = Gtk.Label(label=label, xalign=0)
            dg.style(name, "name")
            title_line.pack_start(name, False, False, 0)
            src_lbl = dg.make_setting_source_label("Hyprland")
            title_line.pack_start(src_lbl, False, False, 0)
            texts.pack_start(title_line, False, False, 0)
            row.source_label = src_lbl
            row.setting_source = "Hyprland"
            sub = Gtk.Label(label=desc, xalign=0)
            sub.set_line_wrap(True)
            dg.style(sub, "demiarch-empty")
            texts.pack_start(sub, False, False, 0)
            row.pack_start(texts, True, True, 0)

            reset = Gtk.Button(label="Reset")
            reset.set_tooltip_text("Remove this override and use the default again")
            reset.connect("clicked", self.reset_one_clicked, key)

            widget = self._control(key, control)
            indicator = dg.setup_setting_row(row, texts, name, sub, widget, reset)
            dg.set_setting_row_modified(row, indicator, reset, False)
            card.pack_start(row, False, False, 0)
            self.rows[key] = {"control": control, "widget": widget, "reset": reset,
                              "row": row, "modified": indicator}
        self.loading = False

    def _control(self, key, control):
        Gtk = self.Gtk
        opt = self.store.BY_KEY[key]
        if control in ("switch", "integer-switch"):
            widget = Gtk.Switch()
            widget.set_valign(Gtk.Align.CENTER)
            widget.connect("state-set", self.on_switch, key)
            return widget
        if control == "spin":
            adj = Gtk.Adjustment(
                value=0,
                lower=opt.get("min", 0),
                upper=opt.get("max", 100),
                step_increment=1,
                page_increment=5,
            )
            widget = Gtk.SpinButton(adjustment=adj, climb_rate=1, digits=0)
            widget.set_numeric(True)
            widget.set_width_chars(6)
            widget.connect("value-changed", self.on_spin, key)
            return widget
        if control == "float":
            adj = Gtk.Adjustment(
                value=0,
                lower=opt.get("min", -1),
                upper=opt.get("max", 100),
                step_increment=0.05,
                page_increment=0.5,
            )
            widget = Gtk.SpinButton(adjustment=adj, climb_rate=0.05, digits=2)
            widget.set_numeric(True)
            widget.set_width_chars(6)
            widget.connect("value-changed", self.on_float, key)
            return widget
        if control == "accel":
            widget = Gtk.ComboBoxText.new_with_entry()
            for value, label in ACCEL_CHOICES:
                widget.append(value, label)
            widget.get_child().set_placeholder_text("Default")
            widget.connect("changed", self.on_accel, key)
            widget.get_child().connect("activate", self.on_accel_entry, key)
            return widget
        # gap: one number, or up to four sides as Advanced accepts them
        widget = Gtk.Entry()
        widget.set_width_chars(10)
        widget.connect("activate", self.on_gap, key)
        widget.connect("focus-out-event", self.on_gap_focus, key)
        return widget

    def refresh(self):
        self.loading = True
        animate_key = getattr(self, "_animate_key", None)
        try:
            try:
                states = self.store.read_settings(list(self.rows))
            except (ValueError, OSError):
                states = {}
            for key, info in self.rows.items():
                state = states.get(key)
                if state is None:
                    continue
                value = state["value"]
                widget = info["widget"]
                control = info["control"]
                if control in ("switch", "integer-switch"):
                    widget.set_active(bool(value))
                elif control == "spin":
                    try:
                        widget.set_value(int(value))
                    except (TypeError, ValueError):
                        pass
                elif control == "float":
                    try:
                        widget.set_value(float(value))
                    except (TypeError, ValueError):
                        pass
                elif control == "accel":
                    if state["modified"] or value:
                        widget.get_child().set_text(_text(value))
                    else:
                        widget.get_child().set_text("")
                else:
                    widget.set_text(_text(value))
                self.dg.set_setting_row_modified(
                    info["row"], info["modified"], info["reset"], bool(state["modified"]),
                    animate=key == animate_key)
        finally:
            self.loading = False

    def apply(self, key, value):
        try:
            norm, reloaded = self.store.set_setting(key, value)
        except (ValueError, OSError) as err:
            self.on_status(str(err), True)
            self.refresh()
            return False
        suffix = "Hyprland reloaded" if reloaded else "saved"
        self.on_status(f"{key} = {self.store.format_display_value(key, norm)} ({suffix})", False)
        self._animate_key = key
        try:
            self.refresh()
        finally:
            self._animate_key = None
        return True

    def reset_one_clicked(self, _button, key):
        self.reset_one(key)

    def reset_one(self, key):
        try:
            removed, reloaded = self.store.reset_setting(key)
        except (ValueError, OSError) as err:
            self.on_status(str(err), True)
            self.refresh()
            return False
        if removed:
            suffix = "Hyprland reloaded" if reloaded else "saved"
            self.on_status(f"{key} is back to its default ({suffix})", False)
        self.refresh()
        return True

    def reset_all(self):
        """Remove the overrides for this section's keys. Returns a list of error strings."""
        errors = []
        for key in self.keys():
            try:
                self.store.reset_setting(key)
            except (ValueError, OSError) as err:
                errors.append(str(err))
        self.refresh()
        return errors

    def on_switch(self, _widget, state, key):
        if not self.loading:
            value = bool(state)
            self.apply(
                key,
                (1 if value else 0) if self.rows[key]["control"] == "integer-switch" else value,
            )
        return False

    def on_spin(self, widget, key):
        if not self.loading:
            self.apply(key, widget.get_value_as_int())

    def on_float(self, widget, key):
        if not self.loading:
            self.apply(key, round(widget.get_value(), 4))

    def on_accel(self, combo, key):
        if self.loading:
            return
        value = combo.get_active_id()
        if value is None:
            return
        self.apply(key, value)

    def on_accel_entry(self, entry, key):
        if self.loading:
            return
        text = entry.get_text().strip()
        if not text:
            self.reset_one(key)
            return
        self.apply(key, text)

    def on_gap(self, entry, key):
        if not self.loading:
            self.apply(key, entry.get_text())

    def on_gap_focus(self, entry, _event, key):
        if not self.loading:
            try:
                current = _text(self.store.read_setting(key)["value"])
            except (ValueError, OSError):
                current = None
            if current is None or entry.get_text().strip() != current:
                self.apply(key, entry.get_text())
        return False


def load_store(here):
    """Load hyprland-settings.py (hyphenated name) so panels share its store helpers."""
    import importlib.machinery
    import importlib.util
    import os
    import sys

    existing = sys.modules.get("hyprland_settings_store")
    if existing is not None:
        return existing
    path = os.path.join(here, "hyprland-settings.py")
    loader = importlib.machinery.SourceFileLoader("hyprland_settings_store", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hyprland_settings_store"] = mod
    loader.exec_module(mod)
    return mod
