#!/usr/bin/env python3
"""Shift swaync notification popups clear of open panels in the same corner (demiArch #384).

Corner panels (Sound, Bluetooth, Network, the corner menus, the app launcher drawer, the
updater opened from the bar) and the calendar sit flush in a screen corner or at the top
centre, over the bar. swaync popups use the same corners, so an open panel can cover them.

Each panel reports the rectangle it covers while it is mapped, as one small file in
$XDG_RUNTIME_DIR/demiarch-panel-clearance/ (see track()). The watcher ("watch", started by
autostart.lua at login) follows Hyprland's event socket and those files. When a panel covers
the corner the popups use, it writes padding for that side into
~/.config/swaync/demiarch-panel-offset.css, which style.css imports, and reloads swaync's CSS
(swaync-client -rs). The popups move at once, including the ones already on screen. swaync's
input region only covers the notification cards, so the extra padding lets clicks through to
the panel. When the panel closes, or its process is gone, the file is emptied again and the
base 8px gap from style.css applies.

  notification-clearance.py watch     run the watcher (single instance per runtime dir)
  notification-clearance.py apply     compute once and apply (used by tests)
  notification-clearance.py reset     empty the offset file and reload swaync's CSS
  notification-clearance.py status    print the offset the current panels need
"""
import fcntl
import glob
import json
import os
import select
import stat
import tempfile
import signal
import socket
import subprocess
import sys
import time

BASE_GAP = 8  # .floating-notifications padding in style.css
EDGE_TOLERANCE = 8  # a panel within this many px of an edge counts as sitting on it
MIN_VISIBLE = 120  # keep at least this much room for popups when a panel is very tall
DEFAULT_NOTIF_WIDTH = 420
STATE_DIRNAME = "demiarch-panel-clearance"
OFFSET_NAME = "demiarch-panel-offset.css"
POLL_SECONDS = 0.5

ANCHOR_ALIASES = {
    "top-left": "northwest", "top-right": "northeast",
    "bottom-left": "southwest", "bottom-right": "southeast",
    "top": "north", "bottom": "south", "left": "west", "right": "east",
    "centre": "center", "": "center",
}
ANCHOR_EDGES = {
    "northwest": ("top", "left"), "northeast": ("top", "right"),
    "southwest": ("bottom", "left"), "southeast": ("bottom", "right"),
    "north": ("top",), "south": ("bottom",), "west": ("left",), "east": ("right",),
    "center": (),
}


def normalize_anchor(value):
    key = str(value or "center").strip().lower()
    key = ANCHOR_ALIASES.get(key, key)
    return key if key in ANCHOR_EDGES else "center"


def _private_dir_ok(path, create=True):
    """True when path is a real directory (not a symlink) owned by this user with mode 0700.

    Creates it with mode 0700 when missing. An existing directory owned by this user that
    grants group or other access is tightened to 0700; a symlink, a non-directory, or a
    directory owned by someone else is refused.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if not create:
            return False
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        except OSError:
            return False
        try:
            st = os.lstat(path)
        except OSError:
            return False
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    if st.st_uid != os.geteuid():
        return False
    if stat.S_IMODE(st.st_mode) != 0o700:
        try:
            os.chmod(path, 0o700)
            st = os.lstat(path)
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode) or stat.S_IMODE(st.st_mode) != 0o700:
            return False
    return True


def runtime_dir():
    """XDG_RUNTIME_DIR, or a verified private /tmp/demiarch-runtime-<uid> fallback."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return runtime
    fallback = f"/tmp/demiarch-runtime-{os.geteuid()}"
    return fallback if _private_dir_ok(fallback) else None


def state_dir():
    """The verified 0700 directory holding panel reports, or None when it is unsafe."""
    runtime = runtime_dir()
    if not runtime:
        return None
    directory = os.path.join(runtime, STATE_DIRNAME)
    return directory if _private_dir_ok(directory) else None


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def offset_path():
    return os.path.join(config_home(), "swaync", OFFSET_NAME)


