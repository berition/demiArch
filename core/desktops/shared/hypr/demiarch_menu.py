#!/usr/bin/env python3
"""Native GTK3 + gtk-layer-shell menu engine for demiArch.

Replaces rofi dmenu popups (Power menu, Settings Hub, Update channel, Windows,
Title bars, Notifications, Updates right-click menu) with a shared, matugen-themed
GTK3 layer-shell menu supporting both centered keybind launches and corner-anchored
bar launches.

Usage:
  demiarch_menu.py run [OPTIONS]       open a menu and print the chosen item
  demiarch_menu.py daemon              run the pre-warmed resident menu daemon
  demiarch_menu.py status [--json]     show active menu state and last action
  demiarch_menu.py last [--json]       show the last recorded menu action
  demiarch_menu.py close [--menu-id ID] close an open menu cleanly
"""
import argparse
import datetime
import fcntl
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

MENU_CLASS = "org.demiarch.menu"
MENU_NAMESPACE = "demiarch-menu"
MENU_BACKDROP_NAMESPACE = "demiarch-menu-backdrop"
BAR_HEIGHT = 44

ANCHOR_ALIASES = {
    "": "center",
    "center": "center",
    "centre": "center",
    "top-left": "northwest",
    "top-right": "northeast",
    "bottom-left": "southwest",
    "bottom-right": "southeast",
    "top": "north",
    "bottom": "south",
    "left": "west",
    "right": "east",
    "northwest": "northwest",
    "northeast": "northeast",
    "southwest": "southwest",
    "southeast": "southeast",
    "north": "north",
    "south": "south",
    "west": "west",
    "east": "east",
}

ANCHOR_EDGES = {
    "center": (),
    "northwest": ("top", "left"),
    "northeast": ("top", "right"),
    "southwest": ("bottom", "left"),
    "southeast": ("bottom", "right"),
    "north": ("top",),
    "south": ("bottom",),
    "west": ("left",),
    "east": ("right"),
}
ANCHOR_EDGES["east"] = ("right",)

BOTTOM_UP_ANCHORS = frozenset({"southwest", "southeast", "south"})

DEFAULT_PALETTE = {
    "surface": "#131318",
    "container": "#1f1f25",
    "text": "#e4e1e9",
    "muted": "#918f9a",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "urgent": "#ffb4ab",
}

MENU_CSS = """
window.demiarch-menu-window {{
  background-color: transparent;
  background-image: none;
}}
.demiarch-menu-frame {{
  background-color: alpha({surface}, 0.88);
  color: {text};
  border-style: solid;
  border-color: alpha({primary}, 0.55);
  border-width: 2px;
  border-radius: 10px;
  padding: 10px;
  font-family: "Maple Mono NF", "Noto Sans", sans-serif;
  font-style: italic;
  font-size: 11pt;
}}
.demiarch-menu-frame.center {{
  border-radius: 10px;
  border-width: 2px;
}}
.demiarch-menu-frame.northwest {{
  border-radius: 0 0 10px 0;
  border-width: 0 2px 2px 0;
}}
.demiarch-menu-frame.northeast {{
  border-radius: 0 0 0 10px;
  border-width: 0 0 2px 2px;
}}
.demiarch-menu-frame.southwest {{
  border-radius: 0 10px 0 0;
  border-width: 2px 2px 0 0;
}}
.demiarch-menu-frame.southeast {{
  border-radius: 10px 0 0 0;
  border-width: 2px 0 0 2px;
}}
.demiarch-menu-frame.north {{
  border-radius: 0 0 10px 10px;
  border-width: 0 2px 2px 2px;
}}
.demiarch-menu-frame.south {{
  border-radius: 10px 10px 0 0;
  border-width: 2px 2px 0 2px;
}}
.demiarch-menu-frame.west {{
  border-radius: 0 10px 10px 0;
  border-width: 2px 2px 2px 0;
}}
.demiarch-menu-frame.east {{
  border-radius: 10px 0 0 10px;
  border-width: 2px 0 2px 2px;
}}
.demiarch-menu-header {{
  padding: 2px 6px 8px 6px;
  border-bottom: 1px solid alpha({primary}, 0.22);
  margin-bottom: 6px;
}}
.demiarch-menu-frame.bottom-up .demiarch-menu-header {{
  padding: 8px 6px 2px 6px;
  border-bottom: none;
  border-top: 1px solid alpha({primary}, 0.22);
  margin-bottom: 0;
  margin-top: 6px;
}}
.demiarch-menu-title {{
  color: {primary};
  font-weight: bold;
  font-size: 11.5pt;
}}
.demiarch-menu-subtitle {{
  color: {muted};
  font-size: 9.5pt;
}}
.demiarch-menu-search {{
  background-color: {container};
  color: {text};
  border: 1px solid alpha({primary}, 0.35);
  border-radius: 7px;
  padding: 6px 10px;
  margin-bottom: 6px;
  caret-color: {primary};
}}
.demiarch-menu-frame.bottom-up .demiarch-menu-search {{
  margin-bottom: 0;
  margin-top: 6px;
}}
.demiarch-menu-search:focus {{
  border-color: {primary};
}}
.demiarch-menu-scroll, .demiarch-menu-scroll viewport, .demiarch-menu-list {{
  background-color: transparent;
}}
.demiarch-menu-list row {{
  background-color: transparent;
  border: 1px solid transparent;
  border-radius: 7px;
  padding: 7px 10px;
  margin: 2px 0;
  transition: background-color 80ms ease, border-color 80ms ease;
}}
.demiarch-menu-list row:selected,
.demiarch-menu-list row:selected:hover {{
  background-color: alpha({primary}, 0.22);
  border-color: {primary};
}}
/* Only the selected row draws a highlight. A hovered but unselected row (pointer
   resting on a row after keyboard navigation, or between crossing events) stays
   plain, so two entries can never appear highlighted at once. */
.demiarch-menu-list row:hover:not(:selected) {{
  background-color: transparent;
  background-image: none;
  border-color: transparent;
}}
.demiarch-menu-list row.demiarch-menu-row-destructive .demiarch-menu-label {{
  color: {urgent};
}}
.demiarch-menu-list row.demiarch-menu-row-destructive:selected,
.demiarch-menu-list row.demiarch-menu-row-destructive:selected:hover {{
  background-color: alpha({urgent}, 0.18);
  border-color: {urgent};
}}
.demiarch-menu-list row.demiarch-menu-row-accent .demiarch-menu-label {{
  color: {tertiary};
}}
.demiarch-menu-list row.demiarch-menu-row-accent:selected,
.demiarch-menu-list row.demiarch-menu-row-accent:selected:hover {{
  background-color: alpha({tertiary}, 0.18);
  border-color: {tertiary};
}}
.demiarch-menu-label {{
  color: {text};
  font-weight: bold;
}}
.demiarch-menu-row-sub {{
  color: {muted};
  font-size: 9.5pt;
}}
.demiarch-menu-badge {{
  background-color: {primary};
  color: {surface};
  border-radius: 6px;
  padding: 1px 7px;
  font-size: 8.5pt;
  font-weight: bold;
}}
.demiarch-menu-shortcut {{
  color: {muted};
  font-size: 9pt;
}}
.demiarch-menu-glyph {{
  color: {primary};
  font-style: normal;
  font-size: 12pt;
  min-width: 20px;
}}
.demiarch-menu-list row.demiarch-menu-row-destructive .demiarch-menu-glyph {{
  color: {urgent};
}}
.demiarch-menu-list row.demiarch-menu-row-accent .demiarch-menu-glyph {{
  color: {tertiary};
}}
.demiarch-menu-sep {{
  background-color: alpha({primary}, 0.22);
  min-height: 1px;
  margin: 4px 6px;
}}
/* Section dividers are their own non-selectable rows, outside any item's
   highlight box, so separated items keep the same highlight height as others. */
.demiarch-menu-list row.demiarch-menu-sep-row,
.demiarch-menu-list row.demiarch-menu-sep-row:hover,
.demiarch-menu-list row.demiarch-menu-sep-row:selected {{
  background-color: transparent;
  background-image: none;
  border-color: transparent;
  border-width: 0;
  border-radius: 0;
  padding: 0;
  margin: 0;
}}
.demiarch-menu-empty {{
  color: {muted};
  padding: 12px 8px;
}}
"""


def normalize_anchor(value):
    """Normalize --anchor / --corner names to canonical compass anchors."""
    if value is None:
        return "center"
    key = str(value).strip().lower()
    if key in ANCHOR_ALIASES:
        return ANCHOR_ALIASES[key]
    raise ValueError(f"unknown anchor/corner '{value}'")


def is_bottom_up_anchor(anchor):
    """True for bottom-bar anchors where menus populate upwards away from the bar."""
    return normalize_anchor(anchor) in BOTTOM_UP_ANCHORS


