#!/usr/bin/env python3
"""The demiArch login loading screen: the dA mark and matugen-themed loading indicator on the
wallpaper colors, fullscreen on every screen, as a GTK layer-shell overlay. loading.sh starts
it and decides when the desktop is ready.

  SIGUSR1 / SIGTERM   fade out and exit
  Esc, any key, click fade out and exit (the keyboard is only grabbed while this is up)
  on its own          fades out after 20 seconds whatever happens (it can never stay up)

Needs python-gobject, gtk3 and gtk-layer-shell. Without them it exits at once and the login
simply has no loading screen.

  --max-seconds N     end after N seconds whatever happens (default 20). On the first login of a
                      fresh install loading.sh passes a longer limit, because this one screen
                      also stays up while the first-login setup runs.
  --status-file PATH  a file whose first line is the status text under the mark; it is read
                      again as the dots animate, so the text changes in place (for example from
                      "Loading session" to "Setting up"). Default: $DEMIARCH_LOADING_STATUS.
  --setup             accepted for compatibility: starts with "Setting up desktop"
  --parent PID        with --setup: end when PID is gone, even if it was killed
  --preview           open a regular window when layer-shell is unavailable (for screenshots/tests)"""
import os
import re
import signal
import sys
import time

HARD_TIMEOUT_MS = 20000
FADE_MS = 400
PULSE_MS = 65
DOTS_MS = 450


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
    gi.require_version("GdkPixbuf", "2.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, GtkLayerShell
except (ImportError, ValueError):
    sys.exit(0)

# The dA mark (kit-1/mark.svg), in its own 338.44 x 376.56 box. Absolute M, L and Z only.
MARK = ("M112.50,376.56 L45.94,376.56 L0.00,376.56 L39.59,244.60 L39.59,244.60 L50.41,208.52 "
        "L96.35,208.52 L162.91,208.52 L225.47,0.00 L338.44,376.56 L292.50,376.56 L252.91,244.60 "
        "L198.03,244.60 L158.44,376.56 Z M56.76,340.48 L123.32,340.48 L152.09,244.60 L85.53,244.60 Z "
        "M225.47,153.12 L208.85,208.52 L242.09,208.52 Z")
MARK_W, MARK_H = 338.44, 376.56
SETUP = "--setup" in sys.argv[1:]
PREVIEW = "--preview" in sys.argv[1:]
PARENT = None
args = sys.argv[1:]
if SETUP:
    HARD_TIMEOUT_MS = 300000
if "--max-seconds" in args:
    try:
        seconds = int(args[args.index("--max-seconds") + 1])
        if seconds > 0:
            HARD_TIMEOUT_MS = seconds * 1000
    except (IndexError, ValueError):
        pass
if SETUP:
    if "--parent" in args:
        try:
            PARENT = int(args[args.index("--parent") + 1])
        except (IndexError, ValueError):
            PARENT = None

STATUS_FILE = os.environ.get("DEMIARCH_LOADING_STATUS") or None
if "--status-file" in args:
    try:
        STATUS_FILE = args[args.index("--status-file") + 1]
    except IndexError:
        pass
STATUS_BASE = "Setting up desktop" if SETUP else "Loading session"


DEFAULT_HEX_PALETTE = {
    "surface": "#131318",
    "container": "#1f1f25",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "text": "#e4e1e9",
    "muted": "#918f9a",
}


def hex_colors(path=None):
    """Matugen palette hex tokens from waybar/colors.css with safe fallbacks."""
    found = dict(DEFAULT_HEX_PALETTE)
    if path is None:
        path = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                            "waybar", "colors.css")
    try:
        with open(path, encoding="utf-8") as handle:
            parsed = dict(re.findall(r"@define-color\s+(\w+)\s+(#[0-9a-fA-F]{6})", handle.read()))
            for key in found:
                if key in parsed:
                    found[key] = parsed[key]
            if "text" not in parsed and "on_surface" in parsed:
                found["text"] = parsed["on_surface"]
            if "surface" not in parsed and "background" in parsed:
                found["surface"] = parsed["background"]
    except OSError:
        pass
    return found