# ── panel side: report the rectangle a panel covers ──────────────────────────────────────

def _proc_state(pid):
    """Process state letter from /proc/<pid>/stat ("Z" zombie, "X"/"x" dead), or ""."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            data = fh.read()
        # The command name sits in parentheses and may itself contain spaces or parentheses.
        fields = data[data.rindex(") ") + 2:].split()
        return fields[0] if fields else ""
    except (OSError, ValueError, IndexError):
        return ""


def _proc_start(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            data = fh.read()
        return data[data.rindex(")") + 2:].split()[19]
    except (OSError, ValueError, IndexError):
        return ""


def _report_path(window, directory=None):
    directory = directory or state_dir()
    if not directory:
        return None
    return os.path.join(directory, f"{os.getpid()}-{id(window):x}.json")


def write_report(window, rect, monitor):
    """rect and monitor are (x, y, w, h) in layout coordinates."""
    directory = state_dir()
    if not directory:
        return
    tmp = None
    try:
        path = _report_path(window, directory)
        fd, tmp = tempfile.mkstemp(prefix=".report-", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({
                "pid": os.getpid(),
                "start": _proc_start(os.getpid()),
                "rect": [int(v) for v in rect],
                "monitor": [int(v) for v in monitor],
            }, fh)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass


def clear_report(window):
    path = _report_path(window)
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def anchored_rect(anchor, width, height, monitor):
    """Rectangle of a width x height surface placed flush at anchor on monitor (x, y, w, h)."""
    mx, my, mw, mh = monitor
    edges = ANCHOR_EDGES[normalize_anchor(anchor)]
    if "left" in edges:
        x = mx
    elif "right" in edges:
        x = mx + mw - width
    else:
        x = mx + (mw - width) // 2
    if "top" in edges:
        y = my
    elif "bottom" in edges:
        y = my + mh - height
    else:
        y = my + (mh - height) // 2
    return (x, y, width, height)


def _monitor_geometry(window, Gdk):
    display = window.get_display()
    monitor = None
    gdk_window = window.get_window()
    if gdk_window is not None:
        try:
            monitor = display.get_monitor_at_window(gdk_window)
        except Exception:  # noqa: BLE001 - fall back to the pointer's monitor
            monitor = None
    if monitor is None:
        seat = display.get_default_seat()
        pointer = seat.get_pointer() if seat is not None else None
        if pointer is not None:
            _screen, px, py = pointer.get_position()
            monitor = display.get_monitor_at_point(px, py)
    if monitor is None:
        monitor = display.get_primary_monitor() or display.get_monitor(0)
    if monitor is None:
        return None
    g = monitor.get_geometry()
    return (g.x, g.y, g.width, g.height)


def track(window, anchor, widget=None, enabled=True, offset=(0, 0)):
    """Report window's covered rectangle while it is mapped.

    anchor: the corner the panel sits in (compass or top-left style names). A callable is
    read each time, for windows whose anchor changes (the app launcher).
    widget: the visible card inside a window whose surface covers the whole screen (the
    calendar). Its allocation, relative to the window, is reported instead.
    enabled: False when the window is not a layer surface placed at anchor (fallbacks).
    A callable is read each time.
    offset: (dx, dy) added to the anchored rectangle, for a floating window placed a
    little away from its anchor, such as the calendar card below the top bar (#536).
    Never raises: a panel must open normally even when reporting fails.
    """
    try:
        from gi.repository import Gdk
    except Exception:  # noqa: BLE001
        return
    if getattr(window, "_demiarch_clearance_tracked", False):
        return
    window._demiarch_clearance_tracked = True

    def current_anchor():
        try:
            return normalize_anchor(anchor() if callable(anchor) else anchor)
        except Exception:  # noqa: BLE001
            return "center"

    def update(*_args):
        try:
            if not (enabled() if callable(enabled) else enabled) or not window.get_mapped():
                clear_report(window)
                return False
            a = current_anchor()
            monitor = _monitor_geometry(window, Gdk)
            if monitor is None:
                return False
            if widget is not None:
                alloc = widget.get_allocation()
                ok, tx, ty = widget.translate_coordinates(window, 0, 0)
                if not ok or alloc.width <= 1 or alloc.height <= 1:
                    return False
                rect = (monitor[0] + tx, monitor[1] + ty, alloc.width, alloc.height)
            else:
                if a == "center":
                    clear_report(window)
                    return False
                w, h = window.get_size()
                if w <= 1 or h <= 1:
                    return False
                rect = anchored_rect(a, w, h, monitor)
                try:
                    dx, dy = offset() if callable(offset) else offset
                except Exception:  # noqa: BLE001
                    dx, dy = 0, 0
                rect = (rect[0] + int(dx), rect[1] + int(dy), rect[2], rect[3])
            if getattr(window, "_demiarch_clearance_last", None) != (rect, monitor):
                window._demiarch_clearance_last = (rect, monitor)
                write_report(window, rect, monitor)
        except Exception:  # noqa: BLE001
            pass
        return False

    def later(*_args):
        try:
            from gi.repository import GLib
            GLib.idle_add(update)
        except Exception:  # noqa: BLE001
            pass
        return False

    def gone(*_args):
        clear_report(window)
        window._demiarch_clearance_last = None
        return False

    window._demiarch_clearance_refresh = later
    window.connect("map-event", later)
    window.connect("size-allocate", later)
    window.connect("unmap", gone)
    window.connect("destroy", gone)
    later()


# ── watcher side ─────────────────────────────────────────────────────────────────────────

def _read_json_command(args, timeout=2.0):
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        if out.returncode != 0 or not out.stdout.strip():
            return None
        return json.loads(out.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def read_position():
    """(positionX, positionY) of the popups: the rendered config, else the saved position."""
    cfg = config_home()
    for name in ("demiarch/swaync-config.json", "swaync/config.json"):
        try:
            with open(os.path.join(cfg, name), encoding="utf-8") as fh:
                data = json.load(fh)
            x = data.get("positionX", "right")
            y = data.get("positionY", "bottom")
            width = data.get("notification-window-width", DEFAULT_NOTIF_WIDTH)
            return (x if x in ("left", "right", "center") else "right",
                    y if y in ("top", "bottom", "center") else "top",
                    int(width) if isinstance(width, (int, float)) and width > 0 else DEFAULT_NOTIF_WIDTH)
        except (OSError, ValueError, AttributeError):
            continue
    return ("right", "bottom", DEFAULT_NOTIF_WIDTH)


def read_monitors():
    """Monitors as dicts with logical x, y, w, h, reserved [l, t, r, b], focused."""
    data = _read_json_command(["hyprctl", "monitors", "-j"])
    monitors = []
    if isinstance(data, list):
        for m in data:
            try:
                scale = float(m.get("scale") or 1) or 1
                w, h = float(m["width"]), float(m["height"])
                if int(m.get("transform", 0)) % 2:
                    w, h = h, w
                reserved = list(m.get("reserved") or [0, 0, 0, 0])[:4]
                monitors.append({
                    "x": int(m.get("x", 0)), "y": int(m.get("y", 0)),
                    "w": int(round(w / scale)), "h": int(round(h / scale)),
                    "reserved": [int(v) for v in reserved],
                    "focused": bool(m.get("focused")),
                })
            except (KeyError, TypeError, ValueError):
                continue
    return monitors


def _alive(pid, start):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return False
    if _proc_state(pid) in ("Z", "X", "x"):
        return False  # zombie or dead: the panel is gone even though the PID still exists
    if start and _proc_start(pid) not in ("", str(start)):
        return False  # PID reused by another process
    return True


def read_panels():
    """Rectangles reported by live panels; files of dead panels are removed."""
    panels = []
    directory = state_dir()
    if not directory:
        return panels
    for path in glob.glob(os.path.join(directory, "*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            rect = tuple(int(v) for v in data["rect"])
            monitor = tuple(int(v) for v in data["monitor"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not _alive(data.get("pid"), data.get("start")):
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        panels.append({"rect": rect, "monitor": monitor})
    return panels


def _overlap(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0) > 0


def panel_clearance(panel, monitor, pos_x, pos_y, notif_width):
    """Distance from the popup edge to the panel's inner edge when the panel covers the
    popup corner on this monitor, else None."""
    px, py, pw, ph = panel["rect"]
    mx, my, mw, mh = monitor["x"], monitor["y"], monitor["w"], monitor["h"]
    if not _overlap(px, px + pw, mx, mx + mw) or not _overlap(py, py + ph, my, my + mh):
        return None
    if pos_y == "top":
        # Corner panels sit flush at the top, but the calendar card starts just below the
        # top bar (bar height + 4px), so allow the reserved top strip plus a small gap.
        if py - my > max(EDGE_TOLERANCE, monitor["reserved"][1] + 12):
            return None
        extent = py + ph - my
    else:
        if (my + mh) - (py + ph) > EDGE_TOLERANCE:
            return None
        extent = my + mh - py
    if pos_x == "left":
        covers = px - mx <= EDGE_TOLERANCE
    elif pos_x == "right":
        covers = (mx + mw) - (px + pw) <= EDGE_TOLERANCE
    else:
        half = notif_width / 2
        covers = _overlap(px, px + pw, mx + mw / 2 - half, mx + mw / 2 + half)
    return extent if covers else None


def compute_offset(panels=None, monitors=None, position=None):
    """(side, padding) the popups need: side is "top" or "bottom"; padding is None when the
    base gap is enough."""
    pos_x, pos_y, notif_width = position or read_position()
    side = "top" if pos_y == "top" else "bottom"
    if pos_y == "center":
        return (side, None)
    panels = read_panels() if panels is None else panels
    monitors = read_monitors() if monitors is None else monitors
    best = None
    best_monitor = None
    for panel in panels:
        focused = [m for m in monitors if m.get("focused")]
        candidates = focused or monitors or [{
            "x": panel["monitor"][0], "y": panel["monitor"][1],
            "w": panel["monitor"][2], "h": panel["monitor"][3],
            "reserved": [0, 0, 0, 0], "focused": True,
        }]
        for mon in candidates:
            extent = panel_clearance(panel, mon, pos_x, pos_y, notif_width)
            if extent is None:
                continue
            reserved = mon["reserved"][1] if side == "top" else mon["reserved"][3]
            padding = extent + BASE_GAP - reserved
            if best is None or padding > best:
                best, best_monitor = padding, mon
    if best is None or best <= BASE_GAP:
        return (side, None)
    if best_monitor is not None:
        rl, rt, rr, rb = best_monitor["reserved"]
        room = best_monitor["h"] - rt - rb - BASE_GAP - MIN_VISIBLE
        best = min(best, max(BASE_GAP, room))
    if best <= BASE_GAP:
        return (side, None)
    return (side, int(round(best)))


def popup_dim_css(cfg_home=None):
    """Return a swaync .blank-window override when bar.json changes popup_dim from defaults."""
    base = cfg_home if cfg_home is not None else config_home()
    enabled, opacity = True, 0.20
    try:
        with open(os.path.join(base, "demiarch", "bar.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    if isinstance(cfg, dict):
        if isinstance(cfg.get("popup_dim"), bool):
            enabled = cfg["popup_dim"]
        value = cfg.get("popup_dim_opacity", opacity)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = float(value)
            if value == value and abs(value) != float("inf"):
                opacity = max(0.0, min(1.0, value))
    if not enabled or opacity <= 0.0:
        return "blankwindow, .blank-window { background: transparent; }\n"
    if abs(opacity - 0.20) > 1e-6:
        return f"blankwindow, .blank-window {{ background: alpha(shade(@surface, 0.5), {opacity:.4f}); }}\n"
    return ""


def offset_css(side, padding):
    dim_rule = popup_dim_css()
    if padding is None:
        return "/* demiArch #384: no panel covers the notification corner. */\n" + dim_rule
    return ("/* demiArch #384: written by notification-clearance.py while a panel is open. */\n"
            f".floating-notifications {{ padding-{side}: {int(padding)}px; }}\n" + dim_rule)


def _swaync_running():
    try:
        out = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "swaync"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=5, check=False)
        return out.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _reload_css():
    if not _swaync_running():
        return  # nothing to reload; swaync reads the file when it starts
    try:
        subprocess.run(["swaync-client", "-rs"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def write_offset(side, padding, reload=True):
    """Write the offset CSS when it changed; reload swaync's CSS then. Returns True on change."""
    path = offset_path()
    text = offset_css(side, padding)
    try:
        with open(path, encoding="utf-8") as fh:
            if fh.read() == text:
                return False
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".demiarch-panel-offset-", suffix=".tmp",
                                   dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.chmod(tmp, 0o644)  # readable by swaync, like the other style files
            os.replace(tmp, path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
    except OSError:
        return False
    if reload:
        _reload_css()
    return True


def apply_once():
    side, padding = compute_offset()
    write_offset(side, padding)
    return side, padding


def event_socket():
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
    runtime = runtime_dir()
    dirs = ([os.path.join(runtime, "hypr")] if runtime else []) + ["/tmp/hypr"]
    if sig:
        for d in dirs:
            p = os.path.join(d, sig, ".socket2.sock")
            if os.path.exists(p):
                return p
    newest = None
    for d in dirs:
        for p in glob.glob(os.path.join(d, "*", ".socket2.sock")):
            if newest is None or os.path.getmtime(p) > os.path.getmtime(newest):
                newest = p
    return newest


def watch():
    runtime = runtime_dir()
    if not runtime or not state_dir():
        print("notification-clearance: runtime directory is not a private directory of this "
              "user; not starting", file=sys.stderr)
        return 1
    lock_path = os.path.join(runtime, f"demiarch-panel-clearance.{os.getuid()}.lock")
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as err:
        print(f"notification-clearance: cannot open lock {lock_path}: {err}", file=sys.stderr)
        return 1
    lock = os.fdopen(fd, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0

    stopping = {"flag": False}

    def stop(*_args):
        stopping["flag"] = True

    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, stop)

    sock = None
    sock_checked = 0.0
    try:
        while not stopping["flag"]:
            if sock is None and time.monotonic() - sock_checked > 2:
                sock_checked = time.monotonic()
                path = event_socket()
                if path:
                    try:
                        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        sock.connect(path)
                    except OSError:
                        sock = None
            readers = [sock] if sock is not None else []
            try:
                ready, _, _ = select.select(readers, [], [], POLL_SECONDS)
            except InterruptedError:
                ready = []
            if ready:
                try:
                    chunk = sock.recv(65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    sock.close()
                    sock = None
                else:
                    pass  # any event wakes the loop, which recomputes below
            # Every wake-up recomputes: panel files, dead panel processes and position
            # changes do not all raise Hyprland events. The CSS is only rewritten on change.
            apply_once()
    finally:
        write_offset("bottom", None)
        if sock is not None:
            sock.close()
    return 0


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "watch":
        return watch()
    if cmd == "apply":
        apply_once()
        return 0
    if cmd == "reset":
        write_offset("bottom", None)
        return 0
    if cmd == "status":
        side, padding = compute_offset()
        print(f"side: {side}")
        print(f"padding: {'base' if padding is None else str(padding) + 'px'}")
        return 0
    print("usage: notification-clearance.py watch | apply | reset | status", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
