#!/usr/bin/env python3
"""Optional click-through cursor trails for the Hyprland desktop (#568)."""
import contextlib
import datetime
import fcntl
import io
import json
import math
import os
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import cursor_trails as ct

NAMESPACE = "demiarch-cursor-trails"
GAME_CLASS = re.compile(r"^(?:steam_app_.*|gamescope|Minecraft.*|minecraft-launcher|steam_proton)$")
IDLE_FAST = 0.1
IDLE_SLOW = 0.25
IDLE_GRACE = 2.0
CPU_WINDOW = 3.0
CPU_LIMIT = 0.05

EVENTS = {
    "activewindow", "activewindowv2", "focusedmon", "focusedmonv2",
    "fullscreen", "fullscreenv2", "openwindow", "closewindow",
    "movewindow", "movewindowv2", "workspace", "workspacev2",
    "activespecial", "activespecialv2", "monitoradded", "monitoraddedv2",
    "monitorremoved", "monitorremovedv2", "changefloatingmode",
    "changetags", "pin", "minimized", "configreloaded", "windowtitlev2",
}


# ─────────────────────────────────────────────────────────────── lifecycle ──
def runtime_files(environ=None):
    env = os.environ if environ is None else environ
    runtime = env.get("XDG_RUNTIME_DIR", "")
    if not runtime or not os.path.isabs(runtime):
        return None
    return (os.path.join(runtime, "demiarch-cursor-trails.lock"),
            os.path.join(runtime, "demiarch-cursor-trails.json"))


CAPTURE_PAUSE_SIGNAL = getattr(signal, "SIGRTMIN", None)


def capture_pause_path(environ=None):
    files = runtime_files(environ)
    if not files:
        return None
    return os.path.join(os.path.dirname(files[0]), "demiarch-cursor-trails.capture-pause")


def _is_magic_lamp(pid):
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            args = fh.read().split(b"\0")
        return any(os.path.basename(arg) == b"magic-lamp.py" for arg in args)
    except OSError:
        return False


def capture_pause_active(environ=None):
    """True while magic-lamp.py holds a capture pause (it writes its PID to the pause file).

    A pause left by a capture that died is ignored, so the trails always come back.
    """
    path = capture_pause_path(environ)
    if not path:
        return False
    try:
        with open(path, encoding="ascii") as fh:
            pid = int(fh.read(32).strip())
    except (OSError, ValueError, UnicodeError):
        return False
    return _is_magic_lamp(pid)


def _read_runtime(path):
    try:
        value = ct._optional_json(path)
        return value if isinstance(value, dict) else {}
    except (ct.TrailError, OSError):
        return {}