def compute_placement(anchor, width, height, bar_height=BAR_HEIGHT, monitor_geom=None):
    """Pure placement math for layer-shell edges, margins, and fallback (x, y).

    monitor_geom, when provided, is a dict/tuple (x, y, w, h) or {"x","y","width","height"}.
    """
    norm = normalize_anchor(anchor)
    edges = list(ANCHOR_EDGES[norm])
    margins = {"top": 0, "bottom": 0, "left": 0, "right": 0}
    if monitor_geom is None:
        mx, my, mw, mh = 0, 0, 1920, 1080
    elif isinstance(monitor_geom, dict):
        mx = int(monitor_geom.get("x", 0))
        my = int(monitor_geom.get("y", 0))
        mw = int(monitor_geom.get("width", 1920))
        mh = int(monitor_geom.get("height", 1080))
    else:
        mx, my, mw, mh = (int(v) for v in monitor_geom)

    w = max(1, int(width))
    h = max(1, int(height))
    bh = max(0, int(bar_height))

    if norm == "center":
        x = mx + max(0, (mw - w) // 2)
        y = my + max(0, (mh - h) // 2)
    else:
        if "left" in edges:
            x = mx
        elif "right" in edges:
            x = mx + max(0, mw - w)
        else:
            x = mx + max(0, (mw - w) // 2)

        if "top" in edges:
            y = my
        elif "bottom" in edges:
            y = my + max(0, mh - h)
        else:
            y = my + max(0, (mh - h) // 2)

    max_height = max(120, mh - bh)
    return {
        "anchor": norm,
        "edges": edges,
        "margins": margins,
        "fallback_x": x,
        "fallback_y": y,
        "max_height": max_height,
        "bottom_up": norm in BOTTOM_UP_ANCHORS,
    }


def _secure_runtime_dir(environ=None):
    """Return XDG_RUNTIME_DIR, or a user-private 0700 fallback directory in /tmp."""
    env = os.environ if environ is None else environ
    xdg = env.get("XDG_RUNTIME_DIR")
    if xdg:
        return xdg
    uid = os.getuid()
    fallback = f"/tmp/demiarch-runtime-{uid}"
    try:
        os.mkdir(fallback, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(fallback)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o777) != 0o700:
        raise RuntimeError(
            f"unsafe runtime fallback directory {fallback!r}: "
            f"expected directory owned by uid {uid} with mode 0700"
        )
    return fallback


def state_dir():
    base = _secure_runtime_dir()
    path = os.path.join(base, f"demiarch-menu-{os.getuid()}")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def active_file():
    return os.path.join(state_dir(), "active.json")


def last_file():
    return os.path.join(state_dir(), "last.json")


def lock_file():
    return os.path.join(state_dir(), "menu.lock")


def _process_is_menu_daemon():
    """True when this process is the resident menu daemon (argv contains 'daemon')."""
    try:
        with open("/proc/self/cmdline", "rb") as fh:
            args = fh.read().split(b"\0")
    except OSError:
        return False
    return b"daemon" in args[1:]


def daemon_socket_path():
    return os.path.join(state_dir(), "menu.sock")


def daemon_lock_file():
    return os.path.join(state_dir(), "daemon.lock")


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_pid(pid, timeout_s=0.5):
    if not _pid_alive(pid):
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return True
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.025)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return True
    time.sleep(0.05)
    return not _pid_alive(pid)


def _close_rofi_if_open():
    """Replace an open rofi app drawer without spawning subprocesses."""
    uid = os.getuid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            with open(f"/proc/{pid}/comm", "rb") as fh:
                if fh.read().strip() == b"rofi":
                    os.kill(pid, signal.SIGTERM)
        except OSError:
            continue


def app_launcher_pidfile():
    base = _secure_runtime_dir()
    return os.path.join(base, f"demiarch-app-launcher.{os.getuid()}.pid")


def app_launcher_socket_path():
    base = _secure_runtime_dir()
    return os.path.join(base, f"demiarch-app-launcher.{os.getuid()}.sock")


def _app_launcher_cmdline(pid):
    """Return argv for a live process of this account, or None."""
    if not _pid_alive(pid):
        return None
    try:
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return None
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
    except OSError:
        return None


def _app_launcher_script_args(pid):
    """Return arguments passed to app-launcher.py if pid is running it directly, else None."""
    args = _app_launcher_cmdline(pid)
    if not args:
        return None
    exe = os.path.basename(args[0])
    if exe == "app-launcher.py":
        return args[1:]
    if exe.startswith("python"):
        i = 1
        while i < len(args):
            tok = args[i]
            if tok in ("-c", "-m"):
                return None
            if tok.startswith("-"):
                i += 2 if tok in ("-W", "-X") else 1
                continue
            if os.path.basename(tok) == "app-launcher.py":
                return args[i + 1 :]
            return None
    return None


def _is_app_launcher(pid, include_daemon=True):
    """True when pid is a live process of this account running app-launcher.py."""
    script_args = _app_launcher_script_args(pid)
    if script_args is None:
        return False
    if not include_daemon and "--daemon" in script_args:
        return False
    return True


def _is_app_launcher_daemon(pid):
    """True when pid is a live resident app-launcher.py --daemon process."""
    script_args = _app_launcher_script_args(pid)
    return script_args is not None and "--daemon" in script_args


def _dismiss_app_launcher_daemon(timeout_s=0.5):
    """Ask the resident app launcher daemon to hide its drawer without exiting."""
    sock_path = app_launcher_socket_path()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(sock_path)
            sock.sendall(b"dismiss\n")
            sock.shutdown(socket.SHUT_WR)
            reply = sock.recv(256).decode("utf-8", "replace").strip()
            return reply in ("closed", "ok")
    except OSError:
        return False


def _app_launcher_pids():
    """Pids of this account's open native app drawer (app-launcher.py).

    The open-state pid file is trusted only when it still names an app-launcher.py process;
    a stale or reused pid is dropped. Without a usable pid file, fall back to scanning /proc
    for non-daemon one-shot instances so an idle resident --daemon is never targeted.
    """
    path = app_launcher_pidfile()
    pids = []
    if os.path.exists(path):
        pid = None
        try:
            with open(path, encoding="utf-8") as fh:
                pid = int(fh.read().strip())
        except (OSError, ValueError):
            pid = None
        if pid is not None and _is_app_launcher(pid):
            pids.append(pid)
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    if not pids:
        try:
            entries = os.listdir("/proc")
        except OSError:
            entries = []
        for name in entries:
            if (
                name.isdigit()
                and int(name) != os.getpid()
                and _is_app_launcher(int(name), include_daemon=False)
            ):
                pids.append(int(name))
    return pids


def close_app_launcher():
    """Close an open native app drawer so menus never stack on top of it.

    Daemon-backed drawers are dismissed over the daemon socket so the resident process
    stays warm in memory. One-shot app-launcher.py instances (and unresponsive daemons)
    are terminated directly.
    """
    pids = _app_launcher_pids()
    if not pids:
        return False
    closed = False
    for pid in pids:
        if _is_app_launcher_daemon(pid):
            if _dismiss_app_launcher_daemon():
                closed = True
                continue
        _terminate_pid(pid)
        closed = True
        try:
            os.remove(app_launcher_pidfile())
        except OSError:
            pass
    return closed


def _send_daemon_request(payload, timeout_s=None):
    """Send a JSON request to the resident menu daemon; return parsed reply or None."""
    sock_path = daemon_socket_path()
    if not os.path.exists(sock_path):
        return None
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(0.35)
        sock.connect(sock_path)
        sock.settimeout(timeout_s)
        data = (json.dumps(payload) + "\n").encode("utf-8")
        sock.sendall(data)
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
        sock.close()
        raw = b"".join(chunks).decode("utf-8", "replace").strip()
        return json.loads(raw) if raw else None
    except (OSError, json.JSONDecodeError):
        return None


def _spawn_background_daemon():
    """Start a detached resident menu daemon in the background so future opens are instant."""
    if os.environ.get("DEMIARCH_MENU_NO_DAEMON") == "1":
        return False
    if os.environ.get("DEMIARCH_MENU_AUTO_DAEMON", "1") == "0":
        return False
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False
    if _send_daemon_request({"cmd": "ping"}, timeout_s=0.15) is not None:
        return True
    env = os.environ.copy()
    for key in ("DEMIARCH_PANEL_TIMING_ID", "DEMIARCH_PANEL_TIMING_FILE"):
        env.pop(key, None)
    ld = env.get("LD_PRELOAD", "")
    if ld:
        kept = [tok for tok in ld.split(":") if tok and "libgtk-layer-shell" not in tok]
        if kept:
            env["LD_PRELOAD"] = ":".join(kept)
        else:
            env.pop("LD_PRELOAD", None)
    try:
        subprocess.Popen(
            [sys.executable, os.path.realpath(__file__), "daemon"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=env,
        )
        return True
    except OSError:
        return False


def get_active_menu():
    data = _read_json(active_file())
    if not data:
        return None
    if not _pid_alive(data.get("pid")):
        try:
            os.remove(active_file())
        except OSError:
            pass
        return None
    return data


def record_last(menu_id, title, anchor, outcome, selected=None):
    entry = {
        "menu_id": menu_id,
        "title": title,
        "anchor": anchor,
        "outcome": outcome,
        "timestamp": _now_iso(),
    }
    if selected is not None:
        entry["selected_id"] = selected.get("id")
        entry["selected_index"] = selected.get("index")
        entry["selected_label"] = selected.get("label")
    try:
        _write_json(last_file(), entry)
    except OSError:
        pass
    return entry


def acquire_menu_slot(menu_id, title, anchor, toggle=True):
    """Coordinate single-instance menu toggle/replace under flock.

    Returns "toggled_off" if the same menu_id was already open and was closed,
    or "proceed" if this process now owns active.json.
    """
    with open(lock_file(), "w", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        existing = get_active_menu()
        if existing is not None:
            existing_pid = existing.get("pid")
            existing_id = existing.get("menu_id")
            if existing.get("daemon"):
                _send_daemon_request({"cmd": "close"}, timeout_s=0.5)
            elif existing_pid != os.getpid():
                _terminate_pid(existing_pid)
            try:
                os.remove(active_file())
            except OSError:
                pass
            if toggle and existing_id == menu_id:
                record_last(menu_id, title, anchor, "toggled_off")
                return "toggled_off"
        _close_rofi_if_open()
        close_app_launcher()
        _write_json(active_file(), {
            "menu_id": menu_id,
            "pid": os.getpid(),
            "title": title,
            "anchor": anchor,
            "started_at": _now_iso(),
        })
        return "proceed"


def release_menu_slot():
    data = _read_json(active_file())
    if data and data.get("pid") == os.getpid():
        try:
            os.remove(active_file())
        except OSError:
            pass


def close_active_menu(menu_id=None, token=None):
    # Try daemon socket first so closing an open menu never kills the resident daemon.
    request = {"cmd": "close", "menu_id": menu_id}
    if token:
        request["token"] = str(token)
    reply = _send_daemon_request(request, timeout_s=0.5)
    if isinstance(reply, dict) and reply.get("stale"):
        # Keep the active record of the menu that opened after this close was sent.
        return False
    if isinstance(reply, dict) and "closed" in reply:
        if reply["closed"]:
            return True
    with open(lock_file(), "w", encoding="utf-8") as lfh:
        fcntl.flock(lfh.fileno(), fcntl.LOCK_EX)
        existing = get_active_menu()
        if existing is None:
            return False
        if menu_id and existing.get("menu_id") != menu_id:
            return False
        if not existing.get("daemon"):
            _terminate_pid(existing.get("pid"))
        try:
            os.remove(active_file())
        except OSError:
            pass
        return True


def _import_panel_sort():
    here = os.path.dirname(os.path.realpath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        import panel_sort

        return panel_sort
    except ImportError:
        return None


def normalize_items(raw_items):
    """Normalize menu items into a consistent list of dicts."""
    items = []
    for idx, raw in enumerate(raw_items):
        if isinstance(raw, str):
            raw = {"id": str(idx), "label": raw}
        elif not isinstance(raw, dict):
            continue
        label = str(raw.get("label", "")).strip()
        if not label:
            continue
        item_id = str(raw.get("id", idx))
        style = str(raw.get("style", "normal")).strip().lower()
        if style not in ("normal", "accent", "destructive"):
            style = "normal"
        items.append({
            "index": idx,
            "id": item_id,
            "label": label,
            "subtitle": str(raw.get("subtitle") or "").strip(),
            "icon": str(raw.get("icon") or "").strip(),
            "badge": str(raw.get("badge") or "").strip(),
            "shortcut": str(raw.get("shortcut") or "").strip(),
            "keywords": str(raw.get("keywords") or "").strip(),
            "style": style,
            "active": bool(raw.get("active", False)),
            "separator_before": bool(raw.get("separator_before", False)),
        })
    return items


def filter_items(items, query):
    """Case-insensitive filter matching label, subtitle, keywords, badge, and id."""
    q = (query or "").strip().lower()
    if not q:
        return list(items)
    tokens = q.split()
    matched = []
    for item in items:
        haystack = " ".join((
            item["label"],
            item["subtitle"],
            item["keywords"],
            item["badge"],
            item["id"],
        )).lower()
        if all(tok in haystack for tok in tokens):
            matched.append(item)
    return matched


def parse_stdin_items(text, fmt="auto"):
    """Parse menu items from JSON, TSV, or plain lines."""
    stripped = text.strip()
    if not stripped:
        return {}, []
    if fmt == "json" or (fmt == "auto" and stripped[0] in ("{", "[")):
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed, normalize_items(parsed.get("items", []))
        if isinstance(parsed, list):
            return {}, normalize_items(parsed)
        raise ValueError("JSON menu spec must be an object or array")
    rows = []
    for idx, line in enumerate(text.splitlines()):
        if not line.strip():
            continue
        if fmt == "tsv" or (fmt == "auto" and "\t" in line):
            parts = line.split("\t")
            row = {
                "id": parts[0] if len(parts) > 0 and parts[0] else str(idx),
                "label": parts[1] if len(parts) > 1 else parts[0],
                "subtitle": parts[2] if len(parts) > 2 else "",
                "icon": parts[3] if len(parts) > 3 else "",
                "keywords": parts[4] if len(parts) > 4 else "",
                "badge": parts[5] if len(parts) > 5 else "",
                "style": parts[6] if len(parts) > 6 else "normal",
            }
            rows.append(row)
        else:
            rows.append({"id": str(idx), "label": line.strip()})
    return {}, normalize_items(rows)


def _read_palette_fast():
    """Read matugen colors from waybar/colors.css without importing GTK."""
    import re
    pal = dict(DEFAULT_PALETTE)
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(cfg, "waybar", "colors.css")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return pal
    for name, value in re.findall(r"@define-color\s+([A-Za-z_]+)\s+(#[0-9a-fA-F]{6})\s*;", text):
        if name in pal:
            pal[name] = value
    return pal


def _colors_file_signature():
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(cfg, "waybar", "colors.css")
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def build_menu_css(colors=None):
    pal = dict(DEFAULT_PALETTE)
    if colors is not None:
        pal.update(colors)
    elif _GTK_CACHE.get("dg") is not None:
        pal.update(_GTK_CACHE["dg"].palette())
    else:
        pal.update(_read_palette_fast())
    return MENU_CSS.format(**pal)


def _is_icon_name(icon):
    """Heuristic: ASCII icon theme names use Gtk.Image; unicode glyphs render as labels."""
    if not icon:
        return False
    return all(ord(ch) < 128 for ch in icon) and ("-" in icon or icon.isalnum() or "_" in icon)


# Lazy GTK loader: CLI subcommands (status/last/close/--dry-run) and daemon clients
# avoid the ~110ms PyGObject/GTK3 cold import completely.
_GTK_CACHE = {}
_CSS_PROVIDER = None


def _ensure_gtk():
    if _GTK_CACHE:
        return _GTK_CACHE
    try:
        # Load demiarch_gtk FIRST so libgtk-layer-shell is preloaded before GTK/libwayland-client.
        import demiarch_gtk as _dg
        from gi.repository import Gdk as _Gdk, GLib as _GLib, Gtk as _Gtk, Pango as _Pango
        has_gtk = True
    except ImportError:
        _dg = None
        _Gdk = _GLib = _Gtk = _Pango = None
        has_gtk = False

    _GTK_CACHE["dg"] = _dg
    _GTK_CACHE["Gdk"] = _Gdk
    _GTK_CACHE["GLib"] = _GLib
    _GTK_CACHE["Gtk"] = _Gtk
    _GTK_CACHE["Pango"] = _Pango
    _GTK_CACHE["HAS_GTK"] = has_gtk
    if _dg is not None:
        global BAR_HEIGHT
        BAR_HEIGHT = _dg.BAR_HEIGHT

    if has_gtk:
        _GTK_CACHE["_MenuBackdrop"] = _define_menu_backdrop(_dg, _Gdk, _Gtk)
        _GTK_CACHE["MenuWindow"] = _define_menu_window(_dg, _Gdk, _GLib, _Gtk, _Pango)
    else:
        _GTK_CACHE["_MenuBackdrop"] = None
        _GTK_CACHE["MenuWindow"] = None
    return _GTK_CACHE


def __getattr__(name):
    if name in ("MenuWindow", "_MenuBackdrop", "HAS_GTK", "dg", "Gdk", "GLib", "Gtk", "Pango"):
        cache = _ensure_gtk()
        return cache[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")



def _define_menu_backdrop(dg, Gdk, Gtk):
    class _MenuBackdrop:
        """Fullscreen transparent layer-shell click catcher to dismiss the menu on outside click."""

        def __init__(self, on_click, monitor=None):
            self.on_click = on_click
            self.windows = []
            LayerShell = dg._layer_shell() if dg is not None else None
            display = Gdk.Display.get_default() if Gdk is not None else None
            if LayerShell is None or display is None or not LayerShell.is_supported():
                return
            # Hyprland's menu-backdrop-dim rule (dim_around = true) already dims
            # demiarch-menu-backdrop; keep the surface transparent to avoid double-dimming (#691).
            for index in range(display.get_n_monitors()):
                win = Gtk.Window()
                win.set_app_paintable(True)
                visual = win.get_screen().get_rgba_visual()
                if visual:
                    win.set_visual(visual)
                LayerShell.init_for_window(win)
                LayerShell.set_namespace(win, MENU_BACKDROP_NAMESPACE)
                LayerShell.set_layer(win, LayerShell.Layer.TOP)
                LayerShell.set_exclusive_zone(win, -1)
                LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.NONE)
                for edge in (
                    LayerShell.Edge.TOP,
                    LayerShell.Edge.BOTTOM,
                    LayerShell.Edge.LEFT,
                    LayerShell.Edge.RIGHT,
                ):
                    LayerShell.set_anchor(win, edge, True)
                mon = display.get_monitor(index)
                if mon is not None:
                    LayerShell.set_monitor(win, mon)
                win.add(Gtk.DrawingArea())
                win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
                win.connect("button-press-event", self._clicked)
                win.connect("delete-event", lambda *_: True)
                self.windows.append(win)

        def _clicked(self, *_):
            self.on_click()
            return True

        def show(self):
            for win in self.windows:
                win.show_all()

        def destroy(self):
            for win in self.windows:
                win.destroy()
            self.windows = []

    return _MenuBackdrop


def _define_menu_window(dg, Gdk, GLib, Gtk, Pango):
    _MenuBackdrop = _GTK_CACHE["_MenuBackdrop"]

    class MenuWindow(Gtk.Window):
        """Native GTK3 + gtk-layer-shell popup menu."""

        def __init__(
            self,
            items,
            title="Menu",
            subtitle="",
            anchor="center",
            width=320,
            searchable=False,
            placeholder="Search...",
            on_finish=None,
            menu_id=None,
        ):
            super().__init__(title=title)
            self.all_items = normalize_items(items)
            self.visible_items = list(self.all_items)
            self.menu_id = menu_id
            self.menu_title = title
            self.menu_subtitle = subtitle
            self.anchor = normalize_anchor(anchor)
            self.bottom_up = is_bottom_up_anchor(self.anchor)
            self.menu_width = max(200, int(width))
            self.searchable = bool(searchable)
            # Only the Settings Hub menu gets the sort button (#603).
            self.sort_panel = None
            if self.searchable and menu_id == "settings":
                self.sort_panel = "settings"
            self.sort_button = None
            self.placeholder = placeholder
            self.selected_item = None
            self.cancelled = False
            self._placed = False
            self._backdrop = None
            self._rows = []
            self._last_pointer_root = None
            self._on_finish = on_finish
            self._finished = False
            self._locked_scroll_height = None
            self._locked_window_height = None

            self.set_decorated(False)
            self.set_resizable(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_app_paintable(True)
            visual = self.get_screen().get_rgba_visual()
            if visual:
                self.set_visual(visual)
            self.set_size_request(self.menu_width, -1)
            self.get_style_context().add_class("demiarch-menu-window")

            frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            frame.get_style_context().add_class("demiarch-menu-frame")
            frame.get_style_context().add_class(self.anchor)
            if self.bottom_up:
                frame.get_style_context().add_class("bottom-up")
            self.frame = frame
            self.add(frame)

            self.header_box = None
            if self.menu_title or self.menu_subtitle:
                header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                header.get_style_context().add_class("demiarch-menu-header")
                if self.menu_title:
                    t_lbl = Gtk.Label(label=self.menu_title, xalign=0)
                    t_lbl.get_style_context().add_class("demiarch-menu-title")
                    header.pack_start(t_lbl, True, True, 0)
                if self.menu_subtitle:
                    s_lbl = Gtk.Label(label=self.menu_subtitle, xalign=1)
                    s_lbl.get_style_context().add_class("demiarch-menu-subtitle")
                    header.pack_end(s_lbl, False, False, 0)
                self.header_box = header

            self.search_entry = None
            if self.searchable:
                entry = Gtk.Entry()
                entry.set_placeholder_text(self.placeholder)
                entry.get_style_context().add_class("demiarch-menu-search")
                entry.connect("changed", self._on_search_changed)
                self.search_entry = entry
                if self.sort_panel is not None:
                    panel_sort = _import_panel_sort()
                    if panel_sort is not None:
                        self.sort_button = panel_sort.make_sort_button(
                            self.sort_panel, self._on_sort_changed, Gtk, search=self.search_entry
                        )

            self.scroll = Gtk.ScrolledWindow()
            self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.scroll.set_propagate_natural_height(True)
            self.scroll.get_style_context().add_class("demiarch-menu-scroll")

            self.listbox = Gtk.ListBox()
            self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
            self.listbox.set_activate_on_single_click(True)
            self.listbox.set_valign(Gtk.Align.END if self.bottom_up else Gtk.Align.START)
            self.listbox.get_style_context().add_class("demiarch-menu-list")
            self.listbox.connect("row-activated", self._on_row_activated)
            self.listbox.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
            )
            self.listbox.connect("motion-notify-event", self._on_listbox_motion)
            self.scroll.add(self.listbox)

            self.empty_label = Gtk.Label(label="No matching items")
            self.empty_label.get_style_context().add_class("demiarch-menu-empty")
            self.empty_label.set_valign(Gtk.Align.END if self.bottom_up else Gtk.Align.START)
            self.listbox.set_placeholder(self.empty_label)
            self.empty_label.show()

            # Bar-outwards packing: bottom-bar anchors place header & search closest to
            # the bottom bar with the list growing upwards away from the bar.
            if self.bottom_up:
                frame.pack_start(self.scroll, True, True, 0)
                if self.search_entry is not None:
                    frame.pack_start(self._search_row(), False, False, 0)
                if self.header_box is not None:
                    frame.pack_start(self.header_box, False, False, 0)
            else:
                if self.header_box is not None:
                    frame.pack_start(self.header_box, False, False, 0)
                if self.search_entry is not None:
                    frame.pack_start(self._search_row(), False, False, 0)
                frame.pack_start(self.scroll, True, True, 0)

            self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("button-press-event", self._on_button_press)
            self.connect("key-press-event", self._on_key_press)
            self.connect("focus-out-event", self._on_focus_out)
            self.connect("destroy", self._on_destroy)
            if dg is not None and hasattr(dg, "track_panel_clearance"):
                # Notifications in the same corner move clear of this menu (#384).
                dg.track_panel_clearance(self, lambda: self.anchor)

            if self.sort_button is not None:
                self._on_search_changed(self.search_entry)
            else:
                self._populate(self.all_items)

        def _search_row(self):
            # The sort button sits to the right of the search field (#603).
            if self.sort_button is None:
                return self.search_entry
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            row.pack_start(self.search_entry, True, True, 0)
            row.pack_start(self.sort_button, False, False, 0)
            return row

        def _on_sort_changed(self, _mode):
            self._on_search_changed(self.search_entry)
            self.search_entry.grab_focus()

        def _build_row(self, item):
            row = Gtk.ListBoxRow()
            row._menu_item = item
            if item["style"] == "destructive":
                row.get_style_context().add_class("demiarch-menu-row-destructive")
            elif item["style"] == "accent":
                row.get_style_context().add_class("demiarch-menu-row-accent")

            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_valign(Gtk.Align.CENTER)

            if item["icon"]:
                if _is_icon_name(item["icon"]):
                    img = Gtk.Image.new_from_icon_name(item["icon"], Gtk.IconSize.LARGE_TOOLBAR)
                    img.set_pixel_size(18)
                    box.pack_start(img, False, False, 0)
                else:
                    glyph = Gtk.Label(label=item["icon"], xalign=0.5)
                    glyph.get_style_context().add_class("demiarch-menu-glyph")
                    box.pack_start(glyph, False, False, 0)

            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            lbl = Gtk.Label(label=item["label"], xalign=0)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.get_style_context().add_class("demiarch-menu-label")
            text_box.pack_start(lbl, False, False, 0)

            if item["subtitle"]:
                sub = Gtk.Label(label=item["subtitle"], xalign=0)
                sub.set_ellipsize(Pango.EllipsizeMode.END)
                sub.get_style_context().add_class("demiarch-menu-row-sub")
                text_box.pack_start(sub, False, False, 0)

            box.pack_start(text_box, True, True, 0)

            if item["badge"]:
                badge = Gtk.Label(label=item["badge"])
                badge.get_style_context().add_class("demiarch-menu-badge")
                badge.set_valign(Gtk.Align.CENTER)
                box.pack_end(badge, False, False, 0)

            if item["shortcut"]:
                sc = Gtk.Label(label=item["shortcut"])
                sc.get_style_context().add_class("demiarch-menu-shortcut")
                sc.set_valign(Gtk.Align.CENTER)
                box.pack_end(sc, False, False, 0)

            event_box = Gtk.EventBox()
            event_box.set_visible_window(False)
            event_box.set_above_child(True)
            event_box.add(box)
            event_box.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
            event_box.connect("enter-notify-event", self._on_row_pointer, row)
            event_box.connect("motion-notify-event", self._on_row_pointer, row)
            row.add(event_box)
            # Also catch events directly on the row (and synthetic test emissions).
            row.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
            row.connect("enter-notify-event", self._on_row_pointer, row)
            row.connect("motion-notify-event", self._on_row_pointer, row)
            return row

        def _build_separator_row(self):
            row = Gtk.ListBoxRow()
            row.set_selectable(False)
            row.set_activatable(False)
            row.set_can_focus(False)
            row.get_style_context().add_class("demiarch-menu-sep-row")
            sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            sep.get_style_context().add_class("demiarch-menu-sep")
            row.add(sep)
            return row

        def _scroll_to_anchor_edge(self):
            vadj = self.scroll.get_vadjustment()
            if vadj is None:
                return False
            if self.bottom_up:
                target = max(0.0, vadj.get_upper() - vadj.get_page_size())
            else:
                target = 0.0
            vadj.set_value(target)
            return False

        def _scroll_row_into_view(self, row):
            if row is None:
                return
            vadj = self.scroll.get_vadjustment()
            if vadj is None:
                return
            alloc = row.get_allocation()
            if alloc.height <= 0:
                return
            top = float(alloc.y)
            bottom = top + float(alloc.height)
            cur = vadj.get_value()
            page = vadj.get_page_size()
            if top < cur:
                vadj.set_value(top)
            elif bottom > cur + page:
                vadj.set_value(max(0.0, bottom - page))

        def _populate(self, items):
            for child in self.listbox.get_children():
                self.listbox.remove(child)
            self._rows = []
            self.visible_items = list(items)
            if self.bottom_up:
                # Reverse visual order so primary item (#0) sits at the bottom closest to the bar.
                for item in reversed(self.visible_items):
                    row = self._build_row(item)
                    self.listbox.add(row)
                    self._rows.append(row)
                    if item["separator_before"]:
                        self.listbox.add(self._build_separator_row())
            else:
                for item in self.visible_items:
                    if item["separator_before"]:
                        self.listbox.add(self._build_separator_row())
                    row = self._build_row(item)
                    self.listbox.add(row)
                    self._rows.append(row)
            self.listbox.show_all()
            if self._rows:
                default_logical = 0
                for i, item in enumerate(self.visible_items):
                    if item["active"]:
                        default_logical = i
                        break
                visual_idx = (len(self._rows) - 1 - default_logical) if self.bottom_up else default_logical
                self.select_index(visual_idx)
            self._scroll_to_anchor_edge()
            GLib.idle_add(self._scroll_to_anchor_edge)

        def select_index(self, index):
            if not self._rows:
                return None
            index = index % len(self._rows)
            row = self._rows[index]
            self.listbox.select_row(row)
            self._scroll_row_into_view(row)
            return row._menu_item

        def current_index(self):
            row = self.listbox.get_selected_row()
            if row is None or row not in self._rows:
                return -1
            return self._rows.index(row)

        def move_selection(self, delta):
            if not self._rows:
                return None
            cur = self.current_index()
            if cur < 0:
                return self.select_index(0 if delta >= 0 else len(self._rows) - 1)
            return self.select_index(cur + delta)

        def activate_selected(self):
            row = self.listbox.get_selected_row()
            if row is None:
                return False
            self.selected_item = row._menu_item
            self.cancelled = False
            self.close()
            return True

        def _on_button_press(self, _widget, event):
            # A second right-click toggles off non-search menus (such as the Updates menu)
            # even when the corner-anchored menu overlaps the bar icon (#691).
            if getattr(event, "button", None) == 3 and not self.searchable:
                self.cancel()
                return True
            return False

        def cancel(self):
            self.selected_item = None
            self.cancelled = True
            self.close()

        def _pointer_coords(self, widget, event):
            rx = round(getattr(event, "x_root", 0.0))
            ry = round(getattr(event, "y_root", 0.0))
            lx = getattr(event, "x", 0.0)
            ly = getattr(event, "y", 0.0)
            if (lx or ly) and widget is not None:
                # Translate into toplevel window coordinates so coordinates stay
                # invariant across scrolled viewport movement and never depend on
                # Wayland x_root/y_root (which can be 0).
                translated = widget.translate_coordinates(
                    self, int(round(lx)), int(round(ly))
                )
                if translated is not None:
                    return (translated[0], translated[1])
                if self.listbox is not None:
                    translated = widget.translate_coordinates(
                        self.listbox, int(round(lx)), int(round(ly))
                    )
                    if translated is not None:
                        return (translated[0], translated[1])
            return (rx, ry)

        def _on_listbox_motion(self, listbox, event):
            # Ignore events that bubbled up from a child row EventBox's input-only
            # GdkWindow: their event.x/event.y are relative to that child EventBox
            # (0..row_height), NOT the ListBox, so get_row_at_y(event.y) would
            # always resolve to row 0.
            ev_win = getattr(event, "window", None)
            lb_win = listbox.get_window()
            if ev_win is not None and lb_win is not None and ev_win != lb_win:
                return False
            coords = self._pointer_coords(listbox, event)
            if coords == self._last_pointer_root:
                return False
            self._last_pointer_root = coords
            row = listbox.get_row_at_y(int(event.y))
            if row is not None and row in self._rows and row.get_selectable():
                if self.listbox.get_selected_row() is not row:
                    self.listbox.select_row(row)
            return False

        def _on_row_pointer(self, widget, event, row):
            # Ignore grab/ungrab synthetic crossing events.
            mode = getattr(event, "mode", None)
            if mode in (Gdk.CrossingMode.GRAB, Gdk.CrossingMode.UNGRAB):
                return False
            # When an event originates in the row's child EventBox input-only
            # window and bubbles up to the Gtk.ListBoxRow, skip the duplicate on
            # row so we don't translate EventBox-local coords as row-local coords.
            if widget is row:
                ev_win = getattr(event, "window", None)
                row_win = row.get_window()
                if ev_win is not None and row_win is not None and ev_win != row_win:
                    return False
            # Follow the pointer only when it actually moved. Layout changes,
            # scrolling, or keyboard navigation can send crossing events with
            # unchanged coordinates; those must not undo keyboard selection.
            coords = self._pointer_coords(widget, event)
            if coords == self._last_pointer_root:
                return False
            self._last_pointer_root = coords
            if row in self._rows and row.get_selectable():
                if self.listbox.get_selected_row() is not row:
                    self.listbox.select_row(row)
            return False

        def _on_row_activated(self, _listbox, row):
            if row is not None and hasattr(row, "_menu_item"):
                self.selected_item = row._menu_item
                self.cancelled = False
                self.close()

        def _on_search_changed(self, entry):
            query = entry.get_text()
            items = self.all_items
            # The hub filters without ranking, so typed searches keep the chosen sort (#603).
            if self.sort_button is not None:
                panel_sort = _import_panel_sort()
                if panel_sort is not None:
                    items = panel_sort.sort_items(
                        items,
                        self.sort_button.sort_mode,
                        panel_sort.load_usage(self.sort_panel),
                        lambda it: it["id"],
                        lambda it: it["label"],
                    )
            self._populate(filter_items(items, query))

        def _on_key_press(self, _widget, event):
            if self.sort_button is not None:
                handled = self.sort_button.handle_sort_key(event)
                if handled is not None:
                    return handled
            key = event.keyval
            if key == Gdk.KEY_Escape:
                self.cancel()
                return True
            if key in (Gdk.KEY_Down, Gdk.KEY_KP_Down, Gdk.KEY_Tab):
                self.move_selection(1)
                return True
            if key in (Gdk.KEY_Up, Gdk.KEY_KP_Up, Gdk.KEY_ISO_Left_Tab):
                self.move_selection(-1)
                return True
            if key == Gdk.KEY_Page_Down:
                self.move_selection(6)
                return True
            if key == Gdk.KEY_Page_Up:
                self.move_selection(-6)
                return True
            if key == Gdk.KEY_Home and self._rows:
                self.select_index(len(self._rows) - 1 if self.bottom_up else 0)
                return True
            if key == Gdk.KEY_End and self._rows:
                self.select_index(0 if self.bottom_up else len(self._rows) - 1)
                return True
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.activate_selected()
                return True
            if not self.searchable:
                if key == Gdk.KEY_j:
                    self.move_selection(1)
                    return True
                if key == Gdk.KEY_k:
                    self.move_selection(-1)
                    return True
                if key == Gdk.KEY_space:
                    self.activate_selected()
                    return True
            return False

        def _register_shared_panel(self):
            # Resident daemons stay alive when a menu closes, so register a proxy pid in
            # the shared bar-panel pidfile; opening any other panel then hides this menu.
            if dg is None or not hasattr(dg, "register_resident_bar_panel"):
                return
            dismiss = None
            if _process_is_menu_daemon():
                dismiss = [sys.executable, os.path.realpath(__file__), "close"]
            dg.register_resident_bar_panel(self.menu_id or "menu", dismiss)
            self._shared_panel_token = dg.resident_bar_panel_token()

        def _guard_placement(self):
            guard = getattr(dg, "PANEL_PLACEMENT_GUARD_SEC", 0.35) if dg is not None else 0.35
            self._placement_guard_until = time.monotonic() + guard
            GLib.timeout_add(int(guard * 1000) + 20, self._close_if_unfocused)

        def _cancel_leave_close(self):
            src = getattr(self, "_leave_close_source", None)
            if src is not None:
                try:
                    GLib.source_remove(src)
                except Exception:
                    pass
                self._leave_close_source = None

        def _on_pointer_enter(self, _widget, event):
            if getattr(event, "detail", None) == Gdk.NotifyType.INFERIOR:
                return False
            self._pointer_inside = True
            self._pointer_entered = True
            self._cancel_leave_close()
            return False

        def _on_pointer_leave(self, _widget, event):
            if getattr(event, "detail", None) == Gdk.NotifyType.INFERIOR:
                return False
            self._pointer_inside = False
            if os.environ.get("DEMIARCH_MENU_NO_FOCUS_CLOSE") == "1":
                return False
            if not getattr(self, "_pointer_entered", False):
                return False
            if time.monotonic() < getattr(self, "_placement_guard_until", 0.0):
                return False
            self._cancel_leave_close()
            delay = getattr(dg, "PANEL_LEAVE_CLOSE_MS", 350) if dg is not None else 350
            self._leave_close_source = GLib.timeout_add(delay, self._close_if_pointer_left)
            return False

        def _close_if_pointer_left(self):
            self._leave_close_source = None
            if (getattr(self, "_pointer_inside", False)
                    or time.monotonic() < getattr(self, "_placement_guard_until", 0.0)
                    or not self.get_mapped()):
                return False
            self.cancel()
            return False

        def _on_focus_out(self, *_):
            if os.environ.get("DEMIARCH_MENU_NO_FOCUS_CLOSE") == "1":
                return False
            if time.monotonic() < getattr(self, "_placement_guard_until", 0.0):
                return False
            GLib.timeout_add(120, self._close_if_unfocused)
            return False

        def _close_if_unfocused(self):
            if time.monotonic() < getattr(self, "_placement_guard_until", 0.0):
                return False
            if not self.has_toplevel_focus():
                self.cancel()
            return False

        def _lock_geometry(self, max_height):
            """Lock scroll and window height once from initial items to prevent filter jitter."""
            max_scroll = max(80, min(520, max_height - 96))
            _min_list_h, nat_list_h = self.listbox.get_preferred_height_for_width(
                max(160, self.menu_width - 24)
            )
            locked_scroll = min(max_scroll, max(48, nat_list_h))
            self._locked_scroll_height = locked_scroll
            self.scroll.set_propagate_natural_height(False)
            self.scroll.set_min_content_height(locked_scroll)
            self.scroll.set_max_content_height(locked_scroll)
            self.scroll.set_size_request(-1, locked_scroll)
            _min_win_h, nat_win_h = self.get_preferred_height_for_width(self.menu_width)
            locked_win = max(80, min(max_height, nat_win_h))
            self._locked_window_height = locked_win
            self.set_size_request(self.menu_width, locked_win)
            self.set_default_size(self.menu_width, locked_win)
            return locked_win

        def _place(self):
            if self._placed:
                return
            monitor, _ = dg._monitor_for_pointer() if dg is not None else (None, 0)
            self._dim_monitor = monitor
            geom = monitor.get_geometry() if monitor is not None else None
            geom_tuple = (geom.x, geom.y, geom.width, geom.height) if geom is not None else None
            probe = compute_placement(self.anchor, self.menu_width, 200, BAR_HEIGHT, geom_tuple)
            locked_h = self._lock_geometry(probe["max_height"])
            placement = compute_placement(
                self.anchor, self.menu_width, locked_h, BAR_HEIGHT, geom_tuple
            )

            # Anchored bar menus (Power, Settings Hub, Updates, submenus) use the shared
            # floating Hyprland-window panel path (#536) for unified placement, blur & fade.
            if self.anchor != "center" and dg is not None and hasattr(dg, "FloatingPopupPlacer"):
                wm_class = dg.panel_window_class(self.anchor)
                self._panel_class = wm_class
                dg.set_window_class(wm_class)
                if hasattr(dg, "close_other_bar_panel"):
                    dg.close_other_bar_panel(self.menu_id or "menu")
                self._register_shared_panel()
                self._placer = dg.FloatingPopupPlacer(
                    self, self.anchor, wm_class,
                    on_guard=self._guard_placement,
                )
                self.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
                self.connect("enter-notify-event", self._on_pointer_enter)
                self.connect("leave-notify-event", self._on_pointer_leave)
                if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
                    self.move(placement["fallback_x"], placement["fallback_y"])
                self._placed = True
                return

            LayerShell = dg._layer_shell() if dg is not None else None
            if LayerShell is not None and LayerShell.is_supported():
                LayerShell.init_for_window(self)
                LayerShell.set_namespace(self, MENU_NAMESPACE)
                LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
                LayerShell.set_exclusive_zone(self, -1)
                LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.EXCLUSIVE)
                edge_map = {
                    "top": LayerShell.Edge.TOP,
                    "bottom": LayerShell.Edge.BOTTOM,
                    "left": LayerShell.Edge.LEFT,
                    "right": LayerShell.Edge.RIGHT,
                }
                for edge_name in placement["edges"]:
                    LayerShell.set_anchor(self, edge_map[edge_name], True)
                for edge_name, margin in placement["margins"].items():
                    if margin:
                        LayerShell.set_margin(self, edge_map[edge_name], margin)
                if monitor is not None:
                    LayerShell.set_monitor(self, monitor)
                self._placed = True
                return

            self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
            self.move(placement["fallback_x"], placement["fallback_y"])
            self._placed = True

        def show_all(self):
            self._place()
            placer = getattr(self, "_placer", None)
            hidden = bool(placer is not None and getattr(placer, "_hidden_for_placement", False))
            if self._backdrop is None:
                if placer is not None and dg is not None and hasattr(dg, "_PanelBackdrop"):
                    self._backdrop = dg._PanelBackdrop(
                        self.cancel, floating=True, placer=placer, owner=self,
                    )
                else:
                    self._backdrop = _MenuBackdrop(self.cancel, monitor=getattr(self, "_dim_monitor", None))
            if hidden:
                self._backdrop.show(hidden=True)
                placer.add_reveal_callback(self._backdrop.reveal)
            else:
                self._backdrop.show()
            super().show_all()
            if hidden:
                placer._last_trigger = "show"
                placer.schedule(initial=True)
            if self.search_entry is not None:
                self.search_entry.grab_focus()
            else:
                self.grab_focus()
            self._scroll_to_anchor_edge()
            GLib.idle_add(self._scroll_to_anchor_edge)

        def _on_destroy(self, *_):
            if (
                self.sort_panel is not None
                and not self.cancelled
                and isinstance(self.selected_item, dict)
            ):
                panel_sort = _import_panel_sort()
                if panel_sort is not None:
                    panel_sort.record_use(self.sort_panel, self.selected_item.get("id"))
            self._cancel_leave_close()
            if getattr(self, "_panel_class", None) and dg is not None and hasattr(dg, "release_resident_bar_panel"):
                token = getattr(self, "_shared_panel_token", None)
                if token is not None:
                    # A replaced menu may be destroyed after the next menu registered.
                    dg.release_resident_bar_panel(token=token)
                else:
                    dg.release_resident_bar_panel()
            placer = getattr(self, "_placer", None)
            if placer is not None:
                placer.stop()
            if self._backdrop is not None:
                self._backdrop.destroy()
                self._backdrop = None
            if not self._finished:
                self._finished = True
                if self._on_finish is not None:
                    self._on_finish(self)
                elif Gtk.main_level() > 0:
                    Gtk.main_quit()

    return MenuWindow


def install_menu_css(force_reload=False):
    global _CSS_PROVIDER
    cache = _ensure_gtk()
    if not cache["HAS_GTK"]:
        return None
    dg = cache["dg"]
    Gdk = cache["Gdk"]
    Gtk = cache["Gtk"]
    dg.init(MENU_CLASS)
    if _CSS_PROVIDER is None:
        _CSS_PROVIDER = Gtk.CssProvider()
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, _CSS_PROVIDER, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
            )
    if force_reload or _CSS_PROVIDER is not None:
        css = build_menu_css()
        panel_sort = _import_panel_sort()
        if panel_sort is not None:
            css += panel_sort.SORT_BUTTON_CSS
        _CSS_PROVIDER.load_from_data(css.encode("utf-8"))
    return _CSS_PROVIDER


def _format_selection(item, fmt):
    if fmt == "index":
        return str(item["index"])
    if fmt == "label":
        return item["label"]
    if fmt == "json":
        return json.dumps(item)
    return str(item["id"])


def cmd_status(as_json=False):
    active = get_active_menu()
    last = _read_json(last_file())
    daemon_ping = _send_daemon_request({"cmd": "ping"}, timeout_s=0.15)
    payload = {
        "open": active is not None,
        "active": active,
        "last": last,
        "state_dir": state_dir(),
        "daemon_running": daemon_ping is not None,
        "daemon_pid": daemon_ping.get("pid") if isinstance(daemon_ping, dict) else None,
    }
    if as_json:
        print(json.dumps(payload, indent=2))
        return 0
    if active:
        print(f"open: {active.get('menu_id')} (pid {active.get('pid')}, anchor {active.get('anchor')})")
    else:
        print("open: none")
    if last:
        extra = f" -> {last.get('selected_id')}" if last.get("selected_id") is not None else ""
        print(f"last: {last.get('menu_id')} ({last.get('outcome')}{extra}) at {last.get('timestamp')}")
    else:
        print("last: none")
    return 0


def cmd_last(as_json=False):
    last = _read_json(last_file())
    if as_json:
        print(json.dumps(last or {}, indent=2))
        return 0
    if not last:
        print("none")
        return 0
    extra = f" -> {last.get('selected_id')}" if last.get("selected_id") is not None else ""
    print(f"{last.get('menu_id')} ({last.get('outcome')}{extra}) at {last.get('timestamp')}")
    return 0


def cmd_close(menu_id=None, as_json=False, token=None):
    closed = close_active_menu(menu_id=menu_id, token=token)
    if as_json:
        print(json.dumps({"closed": closed, "menu_id": menu_id}))
    else:
        print("closed" if closed else "none")
    return 0


def cmd_daemon():
    """Run the pre-warmed GTK3 resident menu daemon listening on state_dir()/menu.sock."""
    cache = _ensure_gtk()
    if not cache["HAS_GTK"]:
        print("demiarch_menu: GTK3 / python-gobject is not available", file=sys.stderr)
        return 1

    GLib = cache["GLib"]
    Gtk = cache["Gtk"]
    MenuWindow = cache["MenuWindow"]
    dg = cache["dg"]

    lock_fh = open(daemon_lock_file(), "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_fh.close()
        return 0

    sock_path = daemon_socket_path()
    try:
        os.unlink(sock_path)
    except OSError:
        pass

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    os.chmod(sock_path, 0o600)
    server.listen(16)
    server.setblocking(False)

    install_menu_css(force_reload=True)
    color_sig = [_colors_file_signature()]

    current = {"win": None, "conn": None, "spec": None, "output": "id", "reason": None}

    def _reply_and_close(conn, payload):
        if conn is None:
            return
        try:
            conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass

    def _clear_active_if_ours():
        data = _read_json(active_file())
        if data and data.get("pid") == os.getpid():
            try:
                os.remove(active_file())
            except OSError:
                pass

    def _dismiss_current(reason="closed"):
        win = current["win"]
        if win is None:
            return False
        conn = current["conn"]
        spec = current["spec"]
        current["win"] = None
        current["conn"] = None
        current["spec"] = None
        current["reason"] = None
        _clear_active_if_ours()
        # Synchronously reply, release the resident bar-panel proxy, and destroy the
        # old window before a replacement menu opens. Gtk.Window.close() is async, so
        # overwriting current["conn"] before destroy closed the old client with EOF
        # (triggering its one-shot fallback and a duplicate window) and left the old
        # proxy in the pidfile for close_other_bar_panel() to SIGTERM (~750ms deadlock).
        win.selected_item = None
        win.cancelled = True
        win._finished = True
        try:
            win.hide()
        except Exception:
            pass
        if spec is not None:
            record_last(spec["menu_id"], spec["title"], spec["anchor"], reason)
        _reply_and_close(conn, {"outcome": reason})
        win.destroy()
        if (
            getattr(win, "_panel_class", None)
            and dg is not None
            and hasattr(dg, "release_resident_bar_panel")
        ):
            token = getattr(win, "_shared_panel_token", None)
            if token is not None:
                dg.release_resident_bar_panel(token=token)
            else:
                dg.release_resident_bar_panel()
        return True

    def _on_window_finish(win):
        if current["win"] is not win:
            return
        conn = current["conn"]
        spec = current["spec"]
        out_fmt = current["output"]
        reason = current["reason"]
        current["win"] = None
        current["conn"] = None
        current["spec"] = None
        current["reason"] = None
        _clear_active_if_ours()

        if win.selected_item is not None and reason is None:
            record_last(
                spec["menu_id"], spec["title"], spec["anchor"], "selected", win.selected_item
            )
            _reply_and_close(conn, {
                "outcome": "selected",
                "output": _format_selection(win.selected_item, out_fmt),
                "item": win.selected_item,
            })
        else:
            outcome = reason or "cancelled"
            record_last(spec["menu_id"], spec["title"], spec["anchor"], outcome)
            _reply_and_close(conn, {"outcome": outcome})

    def _maybe_reload_css():
        sig = _colors_file_signature()
        if sig != color_sig[0]:
            color_sig[0] = sig
            install_menu_css(force_reload=True)

    def _handle_client(conn):
        try:
            conn.settimeout(1.0)
            chunks = []
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break
            raw = b"".join(chunks).decode("utf-8", "replace").strip()
            req = json.loads(raw) if raw else {}
        except (OSError, json.JSONDecodeError):
            try:
                conn.close()
            except OSError:
                pass
            return

        cmd = req.get("cmd")
        if cmd == "ping":
            _reply_and_close(conn, {"ok": True, "pid": os.getpid()})
            return

        if cmd == "close":
            if dg is not None and hasattr(dg, "panel_close_token_is_stale") \
                    and dg.panel_close_token_is_stale(req.get("token")):
                # A close meant for an earlier open generation; the menu opened since stays.
                _reply_and_close(conn, {"closed": False, "stale": True})
                return
            target_id = req.get("menu_id")
            if current["win"] is not None:
                if target_id is None or (
                    current["spec"] and current["spec"].get("menu_id") == target_id
                ):
                    _dismiss_current("closed")
                    _reply_and_close(conn, {"closed": True})
                    return
            _reply_and_close(conn, {"closed": False})
            return

        if cmd == "run":
            spec = req.get("spec") or {}
            items = spec.get("items") or []
            if dg is not None and (
                "timing" in req or getattr(dg, "_panel_trace_forwarded", False)
                or os.environ.get("DEMIARCH_PANEL_TIMING") == "1"
            ):
                dg.forward_panel_timing(req.get("timing"))
            if dg is not None and hasattr(dg, "panel_timing_log"):
                dg.panel_timing_log(spec.get("menu_id") or "menu", "daemon_receive", anchor=spec.get("anchor"))
            if not items:
                _reply_and_close(conn, {"outcome": "error", "error": "no menu items provided"})
                return

            toggle = not bool(req.get("no_toggle", False))
            if current["win"] is not None:
                prev_id = current["spec"].get("menu_id") if current["spec"] else None
                if toggle and prev_id == spec.get("menu_id"):
                    _dismiss_current("toggled_off")
                    _reply_and_close(conn, {"outcome": "toggled_off"})
                    return
                _dismiss_current("replaced")

            _close_rofi_if_open()
            close_app_launcher()
            _maybe_reload_css()

            _write_json(active_file(), {
                "menu_id": spec["menu_id"],
                "pid": os.getpid(),
                "daemon": True,
                "title": spec["title"],
                "anchor": spec["anchor"],
                "started_at": _now_iso(),
            })

            win = MenuWindow(
                items=items,
                title=spec["title"],
                subtitle=spec["subtitle"],
                anchor=spec["anchor"],
                width=spec["width"],
                searchable=spec["searchable"],
                placeholder=spec["placeholder"],
                on_finish=_on_window_finish,
                menu_id=spec["menu_id"],
            )
            current["win"] = win
            current["conn"] = conn
            current["spec"] = spec
            current["output"] = req.get("output", "id")
            current["reason"] = None
            win.show_all()
            return

        _reply_and_close(conn, {"outcome": "error", "error": f"unknown cmd {cmd!r}"})

    def _on_accept(_source, _cond):
        while True:
            try:
                conn, _ = server.accept()
            except BlockingIOError:
                break
            except OSError:
                break
            _handle_client(conn)
        return True

    def _on_reload_signal(*_):
        color_sig[0] = _colors_file_signature()
        install_menu_css(force_reload=True)
        return True

    def _on_shutdown_signal(*_):
        _dismiss_current("cancelled")
        if Gtk.main_level() > 0:
            Gtk.main_quit()
        return False

    GLib.io_add_watch(server.fileno(), GLib.IO_IN, _on_accept)

    _sig_add = None
    try:
        import gi as _gi
        _gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix as _GLibUnix
        _sig_add = _GLibUnix.signal_add
    except Exception:
        _sig_add = getattr(GLib, "unix_signal_add", None)
    # SIGTERM/SIGINT exit promptly even when the main thread is blocked (#561).
    import demiarch_gtk as _dg
    _dg.install_shutdown_signals(on_shutdown=_on_shutdown_signal, quit_loop=False)
    if _sig_add is not None and hasattr(signal, "SIGUSR2"):
        _sig_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, _on_reload_signal)

    try:
        Gtk.main()
    finally:
        _clear_active_if_ours()
        try:
            server.close()
        except OSError:
            pass
        try:
            os.unlink(sock_path)
        except OSError:
            pass
        try:
            lock_fh.close()
        except OSError:
            pass
    return 0


def _load_spec(args):
    meta = {}
    items = []
    if args.spec:
        if args.spec == "-":
            raw = sys.stdin.read()
        else:
            with open(args.spec, encoding="utf-8") as fh:
                raw = fh.read()
        meta, items = parse_stdin_items(raw, fmt=args.stdin_format)
    elif not sys.stdin.isatty():
        meta, items = parse_stdin_items(sys.stdin.read(), fmt=args.stdin_format)

    menu_id = args.menu_id or meta.get("menu_id") or "menu"
    title = args.title if args.title is not None else meta.get("title", "Menu")
    subtitle = args.subtitle if args.subtitle is not None else meta.get("subtitle", "")
    raw_anchor = args.corner or args.anchor or meta.get("anchor") or meta.get("corner") or "center"
    anchor = normalize_anchor(raw_anchor)
    width = int(args.width if args.width is not None else meta.get("width", 320))
    if args.search is True:
        searchable = True
    elif args.search is False:
        searchable = False
    else:
        searchable = bool(meta.get("searchable", False))
    placeholder = args.placeholder or meta.get("placeholder") or "Search..."
    return {
        "menu_id": menu_id,
        "title": title,
        "subtitle": subtitle,
        "anchor": anchor,
        "width": width,
        "searchable": searchable,
        "placeholder": placeholder,
        "items": items,
    }


def _menu_timing_request(menu_id):
    """Pass timing settings to the resident daemon without importing GTK in the client."""
    now = time.monotonic()
    start = now
    try:
        def process_start(pid):
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                fields = fh.read().rsplit(")", 1)[1].split()
            age = time.clock_gettime(time.CLOCK_BOOTTIME) - int(fields[19]) / os.sysconf("SC_CLK_TCK")
            return time.monotonic() - max(0.0, age)

        start = process_start(os.getpid())
        # power.sh and the other menu launchers run this client as their child.
        parent = os.getppid()
        with open(f"/proc/{parent}/cmdline", "rb") as fh:
            argv = fh.read().split(b"\0")
        if len(argv) > 1:
            script = os.fsdecode(argv[1])
            if os.path.dirname(os.path.realpath(script)) == _HERE and script.endswith(".sh"):
                start = process_start(parent)
    except (OSError, ValueError, IndexError):
        pass
    data = {"panel": menu_id or "menu", "start_ms": start * 1000.0}
    if os.environ.get("DEMIARCH_PANEL_TIMING_ID"):
        data["id"] = os.environ["DEMIARCH_PANEL_TIMING_ID"]
    if os.environ.get("DEMIARCH_PANEL_TIMING_FILE"):
        data["path"] = os.environ["DEMIARCH_PANEL_TIMING_FILE"]
    return data


def cmd_run(args):
    spec = _load_spec(args)
    items = spec["items"]
    if not items:
        print("demiarch_menu: no menu items provided", file=sys.stderr)
        return 1

    placement = compute_placement(spec["anchor"], spec["width"], max(80, len(items) * 44 + 60))
    if args.dry_run:
        record_last(spec["menu_id"], spec["title"], spec["anchor"], "dry_run")
        summary = {
            "dry_run": True,
            "menu_id": spec["menu_id"],
            "title": spec["title"],
            "subtitle": spec["subtitle"],
            "anchor": spec["anchor"],
            "width": spec["width"],
            "searchable": spec["searchable"],
            "item_count": len(items),
            "items": items,
            "placement": placement,
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(
                f"dry-run: menu={spec['menu_id']} title={spec['title']!r} "
                f"anchor={spec['anchor']} items={len(items)}"
            )
        return 0

    # Fast path: delegate to resident pre-warmed daemon (avoids ~110ms GTK3 import in client).
    if (
        not getattr(args, "no_daemon", False)
        and os.environ.get("DEMIARCH_MENU_NO_DAEMON") != "1"
    ):
        request = {
            "cmd": "run",
            "spec": spec,
            "output": args.output,
            "no_toggle": bool(args.no_toggle),
        }
        if os.environ.get("DEMIARCH_PANEL_TIMING") == "1":
            request["timing"] = _menu_timing_request(spec.get("menu_id"))
        reply = _send_daemon_request(request, timeout_s=None)
        if isinstance(reply, dict) and "outcome" in reply:
            outcome = reply["outcome"]
            if outcome == "selected":
                print(reply.get("output", ""))
                return 0
            if outcome == "toggled_off":
                return 0
            return 1

    cache = _ensure_gtk()
    if not cache["HAS_GTK"]:
        print("demiarch_menu: GTK3 / python-gobject is not available", file=sys.stderr)
        return 1

    GLib = cache["GLib"]
    Gtk = cache["Gtk"]
    MenuWindow = cache["MenuWindow"]

    slot = acquire_menu_slot(
        spec["menu_id"], spec["title"], spec["anchor"], toggle=not args.no_toggle
    )
    if slot == "toggled_off":
        return 0

    win = None

    def _on_signal(*_):
        if win is not None:
            GLib.idle_add(win.cancel)
        else:
            Gtk.main_quit()
        return False

    try:
        install_menu_css()
        win = MenuWindow(
            items=items,
            title=spec["title"],
            subtitle=spec["subtitle"],
            anchor=spec["anchor"],
            width=spec["width"],
            searchable=spec["searchable"],
            placeholder=spec["placeholder"],
            menu_id=spec["menu_id"],
        )
        _sig_add = None
        try:
            import gi as _gi
            _gi.require_version("GLibUnix", "2.0")
            from gi.repository import GLibUnix as _GLibUnix
            _sig_add = _GLibUnix.signal_add
        except Exception:
            _sig_add = getattr(GLib, "unix_signal_add", None)
        # SIGTERM/SIGINT exit promptly even when the main thread is blocked (#561).
        import demiarch_gtk as _dg
        _dg.install_shutdown_signals(on_shutdown=_on_signal, quit_loop=False)
        win.show_all()
        Gtk.main()
    finally:
        release_menu_slot()

    if not getattr(args, "no_daemon", False):
        _spawn_background_daemon()

    if win is not None and win.selected_item is not None:
        record_last(spec["menu_id"], spec["title"], spec["anchor"], "selected", win.selected_item)
        print(_format_selection(win.selected_item, args.output))
        return 0

    record_last(spec["menu_id"], spec["title"], spec["anchor"], "cancelled")
    return 1


def build_parser():
    parser = argparse.ArgumentParser(
        prog="demiarch_menu.py",
        description="Native GTK3 + gtk-layer-shell menu engine for demiArch.",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Open a native GTK3 menu and print the chosen item.")
    p_run.add_argument("--menu-id", default=None, help="Stable menu identifier for toggle/replace.")
    p_run.add_argument("--title", default=None, help="Menu header title.")
    p_run.add_argument("--subtitle", default=None, help="Optional header subtitle.")
    p_run.add_argument("--anchor", default=None, help="Compass anchor or center.")
    p_run.add_argument("--corner", default=None, help="Alias for --anchor (top-left, bottom-right, ...).")
    p_run.add_argument("--width", type=int, default=None, help="Menu width in pixels.")
    search_grp = p_run.add_mutually_exclusive_group()
    search_grp.add_argument("--search", dest="search", action="store_true", default=None)
    search_grp.add_argument("--no-search", dest="search", action="store_false")
    p_run.add_argument("--placeholder", default=None, help="Search input placeholder.")
    p_run.add_argument("--spec", default=None, help="Path to JSON/TSV spec file, or '-' for stdin.")
    p_run.add_argument("--stdin-format", choices=("auto", "json", "tsv", "lines"), default="auto")
    p_run.add_argument("--output", choices=("id", "index", "label", "json"), default="id")
    p_run.add_argument("--no-toggle", action="store_true", help="Do not toggle off when same menu-id is open.")
    p_run.add_argument("--no-daemon", action="store_true", help="Run standalone without using or spawning the daemon.")
    p_run.add_argument("--dry-run", action="store_true", help="Validate spec and print placement without opening GTK.")
    p_run.add_argument("--json", action="store_true", help="Emit JSON output (with --dry-run).")

    sub.add_parser("daemon", help="Run the resident pre-warmed GTK3 menu daemon.")

    p_status = sub.add_parser("status", help="Show active menu state and last action.")
    p_status.add_argument("--json", action="store_true")

    p_last = sub.add_parser("last", help="Show last recorded menu action.")
    p_last.add_argument("--json", action="store_true")

    p_close = sub.add_parser("close", help="Close any open native menu.")
    p_close.add_argument("--menu-id", default=None)
    p_close.add_argument("--token", default=None,
                         help="Only close the menu opened with this panel generation token.")
    p_close.add_argument("--json", action="store_true")

    return parser


def main(argv=None):
    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list or args_list[0].startswith("-"):
        if not args_list or args_list[0] not in ("-h", "--help"):
            args_list = ["run"] + args_list
    parser = build_parser()
    args = parser.parse_args(args_list)
    try:
        if args.command == "status":
            return cmd_status(as_json=args.json)
        if args.command == "last":
            return cmd_last(as_json=args.json)
        if args.command == "close":
            token = args.token or os.environ.get("DEMIARCH_PANEL_TOKEN")
            return cmd_close(menu_id=args.menu_id, as_json=args.json, token=token)
        if args.command == "daemon":
            return cmd_daemon()
        return cmd_run(args)
    except ValueError as exc:
        print(f"demiarch_menu: {exc}", file=sys.stderr)
        return 2


if __name__ != "__main__":
    _ensure_gtk()


if __name__ == "__main__":
    raise SystemExit(main())
