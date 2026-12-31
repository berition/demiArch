#!/usr/bin/env python3
"""Bar settings: a native GTK3 window (demiArch #550).

Change the top and bottom bars, borders, and taskbar behavior. Every change goes through
bar.sh so the window and the command line behave the same.

  bar-settings.py          the settings window
  bar-settings.py --dump   print the current settings as JSON (tests, no display needed)
"""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "bar.sh")

# Wait for spin buttons to settle so holding an arrow or scrolling applies once.
SPIN_DEBOUNCE_MS = 400

FOLLOW_CHOICES = (
    ("never", "Never"),
    ("empty", "When workspace is left empty"),
    ("always", "Always"),
)

# (key, label, description, kind, limits)
LAYOUT = (
    ("bar_height", "Bar height", "Height of the top and bottom bars, in pixels.", "int", (28, 72)),
    ("show_top", "Show top bar", "Show the settings button, window title, clock, and power button.", "bool", None),
    ("show_bottom", "Show bottom bar", "Show workspaces, taskbar windows, and system status.", "bool", None),
    ("auto_hide", "Auto-hide", "Hide the bars until the pointer reaches the screen edge.", "bool", None),
)
TASKBAR = (
    ("follow_dragged_window", "Follow dragged window",
     "Choose whether dragging a taskbar window card to another workspace switches to it.",
     "choice", None),
    ("hover_previews", "Hover previews", "Show window previews when hovering over taskbar windows.", "bool", None),
    ("chrome_dnd", "Drag and drop", "Drag taskbar windows to reorder them or move them to another workspace.", "bool", None),
    ("spatial_taskbar_order", "Order windows by screen position",
     "Sort taskbar windows from left to right and top to bottom.", "bool", None),
)
APPEARANCE = (
    ("edge_flush", "Flush edges", "Square the corners that touch the screen edge and hide the borders on those edges. The bars stay where they are.", "bool", None),
    ("border_size", "Border size", "In pixels. Follows the desktop border size until changed here.", "float", (0, 8)),
    ("rounding", "Corner rounding", "In pixels. Follows the desktop corner rounding until changed here.", "float", (0, 24)),
    ("rounding_power", "Corner shape", "Higher values make rounded corners squarer.", "float", (2, 20)),
    ("outer_border_ring", "Outer border ring", "Draw a dark ring around the bar borders.", "bool", None),
    ("animate_border_angle", "Animate borders", "Move the border gradient. Paused by Reduced Effects.", "bool", None),
)
POPUPS = (
    ("popup_dim_opacity", "Popup dim strength",
     "Opacity of the dim behind popups, from 0 (transparent) to 1.", "float", (0, 1)),
    ("popup_dim", "Dim behind popups",
     "Dim the monitor showing a bar or tray popup. Applies the next time a popup opens.",
     "bool", None),
)
SPECS = {spec[0]: spec for spec in (*LAYOUT, *TASKBAR, *APPEARANCE, *POPUPS)}


def run_script(args):
    return subprocess.run(
        ["bash", SCRIPT, *args], capture_output=True, text=True, timeout=30
    )


def command(args):
    res = run_script(args)
    if res.returncode != 0:
        msg = (res.stderr.strip().splitlines() or res.stdout.strip().splitlines()
               or ["could not change bar settings"])[-1]
        raise RuntimeError(msg.replace("bar.sh: ", ""))
    return res.stdout


def read_settings():
    return json.loads(command(["get", "--json"]))


_BAR = None


def bar_module():
    """demiarch-bar.py, which owns the bar height floor and the config path."""
    global _BAR
    if _BAR is None:
        loader = importlib.machinery.SourceFileLoader(
            "demiarch_bar_for_settings", os.path.join(HERE, "demiarch-bar.py")
        )
        spec = importlib.util.spec_from_loader(loader.name, loader)
        _BAR = importlib.util.module_from_spec(spec)
        loader.exec_module(_BAR)
    return _BAR


def height_floor():
    """Smallest bar height both bars can draw, or None when it cannot be read."""
    try:
        bar = bar_module()
        return int(bar.bar_height_floor(bar.load_config(resolve_hyprland=True)))
    except Exception:  # pylint: disable=broad-except
        return None