def write_runtime(path, value):
    directory = os.path.dirname(path)
    ct._check_write(path)
    fd, tmp = tempfile.mkstemp(prefix=".cursor-trails.", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, separators=(",", ":"))
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def daemon_status(environ=None):
    files = runtime_files(environ)
    stopped = {"running": False, "pid": None}
    if not files:
        return stopped
    try:
        fd = os.open(files[0], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return stopped
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return stopped
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                pid = int(os.read(fd, 32).decode("ascii").strip())
            except (ValueError, UnicodeError):
                pid = None
            info = _read_runtime(files[1])
            result = {"running": True, "pid": pid}
            if info.get("pid") == pid and pid is not None:
                for key in ("active", "reason", "fps"):
                    if key in info:
                        result[key] = info[key]
            return result
        return stopped
    finally:
        os.close(fd)


def reduced_enabled(environ=None):
    path = ct.paths(environ)["reduced_effects"]
    try:
        if os.path.isfile(path) and not os.path.islink(path):
            value = ct._optional_json(path)
            return isinstance(value, dict) and value.get("enabled") is True
    except (ct.TrailError, OSError):
        pass
    return False


def load_config(environ=None):
    """Return the saved settings and effective preset, or None when trails should not run."""
    locations = ct.paths(environ)
    try:
        settings = ct._saved(locations["settings"])
    except ct.TrailError:
        return None
    if not settings["enabled"] or reduced_enabled(environ):
        return None
    state = ct.status(environ, runtime=False)
    entries = ct.discover(environ)
    ct.recover_sprite_preset(entries, settings.get("preset", ct.DEFAULT_PRESET))
    try:
        preset = ct.effective_preset(entries, state["preset"], state.get("overrides", {}),
                                     sprite_fallback=True)
    except ct.TrailError:
        return None
    result = {"settings": settings, "preset": preset, "id": state["preset"]}
    mode = preset["mode"]
    sprite = preset.get(mode, {}).get("sprite")
    if sprite:
        root = os.path.dirname(entries[state["preset"]]["path"])
        result["sprite_root"] = root
        try:
            info = os.lstat(os.path.join(root, sprite))
            result["sprite_stamp"] = [info.st_dev, info.st_ino, info.st_size,
                                      info.st_mtime_ns, info.st_ctime_ns]
        except OSError:
            result["sprite_stamp"] = None
    return result


def should_run(environ=None):
    try:
        settings = ct._saved(ct.paths(environ)["settings"])
    except ct.TrailError:
        return False
    return settings["enabled"] and not reduced_enabled(environ)


def _is_daemon(pid):
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            args = fh.read().split(b"\0")
        return any(os.path.basename(arg) == b"cursor_trails_daemon.py" for arg in args)
    except OSError:
        return False


def _signal(pid, sig):
    if not _is_daemon(pid):
        raise ct.TrailError("cannot identify the cursor trails background process")
    try:
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            fd = os.pidfd_open(pid)
            try:
                if not _is_daemon(pid):
                    raise ct.TrailError("cursor trails background process changed")
                signal.pidfd_send_signal(fd, sig)
            finally:
                os.close(fd)
        else:
            os.kill(pid, sig)
    except ProcessLookupError:
        pass


def stop(environ=None):
    info = daemon_status(environ)
    if not info["running"]:
        return
    # A starting process may hold the lock just before writing its PID.
    deadline = time.monotonic() + 2.0
    while info["running"] and info["pid"] is None and time.monotonic() < deadline:
        time.sleep(0.02)
        info = daemon_status(environ)
    if not info["running"]:
        return
    _signal(info["pid"], signal.SIGTERM)
    while time.monotonic() < deadline:
        current = daemon_status(environ)
        if not current["running"]:
            return
        time.sleep(0.02)
    raise ct.TrailError("cursor trails background process did not stop")


def start(environ=None):
    env = dict(os.environ if environ is None else environ)
    if not should_run(env):
        return
    # Saving a choice outside the desktop applies it at the next Hyprland login.
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE") or not runtime_files(env):
        return
    if daemon_status(env)["running"]:
        return
    read_fd, write_fd = os.pipe()
    try:
        proc = subprocess.Popen(
            [sys.executable, "-B", os.path.realpath(__file__), "--ready-fd", str(write_fd)],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
            pass_fds=(write_fd,))
    except BaseException:
        os.close(read_fd)
        os.close(write_fd)
        raise
    # Reap the process even when a graphical settings application started it.
    threading.Thread(target=proc.wait, daemon=True).start()
    os.close(write_fd)
    try:
        ready, _, _ = select.select([read_fd], [], [], 5.0)
        message = os.read(read_fd, 1) if ready else b""
        if message != b"1":
            raise ct.TrailError("cursor trails background process could not start; "
                                "check that GTK3 and gtk-layer-shell are available")
    finally:
        os.close(read_fd)


def sync(environ=None, retry=False):
    """Start, stop or reload the daemon to match saved settings."""
    if not runtime_files(environ):
        return
    if not should_run(environ):
        stop(environ)
        return
    info = daemon_status(environ)
    if info["running"]:
        if info["pid"] is not None:
            _signal(info["pid"], signal.SIGUSR1 if retry else signal.SIGUSR2)
    else:
        start(environ)


# ───────────────────────────────────────────────────────────── pure logic ──
def on_battery(root="/sys/class/power_supply"):
    try:
        names = os.listdir(root)
    except OSError:
        return False
    external = False
    discharging = False
    for name in names:
        directory = os.path.join(root, name)

        def value(key):
            try:
                with open(os.path.join(directory, key), encoding="utf-8") as fh:
                    return fh.read().strip()
            except OSError:
                return ""

        kind = value("type")
        if value("scope") == "Device":
            continue
        if kind == "Battery" and value("status") == "Discharging":
            discharging = True
        elif kind in ("Mains", "USB", "USB_C", "USB_PD") and value("online") == "1":
            external = True
    return discharging and not external


def frame_limit(settings_fps, battery=False, throttled=False):
    fps = settings_fps
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 60:
        fps = ct.DEFAULT_FPS
    fps = min(fps, 60)
    if battery:
        fps = min(fps, 20)
    if throttled:
        fps = max(1, fps // 2)
    return fps


def bounded_particles(items):
    return [item for item in items if item["age_ms"] < 2000][:ct.MAX_PARTICLES]


class Scheduler:
    def __init__(self, now):
        self.idle_since = now

    def delay(self, now, fps, moving=False, paused=False):
        if paused:
            return None
        if moving:
            self.idle_since = None
            return 1.0 / fps
        if self.idle_since is None:
            self.idle_since = now
        return IDLE_FAST if now - self.idle_since < IDLE_GRACE else IDLE_SLOW


class CPUGuard:
    def __init__(self, now, cpu):
        self.start = now
        self.cpu = cpu
        self.throttled = False
        self.paused = False
        self.good = 0

    def reset(self, now, cpu):
        self.__init__(now, cpu)

    def sample(self, now, cpu):
        elapsed = now - self.start
        if elapsed < CPU_WINDOW:
            return
        usage = (cpu - self.cpu) / elapsed
        self.start, self.cpu = now, cpu
        if self.paused:
            return
        if usage > CPU_LIMIT:
            self.good = 0
            if self.throttled:
                self.paused = True
            else:
                self.throttled = True
        elif self.throttled:
            self.good += 1
            if self.good >= 3:
                self.throttled = False
                self.good = 0


def contains(rect, point):
    if rect is None or point is None:
        return False
    x, y, w, h = rect
    return x <= point[0] < x + w and y <= point[1] < y + h


def monitor_at(monitors, point, rect_of):
    for monitor in monitors:
        if contains(rect_of(monitor), point):
            return monitor
    return None


def is_fullscreen(client):
    value = client.get("fullscreen", 0)
    if isinstance(value, bool):
        return value
    # Hyprland: 1 = maximized, 2 = fullscreen, 3 = both.
    return isinstance(value, int) and bool(value & 2)


def is_game(client):
    if not client:
        return False
    tags = client.get("tags") or []
    return (any(str(tag).rstrip("*") == "game" for tag in tags)
            or bool(GAME_CLASS.match(str(client.get("class") or "")))
            or client.get("contentType") == "game" or client.get("content") == "game")


def visible_clients(monitors, clients):
    by_id = {m.get("id"): m for m in monitors}
    result = []
    for client in clients:
        if not client.get("mapped", True) or client.get("hidden"):
            continue
        monitor = by_id.get(client.get("monitor"))
        if monitor is None:
            continue
        workspace = (client.get("workspace") or {}).get("id")
        active = (monitor.get("activeWorkspace") or {}).get("id")
        special = (monitor.get("specialWorkspace") or {}).get("id")
        if (workspace is None or active is None or workspace == active
                or (special not in (None, 0) and workspace == special)
                or client.get("pinned")):
            result.append(client)
    return result


def pause_reason(monitors, clients, active, point, rect_of):
    if active:
        if is_fullscreen(active):
            return "fullscreen"
        if is_game(active):
            return "game"
    monitor = monitor_at(monitors, point, rect_of)
    visible = visible_clients(monitors, clients)
    if monitor is not None:
        for client in visible:
            if client.get("monitor") == monitor.get("id") and is_fullscreen(client):
                return "fullscreen"

    # Check the uppermost window under the pointer.
    def stacking(client):
        workspace = (client.get("workspace") or {})
        focus = client.get("focusHistoryID", 9999)
        if not isinstance(focus, int):
            focus = 9999
        return (
            bool(str(workspace.get("name") or "").startswith("special")),
            is_fullscreen(client),
            bool(client.get("pinned")),
            bool(client.get("floating")),
            -focus,
        )

    for client in sorted(visible, key=stacking, reverse=True):
        at, size = client.get("at"), client.get("size")
        if (isinstance(at, (list, tuple)) and isinstance(size, (list, tuple))
                and len(at) == 2 and len(size) == 2):
            if contains((at[0], at[1], size[0], size[1]), point):
                return "game" if is_game(client) else None
    return None


def intersects(rect, item):
    x, y, w, h = rect
    radius = item["width"] / 2.0 + 1.0
    return (item["x"] + radius >= x and item["x"] - radius <= x + w
            and item["y"] + radius >= y and item["y"] - radius <= y + h)


def bounded_items(items, preset):
    """Apply count and lifetime limits without discarding the ribbon's existing history."""
    mode = preset["mode"]
    if mode == "particles":
        return bounded_particles(items)
    limit = {"ribbon": ct.MAX_RIBBON_POINTS, "tether": 32}.get(mode, 0)
    life = min(2000.0, preset["lifetime_ms"])
    result = []
    for item in items:
        if len(result) >= limit or item["age_ms"] >= life:
            break
        result.append(item)
    return result


def smooth_path(points):
    """Sample a centripetal Catmull-Rom curve through the given points."""
    clean = []
    for x, y in points:
        point = (float(x), float(y))
        if not clean or math.hypot(point[0] - clean[-1][0], point[1] - clean[-1][1]) > 1e-6:
            clean.append(point)
    count = len(clean)
    if count < 2:
        return clean
    subdivisions = 4 if count <= 16 else 3 if count <= 48 else 2
    result = [clean[0]]

    def mix(a, b, ta, tb, t):
        f = (t - ta) / (tb - ta)
        return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)

    def knot(t, a, b):
        return t + math.sqrt(math.hypot(b[0] - a[0], b[1] - a[1]))

    for i in range(count - 1):
        p1, p2 = clean[i], clean[i + 1]
        p0 = clean[i - 1] if i > 0 else (2 * p1[0] - p2[0], 2 * p1[1] - p2[1])
        p3 = clean[i + 2] if i + 2 < count else (2 * p2[0] - p1[0], 2 * p2[1] - p1[1])
        t0 = 0.0
        t1 = knot(t0, p0, p1)
        t2 = knot(t1, p1, p2)
        t3 = knot(t2, p2, p3)
        for sub in range(1, subdivisions):
            t = t1 + (t2 - t1) * sub / subdivisions
            a1 = mix(p0, p1, t0, t1, t)
            a2 = mix(p1, p2, t1, t2, t)
            a3 = mix(p2, p3, t2, t3, t)
            b1 = mix(a1, a2, t0, t2, t)
            b2 = mix(a2, a3, t1, t3, t)
            result.append(mix(b1, b2, t1, t2, t))
        result.append(p2)
    return result


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, float(value)))


