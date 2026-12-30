#!/usr/bin/env python3
"""Window placement for the floating desktop (started from mode.lua, one copy per session).

Floating windows would all open in the same place. This listens to Hyprland's event socket and

  * remembers where each app (window class) was when its window closed, in
    ~/.local/state/demiarch/window-positions.json, and puts the next window of that app back
    there, at the same size, when the spot is still on a connected monitor;
  * otherwise cascades: 32px right and down from the window opened before it, wrapping back to
    the top-left of the work area when the window would run off the screen.

Dialogs and pop-ups (modal windows, file pickers, password prompts, Picture-in-Picture),
games, fullscreen, pinned and special-workspace windows are left alone. A closed window can't
be asked where it was, so the daemon keeps a snapshot of every window from `hyprctl clients`
(on each event and once a second).

  windowpos.py            run (does nothing when another copy is running, or outside Hyprland)
"""
import fcntl
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time

STEP = 32           # cascade offset, px
MIN_W, MIN_H = 160, 100
POLL_SECONDS = 1.0
SAME_SPOT = 8       # windows this close to a spot count as being on it

# Apps and titles that are never placed: dialogs and prompts (rules.lua floats and centres them),
# Picture-in-Picture, games and the screensaver.
SKIP_CLASS = re.compile(
    r"^(xdg-desktop-portal.*|org\.freedesktop\.impl\.portal.*|hyprpolkitagent|org\.hyprland\.polkitagent|"
    r".*polkit.*|pinentry-.*|gcr-prompter|org\.demiarch\.screensaver|demiarch-screensaver|"
    r"steam_app_.*|gamescope|steam_proton|Minecraft.*|minecraft-launcher|)$")
SKIP_TITLE = re.compile(
    r"^(Open File|Open Files|Save File|Save As|Open Folder|Select a File|Choose Files|File Upload|"
    r"Open|Save|Select Folder.*|Picture-in-Picture|Picture in picture|Picture in Picture)$")
SKIP_TAGS = {"dialog", "game", "no-place"}


def state_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "demiarch", "window-positions.json")


# ── Rules (pure functions, covered by tests/test-windowpos.py) ─────────────────────────────
def never_placed(c):
    """True for windows that are left alone for as long as they live."""
    if SKIP_CLASS.match(c.get("class") or "") or SKIP_TITLE.match(c.get("title") or ""):
        return True
    # Hyprland appends "*" to tags that come from window rules.
    if any(str(tag).rstrip("*") in SKIP_TAGS for tag in (c.get("tags") or [])):
        return True
    # Untitled windows are menus and pop-ups (Steam's drop-downs, for example). They must stay
    # where the app put them, not be moved or resized to the spot remembered for the app.
    # A menu that does have a title can be tagged "no-place" by a window rule in rules.lua.
    if not (c.get("title") or ""):
        return True
    w, h = c.get("size", [0, 0])
    return w < MIN_W or h < MIN_H


def placeable_now(c):
    """Floating, shown, on a normal workspace, not fullscreen and not pinned."""
    ws = (c.get("workspace") or {}).get("name", "")
    return (bool(c.get("mapped", True)) and not c.get("hidden") and bool(c.get("floating"))
            and not c.get("fullscreen") and not c.get("pinned") and not ws.startswith("special"))


def work_areas(monitors):
    """Each monitor's usable rectangle (x, y, w, h) in layout coordinates, bars excluded."""
    areas = {}
    for m in monitors:
        scale = m.get("scale") or 1
        w, h = m["width"], m["height"]
        if m.get("transform", 0) % 2:
            w, h = h, w
        w, h = w / scale, h / scale
        rl, rt, rr, rb = (m.get("reserved") or [0, 0, 0, 0])[:4]
        areas[m["id"]] = (m["x"] + rl, m["y"] + rt, w - rl - rr, h - rt - rb)
    return areas


def fits(x, y, w, h, areas):
    return any(x >= ax and y >= ay and x + w <= ax + aw and y + h <= ay + ah
               for ax, ay, aw, ah in areas)


def occupied(x, y, others):
    return any(abs(o["at"][0] - x) < SAME_SPOT and abs(o["at"][1] - y) < SAME_SPOT for o in others)


def cascade(base, w, h, area, others):
    """The next spot STEP px down and right of base, wrapping to the area's top-left."""
    ax, ay, aw, ah = area
    x, y = base
    for _ in range(64):
        x, y = x + STEP, y + STEP
        if x + w > ax + aw or y + h > ay + ah:
            x, y = ax, ay
        if not occupied(x, y, others):
            break
    return int(x), int(y)