def colors(path=None):
    """Matugen palette as normalized RGB tuples (0..1)."""
    return {
        k: tuple(int(v[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        for k, v in hex_colors(path).items()
    }


def _parse_mark_polygons():
    polygons = []
    current = []
    tokens = re.findall(r"[MLZ]|-?\d+(?:\.\d+)?", MARK)
    i = 0
    while i < len(tokens):
        cmd = tokens[i]
        if cmd in ("M", "L"):
            current.append((float(tokens[i + 1]), float(tokens[i + 2])))
            i += 3
        elif cmd == "Z":
            if current:
                polygons.append(current)
                current = []
            i += 1
        else:
            i += 1
    if current:
        polygons.append(current)
    return polygons


def _rasterize_mark_pixbuf(target_h, color_hex):
    """Render the dA mark to an anti-aliased RGBA GdkPixbuf in color_hex."""
    target_h = max(32, int(round(target_h)))
    target_w = max(32, int(round(target_h * (MARK_W / MARK_H))))

    # Prefer librsvg via GdkPixbufLoader when available.
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {MARK_W} {MARK_H}" '
        f'width="{target_w}" height="{target_h}">'
        f'<path fill="{color_hex}" fill-rule="evenodd" d="{MARK}"/>'
        f"</svg>"
    ).encode("utf-8")
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
        loader.set_size(target_w, target_h)
        loader.write(svg)
        loader.close()
        pb = loader.get_pixbuf()
        if pb is not None:
            return pb
    except Exception:
        pass

    # Pure-Python 3x supersampled even-odd polygon scanline rasterizer fallback.
    r = int(color_hex[1:3], 16)
    g = int(color_hex[3:5], 16)
    b = int(color_hex[5:7], 16)
    ss = 3
    sw, sh = target_w * ss, target_h * ss
    sx = sw / MARK_W
    sy = sh / MARK_H
    edges = []
    for poly in _parse_mark_polygons():
        pts = [(x * sx, y * sy) for x, y in poly]
        n = len(pts)
        for idx in range(n):
            x0, y0 = pts[idx]
            x1, y1 = pts[(idx + 1) % n]
            if y0 == y1:
                continue
            if y0 > y1:
                x0, y0, x1, y1 = x1, y1, x0, y0
            edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0)))

    buf = bytearray(target_w * target_h * 4)
    samples = ss * ss
    for py in range(target_h):
        row_cov = [0] * target_w
        base_sy = py * ss
        for sub_y in range(ss):
            yf = base_sy + sub_y + 0.5
            xs = []
            for y0, y1, x0, slope in edges:
                if y0 <= yf < y1:
                    xs.append(x0 + (yf - y0) * slope)
            xs.sort()
            for j in range(0, len(xs) - 1, 2):
                x_start = max(0, int(xs[j] + 0.5))
                x_end = min(sw, int(xs[j + 1] + 0.5))
                for sx_i in range(x_start, x_end):
                    row_cov[sx_i // ss] += 1
        row_off = py * target_w * 4
        for px, cov in enumerate(row_cov):
            if cov:
                off = row_off + px * 4
                buf[off] = r
                buf[off + 1] = g
                buf[off + 2] = b
                buf[off + 3] = min(255, (cov * 255) // samples)

    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(bytes(buf)),
        GdkPixbuf.Colorspace.RGB,
        True,
        8,
        target_w,
        target_h,
        target_w * 4,
    )


def build_css(palette_hex=None):
    """Build pure GTK3 CSS styled with the matugen palette tokens."""
    pal = palette_hex if palette_hex is not None else hex_colors()
    return f"""
@define-color surface {pal['surface']};
@define-color container {pal['container']};
@define-color primary {pal['primary']};
@define-color tertiary {pal['tertiary']};
@define-color text {pal['text']};
@define-color muted {pal['muted']};

window.demiarch-loading-window {{
    background-color: @surface;
    color: @text;
}}

.demiarch-loading-title {{
    color: @text;
    font-family: "Maple Mono NF", "Noto Sans", sans-serif;
    font-size: 30px;
    font-weight: 700;
    letter-spacing: 0.5px;
}}

.demiarch-loading-progress trough {{
    background-color: @container;
    border: 1px solid alpha(@primary, 0.25);
    border-radius: 999px;
    min-height: 7px;
}}

.demiarch-loading-progress progress {{
    background-image: linear-gradient(90deg, @primary, @tertiary);
    border-radius: 999px;
    min-height: 7px;
}}

.demiarch-loading-spinner {{
    color: @primary;
}}

.demiarch-loading-status {{
    color: @muted;
    font-family: "Maple Mono NF", "Noto Sans", sans-serif;
    font-size: 14px;
    font-style: italic;
}}
"""


PALETTE_HEX = hex_colors()
windows = []
progress_bars = []
status_labels = []
spinners = []
leaving = False
pulse_source_id = None
dots_source_id = None
dot_step = 0
css_loaded = False


def install_css():
    global css_loaded
    if css_loaded:
        return
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(build_css(PALETTE_HEX).encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    css_loaded = True


def read_status_base():
    """The status text from the status file, or the starting one if there is none."""
    if STATUS_FILE:
        try:
            with open(STATUS_FILE, encoding="utf-8") as handle:
                text = handle.readline().strip()
            if text:
                return text
        except OSError:
            pass
    return STATUS_BASE


def _status_text(step):
    base = read_status_base()
    dots = "." * ((step % 3) + 1)
    pad = " " * (3 - len(dots))
    return f"{base}{dots}{pad}"


def pulse_tick():
    for bar in progress_bars:
        bar.pulse()
    return True


def dots_tick():
    global dot_step
    dot_step = (dot_step + 1) % 3
    text = _status_text(dot_step)
    for label in status_labels:
        label.set_text(text)
    return True


def finish():
    global pulse_source_id, dots_source_id
    if pulse_source_id is not None:
        GLib.source_remove(pulse_source_id)
        pulse_source_id = None
    if dots_source_id is not None:
        GLib.source_remove(dots_source_id)
        dots_source_id = None
    for spinner in spinners:
        spinner.stop()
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
        opacity = max(0.0, 1.0 - state["n"] / steps)
        for window in windows:
            Gtk.Widget.set_opacity(window, opacity)
        if state["n"] >= steps:
            return finish()
        return True

    GLib.timeout_add(16, tick)
    return True


def blank_cursor(display):
    """A fully transparent pointer cursor for display, or None if it cannot be created."""
    if display is None:
        return None
    cursor = None
    try:
        cursor = Gdk.Cursor.new_from_name(display, "none")
    except (TypeError, ValueError):
        # PyGObject raises TypeError when the constructor returns NULL (name not in the theme).
        cursor = None
    if cursor is None:
        try:
            cursor = Gdk.Cursor.new_for_display(display, Gdk.CursorType.BLANK_CURSOR)
        except (TypeError, ValueError):
            cursor = None
    return cursor


def hide_overlay_cursor(widget, *_args):
    """Hide the pointer over a realized overlay window. Does nothing before the window is realized."""
    if widget is None:
        return
    try:
        gdk_window = widget.get_window()
        if gdk_window is None:
            return
        cursor = blank_cursor(gdk_window.get_display())
        if cursor is not None:
            gdk_window.set_cursor(cursor)
    except Exception:
        # A missing cursor must never keep the loading screen from showing.
        pass


def build_content(mark_height=168):
    """Build the centered loading screen widget hierarchy."""
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    outer.set_hexpand(True)
    outer.set_vexpand(True)
    outer.set_halign(Gtk.Align.CENTER)
    outer.set_valign(Gtk.Align.CENTER)

    pb = _rasterize_mark_pixbuf(mark_height, PALETTE_HEX["primary"])
    mark = Gtk.Image.new_from_pixbuf(pb)
    mark.set_margin_bottom(24)
    outer.pack_start(mark, False, False, 0)

    title = Gtk.Label(label="Setting up" if SETUP else "demiArch")
    title.get_style_context().add_class("demiarch-loading-title")
    title.set_margin_bottom(22)
    outer.pack_start(title, False, False, 0)

    bar = Gtk.ProgressBar()
    bar.get_style_context().add_class("demiarch-loading-progress")
    bar.set_size_request(280, -1)
    bar.set_halign(Gtk.Align.CENTER)
    bar.set_pulse_step(0.075)
    bar.pulse()
    bar.set_margin_bottom(18)
    outer.pack_start(bar, False, False, 0)
    progress_bars.append(bar)

    status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    status_row.set_halign(Gtk.Align.CENTER)

    spinner = Gtk.Spinner()
    spinner.get_style_context().add_class("demiarch-loading-spinner")
    spinner.set_size_request(16, 16)
    spinner.start()
    status_row.pack_start(spinner, False, False, 0)
    spinners.append(spinner)

    status = Gtk.Label(label=_status_text(0))
    status.get_style_context().add_class("demiarch-loading-status")
    status_row.pack_start(status, False, False, 0)
    status_labels.append(status)

    outer.pack_start(status_row, False, False, 0)
    return outer


def open_window(monitor_index, layer_shell=True):
    install_css()
    window = Gtk.Window()
    window.get_style_context().add_class("demiarch-loading-window")
    visual = window.get_screen().get_rgba_visual()
    if visual:
        window.set_visual(visual)

    mark_height = 168
    if layer_shell:
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_namespace(window, "demiarch-setting-up" if SETUP else "demiarch-loading")
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_exclusive_zone(window, -1)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.EXCLUSIVE)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                     GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(window, edge, True)
        display = Gdk.Display.get_default()
        monitor = display.get_monitor(monitor_index)
        GtkLayerShell.set_monitor(window, monitor)
        geom = monitor.get_geometry()
        mark_height = max(112, min(220, int(min(geom.width, geom.height) * 0.20)))
    else:
        window.set_title("demiArch Loading Preview")
        window.set_decorated(False)
        window.set_default_size(1280, 720)
        window.connect("destroy", finish)
        mark_height = 152

    window.add(build_content(mark_height=mark_height))
    window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.KEY_PRESS_MASK)
    window.connect("button-press-event", leave)
    window.connect("key-press-event", leave)
    # Hide the pointer while the overlay is shown. The child widgets share the top-level
    # Gdk.Window, so its cursor covers the whole overlay. "realize" covers a window that is
    # realized later; the call after show_all() covers one that is already realized.
    window.connect("realize", hide_overlay_cursor)
    window.show_all()
    hide_overlay_cursor(window)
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
    global pulse_source_id, dots_source_id
    display = Gdk.Display.get_default()
    if display is None:
        return 0
    layer_shell = GtkLayerShell.is_supported()
    if not layer_shell and not PREVIEW:
        return 0
    if PARENT is not None and os.getppid() != PARENT:
        return 0
    if layer_shell:
        for index in range(display.get_n_monitors()):
            open_window(index, layer_shell=True)
    else:
        open_window(0, layer_shell=False)
    pulse_source_id = GLib.timeout_add(PULSE_MS, pulse_tick)
    dots_source_id = GLib.timeout_add(DOTS_MS, dots_tick)
    # SIGTERM/SIGINT fade out and exit promptly even when the main thread is blocked (#561).
    _dg = None
    try:
        _here = os.path.dirname(os.path.realpath(__file__))
        if _here not in sys.path:
            sys.path.insert(0, _here)
        import demiarch_gtk as _dg
        _dg.install_shutdown_signals(on_shutdown=leave, quit_loop=False)
    except Exception:
        _dg = None
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, leave)
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, leave)
    # SIGUSR1 ends the overlay. A self-pipe watch delivers it without GLib.unix_signal_add(),
    # which is missing on some PyGObject/GLib combinations (#565).
    if _dg is not None and hasattr(_dg, "install_glib_signal"):
        _dg.install_glib_signal(signal.SIGUSR1, leave)
    else:
        signal.signal(signal.SIGUSR1, lambda *_: GLib.idle_add(lambda: leave() and False))
    GLib.timeout_add(HARD_TIMEOUT_MS, leave)
    if PARENT is not None:
        GLib.timeout_add(500, parent_gone)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