def _rgb(color, theme):
    color = theme if color == "theme" else color
    return tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


def _trail_color(preset, ratio, theme=None):
    colors = preset["colors"]
    if colors == "theme":
        return "theme"
    if len(colors) == 1:
        return colors[0]
    position = _clamp(ratio) * (len(colors) - 1)
    index = min(len(colors) - 2, int(position))
    fraction = position - index
    a, b = _rgb(colors[index], theme), _rgb(colors[index + 1], theme)
    return "#" + "".join(f"{round((x + (y - x) * fraction) * 255):02X}" for x, y in zip(a, b))


def ribbon_geometry(items, preset):
    """Return a smooth ribbon from the pointer to its tail, styled by the preset."""
    items = bounded_items(items, preset)
    if len(items) < 2:
        return []
    opts = preset["ribbon"]
    length = opts["length"]
    points = [(items[0]["x"], items[0]["y"])]
    traveled = 0.0
    for item in items[1:]:
        before = points[-1]
        point = (item["x"], item["y"])
        distance = math.hypot(point[0] - before[0], point[1] - before[1])
        if traveled + distance > length:
            fraction = (length - traveled) / distance
            point = (before[0] + (point[0] - before[0]) * fraction,
                     before[1] + (point[1] - before[1]) * fraction)
            points.append(point)
            break
        points.append(point)
        traveled += distance
        if traveled >= length:
            break
    samples = smooth_path(points)
    if len(samples) < 2:
        return []

    distances = [0.0]
    for a, b in zip(samples, samples[1:]):
        distances.append(distances[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    # The simulation stores the time-based fade in the head's opacity.
    fade = _clamp(items[0]["opacity"] / preset["opacity"])
    result = []
    for (x, y), distance in zip(samples, distances):
        if distance > length and result:
            before = result[-1]
            previous_distance = distances[len(result) - 1]
            fraction = (length - previous_distance) / (distance - previous_distance)
            x = before["x"] + (x - before["x"]) * fraction
            y = before["y"] + (y - before["y"]) * fraction
            distance = length
        ratio = _clamp(distance / length)
        result.append({
            "x": x, "y": y,
            "width": _clamp(opts["start_width"], 1, 32) * (1.0 - opts["taper"] * ratio),
            "opacity": _clamp(preset["opacity"] * fade * (1.0 - ratio)),
            "color": _trail_color(preset, ratio),
        })
        if distance >= length:
            break
    return result


def tether_geometry(items, preset, cursor):
    """Connect the lagging spring points to the current pointer position."""
    items = bounded_items(items, preset)
    if not items or cursor is None:
        return []
    samples = smooth_path([tuple(cursor)] + [(item["x"], item["y"]) for item in items])
    if len(samples) < 2:
        return []
    distances = [0.0]
    for a, b in zip(samples, samples[1:]):
        distances.append(distances[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = distances[-1]
    width = max(1.0, _clamp(preset["size"], 1, 32) * 0.5)
    fade = _clamp(1.0 - items[0]["age_ms"] / min(2000.0, preset["lifetime_ms"]))
    return [{
        "x": x, "y": y, "width": width,
        "opacity": _clamp(preset["opacity"] * fade),
        "color": _trail_color(preset, distance / total),
    } for (x, y), distance in zip(samples, distances)]


def trail_edges(samples):
    edges = []
    for i, point in enumerate(samples):
        a = samples[max(0, i - 1)]
        b = samples[min(len(samples) - 1, i + 1)]
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        distance = math.hypot(dx, dy)
        if distance <= 1e-9:
            a, b = (samples[i - 1], point) if i else (point, samples[min(1, len(samples) - 1)])
            dx, dy = b["x"] - a["x"], b["y"] - a["y"]
            distance = math.hypot(dx, dy)
        nx, ny = (-dy / distance, dx / distance) if distance > 1e-9 else (0.0, 1.0)
        radius = point["width"] / 2.0
        edges.append(((point["x"] + nx * radius, point["y"] + ny * radius),
                      (point["x"] - nx * radius, point["y"] - ny * radius)))
    return edges


def segment_intersects(rect, a, b, radius=0.0):
    x, y, w, h = rect
    dx, dy = b[0] - a[0], b[1] - a[1]
    low, high = 0.0, 1.0
    for p, q in ((-dx, a[0] - (x - radius)), (dx, x + w + radius - a[0]),
                 (-dy, a[1] - (y - radius)), (dy, y + h + radius - a[1])):
        if p == 0:
            if q < 0:
                return False
        elif p < 0:
            low = max(low, q / p)
        else:
            high = min(high, q / p)
        if low > high:
            return False
    return True


def trail_intersects(rect, samples):
    for a, b in zip(samples, samples[1:]):
        radius = max(a["width"], b["width"]) / 2.0 + 1.0
        if segment_intersects(rect, (a["x"], a["y"]), (b["x"], b["y"]), radius):
            return True
    return False


class SpriteCache:
    """Decode the active PNG once, including remembering a failed load."""
    MAX_BYTES = ct.MAX_SPRITE_BYTES

    def __init__(self, cairo_module, warn):
        self.cairo = cairo_module
        self.warn = warn
        self.clear()

    def clear(self):
        self.key = None
        self.loaded = False
        self.surface = None

    def get(self, preset, root):
        mode = preset["mode"]
        if mode not in ("particles", "tether"):
            return None
        sprite = preset.get(mode, {}).get("sprite")
        if not sprite:
            return None
        key = (root, mode, preset.get("name"), sprite)
        if self.loaded and key == self.key:
            return self.surface
        self.key = key
        self.loaded = True
        self.surface = None
        try:
            data = ct._sprite(root, sprite)
            if len(data) > self.MAX_BYTES:
                raise ct.TrailError("sprite file is too large")
            surface = self.cairo.ImageSurface.create_from_png(io.BytesIO(data))
            if not (1 <= surface.get_width() <= 512 and 1 <= surface.get_height() <= 512):
                raise ct.TrailError("PNG sides must each be 1-512 pixels")
            self.surface = surface
        except (ct.TrailError, OSError, ValueError, RuntimeError, MemoryError,
                getattr(self.cairo, "Error", RuntimeError)) as error:
            self.warn(f"{mode}.sprite {sprite}: {error}; using dots")
        return self.surface


# ───────────────────────────────────────────────────────────────────── IPC ──
class Hyprland:
    def __init__(self, environ=None):
        env = os.environ if environ is None else environ
        runtime = env.get("XDG_RUNTIME_DIR", "")
        signature = env.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        self.directory = os.path.join(runtime, "hypr", signature)

    def request(self, command):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            sock.connect(os.path.join(self.directory, ".socket.sock"))
            sock.sendall(("j/" + command).encode("ascii"))
            chunks = []
            total = 0
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > 4 * 1024 * 1024:
                    raise ValueError("Hyprland response is too large")
                chunks.append(chunk)
        return json.loads(b"".join(chunks).decode("utf-8"))

    def snapshot(self):
        monitors = self.request("monitors")
        clients = self.request("clients")
        active = self.request("activewindow")
        if (not isinstance(monitors, list) or not isinstance(clients, list)
                or not all(isinstance(m, dict) for m in monitors + clients)
                or not isinstance(active, dict)):
            raise ValueError("invalid Hyprland state")
        monitors = [m for m in monitors if not m.get("disabled")]
        return monitors, clients, active

    def cursor(self):
        value = self.request("cursorpos")
        if not isinstance(value, dict):
            raise ValueError("invalid cursor position")
        return ct._position([value.get("x"), value.get("y")])

    def ended(self):
        return not os.path.exists(os.path.join(self.directory, ".socket.sock"))


# ────────────────────────────────────────────────────────────── controller ──
class Controller:
    """Daemon state, independent of GTK so tests can use a fake clock."""

    def __init__(self, ipc, view, environ=None, clock=time.monotonic,
                 cpu=time.process_time, battery=on_battery, rect_of=None):
        self.ipc = ipc
        self.view = view
        self.env = os.environ if environ is None else environ
        self.clock = clock
        self.cpu = cpu
        self.battery = battery
        if rect_of is None:
            from demiarch_gtk import monitor_logical_rect
            rect_of = lambda monitor: monitor_logical_rect(monitor)[0]
        self.rect_of = rect_of
        now = clock()
        self.scheduler = Scheduler(now)
        self.guard = CPUGuard(now, cpu())
        self.config = None
        self.simulation = ct.initial_state("particles")
        self.monitors = []
        self.clients = []
        self.active = {}
        self.position = None
        self.last_tick = now
        self.last_frame = -math.inf
        self.battery_checked = -math.inf
        self.battery_on = False
        self.reason = "idle"
        self.ended = False
        self.loaded = False

    def clear(self):
        self.simulation = ct.initial_state("particles")
        self.view.clear()

    def fps(self):
        limit = self.config["settings"]["fps"] if self.config else ct.DEFAULT_FPS
        return frame_limit(limit, self.battery_on, self.guard.throttled)

    def blocked(self):
        if self.config is None:
            return "disabled"
        if self.config["preset"]["mode"] not in ct.MODES:
            return "unsupported-mode"
        if self.guard.paused:
            return "cpu-limit"
        if self.reason == "ipc-error":
            return "ipc-error"
        return pause_reason(self.monitors, self.clients, self.active,
                            self.position, self.rect_of)

    def capture_paused(self):
        return capture_pause_active(self.env)

    def state(self):
        active = bool(self.simulation["items"]) and self.reason == "active"
        return {"active": active, "reason": self.reason,
                "fps": self.fps() if active else 0}

    def pause(self, reason):
        self.clear()
        self.reason = reason
        self.scheduler = Scheduler(self.clock())

    def _failure(self, error):
        self.pause("ipc-error")
        if self.ipc.ended():
            self.ended = True
            self.reason = "session-ended"

    def reload(self, reset_cpu=False):
        config = load_config(self.env)
        changed = not self.loaded or config != self.config
        self.loaded = True
        self.config = config
        now = self.clock()
        if changed or reset_cpu:
            if reset_cpu or self.guard.paused:
                self.guard.reset(now, self.cpu())
            self.clear()
            if isinstance(self.view, OverlayView):
                self.view.configure(config)
        if config is None:
            self.ended = True
            self.pause("reduced-effects" if reduced_enabled(self.env) else "disabled")
            return None
        if self.capture_paused():
            self.pause("capture")
            return 0.2
        if self.reason == "ipc-error":
            return self.refresh(initial=True)
        return self.refresh(initial=changed)

    def refresh(self, initial=False):
        """Apply a compositor, settings or hotplug change."""
        if self.ended:
            return None
        if self.capture_paused():
            if self.reason != "capture":
                self.pause("capture")
            return 0.2
        previous = self.reason
        try:
            monitors, clients, active = self.ipc.snapshot()
            old_layout = self._layout(self.monitors)
            new_layout = self._layout(monitors)
            self.monitors, self.clients, self.active = monitors, clients, active
            if old_layout != new_layout:
                self.clear()
                self.view.monitors_changed()
                initial = True
            # The focused window takes precedence; avoid polling the pointer while it blocks.
            focused = pause_reason([], [], active, None, self.rect_of)
            if not focused and self.config and self.config["preset"]["mode"] in ct.MODES \
                    and not self.guard.paused:
                self.position = self.ipc.cursor()
        except (OSError, ValueError, ct.TrailError, KeyError, TypeError) as error:
            self._failure(error)
            return self.next_delay()
        self.reason = "idle"
        reason = self.blocked()
        if reason:
            self.pause(reason)
        elif initial or previous not in ("idle", "active"):
            self.clear()
            self.simulation = ct.step(self.simulation, self.config["preset"], self.position, 0)
            self.last_tick = self.clock()
            self.scheduler = Scheduler(self.last_tick)
        else:
            self.reason = previous
        return self.next_delay()

    def _layout(self, monitors):
        return [(m.get("id"), m.get("name"), self.rect_of(m), m.get("scale"),
                 tuple(m.get("reserved") or ())) for m in monitors]

    def update_battery(self, now):
        if now - self.battery_checked >= 5.0:
            self.battery_checked = now
            self.battery_on = bool(self.battery())

    def tick(self):
        if self.ended:
            return None
        now = self.clock()
        if self.capture_paused():
            if self.reason != "capture":
                self.pause("capture")
            return 0.2
        if self.reason == "capture":
            return self.refresh(initial=True)
        # An artificially repeated callback must not exceed the frame-rate cap.
        interval = 1.0 / self.fps()
        if self.simulation["items"] and now - self.last_frame < interval - 0.000001:
            return interval - (now - self.last_frame)

        self.guard.sample(now, self.cpu())
        self.update_battery(now)
        if self.guard.paused:
            if self.reason != "cpu-limit":
                self.pause("cpu-limit")
            return None
        if self.reason == "ipc-error":
            return self.refresh(initial=True)
        if self.reason not in ("idle", "active"):
            return None
        try:
            point = self.ipc.cursor()
        except (OSError, ValueError, ct.TrailError) as error:
            self._failure(error)
            return self.next_delay()

        reason = pause_reason(self.monitors, self.clients, self.active, point, self.rect_of)
        self.position = point
        if reason:
            self.pause(reason)
            return None

        previous = self.simulation.get("cursor")
        moved = previous is not None and point != previous
        had_items = bool(self.simulation["items"])
        dt = max(0.0, (now - self.last_tick) * 1000.0)
        self.last_tick = now

        if not moved and not had_items:
            if previous is None:
                self.simulation = ct.step(self.simulation, self.config["preset"], point, 0)
            return self.scheduler.delay(now, self.fps(), moving=False)

        preset = self.config["preset"]
        if not had_items and moved and self.reason == "idle":
            # The pointer may have started moving at any point between idle checks.
            dt = min(dt, 1000.0 / self.fps())
        self.simulation = ct.step(self.simulation, preset, point, dt)
        items = bounded_items(self.simulation["items"], preset)
        self.simulation["items"] = items
        if items:
            self.last_frame = now
            self.reason = "active"
            try:
                if preset["mode"] == "tether":
                    self.view.draw(items, preset, self.monitors,
                                   cursor=self.simulation["cursor"])
                else:
                    self.view.draw(items, preset, self.monitors)
            except (OSError, ValueError, RuntimeError):
                self.clear()
                raise
        else:
            if had_items:
                self.view.clear()
            self.reason = "idle"
        return self.scheduler.delay(now, self.fps(), moving=bool(items or moved))

    def next_delay(self):
        if self.ended:
            return None
        if self.reason == "capture":
            return 0.2
        if self.reason == "ipc-error":
            return 1.0
        if self.reason not in ("idle", "active"):
            return None
        return self.scheduler.delay(self.clock(), self.fps(),
                                    moving=bool(self.simulation["items"]))


def theme_path(environ=None):
    env = os.environ if environ is None else environ
    return os.path.join(ct._xdg(env, "XDG_CONFIG_HOME", ".config"), "waybar", "colors.css")


# ──────────────────────────────────────────────────────────────── rendering ──
class OverlayView:
    def __init__(self, dg, layer, cairo_module=None, environ=None):
        self.dg = dg
        self.Gtk, self.Gdk = dg.Gtk, dg.Gdk
        self.layer = layer
        if cairo_module is None:
            import cairo as cairo_module
        self.cairo = cairo_module
        self.env = os.environ if environ is None else environ
        self.windows = {}
        self.cache = {}
        self.items = []
        self.preset = None
        self.sprite_root = ct.paths(self.env)["user"]
        self.sprites = SpriteCache(self.cairo, self._warn)
        self.geometry = []
        self.pending_warnings = []
        self.warning_timer = 0
        self.load_theme()

    def configure(self, config):
        self.sprites.clear()
        self.cache.clear()
        self.sprite_root = (config or {}).get("sprite_root", ct.paths(self.env)["user"])
        if config is not None:
            self.sprites.get(config["preset"], self.sprite_root)

    def _warn(self, message):
        message = ct.clean(message)
        if len(message) > 400:
            message = message[:397] + "..."
        self.pending_warnings.append(message)
        self.pending_warnings = self.pending_warnings[-ct.LOG_LIMIT:]
        if self.warning_timer:
            self.dg.GLib.source_remove(self.warning_timer)
            self.warning_timer = 0
        self.flush_warnings()

    def flush_warnings(self):
        self.warning_timer = 0
        if not self.pending_warnings:
            return False
        locations = ct.paths(self.env)
        try:
            # The CLI may still hold the lock while starting this process.
            with ct._write_lock(locations, blocking=False):
                entries = ct._log_entries(locations["log"])
                now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
                for message in self.pending_warnings:
                    entries.append({"time": now, "action": "warning",
                                    "detail": message, "result": "fallback"})
                ct._atomic_write(locations["log"], "".join(
                    ct._text(item) + "\n" for item in entries[-ct.LOG_LIMIT:]))
            self.pending_warnings.clear()
        except BlockingIOError:
            glib = getattr(self.dg, "GLib", None)
            if glib is not None:
                self.warning_timer = glib.timeout_add(100, self.flush_warnings)
        except (OSError, ct.TrailError):
            for message in self.pending_warnings:
                print("cursor-trails: " + message, file=sys.stderr)
            self.pending_warnings.clear()
        return False

    def load_theme(self):
        color = self.dg.palette(theme_path(self.env))["primary"]
        if getattr(self, "theme", None) != color:
            self.theme = color
            self.cache.clear()

    def _gdk_monitor(self, monitor, rect):
        display = self.Gdk.Display.get_default()
        if display is None:
            return None
        fallback = None
        for index in range(display.get_n_monitors()):
            candidate = display.get_monitor(index)
            if candidate is None:
                continue
            connector = None
            if hasattr(candidate, "get_connector"):
                with contextlib.suppress(Exception):
                    connector = candidate.get_connector()
            if connector and connector == monitor.get("name"):
                return candidate
            geo = candidate.get_geometry()
            if (geo.x, geo.y) == (rect[0], rect[1]):
                fallback = candidate
        if fallback is None and display.get_n_monitors() == 1:
            fallback = display.get_monitor(0)
        return fallback

    def _create(self, monitor):
        Gtk, layer = self.Gtk, self.layer
        full, work = self.dg.monitor_logical_rect(monitor)
        gdk_monitor = self._gdk_monitor(monitor, full)
        if gdk_monitor is None:
            return None
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_title("Cursor trails")
        win.set_decorated(False)
        win.set_accept_focus(False)
        win.set_focus_on_map(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_app_paintable(True)
        visual = win.get_screen().get_rgba_visual()
        if visual is not None:
            win.set_visual(visual)

        layer.init_for_window(win)
        layer.set_layer(win, layer.Layer.OVERLAY)
        layer.set_namespace(win, NAMESPACE)
        layer.set_exclusive_zone(win, -1)
        layer.set_keyboard_mode(win, layer.KeyboardMode.NONE)
        layer.set_monitor(win, gdk_monitor)
        for edge in (layer.Edge.TOP, layer.Edge.BOTTOM, layer.Edge.LEFT, layer.Edge.RIGHT):
            layer.set_anchor(win, edge, True)
        win.set_default_size(full[2], full[3])

        record = {"window": win, "full": full, "work": work, "items": [],
                  "id": monitor.get("id")}

        def click_through(widget, *_args):
            widget.input_shape_combine_region(self.cairo.Region())
            gdk = widget.get_window()
            if gdk is not None:
                gdk.set_pass_through(True)

        win.connect("realize", click_through)
        win.connect("map", click_through)
        win.connect("size-allocate", click_through)
        win.connect("draw", lambda widget, ctx: self._draw(record, widget, ctx))
        click_through(win)
        return record

    def _origin(self, record):
        # Exclusive zone -1 ignores bar exclusive zones and spans the full output.
        win = record["window"]
        full, work = record["full"], record["work"]
        size = (win.get_allocated_width(), win.get_allocated_height())
        if size == (work[2], work[3]) and work != full:
            return work
        return full

    def _sprite(self, item, preset):
        cairo = self.cairo
        color = self.theme if item["color"] == "theme" else item["color"]
        mode = preset["mode"]
        section = preset.get(mode, {})
        png = self.sprites.get(preset, self.sprite_root)
        width = float(item["width"])
        if png is not None:
            shape = "png"
            color = "#000000"
            width = _clamp(width, 1, 32)
        elif section.get("sprite") or mode != "particles":
            shape = "dot"
        else:
            shape = section["shape"]
        key = (shape, color, width)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        side = int(math.ceil(width)) + 2
        scale = 2
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, side * scale, side * scale)
        ctx = cairo.Context(surface)
        ctx.scale(scale, scale)
        ctx.translate(side / 2.0, side / 2.0)
        rgb = tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        radius = width / 2.0
        if shape == "png":
            iw, ih = png.get_width(), png.get_height()
            factor = width / max(iw, ih)
            ctx.save()
            ctx.scale(factor, factor)
            ctx.set_source_surface(png, -iw / 2.0, -ih / 2.0)
            ctx.get_source().set_filter(cairo.FILTER_GOOD)
            ctx.paint()
            ctx.restore()
        else:
            ctx.set_source_rgb(*rgb)
        if shape == "star":
            for index in range(10):
                angle = -math.pi / 2 + index * math.pi / 5
                distance = radius if index % 2 == 0 else radius * 0.45
                point = (math.cos(angle) * distance, math.sin(angle) * distance)
                if index == 0:
                    ctx.move_to(*point)
                else:
                    ctx.line_to(*point)
            ctx.close_path()
        elif shape == "spark":
            ctx.move_to(0, -radius)
            ctx.line_to(radius * 0.4, 0)
            ctx.line_to(0, radius)
            ctx.line_to(-radius * 0.4, 0)
            ctx.close_path()
        elif shape == "ember":
            gradient = cairo.RadialGradient(0, 0, 0, 0, 0, radius)
            gradient.add_color_stop_rgba(0, *rgb, 1)
            gradient.add_color_stop_rgba(0.45, *rgb, 0.8)
            gradient.add_color_stop_rgba(1, *rgb, 0)
            ctx.set_source(gradient)
            ctx.arc(0, 0, radius, 0, math.tau)
        else:
            ctx.arc(0, 0, radius, 0, math.tau)
        if shape != "png":
            ctx.fill()
        surface.set_device_scale(scale, scale) if hasattr(surface, "set_device_scale") else surface.flush()
        # Keep device scaling separate: older pycairo versions may not support it.
        cached = (surface, side, scale)
        if len(self.cache) >= 128:
            self.cache.clear()
        self.cache[key] = cached
        return cached

    def _damage(self, record, items):
        win = record["window"]
        origin = self._origin(record)
        geometry = record.get("geometry") or []
        for start in range(0, max(0, len(geometry) - 1), 8):
            chunk = geometry[start:start + 9]
            radius = max(point["width"] for point in chunk) / 2.0 + 2.0
            left = math.floor(min(point["x"] for point in chunk) - origin[0] - radius)
            top = math.floor(min(point["y"] for point in chunk) - origin[1] - radius)
            right = math.ceil(max(point["x"] for point in chunk) - origin[0] + radius)
            bottom = math.ceil(max(point["y"] for point in chunk) - origin[1] + radius)
            win.queue_draw_area(left, top, right - left, bottom - top)
        if record.get("mode") == "ribbon":
            return
        for item in items:
            side = int(math.ceil(item["width"])) + 2
            x = math.floor(item["x"] - origin[0] - side / 2.0) - 1
            y = math.floor(item["y"] - origin[1] - side / 2.0) - 1
            win.queue_draw_area(x, y, side + 3, side + 3)

    def _draw(self, record, widget, ctx):
        cairo = self.cairo
        ctx.save()
        ctx.set_operator(cairo.OPERATOR_SOURCE)
        ctx.set_source_rgba(0, 0, 0, 0)
        ctx.paint()
        ctx.set_operator(cairo.OPERATOR_OVER)
        clip = ctx.clip_extents()
        origin = self._origin(record)
        if self.preset is not None:
            mode = self.preset["mode"]
            if mode in ("ribbon", "tether"):
                self._draw_path(ctx, record.get("geometry") or [], origin)
            particles = [] if mode == "ribbon" else record["items"]
            for item in reversed(particles):
                surface, side, scale = self._sprite(item, self.preset)
                x = item["x"] - origin[0] - side / 2.0
                y = item["y"] - origin[1] - side / 2.0
                if x + side < clip[0] or y + side < clip[1] or x > clip[2] or y > clip[3]:
                    continue
                ctx.save()
                ctx.translate(x, y)
                if not hasattr(surface, "set_device_scale"):
                    ctx.scale(1.0 / scale, 1.0 / scale)
                ctx.set_source_surface(surface, 0, 0)
                ctx.paint_with_alpha(max(0.0, min(1.0, item["opacity"])))
                ctx.restore()
        ctx.restore()
        return False

    def _draw_path(self, ctx, geometry, origin):
        if len(geometry) < 2:
            return
        edges = trail_edges(geometry)
        mesh = self.cairo.MeshPattern()
        clip = ctx.clip_extents()

        def local(point):
            return point[0] - origin[0], point[1] - origin[1]

        for i, (a, b) in enumerate(zip(geometry, geometry[1:])):
            radius = max(a["width"], b["width"]) / 2.0 + 1.0
            ax, ay = local((a["x"], a["y"]))
            bx, by = local((b["x"], b["y"]))
            if (max(ax, bx) + radius < clip[0] or min(ax, bx) - radius > clip[2]
                    or max(ay, by) + radius < clip[1] or min(ay, by) - radius > clip[3]):
                continue
            corners = (edges[i][0], edges[i + 1][0], edges[i + 1][1], edges[i][1])
            mesh.begin_patch()
            mesh.move_to(*local(corners[0]))
            for corner in corners[1:]:
                mesh.line_to(*local(corner))
            for index, point in enumerate((a, b, b, a)):
                mesh.set_corner_color_rgba(index, *_rgb(point["color"], self.theme),
                                           _clamp(point["opacity"]))
            mesh.end_patch()
        if mesh.get_patch_count():
            ctx.set_source(mesh)
            ctx.paint()

    def draw(self, items, preset, monitors, cursor=None):
        if preset != self.preset:
            self.cache.clear()
        self.preset = preset
        mode = preset["mode"]
        items = bounded_items(items, preset)
        geometry = []
        if mode == "ribbon":
            geometry = ribbon_geometry(items, preset)
        elif mode == "tether":
            geometry = tether_geometry(items, preset, cursor)
        self.geometry = geometry
        present = set()
        for monitor in monitors:
            ident = monitor.get("id")
            full, _work = self.dg.monitor_logical_rect(monitor)
            if mode in ("ribbon", "tether"):
                visible = (trail_intersects(full, geometry)
                           or (mode == "tether" and any(intersects(full, item) for item in items)))
                local = list(items) if visible else []
            else:
                local = [item for item in items if intersects(full, item)]
            if not local:
                continue
            record = self.windows.get(ident)
            if record is None:
                record = self._create(monitor)
                if record is None:
                    continue
                self.windows[ident] = record
            present.add(ident)
            win = record["window"]
            old = record["items"]
            if not win.get_visible():
                record["items"] = local
                record.update(mode=mode, geometry=geometry)
                win.input_shape_combine_region(self.cairo.Region())
                win.show_all()
                win.queue_draw()
            else:
                self._damage(record, old)
                record["items"] = local
                record.update(mode=mode, geometry=geometry)
                self._damage(record, local)
        for ident, record in self.windows.items():
            if ident not in present:
                record["items"] = []
                record["geometry"] = []
                if record["window"].get_visible():
                    record["window"].hide()

    def clear(self):
        self.geometry = []
        for record in self.windows.values():
            record["items"] = []
            record["geometry"] = []
            if record["window"].get_visible():
                record["window"].hide()

    def monitors_changed(self):
        for record in self.windows.values():
            record["window"].destroy()
        self.windows.clear()


# ─────────────────────────────────────────────────────────────── main loop ──
class FileWatcher:
    """Watch existing parent directories, including atomic file replacements."""

    def __init__(self, Gio, GLib, targets, callback):
        self.Gio, self.GLib = Gio, GLib
        self.targets = list(targets)  # (path, is_directory)
        self.callback = callback
        self.monitors = {}
        self.pending = 0
        self.closed = False
        self.rebuild()

    def rebuild(self):
        desired = {}
        for path, is_directory in self.targets:
            directory = path if is_directory else os.path.dirname(path)
            while directory and not os.path.isdir(directory):
                parent = os.path.dirname(directory)
                if parent == directory:
                    break
                directory = parent
            desired.setdefault(directory, []).append((path, is_directory))
        for directory in list(self.monitors):
            if directory not in desired:
                self.monitors.pop(directory).cancel()
        self.desired = desired
        for directory in desired:
            if directory in self.monitors:
                continue
            try:
                monitor = self.Gio.File.new_for_path(directory).monitor_directory(
                    self.Gio.FileMonitorFlags.WATCH_MOVES, None)
                monitor.connect("changed", self._changed, directory)
                self.monitors[directory] = monitor
            except self.GLib.Error:
                continue

    def _changed(self, _monitor, file, other, _event, directory):
        names = [f.get_path() for f in (file, other) if f is not None]
        affected = directory
        if _event in (self.Gio.FileMonitorEvent.DELETED, self.Gio.FileMonitorEvent.UNMOUNTED):
            if affected in names:
                self._queue()
                return
        for path, is_directory in self.desired.get(directory, []):
            for name in names:
                if not name:
                    continue
                # Ignore temporary files written before atomic replacement.
                if os.path.basename(name).startswith(".cursor-trails."):
                    continue
                if (name == path or path.startswith(name.rstrip("/") + "/")
                        or (is_directory and os.path.dirname(name) == path
                            and name.endswith(".json"))):
                    self._queue()
                    return

    def _queue(self):
        if not self.closed and not self.pending:
            self.pending = self.GLib.timeout_add(60, self._flush)

    def _flush(self):
        self.pending = 0
        if not self.closed:
            self.rebuild()
            self.callback()
        return False

    def close(self):
        self.closed = True
        if self.pending:
            self.GLib.source_remove(self.pending)
            self.pending = 0
        for monitor in self.monitors.values():
            monitor.cancel()
        self.monitors.clear()


class Service:
    def __init__(self, dg, ipc, view, environ=None):
        self.dg = dg
        self.GLib = dg.GLib
        self.env = os.environ if environ is None else environ
        self.ipc = ipc
        self.view = view
        self.controller = Controller(ipc, view, environ=self.env,
                                     rect_of=lambda m: dg.monitor_logical_rect(m)[0])
        self.loop = dg.GLib.MainLoop()
        self.timer = 0
        self.timer_at = 0.0
        self.event_timer = 0
        self.sources = []
        self.events = None
        self.buffer = b""
        self.watcher = None
        self.published = None
        self.closed = False
        self.files = runtime_files(self.env)
        self.capture_idle = 0
        self.capture_handler = False
        self.previous_capture_handler = None

    def capture_changed(self):
        self.capture_idle = 0

        def apply():
            controller = self.controller
            if controller.ended:
                return
            paused = controller.capture_paused()
            if paused and controller.reason != "capture":
                controller.pause("capture")
                if isinstance(self.view, OverlayView):
                    display = self.dg.Gdk.Display.get_default()
                    if display is not None:
                        display.flush()
                self.schedule(0.2)
            elif not paused and controller.reason == "capture":
                self.schedule(controller.refresh(initial=True))

        self._guard(apply)
        return False

    def publish(self):
        state = self.controller.state()
        state["pid"] = os.getpid()
        if state != self.published and self.files:
            write_runtime(self.files[1], state)
            self.published = state

    def schedule(self, delay):
        if self.controller.ended:
            self.stop()
            return
        if self.timer:
            self.GLib.source_remove(self.timer)
            self.timer = 0
        if delay is not None:
            milliseconds = max(1, int(math.ceil(delay * 1000.0 - 1e-9)))
            self.timer_at = time.monotonic() + milliseconds / 1000.0
            self.timer = self.GLib.timeout_add(milliseconds, self._tick)
        self.publish()

    def _guard(self, fn, *args):
        if self.closed:
            return False
        try:
            fn(*args)
        except Exception as error:
            print(f"cursor-trails: {ct.clean(error)}", file=sys.stderr)
            self.stop()
        return False

    def _tick(self):
        self.timer = 0
        self._guard(lambda: self.schedule(self.controller.tick()))
        return False

    def reload(self, reset_cpu=False):
        controller = self.controller
        self.view.load_theme()
        self.view.cache.clear()
        delay = controller.reload(reset_cpu=reset_cpu)
        self._watch_sprite()
        self.schedule(delay)
        return True

    def settings_changed(self):
        # Theme changes keep the existing trail; preset and settings changes clear it.
        self._guard(self._reload_changed)

    def _reload_changed(self):
        old = self.view.theme
        self.view.load_theme()
        config = load_config(self.env)
        if config != self.controller.config or not self.controller.loaded:
            delay = self.controller.reload()
            self._watch_sprite()
            self.schedule(delay)
        elif old != self.view.theme:
            for record in self.view.windows.values():
                if record["window"].get_visible():
                    self.view._damage(record, record["items"])

    def refresh(self):
        self.event_timer = 0

        def apply():
            previous = self.controller.reason
            delay = self.controller.refresh()
            # Preserve an active frame deadline across unrelated compositor events.
            if (self.timer and previous == self.controller.reason
                    and previous in ("idle", "active") and delay is not None):
                self.publish()
            else:
                self.schedule(delay)

        self._guard(apply)
        return False

    def queue_refresh(self, *_args):
        if not self.closed and not self.event_timer:
            self.event_timer = self.GLib.timeout_add(10, self.refresh)

    def _event(self, _fd, condition):
        if self.closed:
            return False
        try:
            data = self.events.recv(65536)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            self.sources = [source for source in self.sources
                            if source != self.GLib.main_current_source().get_id()]
            self.stop()
            return False
        self.buffer += data
        lines = self.buffer.split(b"\n")
        self.buffer = lines.pop()
        if len(self.buffer) > 1024 * 1024:
            self.stop()
            return False
        for line in lines:
            name = line.decode("utf-8", "replace").partition(">>")[0]
            if name in EVENTS:
                self.queue_refresh()
        return True

    def begin(self):
        GLib = self.GLib
        self.events = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.events.settimeout(0.5)
        self.events.connect(os.path.join(self.ipc.directory, ".socket2.sock"))
        self.events.setblocking(False)

        locations = ct.paths(self.env)
        self.watch_targets = [
            (locations["settings"], False), (locations["reduced_effects"], False),
            (locations["user"], True), (theme_path(self.env), False)]
        self.watcher = FileWatcher(
            self.dg.Gio, GLib, self.watch_targets, self.settings_changed)

        self.sources.append(GLib.io_add_watch(
            self.events.fileno(), GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._event))

        def on_signal(reset=None):
            if reset is None:
                self.stop()
            else:
                self._guard(self.reload, reset)
            return True

        signal_add = getattr(GLib, "unix_signal_add", None)
        if signal_add is None:
            from gi.repository import GLibUnix
            signal_add = GLibUnix.signal_add
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal_add(GLib.PRIORITY_DEFAULT, sig, on_signal)
        signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda: on_signal(True))
        signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, lambda: on_signal(False))
        if CAPTURE_PAUSE_SIGNAL is not None:
            # GLib's Unix signal sources do not support real-time signals.
            def on_capture_signal(_signum, _frame):
                if not self.closed and not self.capture_idle:
                    self.capture_idle = GLib.idle_add(
                        self.capture_changed, priority=GLib.PRIORITY_DEFAULT)

            self.previous_capture_handler = signal.signal(
                CAPTURE_PAUSE_SIGNAL, on_capture_signal)
            self.capture_handler = True

        display = self.dg.Gdk.Display.get_default()
        if display is not None:
            display.connect("monitor-added", self._hotplug)
            display.connect("monitor-removed", self._hotplug)

        now = self.controller.clock()
        self.controller.update_battery(now)
        self.controller.guard.reset(now, self.controller.cpu())
        self.schedule(self.controller.reload())
        self._watch_sprite()

    def _watch_sprite(self):
        if self.watcher is None:
            return
        targets = list(self.watch_targets)
        config = self.controller.config
        if config and config.get("sprite_root"):
            preset = config["preset"]
            sprite = preset[preset["mode"]]["sprite"]
            targets.append((os.path.join(config["sprite_root"], sprite), False))
        if targets != self.watcher.targets:
            self.watcher.targets = targets
            self.watcher.rebuild()

    def _hotplug(self, *_args):
        self.view.clear()
        self.view.monitors_changed()
        self.queue_refresh()

    def stop(self):
        if self.closed:
            return
        self.closed = True
        if self.capture_handler:
            previous = self.previous_capture_handler
            with contextlib.suppress(Exception):
                signal.signal(CAPTURE_PAUSE_SIGNAL,
                              signal.SIG_DFL if previous is None else previous)
            self.capture_handler = False
        for source in (self.timer, self.event_timer, self.capture_idle, *self.sources):
            if source:
                with contextlib.suppress(Exception):
                    self.GLib.source_remove(source)
        self.timer = self.event_timer = self.capture_idle = 0
        self.sources = []
        if self.watcher:
            self.watcher.close()
        if self.events:
            self.events.close()
        if isinstance(self.view, OverlayView) and self.view.warning_timer:
            self.GLib.source_remove(self.view.warning_timer)
            self.view.warning_timer = 0
            for message in self.view.pending_warnings:
                print("cursor-trails: " + message, file=sys.stderr)
            self.view.pending_warnings.clear()
        self.view.monitors_changed()
        self.loop.quit()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ready_fd = None
    if len(argv) == 2 and argv[0] == "--ready-fd":
        ready_fd = int(argv[1])

    def ready(success):
        nonlocal ready_fd
        if ready_fd is not None:
            with contextlib.suppress(OSError):
                os.write(ready_fd, b"1" if success else b"0")
                os.close(ready_fd)
            ready_fd = None

    if not should_run():
        ready(False)
        return 0
    files = runtime_files()
    if not files or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        ready(False)
        return 0

    lock = None
    service = None
    acquired = False
    try:
        lock = os.open(files[0], os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            raise ct.TrailError("invalid cursor trails lock file")
        for attempt in range(10):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if attempt < 9 and not daemon_status()["pid"]:
                    time.sleep(0.01)
                    continue
                ready(daemon_status()["running"])
                return 0
        if not acquired:
            ready(daemon_status()["running"])
            return 0
        os.ftruncate(lock, 0)
        os.write(lock, str(os.getpid()).encode("ascii"))

        import demiarch_gtk as dg
        layer = dg._layer_shell()
        if layer is None:
            raise ct.TrailError("gtk-layer-shell is not installed")
        initialized = dg.Gtk.init_check()
        if isinstance(initialized, tuple):
            initialized = initialized[0]
        if not initialized:
            raise ct.TrailError("no display is available")
        if hasattr(layer, "is_supported") and not layer.is_supported():
            raise ct.TrailError("this display does not support gtk-layer-shell")
        view = OverlayView(dg, layer)
        service = Service(dg, Hyprland(), view)
        service.begin()
        ready(not service.closed)
        if not service.closed:
            service.loop.run()
        return 0
    except (OSError, ValueError, ImportError, ct.TrailError) as error:
        print(f"cursor-trails: {ct.clean(error)}", file=sys.stderr)
        return 1
    finally:
        ready(False)
        if service is not None:
            service.stop()
        if lock is not None:
            if acquired:
                with contextlib.suppress(OSError):
                    os.unlink(files[1])
                with contextlib.suppress(OSError):
                    os.ftruncate(lock, 0)
            os.close(lock)


if __name__ == "__main__":
    raise SystemExit(main())
