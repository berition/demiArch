#!/usr/bin/env python3
"""Fullscreen blur/dim backdrop behind rofi, so the bars' strips are covered too (#29).

rofi's Wayland click-to-exit already puts rofi on a surface the size of the screen, and a click
outside the menu box on it closes rofi. That surface keeps out of the space the bars reserve
(exclusive zone 0), though, so the strips behind the top and bottom bars are not part of it
and the launcher-dim layer rule (blur, dim_around) never reached them. Making rofi's window
fullscreen (exclusive zone -1) covered them, but then the window was the whole screen and
clicks beside the box no longer counted as outside (#29).

So rofi keeps its normal window, and this watcher adds a transparent layer on every screen
while a rofi of this account is open: on the top layer, above the bars (bottom) and below rofi
(overlay), exclusive zone -1 so it covers the whole screen, including behind the bars. The
rofi-backdrop layer rule blurs and dims it. The strips behind the bars are not covered by rofi,
so a click there lands on the backdrop, which closes rofi like a click outside. It never takes
the keyboard.

Started by autostart.lua, and by rofi-backdrop.sh from the launcher, power, settings and
display scripts in case it is not running yet. One instance per account (a lock).

Needs python-gobject, gtk3 and gtk-layer-shell (the loading screen's module). Without them it
exits at once: rofi still closes on an outside click, only the strips behind the bars stay
unblurred."""
import fcntl
import json
import time
import os
import signal
import subprocess
import sys

POLL_MS = 40
# Switching to the Update channel menu closes one rofi and opens the next a moment later
# (#196). The menu being left marks that handoff with this file, and the backdrop then stays
# up while no rofi is open, so the blur and dim behind the bars do not drop and come back
# between the two menus. The marker counts for HANDOFF_S at most, so a menu that never opens
# cannot keep the backdrop up; channel.sh removes it when the Update channel menu closes.
HANDOFF_S = 1.0
# The app drawer starts Update channel through its desktop entry, which takes a moment before
# settings.sh writes the marker. So after rofi is gone the backdrop also stays up this long,
# and a marker written within that time keeps it up. Closing a menu for good hides the
# backdrop this much later, which is short next to its fade-out.
GRACE_S = 0.15


# gtk-layer-shell must be loaded before GTK / libwayland-client (demiArch #209).
try:
    import ctypes
    for _ls_name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
        try:
            ctypes.CDLL(_ls_name, mode=ctypes.RTLD_GLOBAL)
            break
        except OSError:
            continue
except Exception:
    pass

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, GLib, Gtk, GtkLayerShell
except (ImportError, ValueError):
    sys.exit(0)

UID = os.getuid()
NAMESPACE = "demiarch-rofi-backdrop"


def rofi_pids():
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/comm", encoding="utf-8") as handle:
                if handle.read().strip() != "rofi":
                    continue
            if os.stat(f"/proc/{entry}").st_uid == UID:
                pids.append(int(entry))
        except OSError:
            continue
    return pids


def rofi_outputs():
    """The monitors showing a rofi layer (hyprctl names), or None when unknown."""
    try:
        out = subprocess.run(["hyprctl", "layers", "-j"], capture_output=True, text=True,
                             timeout=1, check=True).stdout
        layers = json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    found = set()
    for name, monitor in layers.items():
        for level in (monitor.get("levels") or {}).values():
            for layer in level:
                if layer.get("namespace") == "rofi":
                    found.add(name)
    return found or None


def handoff_pending():
    """True while a rofi menu is handing over to the Update channel menu (#196)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    try:
        age = time.time() - os.stat(os.path.join(runtime, f"demiarch-rofi-handoff.{UID}")).st_mtime
    except OSError:
        return False
    return age < HANDOFF_S


def close_rofi(*_):
    for pid in rofi_pids():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return True


class Backdrop:
    def __init__(self):
        self.windows = {}   # monitor index -> window
        self.shown = set()
        self.gone_since = None   # when rofi was last seen gone while the backdrop was up

    def window(self, index):
        if index in self.windows:
            return self.windows[index]
        window = Gtk.Window()
        window.set_app_paintable(True)
        visual = window.get_screen().get_rgba_visual()
        if visual:
            window.set_visual(visual)
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_namespace(window, NAMESPACE)
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.TOP)
        GtkLayerShell.set_exclusive_zone(window, -1)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.NONE)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                     GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(window, edge, True)
        monitor = Gdk.Display.get_default().get_monitor(index)
        if monitor is not None:
            GtkLayerShell.set_monitor(window, monitor)
        window.add(Gtk.DrawingArea())  # nothing drawn: fully transparent
        window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        window.connect("button-press-event", close_rofi)
        window.connect("delete-event", lambda *_: True)
        self.windows[index] = window
        return window

    def connector(self, index):
        monitor = Gdk.Display.get_default().get_monitor(index)
        try:
            return monitor.get_connector() if monitor is not None else None
        except AttributeError:
            return None

    def update(self, want):
        display = Gdk.Display.get_default()
        count = display.get_n_monitors()
        target = set()
        if want:
            outputs = rofi_outputs()
            for index in range(count):
                if outputs is None or self.connector(index) in outputs:
                    target.add(index)
            if not target:  # connectors unknown or not matching: cover every screen
                target = set(range(count))
        for index in target - self.shown:
            self.window(index).show_all()
        for index in self.shown - target:
            self.windows[index].hide()
        self.shown = target
        return True

    def poll(self):
        if rofi_pids():
            self.gone_since = None
            self.update(True)
        elif self.shown:
            now = time.monotonic()
            if self.gone_since is None:
                self.gone_since = now
            if now - self.gone_since < GRACE_S or handoff_pending():
                return True  # hold the backdrop across a switch to the Update channel menu
            self.gone_since = None
            self.update(False)
        return True


def main():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    lock = open(os.path.join(runtime, f"demiarch-rofi-backdrop.{UID}.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # already running
    display = Gdk.Display.get_default()
    if display is None or not GtkLayerShell.is_supported():
        return 0
    backdrop = Backdrop()
    backdrop.poll()
    GLib.timeout_add(POLL_MS, backdrop.poll)
    signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, lambda *_: Gtk.main_quit() or True)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