def place(client, others, monitors, saved, last):
    """Where a newly opened window goes: (x, y, w, h, resize) or None to leave it.

    others: the other placeable windows now open; saved: class -> {x, y, w, h};
    last: the position of the window opened before this one, or None."""
    areas = work_areas(monitors)
    area = areas.get(client.get("monitor"), next(iter(areas.values()), None))
    if area is None:
        return None
    w, h = client["size"]
    s = saved.get(client.get("class"))
    if s and fits(s["x"], s["y"], s["w"], s["h"], areas.values()):
        if not occupied(s["x"], s["y"], others):
            return s["x"], s["y"], s["w"], s["h"], True
        # The app's spot is taken by a window already there (a second window of the same app):
        # cascade from that spot at the saved size.
        w, h = s["w"], s["h"]
        x, y = cascade((s["x"], s["y"]), w, h, area, others)
        return x, y, w, h, True
    if last is None:
        return None
    x, y = cascade(last, w, h, area, others)
    return x, y, w, h, False


# ── The daemon ────────────────────────────────────────────────────────────────────────────
def hyprctl_json(*args):
    out = subprocess.run(["hyprctl", "-j", *args], capture_output=True, text=True, timeout=5)
    return json.loads(out.stdout)


def dispatch(expr):
    subprocess.run(["hyprctl", "dispatch", expr], capture_output=True, timeout=5)


class Placer:
    def __init__(self):
        self.path = state_path()
        try:
            with open(self.path) as f:
                self.saved = json.load(f)
        except (OSError, ValueError):
            self.saved = {}
        self.known = {}      # address -> {"class", "geom": {x,y,w,h}} for windows that can be placed
        self.last = None     # where the window opened before the next one is
        self.dirty = False

    def save(self):
        if not self.dirty:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), prefix=".window-positions.")
        with os.fdopen(fd, "w") as f:
            json.dump(self.saved, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)
        self.dirty = False

    def remember(self, rec):
        if rec and rec["geom"] and self.saved.get(rec["class"]) != rec["geom"]:
            self.saved[rec["class"]] = rec["geom"]
            self.dirty = True

    def snapshot(self):
        try:
            clients = hyprctl_json("clients")
        except (OSError, ValueError, subprocess.SubprocessError):
            return []
        seen = set()
        for c in clients:
            addr = c.get("address")
            if not addr or never_placed(c):
                continue
            seen.add(addr)
            rec = self.known.setdefault(addr, {"class": c["class"], "geom": None})
            rec["class"] = c["class"]
            if placeable_now(c):
                rec["geom"] = {"x": c["at"][0], "y": c["at"][1], "w": c["size"][0], "h": c["size"][1]}
        for addr in set(self.known) - seen:
            self.remember(self.known.pop(addr))    # closed before its closewindow was read
        self.save()
        return clients

    def opened(self, addr):
        clients = self.snapshot()
        c = next((c for c in clients if c.get("address") == addr), None)
        if not c or never_placed(c) or not placeable_now(c):
            return
        ws = (c.get("workspace") or {}).get("id")
        others = [o for o in clients if o.get("address") != addr and not never_placed(o) and placeable_now(o)
                  and (o.get("workspace") or {}).get("id") == ws]
        if not others:
            self.last = None       # the first window on a workspace opens where the rules put it
        try:
            monitors = hyprctl_json("monitors")
        except (OSError, ValueError, subprocess.SubprocessError):
            return
        target = place(c, others, monitors, self.saved, self.last)
        if target is None:
            self.last = tuple(c["at"])
            return
        x, y, w, h, resize = target
        sel = f"window = 'address:{addr}'"
        if resize:
            dispatch(f"hl.dsp.window.resize({{ x = {int(w)}, y = {int(h)}, {sel} }})")
        dispatch(f"hl.dsp.window.move({{ x = {int(x)}, y = {int(y)}, {sel} }})")
        self.last = (x, y)
        rec = self.known.get(addr)
        if rec:
            rec["geom"] = {"x": x, "y": y, "w": w if resize else c["size"][0], "h": h if resize else c["size"][1]}

    def closed(self, addr):
        self.remember(self.known.pop(addr, None))
        self.save()

    def flush(self):
        for rec in self.known.values():
            self.remember(rec)
        self.save()

    def handle(self, line):
        name, _, data = line.partition(">>")
        if name == "openwindow":
            self.opened("0x" + data.split(",")[0])
        elif name == "closewindow":
            self.closed("0x" + data.split(",")[0])
        else:
            return False
        return True


def main():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not runtime or not sig:
        return 0
    lock = open(os.path.join(runtime, f"demiarch-windowpos.{os.getuid()}.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(os.path.join(runtime, "hypr", sig, ".socket2.sock"))
    placer = Placer()
    placer.snapshot()
    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, lambda *_: (placer.flush(), sys.exit(0)))
    buf = b""
    last_poll = time.monotonic()
    while True:
        ready, _, _ = select.select([sock], [], [], POLL_SECONDS)
        if ready:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                placer.handle(line.decode("utf-8", "replace"))
        if time.monotonic() - last_poll >= POLL_SECONDS:
            placer.snapshot()
            last_poll = time.monotonic()
    placer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
