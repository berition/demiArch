#!/usr/bin/env python3
"""The demiArch login loading screen: the dA mark on the wallpaper colors, fullscreen on every
screen, as a GTK layer-shell overlay. loading.sh starts it and decides when the desktop is ready.

  SIGUSR1 / SIGTERM   fade out and exit
  Esc, any key, click fade out and exit (the keyboard is only grabbed while this is up)
  on its own          fades out after 20 seconds whatever happens (it can never stay up)

Needs python-gobject, gtk3 and gtk-layer-shell. Without them it exits at once and the login
simply has no loading screen.

  --setup             the first-login "Setting up" screen (#144): "Setting up" under the mark,
                      and up until first-login.sh ends it
  --parent PID        with --setup: end when PID (first-login.sh) is gone, even if it was killed
  --max-seconds N     with --setup: end after N seconds whatever happens (default 300)"""
import os
import re
import signal
import sys

HARD_TIMEOUT_MS = 20000
FADE_MS = 400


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

# The dA mark (kit-1/mark.svg), in its own 338.44 x 376.56 box. Absolute M, L and Z only.
MARK = ("M112.50,376.56 L45.94,376.56 L0.00,376.56 L39.59,244.60 L39.59,244.60 L50.41,208.52 "
        "L96.35,208.52 L162.91,208.52 L225.47,0.00 L338.44,376.56 L292.50,376.56 L252.91,244.60 "
        "L198.03,244.60 L158.44,376.56 Z M56.76,340.48 L123.32,340.48 L152.09,244.60 L85.53,244.60 Z "
        "M225.47,153.12 L208.85,208.52 L242.09,208.52 Z")
MARK_W, MARK_H = 338.44, 376.56
SETUP = "--setup" in sys.argv[1:]
PARENT = None
if SETUP:
    HARD_TIMEOUT_MS = 300000
    args = sys.argv[1:]
    if "--max-seconds" in args:
        try:
            seconds = int(args[args.index("--max-seconds") + 1])
            if seconds > 0:
                HARD_TIMEOUT_MS = seconds * 1000
        except (IndexError, ValueError):
            pass
    if "--parent" in args:
        try:
            PARENT = int(args[args.index("--parent") + 1])
        except (IndexError, ValueError):
            PARENT = None


def colors():
    """surface and primary from the waybar colors matugen writes (berition's palette before it)."""
    found = {"surface": "#131318", "primary": "#c1c1ff", "text": "#e4e1e9"}
    path = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                        "waybar", "colors.css")
    try:
        with open(path, encoding="utf-8") as handle:
            for name, value in re.findall(r"@define-color\s+(\w+)\s+(#[0-9a-fA-F]{6})", handle.read()):
                if name in found:
                    found[name] = value
    except OSError:
        pass
    return {k: tuple(int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)) for k, v in found.items()}


PALETTE = colors()
windows = []
leaving = False


def draw(widget, cr):
    width, height = widget.get_allocated_width(), widget.get_allocated_height()
    cr.set_source_rgb(*PALETTE["surface"])
    cr.paint()
    size = min(width, height) * 0.22
    scale = size / MARK_H
    cr.save()
    cr.translate((width - MARK_W * scale) / 2, height * 0.42 - size / 2)
    cr.scale(scale, scale)
    tokens = MARK.replace(",", " ").split()
    i = 0
    while i < len(tokens):
        if tokens[i] == "M":
            cr.move_to(float(tokens[i + 1]), float(tokens[i + 2])); i += 3
        elif tokens[i] == "L":
            cr.line_to(float(tokens[i + 1]), float(tokens[i + 2])); i += 3
        else:
            cr.close_path(); i += 1
    cr.set_fill_rule(1)  # even-odd, the mark's own rule
    cr.set_source_rgb(*PALETTE["primary"])
    cr.fill()
    cr.restore()
    cr.set_source_rgb(*PALETTE["text"])
    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(size * 0.2)
    text = "Setting up" if SETUP else "demiArch"
    extents = cr.text_extents(text)
    cr.move_to((width - extents.width) / 2 - extents.x_bearing, height * 0.42 + size / 2 + size * 0.38)
    cr.show_text(text)
    return False


def finish():
    Gtk.main_quit()
    return False


def leave(*_):
    """Fade every window out, then quit. Safe to call more than once."""
    global leaving
    if leaving:
        return True
    leaving = True
    steps = max(1, FADE_MS // 16)
    state = {"n": 0}

    def tick():
        state["n"] += 1
        for window in windows:
            window.set_opacity(max(0.0, 1.0 - state["n"] / steps))
        if state["n"] >= steps:
            return finish()
        return True

    GLib.timeout_add(16, tick)
    return True


def open_window(monitor_index):
    window = Gtk.Window()
    window.set_app_paintable(True)
    visual = window.get_screen().get_rgba_visual()
    if visual:
        window.set_visual(visual)
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, "demiarch-setting-up" if SETUP else "demiarch-loading")
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_exclusive_zone(window, -1)
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.EXCLUSIVE)
    for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                 GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
        GtkLayerShell.set_anchor(window, edge, True)
    display = Gdk.Display.get_default()
    GtkLayerShell.set_monitor(window, display.get_monitor(monitor_index))
    area = Gtk.DrawingArea()
    area.connect("draw", draw)
    window.add(area)
    window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.KEY_PRESS_MASK)
    window.connect("button-press-event", leave)
    window.connect("key-press-event", leave)
    window.show_all()
    windows.append(window)


def parent_gone():
    """The setup script ended or was killed: do not stay up without it."""
    if os.getppid() != PARENT:
        leave()
        return False
    try:
        os.kill(PARENT, 0)
    except ProcessLookupError:
        leave()
        return False
    except PermissionError:
        pass
    return True


def main():
    display = Gdk.Display.get_default()
    if display is None or not GtkLayerShell.is_supported():
        return 0
    if PARENT is not None and os.getppid() != PARENT:
        return 0
    for index in range(display.get_n_monitors()):
        open_window(index)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGUSR1, leave)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, leave)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, leave)
    GLib.timeout_add(HARD_TIMEOUT_MS, leave)
    if PARENT is not None:
        GLib.timeout_add(500, parent_gone)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