def config_stamp():
    """Modification time and size of bar.json, or None when it does not exist."""
    try:
        st = os.stat(bar_module().bar_config_path())
    except Exception:  # pylint: disable=broad-except
        return None
    return (st.st_mtime_ns, st.st_size)


def write_setting(key, value):
    if key == "auto_hide":
        command(["auto-hide", "on" if value else "off"])
        return
    if isinstance(value, bool):
        value = "true" if value else "false"
    command(["set", key, str(value)])


class BarSettings:
    def __init__(self, dg, Gtk, host=None):
        self.dg, self.Gtk = dg, Gtk
        self.loading = True
        self.state = {}
        self.controls = {}
        self.pending_numbers = {}
        self.number_timer = None
        self.GLib = None
        self.config_monitor = None
        self.config_dir_monitor = None
        self.monitor_timer = None
        self.seen_stamp = None
        # host: an EmbeddedSettingsPage of the combined Settings window (#661).
        self.win = host if host is not None else dg.SettingsWindow(
            "Bar", 940, 640,
            subtitle="Visibility, appearance, and taskbar behavior",
        )
        self.win.add_header_button("Reset to defaults", self.on_reset)

        embedded = host is not None
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL if embedded else Gtk.Orientation.HORIZONTAL,
            spacing=12,
        )
        box.set_homogeneous(not embedded)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.add(box)
        self.win.content.pack_start(self.scroll, True, True, 0)
        if embedded:
            self.left = box
            self.right = box
        else:
            self.left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.pack_start(self.left, True, True, 0)
            box.pack_start(self.right, True, True, 0)

        self.cards = []
        self.section(self.left, "Layout and visibility", LAYOUT)
        self.section(self.left, "Taskbar", TASKBAR)
        self.section(self.left, "Popups", POPUPS)
        self.section(self.right, "Borders and corners", APPEARANCE)

        actions = self.card(self.right, "Bar actions")
        self.summary = self.hint("Show, hide, or restart the running bar.")
        actions.pack_start(self.summary, False, False, 0)
        buttons = Gtk.Box(spacing=8)
        self.action_buttons = {}
        for action, label in (
            ("show", "Show"),
            ("hide", "Hide"),
            ("reload", "Reload colors"),
            ("restart", "Restart"),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", self.on_action, action)
            buttons.pack_start(button, False, False, 0)
            self.action_buttons[action] = button
        actions.pack_start(buttons, False, False, 0)

        self.win.connect("destroy", self.on_destroy)
        self.reload()
        self.watch_config()

    def hint(self, text):
        label = self.Gtk.Label(label=text, xalign=0)
        label.set_line_wrap(True)
        label.set_max_width_chars(38)
        self.dg.style(label, "demiarch-empty")
        return label

    def card(self, parent, title_text):
        card = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=8)
        self.dg.style(card, "demiarch-card")
        title = self.Gtk.Label(label=title_text, xalign=0)
        self.dg.style(title, "name")
        card.pack_start(title, False, False, 0)
        parent.pack_start(card, False, False, 0)
        self.cards.append(card)
        return card

    def section(self, parent, title, specs):
        Gtk = self.Gtk
        card = self.card(parent, title)
        for key, label, desc, kind, limits in specs:
            row = Gtk.Box(spacing=10)
            row.demiarch_row_id = key  # Settings window Advanced list (#661)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name = Gtk.Label(label=label, xalign=0)
            name.set_line_wrap(True)
            name.set_max_width_chars(24)
            texts.pack_start(name, False, False, 0)
            texts.pack_start(self.hint(desc), False, False, 0)
            row.pack_start(texts, True, True, 0)

            if kind == "bool":
                control = Gtk.Switch()
                control.connect("notify::active", self.on_switch, key)
            elif kind == "choice":
                control = Gtk.ComboBoxText()
                for value, choice_label in FOLLOW_CHOICES:
                    control.append(value, choice_label)
                control.connect("changed", self.on_choice, key)
            else:
                low = limits[0]
                if key == "bar_height":
                    floor = height_floor()
                    if floor is not None:
                        low = max(low, floor)
                control = Gtk.SpinButton.new_with_range(
                    low, limits[1], 1 if kind == "int" else (0.05 if key == "popup_dim_opacity" else 0.5)
                )
                control.set_numeric(True)
                control.set_digits(0 if kind == "int" else 2)
                control.set_width_chars(4)
                control.connect("value-changed", self.on_number, key)
            control.set_valign(Gtk.Align.CENTER)
            control.set_tooltip_text(desc)
            accessible = control.get_accessible()
            if accessible:
                accessible.set_name(label)
            if kind == "choice":
                # Wide dropdowns go below the text so both use the full row width.
                texts.pack_start(control, False, False, 0)
            else:
                row.pack_end(control, False, False, 0)
            card.pack_start(row, False, False, 0)
            self.controls[key] = control

    def watch_config(self):
        """Refresh the panel when bar.json changes outside it, e.g. after bar.sh set (#620).

        bar.json is replaced by a rename on every save, so the directory is watched as well as
        the file. Changes the panel makes itself are already shown by its own reload.
        """
        try:
            from gi.repository import Gio
            if self.GLib is None:
                from gi.repository import GLib
                self.GLib = GLib
            path = bar_module().bar_config_path()
            directory = os.path.dirname(path)
            os.makedirs(directory, exist_ok=True)
            flags = Gio.FileMonitorFlags.WATCH_MOVES
            self.config_monitor = Gio.File.new_for_path(path).monitor_file(flags, None)
            self.config_monitor.connect("changed", self.on_config_changed)
            self.config_dir_monitor = Gio.File.new_for_path(directory).monitor_directory(flags, None)
            self.config_dir_monitor.connect("changed", self.on_config_changed, path)
        except Exception:  # pylint: disable=broad-except
            self.config_monitor = None

    def on_config_changed(self, _monitor, gfile, other=None, _event=None, path=None):
        if path is not None:
            names = {os.path.basename(path)}
            changed = {f.get_basename() for f in (gfile, other) if f is not None}
            if not (names & changed) and not any(
                name and name.startswith(".tmp-") for name in changed
            ):
                return
        if self.monitor_timer is not None:
            self.GLib.source_remove(self.monitor_timer)
        self.monitor_timer = self.GLib.timeout_add(200, self.on_config_settled)

    def on_config_settled(self):
        self.monitor_timer = None
        stamp = config_stamp()
        if stamp == self.seen_stamp:
            return False
        # A spin change still waiting to be written wins; it reloads after writing.
        if self.pending_numbers or self.number_timer is not None:
            return False
        self.reload()
        return False

    def refresh_height_floor(self):
        control = self.controls.get("bar_height")
        floor = height_floor()
        if control is None or floor is None:
            return
        low = max(SPECS["bar_height"][4][0], floor)
        if control.get_adjustment().get_lower() != low:
            control.set_range(low, SPECS["bar_height"][4][1])

    def reload(self):
        self.loading = True
        self.seen_stamp = config_stamp()
        try:
            self.state = read_settings()
            self.refresh_height_floor()
            for key, control in self.controls.items():
                value = self.state[key]
                kind = SPECS[key][3]
                if kind == "bool":
                    control.set_active(bool(value))
                    control.set_state(bool(value))
                elif kind == "choice":
                    control.set_active_id(str(value))
                else:
                    control.set_value(float(value))
            status = json.loads(command(["status", "--json"]))
            if not status["running"]:
                text = "The bar is not running. Show or Restart starts it."
            elif status["visible"]:
                text = "The bar is running and visible."
            else:
                text = "The bar is running and hidden."
            self.summary.set_text(text)
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as err:
            self.win.set_status(str(err), error=True)
        finally:
            self.loading = False

    def apply(self, key, value):
        label = SPECS[key][1]
        try:
            write_setting(key, value)
        except (OSError, RuntimeError, subprocess.SubprocessError) as err:
            self.reload()
            self.win.set_status(str(err), error=True)
            return
        self.win.set_status("")
        self.reload()
        if key == "follow_dragged_window":
            shown = dict(FOLLOW_CHOICES).get(value, value)
        elif isinstance(value, bool):
            shown = "on" if value else "off"
        else:
            shown = str(self.state.get(key, value))
        if not self.win.status.get_style_context().has_class("error"):
            self.win.set_status(f"{label}: {shown}")

    def on_switch(self, widget, _param, key):
        state = widget.get_active()
        if not self.loading and bool(state) != self.state.get(key):
            self.flush_numbers()
            self.apply(key, bool(state))

    def on_choice(self, widget, key):
        value = widget.get_active_id()
        if not self.loading and value is not None and value != self.state.get(key):
            self.flush_numbers()
            self.apply(key, value)

    def on_number(self, widget, key):
        if self.loading:
            return
        value = widget.get_value_as_int() if SPECS[key][3] == "int" else widget.get_value()
        if value == self.state.get(key) and key not in self.pending_numbers:
            return
        self.pending_numbers[key] = value
        self.schedule_numbers()

    def schedule_numbers(self):
        if self.GLib is None:
            from gi.repository import GLib
            self.GLib = GLib
        if self.number_timer is not None:
            self.GLib.source_remove(self.number_timer)
        self.number_timer = self.GLib.timeout_add(SPIN_DEBOUNCE_MS, self.on_number_timeout)

    def on_number_timeout(self):
        self.number_timer = None
        self.flush_numbers()
        return False

    def cancel_numbers(self):
        if self.number_timer is not None and self.GLib is not None:
            self.GLib.source_remove(self.number_timer)
        self.number_timer = None
        self.pending_numbers = {}

    def flush_numbers(self, refresh=True):
        """Write spin-button changes that are still waiting for the debounce timer."""
        if self.number_timer is not None and self.GLib is not None:
            self.GLib.source_remove(self.number_timer)
        self.number_timer = None
        pending = self.pending_numbers
        self.pending_numbers = {}
        changed = {
            key: value for key, value in pending.items() if value != self.state.get(key)
        }
        if not changed:
            return
        try:
            for key, value in changed.items():
                write_setting(key, value)
        except (OSError, RuntimeError, subprocess.SubprocessError) as err:
            self.reload()
            self.win.set_status(str(err), error=True)
            return
        self.win.set_status("")
        if not refresh:
            return
        self.reload()
        if len(changed) == 1 and not self.win.status.get_style_context().has_class("error"):
            key, value = next(iter(changed.items()))
            self.win.set_status(f"{SPECS[key][1]}: {self.state.get(key, value)}")

    def on_destroy(self, *_args):
        self.flush_numbers(refresh=False)
        if self.monitor_timer is not None and self.GLib is not None:
            self.GLib.source_remove(self.monitor_timer)
            self.monitor_timer = None
        for monitor in (self.config_monitor, self.config_dir_monitor):
            if monitor is not None:
                monitor.cancel()
        self.config_monitor = self.config_dir_monitor = None

    def run_and_reload(self, args, success):
        try:
            command(args)
        except (OSError, RuntimeError, subprocess.SubprocessError) as err:
            self.reload()
            self.win.set_status(str(err), error=True)
            return
        self.win.set_status("")
        self.reload()
        if not self.win.status.get_style_context().has_class("error"):
            self.win.set_status(success)

    def on_action(self, _button, action):
        self.flush_numbers()
        messages = {
            "show": "Bar shown",
            "hide": "Bar hidden",
            "reload": "Bar reloaded",
            "restart": "Bar restarted",
        }
        self.run_and_reload([action], messages[action])

    def on_reset(self, _button=None):
        # Drop a waiting spin change so it cannot be written back after the reset.
        self.cancel_numbers()
        self.run_and_reload(["reset"], "Bar settings restored to defaults")


def main(argv):
    if "--dump" in argv[1:]:
        try:
            print(json.dumps(read_settings(), indent=2))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as err:
            print(f"bar-settings.py: {err}", file=sys.stderr)
            return 1
        return 0
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import demiarch_gtk as dg
        from gi.repository import Gtk
    except (ImportError, ValueError) as err:
        print(f"bar-settings.py: GTK3 is not available ({err}); use bar.sh instead", file=sys.stderr)
        return 1
    dg.init()
    app = BarSettings(dg, Gtk)
    app.win.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
