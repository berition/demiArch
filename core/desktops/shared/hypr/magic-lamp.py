#!/usr/bin/env python3
"""Magic-lamp funnel minimize and restore animation for Hyprland (#279).

Captures a window frame, reads the window's exact taskbar pill coordinates from
demiarch-bar's geometry.json, and plays a click-through gtk-layer-shell funnel-warp
animation pouring into (minimize) or emerging from (restore) that taskbar pill.

Enabled by default again after v0.1.24 (#315). Falls back cleanly to normal
minimize/restore whenever disabled, Hyprland animations are off, the window's monitor
or geometry is unknown, or frame capture fails. When the taskbar pill geometry is
unavailable, the funnel targets the center of the bar edge on the window's monitor.
A watchdog tears the overlay down if it does not finish on time.

CLI:
  magic-lamp.py status [--json]
  magic-lamp.py last [--json]
  magic-lamp.py config [--json]
  magic-lamp.py enable | disable | toggle
  magic-lamp.py set <key> <value>
  magic-lamp.py reset
  magic-lamp.py capture <address> [--rect X,Y,W,H] [--output PATH] [--dry-run] [--json]
  magic-lamp.py animate <minimize|restore> <address> [--source X,Y,W,H] [--target X,Y,W,H]
                        [--workspace WS] [--monitor NAME] [--image PATH] [--ready-file PATH]
                        [--done-file PATH] [--hold-file PATH] [--hold-timeout-ms MS]
                        [--hold-settle-ms MS] [--outer-rounding PX] [--rounding-power P]
                        [--corner-clip L,T,R,B] [--renderer auto|gl|cairo]
                        [--dry-run] [--json]
  magic-lamp.py clear-cache [--address ADDR]
"""

import contextlib
import argparse
import copy
import datetime
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import tempfile
import time
from dataclasses import dataclass

LAYER_NAMESPACE = "demiarch-magic-lamp"
HOLD_TIMEOUT_MS = 1000
# How long a restore overlay keeps its final frame after the live window was revealed.
HANDOFF_SETTLE_MS = 120
HANDOFF_MIN_FRAMES = 3
HANDOFF_SETTLE_SLACK_S = 0.15
HANDOFF_SETTLE_MAX_MS = 1000
ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")

VALID_CURVES = (
    "ease_in_out_cubic",
    "ease_out_quint",
    "ease_in_out_sine",
    "linear",
)
VALID_STYLES = ("funnel", "taper", "suction")
VALID_EDGES = ("auto", "bottom", "top", "left", "right")

DEFAULT_CONFIG = {
    "enabled": True,
    "duration_ms": 1000,
    "fps": 60,
    "slices": 48,
    "curve": "ease_in_out_cubic",
    "style": "funnel",
    "edge": "auto",
    "capture_timeout_ms": 1000,
    "cache_frames": True,
    "respect_hyprland_animations": True,
    "borders": True,
}

CONFIG_SCHEMA = {
    "enabled": ("bool", None),
    "duration_ms": ("int", (80, 1200)),
    "fps": ("int", (24, 240)),
    "slices": ("int", (8, 96)),
    "curve": ("choice", VALID_CURVES),
    "style": ("choice", VALID_STYLES),
    "edge": ("choice", VALID_EDGES),
    "capture_timeout_ms": ("int", (50, 2000)),
    "cache_frames": ("bool", None),
    "respect_hyprland_animations": ("bool", None),
    "borders": ("bool", None),
}


# ── Paths & storage ────────────────────────────────────────────────────────────────────────


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "demiarch")


def config_file_path():
    return os.path.join(config_dir(), "magic-lamp.json")


def runtime_root():
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_rt:
        return os.path.join(xdg_rt, "demiarch")
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "demiarch", "runtime")


def magic_lamp_runtime_dir():
    return os.path.join(runtime_root(), "magic-lamp")


def frames_cache_dir():
    return os.path.join(magic_lamp_runtime_dir(), "frames")


def active_pids_dir():
    return os.path.join(magic_lamp_runtime_dir(), "active")


def last_action_file_path():
    return os.path.join(magic_lamp_runtime_dir(), "last-action.json")


def bar_geometry_file_path():
    # Must match demiarch-bar.py's geometry_file_path(): $XDG_RUNTIME_DIR/demiarch-bar/geometry.json,
    # falling back to /tmp/demiarch-bar/geometry.json when XDG_RUNTIME_DIR is unset.
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(runtime, "demiarch-bar", "geometry.json")


def _atomic_write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def normalize_address(address):
    if not isinstance(address, str):
        return ""
    addr = address.strip().lower()
    if addr and not addr.startswith("0x") and re.match(r"^[0-9a-f]+$", addr):
        addr = "0x" + addr
    return addr if ADDR_RE.match(addr) else ""


def cached_frame_path(address):
    addr = normalize_address(address)
    if not addr:
        return None
    return os.path.join(frames_cache_dir(), f"{addr}.png")


def cached_frame_meta_path(address):
    addr = normalize_address(address)
    if not addr:
        return None
    return os.path.join(frames_cache_dir(), f"{addr}.json")


# ── Configuration ──────────────────────────────────────────────────────────────────────────


def _coerce_value(key, raw):
    if key not in CONFIG_SCHEMA:
        raise ValueError(f"unknown config key: {key}")
    kind, constraint = CONFIG_SCHEMA[key]
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True
        if s in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"{key} expects a boolean (true/false), got {raw!r}")
    if kind == "int":
        if isinstance(raw, bool):
            raise ValueError(f"{key} expects an integer, got boolean {raw!r}")
        try:
            val = int(str(raw).strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} expects an integer, got {raw!r}") from exc
        lo, hi = constraint
        if val < lo or val > hi:
            raise ValueError(f"{key} must be between {lo} and {hi}, got {val}")
        return val
    if kind == "choice":
        val = str(raw).strip().lower()
        if val not in constraint:
            raise ValueError(f"{key} must be one of {', '.join(constraint)}, got {raw!r}")
        return val
    raise ValueError(f"unsupported schema kind for {key}: {kind}")


def load_config(path=None):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    target = path or config_file_path()
    if not os.path.isfile(target):
        return cfg
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return cfg
    if not isinstance(data, dict):
        return cfg
    for key, val in data.items():
        if key in CONFIG_SCHEMA:
            try:
                cfg[key] = _coerce_value(key, val)
            except ValueError:
                pass
    return cfg


def effective_enabled(cfg):
    """Runtime enabled state, matching minimize.sh. Never merged into the saved config."""
    if os.environ.get("DEMIARCH_MAGIC_LAMP_DISABLE") == "1":
        return False
    override = os.environ.get("DEMIARCH_MAGIC_LAMP", "")
    if override in ("1", "true", "yes", "on"):
        return True
    if override in ("0", "false", "no", "off"):
        return False
    return cfg.get("enabled", True)


def save_config(cfg, path=None):
    target = path or config_file_path()
    clean = {}
    for key in DEFAULT_CONFIG:
        clean[key] = _coerce_value(key, cfg.get(key, DEFAULT_CONFIG[key]))
    _atomic_write_json(target, clean)
    return clean


def set_config_key(key, raw_value, path=None):
    cfg = load_config(path=path)
    cfg[key] = _coerce_value(key, raw_value)
    return save_config(cfg, path=path)


LOG_MAX_BYTES = 256 * 1024


def log_file_path():
    return os.path.join(magic_lamp_runtime_dir(), "magic-lamp.log")


def log_diagnostic(level, message):
    """Append a diagnostic line to magic-lamp.log so fallbacks and errors are not silent.

    minimize.sh sends magic-lamp.py's stderr to the same file. Never raises.
    """
    try:
        path = log_file_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if os.path.getsize(path) > LOG_MAX_BYTES:
                os.replace(path, path + ".1")
        except OSError:
            pass
        stamp = datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")
        text = " ".join(str(message).split())
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} [{level}] {text}\n")
    except Exception:
        pass


def log_window_trace(
    action,
    address,
    outcome,
    *,
    direction=None,
    state=None,
    rect=None,
    reason=None,
    renderer=None,
):
    """Write a concise single-line trace entry to magic-lamp.log for live diagnosis (#598)."""
    parts = [str(action)]
    if direction:
        parts.append(f"dir={direction}")
    parts.append(f"addr={normalize_address(address) or address}")
    if isinstance(state, dict) and state.get("present"):
        cls = state.get("class") or state.get("initial_class") or ""
        if cls:
            parts.append(f"class={cls}")
        parts.append(f"xwayland={1 if state.get('xwayland') else 0}")
        if state.get("pid") is not None:
            parts.append(f"pid={state['pid']}")
        srect = state.get("rect")
        if srect is not None:
            parts.append(f"win={int(round(srect.x))},{int(round(srect.y))},{int(round(srect.w))}x{int(round(srect.h))}")
    if rect is not None:
        parts.append(f"rect={int(round(rect.x))},{int(round(rect.y))},{int(round(rect.w))}x{int(round(rect.h))}")
    if renderer:
        parts.append(f"renderer={renderer}")
    parts.append(f"outcome={outcome}")
    if reason:
        parts.append(f"reason={reason}")
    log_diagnostic("trace", " ".join(parts))


def record_last_action(action, status, **details):
    entry = {
        "timestamp": round(time.time(), 3),
        "action": action,
        "status": status,
    }
    for k, v in details.items():
        if v is not None:
            entry[k] = v
    try:
        _atomic_write_json(last_action_file_path(), entry)
    except OSError:
        pass
    return entry


def read_last_action(path=None):
    target = path or last_action_file_path()
    if not os.path.isfile(target):
        return None
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


# ── Geometry & Magic-Lamp Funnel Math ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h

    @property
    def cx(self):
        return self.x + self.w * 0.5

    @property
    def cy(self):
        return self.y + self.h * 0.5

    def is_valid(self):
        return (
            math.isfinite(self.x)
            and math.isfinite(self.y)
            and math.isfinite(self.w)
            and math.isfinite(self.h)
            and self.w > 0.0
            and self.h > 0.0
        )

    def clamp(self, bounds):
        if bounds is None:
            return self
        x0 = max(bounds.x, min(bounds.right, self.x))
        y0 = max(bounds.y, min(bounds.bottom, self.y))
        x1 = max(x0, min(bounds.right, self.right))
        y1 = max(y0, min(bounds.bottom, self.bottom))
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def to_dict(self):
        return {
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "w": round(self.w, 2),
            "h": round(self.h, 2),
        }

    def to_grim_region(self):
        return f"{int(round(self.x))},{int(round(self.y))} {max(1, int(round(self.w)))}x{max(1, int(round(self.h)))}"


def parse_rect(text):
    if not text:
        return None
    parts = [p.strip() for p in str(text).split(",")]
    if len(parts) != 4:
        raise ValueError(f"rect must be X,Y,W,H, got {text!r}")
    x, y, w, h = (float(p) for p in parts)
    rect = Rect(x, y, w, h)
    if not rect.is_valid():
        raise ValueError(f"rect must have positive width and height, got {text!r}")
    return rect


def _clamp01(v):
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return float(v)


def _lerp(a, b, t):
    return a + (b - a) * t


def _smoothstep(u):
    u = _clamp01(u)
    return u * u * (3.0 - 2.0 * u)


def ease(t, curve="ease_in_out_cubic"):
    """Evaluate easing curve for t in [0, 1]."""
    t = _clamp01(t)
    if curve == "linear":
        return t
    if curve == "ease_in_out_cubic":
        if t < 0.5:
            return 4.0 * t * t * t
        return 1.0 - ((-2.0 * t + 2.0) ** 3) * 0.5
    if curve == "ease_out_quint":
        return 1.0 - ((1.0 - t) ** 5)
    if curve == "ease_in_out_sine":
        return -(math.cos(math.pi * t) - 1.0) * 0.5
    raise ValueError(f"unknown curve: {curve}")


def infer_edge(source, target, bounds=None):
    """Infer which screen edge the taskbar pill sits on."""
    if bounds is not None and bounds.is_valid():
        margin_y = bounds.h * 0.15
        margin_x = bounds.w * 0.15
        d_bottom = abs(bounds.bottom - target.bottom)
        d_top = abs(target.y - bounds.y)
        d_left = abs(target.x - bounds.x)
        d_right = abs(bounds.right - target.right)
        best_d, best_edge = min(
            (d_bottom, "bottom"),
            (d_top, "top"),
            (d_left, "left"),
            (d_right, "right"),
            key=lambda item: item[0],
        )
        threshold = margin_y if best_edge in ("bottom", "top") else margin_x
        if best_d <= threshold:
            return best_edge

    dx = target.cx - source.cx
    dy = target.cy - source.cy
    if abs(dy) >= abs(dx):
        return "bottom" if dy >= 0.0 else "top"
    return "right" if dx >= 0.0 else "left"


def _smootherstep(u):
    u = _clamp01(u)
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def _funnel_profile(u, style):
    u = _clamp01(u)
    if style == "funnel":
        return _smootherstep(u)
    if style == "taper":
        return u
    if style == "suction":
        return u ** 0.55
    raise ValueError(f"unknown style: {style}")


# Funnel phases on the minimize timeline (#495). The pinch phase forms the funnel and pulls
# the edge nearest the dock onto it; the pour phase then slides the rest of the window
# through that funnel. Each phase applies the configured curve once.
PINCH_END = 0.32
POUR_START = 0.10


def funnel_phases(timeline, curve="ease_in_out_cubic"):
    """Return (pinch, pour) in [0, 1] for a point on the minimize timeline."""
    timeline = _clamp01(timeline)
    pinch = ease(timeline / PINCH_END, curve)
    pour = ease((timeline - POUR_START) / (1.0 - POUR_START), curve)
    return pinch, pour


def compute_funnel_frame(
    source,
    target,
    progress,
    *,
    direction="minimize",
    slices=48,
    curve="ease_in_out_cubic",
    style="funnel",
    edge="auto",
    bounds=None,
):
    """Compute warped source->destination strip geometry for one animation frame.

    The funnel envelope is fixed in screen space between the window's far edge and the
    dock target, so strips narrow as they travel into it and the silhouette stays anchored
    to the target (#495).

    Returns a dict with:
      direction, progress, effective_progress, edge, alpha, slices
    where each slice has:
      index, src: (sx, sy, sw, sh), dst: (dx, dy, dw, dh)
    """
    if direction not in ("minimize", "restore"):
        raise ValueError(f"direction must be minimize or restore, got {direction!r}")
    if not source.is_valid():
        raise ValueError("source rect must be valid")
    if not target.is_valid():
        raise ValueError("target rect must be valid")
    if style not in VALID_STYLES:
        raise ValueError(f"unknown style: {style}")
    n = max(1, int(slices))

    raw_p = _clamp01(progress)
    eased_p = ease(raw_p, curve)
    eff_p = eased_p if direction == "minimize" else (1.0 - eased_p)

    resolved_edge = infer_edge(source, target, bounds) if edge == "auto" else edge
    if resolved_edge not in ("bottom", "top", "left", "right"):
        raise ValueError(f"invalid edge: {resolved_edge!r}")

    timeline = raw_p if direction == "minimize" else (1.0 - raw_p)
    pinch, pour = funnel_phases(timeline, curve)

    vertical = resolved_edge in ("bottom", "top")
    forward = resolved_edge in ("bottom", "right")
    if vertical:
        s0, s1, t0, t1 = source.y, source.bottom, target.y, target.bottom
        c0, c1, d0, d1 = source.x, source.right, target.x, target.right
    else:
        s0, s1, t0, t1 = source.x, source.right, target.x, target.right
        c0, c1, d0, d1 = source.y, source.bottom, target.y, target.bottom

    # Work in a frame where "along" grows toward the dock.
    far_s, near_s = (s0, s1) if forward else (-s1, -s0)
    far_t, near_t = (t0, t1) if forward else (-t1, -t0)

    far = _lerp(far_s, far_t, pour)
    near = _lerp(near_s, near_t, pinch)
    if near < far:
        near = far

    # The envelope runs from the window's far edge to where the dock target begins.
    env_start = far_s
    env_end = far_t if far_t > far_s + 1.0 else max(near_t, far_s + 1.0)
    env_span = env_end - env_start

    slice_list = []
    for i in range(n):
        u0 = i / n
        u1 = (i + 1) / n
        a0 = u0 if forward else 1.0 - u1
        a1 = u1 if forward else 1.0 - u0
        p0 = _lerp(far, near, a0)
        p1 = _lerp(far, near, a1)
        mid = (p0 + p1) * 0.5
        k = _funnel_profile((mid - env_start) / env_span, style) * pinch
        # Close any remainder as the pour finishes, in case the envelope ends past the target.
        if pour > 0.0 and env_end > far_t:
            k = k + (1.0 - k) * (pour ** 2)
        if timeline >= 1.0:
            k = 1.0
        q0 = _lerp(c0, d0, k)
        q1 = _lerp(c1, d1, k)
        lo, hi = (p0, p1) if forward else (-p1, -p0)
        if vertical:
            dst = Rect(q0, lo, max(0.0, q1 - q0), max(0.0, hi - lo)).clamp(bounds)
            src = (0.0, u0 * source.h, source.w, (u1 - u0) * source.h)
        else:
            dst = Rect(lo, q0, max(0.0, hi - lo), max(0.0, q1 - q0)).clamp(bounds)
            src = (u0 * source.w, 0.0, (u1 - u0) * source.w, source.h)
        slice_list.append({"index": i, "src": src, "dst": (dst.x, dst.y, dst.w, dst.h)})

    fade_p = ease(timeline, curve)
    alpha = 1.0 if fade_p <= 0.88 else max(0.0, (1.0 - fade_p) / 0.12)

    return {
        "direction": direction,
        "progress": raw_p,
        "effective_progress": eff_p,
        "edge": resolved_edge,
        "alpha": round(alpha, 4),
        "slices": slice_list,
    }


# ── Taskbar Pill Geometry Registry Lookup ──────────────────────────────────────────────────


def read_bar_geometry(path=None):
    target = path or bar_geometry_file_path()
    if not os.path.isfile(target):
        return None
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _entry_to_rect(entry):
    if not isinstance(entry, dict):
        return None
    # demiarch-bar.py writes "width"/"height"; accept "w"/"h" only as a fallback.
    width = entry.get("width", entry.get("w"))
    height = entry.get("height", entry.get("h"))
    try:
        rect = Rect(float(entry["x"]), float(entry["y"]), float(width), float(height))
    except (KeyError, TypeError, ValueError):
        return None
    return rect if rect.is_valid() else None


def _parse_updated_at(value):
    """Return updated_at as epoch seconds, or None when absent/unparseable.

    Accepts numeric epoch values and ISO-8601 strings (demiarch-bar.py writes
    e.g. "2026-12-25T11:27:00Z"). Naive ISO timestamps are treated as UTC.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.timestamp()


def lookup_pill_geometry(address, *, workspace=None, geometry_path=None, max_age_s=86400.0):
    """Look up a window's taskbar pill rect from demiarch-bar's geometry.json.

    Returns (Rect | None, monitor_name | None, source_kind | None) where source_kind is
    "window" or "workspace". Returns (None, None, None) when geometry is unavailable.
    """
    data = read_bar_geometry(path=geometry_path)
    if not data:
        return None, None, None

    if max_age_s is not None:
        updated = _parse_updated_at(data.get("updated_at"))
        if updated is not None and (time.time() - updated) > max_age_s:
            return None, None, None

    addr = normalize_address(address)
    windows = data.get("windows")
    if addr and isinstance(windows, dict):
        entry = windows.get(addr)
        if entry is None:
            for k, v in windows.items():
                if normalize_address(k) == addr:
                    entry = v
                    break
        rect = _entry_to_rect(entry)
        if rect is not None:
            return rect, entry.get("monitor") or None, "window"

    if workspace is not None:
        workspaces = data.get("workspaces")
        if isinstance(workspaces, dict):
            entry = workspaces.get(str(workspace))
            rect = _entry_to_rect(entry)
            if rect is not None:
                return rect, entry.get("monitor") or None, "workspace"

    return None, None, None


# ── Hyprland Queries & Capture ─────────────────────────────────────────────────────────────


def _hyprctl_json(args, timeout=0.35):
    if not shutil.which("hyprctl"):
        return None
    try:
        res = subprocess.run(
            ["hyprctl", *args, "-j"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        return json.loads(res.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def hyprland_animations_enabled():
    """Return False only when Hyprland explicitly reports animations:enabled as off.

    Hyprland 0.57.2 reports this option as a boolean, e.g.
    {"option": "animations:enabled", "bool": true, "set": true}; older versions use "int".
    """
    data = _hyprctl_json(["getoption", "animations:enabled"])
    if not isinstance(data, dict):
        return True
    if "bool" in data:
        val = data["bool"]
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return val != 0
        if isinstance(val, str):
            return val.strip().lower() not in ("false", "0", "no", "off")
        return True
    if "int" in data:
        try:
            return int(data["int"]) != 0
        except (TypeError, ValueError):
            return True
    return True


def query_window_info(address):
    """Query Hyprland clients -j for a window's rect, workspace id, and monitor name."""
    addr = normalize_address(address)
    if not addr:
        return None
    clients = _hyprctl_json(["clients"])
    if not isinstance(clients, list):
        return None
    monitors = _hyprctl_json(["monitors"])
    mon_by_id = {}
    if isinstance(monitors, list):
        for m in monitors:
            if isinstance(m, dict) and "id" in m and "name" in m:
                mon_by_id[m["id"]] = m
    for client in clients:
        if normalize_address(client.get("address", "")) != addr:
            continue
        at = client.get("at") or [0, 0]
        size = client.get("size") or [0, 0]
        rect = None
        if len(at) == 2 and len(size) == 2:
            cand = Rect(float(at[0]), float(at[1]), float(size[0]), float(size[1]))
            if cand.is_valid():
                rect = cand
        ws = (client.get("workspace") or {}).get("id")
        mon_obj = mon_by_id.get(client.get("monitor"))
        mon_name = mon_obj.get("name") if mon_obj else None
        bounds = None
        if mon_obj:
            bounds = _monitor_rect_from_entry(mon_obj)
        return {
            "address": addr,
            "rect": rect,
            "workspace": ws,
            "monitor": mon_name,
            "bounds": bounds,
        }
    return None


def query_monitor_bounds(monitor_name=None):
    monitors = _hyprctl_json(["monitors"])
    if not isinstance(monitors, list) or not monitors:
        return None
    chosen = None
    if monitor_name:
        for m in monitors:
            if isinstance(m, dict) and m.get("name") == monitor_name:
                chosen = m
                break
    if chosen is None:
        for m in monitors:
            if isinstance(m, dict) and m.get("focused"):
                chosen = m
                break
    if chosen is None:
        chosen = monitors[0]
    if not isinstance(chosen, dict):
        return None
    return _monitor_rect_from_entry(chosen)


def detect_capture_backend():
    """Detect available Wayland frame-capture backend (ext-image-copy-capture / screencopy)."""
    for tool in ("grim", "wayshot"):
        if shutil.which(tool):
            return tool
    return "none"


def _capture_bounds(address):
    """Monitor bounds for clamping a capture rect, or None when they cannot be determined."""
    try:
        info = query_window_info(address)
        if info and info.get("bounds") is not None:
            return info["bounds"]
        return query_monitor_bounds(info.get("monitor") if info else None)
    except Exception:
        return None


def _grim_rejected_compression_flag(res):
    """True when an older grim failed because it does not know -l."""
    err = f"{res.stderr or ''}\n{res.stdout or ''}".lower()
    return any(
        marker in err
        for marker in ("invalid option", "unrecognized option", "unknown option", "illegal option", "usage:")
    )



def _client_rect(client):
    at = client.get("at") or []
    size = client.get("size") or []
    if len(at) != 2 or len(size) != 2:
        return None
    rect = Rect(float(at[0]), float(at[1]), float(size[0]), float(size[1]))
    return rect if rect.is_valid() else None


def _rects_overlap(a, b):
    return (
        a.x < b.x + b.w and b.x < a.x + a.w
        and a.y < b.y + b.h and b.y < a.y + a.h
    )


def _workspace_id(client):
    ws = client.get("workspace") or {}
    return ws.get("id") if isinstance(ws, dict) else None


def _stack_layer(client):
    """Render band, bottom to top: tiled, floating, fullscreen, pinned."""
    if client.get("pinned"):
        return 3
    if client.get("fullscreen") or client.get("fullscreenClient"):
        return 2
    if client.get("floating"):
        return 1
    return 0


def _shown_with_target(target, other):
    if other.get("mapped") is False or other.get("hidden"):
        return False
    tags = other.get("tags") or []
    if any(str(tag).split("*")[0] == "demiarch-minimized" for tag in tags):
        return False
    if other.get("monitor") != target.get("monitor"):
        return False
    if other.get("pinned"):
        return True
    return _workspace_id(other) == _workspace_id(target)


def window_is_occluded(address, clients, capture_rect=None):
    """True when a window stacked above address overlaps the capture region.

    hyprctl clients -j follows Hyprland's window stack, lowest first. Focus
    history is not stacking: focusing a floating window does not always raise it.
    """
    addr = normalize_address(address)
    if not addr or not isinstance(clients, list):
        return False
    indexed = [(i, c) for i, c in enumerate(clients) if isinstance(c, dict)]
    target = None
    target_index = None
    for i, client in indexed:
        if normalize_address(client.get("address", "")) == addr:
            target = client
            target_index = i
            break
    if target is None:
        return False
    region = capture_rect if capture_rect is not None and capture_rect.is_valid() else _client_rect(target)
    if region is None:
        return False
    target_layer = _stack_layer(target)
    focused = None
    for _, client in indexed:
        if client.get("focusHistoryID") == 0:
            focused = normalize_address(client.get("address", ""))
            break

    for i, other in indexed:
        if i == target_index:
            continue
        if not _shown_with_target(target, other):
            continue
        other_rect = _client_rect(other)
        if other_rect is None or not _rects_overlap(region, other_rect):
            continue
        other_layer = _stack_layer(other)
        if other_layer != target_layer:
            if other_layer > target_layer:
                return True
            continue
        # Same band. Tiled windows draw the focused one last.
        if target_layer == 0:
            other_addr = normalize_address(other.get("address", ""))
            if other_addr == focused and addr != focused:
                return True
            if addr == focused:
                continue
        if i > target_index:
            return True
    return False


def capture_is_occluded(address, capture_rect=None):
    clients = _hyprctl_json(["clients"])
    if not isinstance(clients, list):
        return False
    return window_is_occluded(address, clients, capture_rect)


EXCLUDED_WINDOW_CLASSES = frozenset({"steam", "steamwebhelper"})
ALLOW_STEAM_ENV = "DEMIARCH_MAGIC_LAMP_ALLOW_STEAM"
MAX_CAPTURE_BORDER_PAD = 48.0


def window_capture_state(address, clients):
    """State of one window in a hyprctl clients list, for detecting changes during capture.

    Returns None when the list is unusable, {"present": False} when the window is gone,
    otherwise present/mapped/hidden flags, identity fields, and its rect.
    """
    addr = normalize_address(address)
    if not addr or not isinstance(clients, list):
        return None
    for client in clients:
        if not isinstance(client, dict):
            continue
        if normalize_address(client.get("address", "")) != addr:
            continue
        return {
            "present": True,
            "mapped": client.get("mapped") is not False,
            "hidden": bool(client.get("hidden")),
            "rect": _client_rect(client),
            "class": str(client.get("class") or ""),
            "initial_class": str(client.get("initialClass") or ""),
            "pid": client.get("pid"),
            "xwayland": bool(client.get("xwayland")),
        }
    return {"present": False}


def window_excluded_reason(state, environ=None):
    """Return a skip reason when a window class is excluded from magic-lamp (#598).

    Steam's XWayland client resizes, unmaps and re-buffers asynchronously on X11; skipping
    magic-lamp for Steam-class windows falls back to plain minimize/restore. Set
    DEMIARCH_MAGIC_LAMP_ALLOW_STEAM=1 to opt back in for live testing.
    """
    if not isinstance(state, dict) or not state.get("present"):
        return None
    env = os.environ if environ is None else environ
    if str(env.get(ALLOW_STEAM_ENV, "")).strip().lower() in ("1", "true", "yes", "on"):
        return None
    for key in ("class", "initial_class"):
        val = str(state.get(key) or "").strip().lower()
        if val in EXCLUDED_WINDOW_CLASSES:
            return "excluded_steam_window"
    return None


def capture_rect_matches_window(capture_rect, window_rect, max_border_pad=MAX_CAPTURE_BORDER_PAD,
                                title_bar_height=0):
    """True when capture_rect plausibly matches window_rect (plus border pads, clamped).

    Border expansion only moves edges outward by at most border_size + extra borders, and
    monitor clamping only moves edges inward. A capture_rect extending far past window_rect
    means the window moved or shrunk since minimize.sh read its geometry (#598).
    """
    if capture_rect is None or window_rect is None:
        return True
    if not capture_rect.is_valid() or not window_rect.is_valid():
        return False
    pad = float(max_border_pad)
    if (window_rect.x - capture_rect.x) > pad:
        return False
    title_bar = max(0.0, float(title_bar_height or 0))
    if not math.isfinite(title_bar):
        return False
    if (window_rect.y - capture_rect.y) > pad + title_bar:
        return False
    if ((capture_rect.x + capture_rect.w) - (window_rect.x + window_rect.w)) > pad:
        return False
    if ((capture_rect.y + capture_rect.h) - (window_rect.y + window_rect.h)) > pad:
        return False
    return True


def write_frame_meta(address, *, capture_rect=None, state=None, method=None):
    """Save capture geometry and window identity beside the cached frame PNG (#598)."""
    meta_path = cached_frame_meta_path(address)
    if not meta_path:
        return False
    payload = {
        "address": normalize_address(address),
        "captured_at": round(time.time(), 3),
        "method": method,
    }
    if capture_rect is not None:
        payload["capture_rect"] = capture_rect.to_dict()
    if isinstance(state, dict) and state.get("present"):
        if state.get("rect") is not None:
            payload["window_rect"] = state["rect"].to_dict()
        if state.get("class"):
            payload["class"] = state["class"]
        if state.get("initial_class"):
            payload["initial_class"] = state["initial_class"]
        if state.get("pid") is not None:
            payload["pid"] = state["pid"]
        payload["xwayland"] = bool(state.get("xwayland"))
    try:
        _atomic_write_json(meta_path, payload)
        return True
    except OSError:
        return False


def read_frame_meta(address):
    """Load the metadata sidecar for a cached frame, or None when absent/unreadable."""
    meta_path = cached_frame_meta_path(address)
    if not meta_path or not os.path.isfile(meta_path):
        return None
    try:
        with open(meta_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def validate_cached_frame(meta, source_rect, live_state=None, tolerance=2.0):
    """Return a rejection reason if a cached frame is stale for this restore, else None (#598)."""
    if not isinstance(meta, dict):
        return None
    if isinstance(live_state, dict) and live_state.get("present"):
        if meta.get("pid") is not None and live_state.get("pid") is not None:
            if meta["pid"] != live_state["pid"]:
                return "stale_frame_pid"
        m_cls = str(meta.get("class") or "").strip().lower()
        l_cls = str(live_state.get("class") or "").strip().lower()
        if m_cls and l_cls and m_cls != l_cls:
            return "stale_frame_class"
        w_meta = meta.get("window_rect")
        w_live = live_state.get("rect")
        if isinstance(w_meta, dict) and w_live is not None:
            try:
                mw, mh = float(w_meta["w"]), float(w_meta["h"])
            except (KeyError, TypeError, ValueError):
                mw = mh = None
            if mw is not None and (abs(mw - w_live.w) > tolerance or abs(mh - w_live.h) > tolerance):
                return "window_size_changed"
    c_meta = meta.get("capture_rect")
    if isinstance(c_meta, dict) and source_rect is not None:
        try:
            cw, ch = float(c_meta["w"]), float(c_meta["h"])
        except (KeyError, TypeError, ValueError):
            cw = ch = None
        if cw is not None and (abs(cw - source_rect.w) > tolerance or abs(ch - source_rect.h) > tolerance):
            return "source_size_changed"
    return None


def capture_state_changed(before, after, tolerance=1.0):
    """Why a capture is stale, or None when the window stayed put and visible.

    Unknown states (clients could not be read) never count as a change.
    """
    if before is None or after is None:
        return None
    if not after.get("present"):
        return "window_gone"
    if not after.get("mapped") or after.get("hidden"):
        return "window_unmapped"
    if not before.get("present"):
        return None
    a, b = before.get("rect"), after.get("rect")
    if a is None or b is None:
        return None
    if any(abs(x - y) > tolerance for x, y in ((a.x, b.x), (a.y, b.y), (a.w, b.w), (a.h, b.h))):
        return "window_geometry_changed"
    return None


def overlay_window_lost(direction, state, *, initial_rect=None, tolerance=2.0):
    """True when the overlay's window is gone, or unmapped/resized during a restore.

    A minimized window stays mapped (hidden by opacity), so an unmapped window means the
    app withdrew it, as Steam does when it hides to the tray. During a minimize the window
    is being hidden anyway, so only a destroyed window ends that overlay early.
    """
    if state is None:
        return False
    if not state.get("present"):
        return True
    if direction == "restore":
        if not state.get("mapped") or state.get("hidden"):
            return True
        if initial_rect is not None and state.get("rect") is not None:
            r = state["rect"]
            if any(
                abs(x - y) > tolerance
                for x, y in (
                    (initial_rect.x, r.x),
                    (initial_rect.y, r.y),
                    (initial_rect.w, r.w),
                    (initial_rect.h, r.h),
                )
            ):
                return True
    return False


# ── Keep the pointer and cursor trails out of captured frames ─────────────────────────────
# grim copies the monitor's last rendered frame. With software cursors that frame contains the
# pointer, and the cursor-trails overlay is a layer above the windows, so both can end up in
# the lamp's texture and be drawn (and warped) with the window. Hide both while grim runs.

TRAILS_PAUSE_SIGNAL = getattr(signal, "SIGRTMIN", None)
CAPTURE_SETTLE_S = 0.04
# Hyprland applies cursor:invisible on its 500 ms cursor timer, not when the option changes.
CAPTURE_CURSOR_TICK_S = 0.52
CAPTURE_PREPARE_S = 0.18
CAPTURE_WARP_LIMIT_S = 0.10


def trails_capture_pause_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.path.isabs(runtime):
        return os.path.join(runtime, "demiarch-cursor-trails.capture-pause")
    return None


def _trails_daemon_pid():
    """PID of the running cursor-trails daemon that supports capture pauses, or None."""
    path = trails_capture_pause_path()
    if not path or TRAILS_PAUSE_SIGNAL is None:
        return None
    lock = os.path.join(os.path.dirname(path), "demiarch-cursor-trails.lock")
    try:
        import fcntl
        fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return None  # nobody holds the lock: not running
        except BlockingIOError:
            pass
        pid = int(os.read(fd, 32).decode("ascii").strip())
    except (OSError, ValueError, UnicodeError):
        return None
    finally:
        os.close(fd)
    if pid <= 1:
        return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            args = fh.read().split(b"\0")
        names = [os.path.basename(a) for a in args]
        daemon = b"cursor_trails_daemon.py" in names or any(
            name == b"cursor_trails.py" and args[i + 1:i + 2] == [b"daemon"]
            for i, name in enumerate(names))
        if not daemon:
            return None
        # An unhandled real-time signal terminates the process. Older or starting daemons
        # must not receive it.
        with open(f"/proc/{pid}/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("SigCgt:"):
                    caught = int(line.split()[1], 16)
                    return pid if caught & (1 << (int(TRAILS_PAUSE_SIGNAL) - 1)) else None
    except (OSError, ValueError, UnicodeError):
        pass
    return None


def _trails_daemon_reason():
    path = trails_capture_pause_path()
    if not path:
        return None
    try:
        with open(os.path.join(os.path.dirname(path), "demiarch-cursor-trails.json"),
                  encoding="utf-8") as fh:
            data = json.load(fh)
        return data.get("reason") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _signal_trails_daemon(pid):
    if TRAILS_PAUSE_SIGNAL is None or not pid:
        return
    try:
        os.kill(pid, TRAILS_PAUSE_SIGNAL)
    except OSError:
        pass


def pause_trails_for_capture():
    """Ask the cursor-trails daemon to hide its overlay. Returns the daemon PID when asked."""
    path = trails_capture_pause_path()
    pid = _trails_daemon_pid()
    if not path or not pid:
        return None
    directory = os.path.dirname(path)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".demiarch-capture-", dir=directory)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(f"{os.getpid()}\n")
        os.replace(tmp, path)
        tmp = None
    except OSError:
        return None
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
    _signal_trails_daemon(pid)
    return pid


def resume_trails_after_capture(pid):
    path = trails_capture_pause_path()
    removed = False
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                owner = fh.read(32).strip()
            if owner == str(os.getpid()):
                os.unlink(path)
                removed = True
        except (OSError, UnicodeError):
            pass
    if pid or removed:
        _signal_trails_daemon(pid or _trails_daemon_pid())


def _cursor_invisible_option(timeout=0.06):
    data = _hyprctl_json(["getoption", "cursor:invisible"], timeout=timeout)
    if isinstance(data, dict):
        for key in ("bool", "int"):
            if key in data:
                return bool(data[key])
    return None


def _set_cursor_invisible(value, timeout=0.1):
    flag = "true" if value else "false"
    try:
        res = subprocess.run(
            ["hyprctl", "eval", f"hl.config({{ cursor = {{ invisible = {flag} }} }})"],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
        return res.returncode == 0 and (res.stdout or "").strip() in ("ok", "")
    except (OSError, subprocess.SubprocessError):
        return False


def hide_cursor_for_capture(state, deadline):
    """Hide the pointer for the capture. Records in state whether it must be restored."""
    if not shutil.which("hyprctl"):
        return False
    remaining = deadline - time.monotonic()
    if remaining <= 0.005:
        return False
    if _cursor_invisible_option(timeout=min(0.06, remaining)) is not False:
        return False  # already hidden, or unknown: leave it alone
    remaining = deadline - time.monotonic()
    if remaining <= 0.005:
        return False
    # A timed-out or interrupted request may still have reached the compositor.
    state["cursor"] = True
    return _set_cursor_invisible(True, timeout=min(0.08, remaining))


def restore_cursor_after_capture(hidden):
    if hidden and not _set_cursor_invisible(False, timeout=0.1):
        log_diagnostic("info", "could not restore the cursor after capture; retrying")
        if not _set_cursor_invisible(False, timeout=0.1):
            log_diagnostic("error", "could not restore the cursor after capture")


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _capture_frame_wait_s(monitors=None, rect=None):
    """Two frame times of the captured or focused monitor, falling back to 60 Hz."""
    refresh = 60.0
    if monitors is None:
        monitors = _hyprctl_json(["monitors"], timeout=0.06)
    if isinstance(monitors, list):
        selected = None
        if rect is not None:
            for m in monitors:
                box = _capture_monitor_box(m)
                if box and box[0] <= rect.cx < box[2] and box[1] <= rect.cy < box[3]:
                    selected = m
                    break
        if selected is None:
            selected = next((m for m in monitors if isinstance(m, dict) and m.get("focused")), None)
        if selected is not None:
            rate = selected.get("refreshRate")
            if _num(rate) and 0 < rate <= 1000:
                refresh = max(float(rate), 10.0)
    return 2.0 / refresh


def _capture_monitor_box(m):
    if not isinstance(m, dict) or m.get("disabled"):
        return None
    x, y, w, h = m.get("x"), m.get("y"), m.get("width"), m.get("height")
    scale = m.get("scale", 1)
    if not all(_num(v) for v in (x, y, w, h, scale)) or w <= 0 or h <= 0 or scale <= 0:
        return None
    w, h = w / scale, h / scale
    transform = m.get("transform", 0)
    if isinstance(transform, int) and transform % 2 == 1:
        w, h = h, w
    return x, y, x + w, y + h


def _capture_hardware_cursor(rect, mode, monitors):
    """True only when every captured monitor reports a hardware cursor."""
    if type(mode) is not int or mode not in (0, 2) or not isinstance(monitors, list):
        return False
    relevant = []
    for m in monitors:
        box = _capture_monitor_box(m)
        if box and box[0] < rect.right and rect.x < box[2] and box[1] < rect.bottom and rect.y < box[3]:
            relevant.append(m)
    return bool(relevant) and all(m.get("hardwareCursorsInUse") is True for m in relevant)


def _capture_cursor_margin():
    # Leave room for the whole cursor image, including rotation and stretching.
    size = 24
    for name in ("HYPRCURSOR_SIZE", "XCURSOR_SIZE"):
        try:
            size = max(size, int(os.environ.get(name, "0")))
        except ValueError:
            pass
    return max(96, 3 * size)


def _capture_warp_target(rect, monitors, original, margin):
    ox, oy = original
    def outside(x, y):
        return (x < rect.x - margin or x > rect.right + margin
                or y < rect.y - margin or y > rect.bottom + margin)

    same, other = [], []
    for m in monitors if isinstance(monitors, list) else []:
        box = _capture_monitor_box(m)
        if not box or m.get("mirrorOf", "none") not in ("none", "", None):
            continue
        # Stay inside the monitor edges, allowing for cursor:hotspot_padding (up to 20).
        x0, y0, x1, y1 = math.ceil(box[0] + 21), math.ceil(box[1] + 21), math.floor(box[2] - 21), math.floor(box[3] - 21)
        if x0 > x1 or y0 > y1:
            continue
        px, py = min(x1, max(x0, ox)), min(y1, max(y0, oy))
        candidates = [
            (math.floor(rect.x - margin - 1), py),
            (math.ceil(rect.right + margin + 1), py),
            (px, math.floor(rect.y - margin - 1)),
            (px, math.ceil(rect.bottom + margin + 1)),
            (x0, y0), (x1, y0), (x0, y1), (x1, y1),
            ((x0 + x1) // 2, (y0 + y1) // 2),
        ]
        target = same if (box[0] < rect.right and rect.x < box[2]
                          and box[1] < rect.bottom and rect.y < box[3]) else other
        target.extend((x, y) for x, y in candidates
                      if x0 <= x <= x1 and y0 <= y <= y1 and outside(x, y))
    candidates = same or other
    if not candidates:
        return None
    return min(candidates, key=lambda p: (p[0] - ox) ** 2 + (p[1] - oy) ** 2)


def _warp_cursor_for_capture(pos, timeout=0.1):
    x, y = pos
    try:
        res = subprocess.run(
            ["hyprctl", "eval", f"hl.dispatch(hl.dsp.cursor.move({{ x = {x}, y = {y} }}))"],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
        return res.returncode == 0 and (res.stdout or "").strip() in ("ok", "")
    except (OSError, subprocess.SubprocessError):
        return False


def restore_cursor_position_after_capture(original):
    if original is not None and not _warp_cursor_for_capture(original):
        log_diagnostic("info", "could not restore the cursor position after capture; retrying")
        if not _warp_cursor_for_capture(original):
            log_diagnostic("error", "could not restore the cursor position after capture")


def _capture_dynamic_cursors():
    """True when dynamic cursors is loaded, enabled, and animating the cursor."""
    plugins = _hyprctl_json(["plugin", "list"], timeout=0.06)
    if not isinstance(plugins, list):
        return False
    loaded = any(isinstance(p, dict) and str(p.get("name", "")).lower().replace("_", "-")
                 in ("dynamic-cursors", "hypr-dynamic-cursors") for p in plugins)
    if not loaded:
        return False
    enabled = _hyprctl_json(["getoption", "plugin:dynamic-cursors:enabled"], timeout=0.06)
    if isinstance(enabled, dict):
        value = enabled.get("bool", enabled.get("int"))
        if value is not None and not value:
            return False
    mode = _hyprctl_json(["getoption", "plugin:dynamic-cursors:mode"], timeout=0.06)
    if isinstance(mode, dict) and str(mode.get("str", "")).strip().lower() == "none":
        return False
    return True


def _capture_trails_layer_present(timeout):
    layers = _hyprctl_json(["layers"], timeout=timeout)
    if not isinstance(layers, dict):
        return None
    for monitor in layers.values():
        levels = monitor.get("levels") if isinstance(monitor, dict) else None
        if not isinstance(levels, dict):
            continue
        for entries in levels.values():
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict) and entry.get("namespace") == "demiarch-cursor-trails":
                        return True
    return False


def _wait_for_capture_warp(state, monitors, rect):
    """Confirm the new cursor position, then allow the captured monitor one frame."""
    deadline = state["warp_deadline"]
    tx, ty = state["warp_target"]
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        pos = _hyprctl_json(["cursorpos"], timeout=remaining)
        now = time.monotonic()
        if now >= deadline:
            return False
        if (isinstance(pos, dict) and _num(pos.get("x")) and _num(pos.get("y"))
                and abs(pos["x"] - tx) <= 1 and abs(pos["y"] - ty) <= 1):
            break
        time.sleep(min(0.005, deadline - now))
    frame = _capture_frame_wait_s(monitors, rect) / 2.0
    if now + frame > deadline:
        return False
    time.sleep(frame)
    return time.monotonic() <= deadline


def warp_cursor_for_capture(state, rect, monitors):
    """Move a software cursor out of the capture region. Returns the outcome."""
    if rect is None or not isinstance(monitors, list):
        return "fallback"
    zoom = _hyprctl_json(["getoption", "cursor:zoom_factor"], timeout=0.06)
    # Moving the cursor while zoomed would also move the captured view.
    if isinstance(zoom, dict) and _num(zoom.get("float")) and zoom["float"] != 1:
        return "fallback"
    cursor = _hyprctl_json(["cursorpos"], timeout=0.06)
    if not isinstance(cursor, dict) or not _num(cursor.get("x")) or not _num(cursor.get("y")):
        return "fallback"
    original = (cursor["x"], cursor["y"])
    margin = _capture_cursor_margin()
    ox, oy = original
    if (ox < rect.x - margin or ox > rect.right + margin
            or oy < rect.y - margin or oy > rect.bottom + margin):
        return "outside"
    target = _capture_warp_target(rect, monitors, original, margin)
    if target is None:
        return "fallback"
    # A timed-out request may still have reached the compositor.
    state["warp"] = original
    state["warp_target"] = target
    state["warp_deadline"] = time.monotonic() + CAPTURE_WARP_LIMIT_S
    if _warp_cursor_for_capture(target, timeout=CAPTURE_WARP_LIMIT_S):
        return "warped"
    restore_cursor_position_after_capture(original)
    state["warp"] = None
    return "fallback"


@contextlib.contextmanager
def capture_without_cursor(rect=None):
    """Pause cursor trails and keep the pointer out of the captured frame."""
    started = time.monotonic()
    deadline = started + CAPTURE_PREPARE_S - CAPTURE_SETTLE_S
    state = {"cursor": False, "warp": None}
    trails_pid = None
    previous = {}
    cleaning = False

    def terminate(signum, _frame):
        nonlocal cleaning
        if not cleaning:
            cleaning = True
            raise SystemExit(128 + signum)

    try:
        if threading.current_thread() is threading.main_thread():
            # minimize.sh uses timeout, which sends SIGTERM. Run cleanup before exiting.
            for sig in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(sig) == signal.SIG_DFL:
                    previous[sig] = signal.signal(sig, terminate)
        try:
            trails_pid = pause_trails_for_capture()
        except Exception as exc:
            log_diagnostic("info", f"could not pause cursor trails for capture: {exc}")
        hidden = False
        warped = False
        monitors = None
        hardware = False
        try:
            if rect is not None and shutil.which("hyprctl"):
                option = _hyprctl_json(["getoption", "cursor:no_hardware_cursors"], timeout=0.06)
                mode = option.get("int") if isinstance(option, dict) else None
                monitors = _hyprctl_json(["monitors"], timeout=0.06)
                hardware = _capture_hardware_cursor(rect, mode, monitors)
                if hardware and _capture_dynamic_cursors():
                    hardware = False
            if not hardware:
                if rect is not None and shutil.which("hyprctl"):
                    outcome = "fallback"
                    visible = _cursor_invisible_option(timeout=0.06)
                    if visible is False:
                        try:
                            outcome = warp_cursor_for_capture(state, rect, monitors)
                        except Exception as exc:
                            log_diagnostic("info", f"could not move the cursor for capture: {exc}")
                            if state["warp"] is not None:
                                restore_cursor_position_after_capture(state["warp"])
                                state["warp"] = None
                    warped = outcome == "warped"
                    if outcome == "fallback" and visible is False:
                        # Detection uses its own short timeouts; still allow the fallback hide.
                        hidden = hide_cursor_for_capture(
                            state, max(deadline, time.monotonic() + 0.14))
                else:
                    hidden = hide_cursor_for_capture(state, deadline)
        except Exception as exc:
            log_diagnostic("info", f"could not hide the cursor for capture: {exc}")
        hidden_at = time.monotonic()
        try:
            if warped and not _wait_for_capture_warp(state, monitors, rect):
                log_diagnostic("info", "cursor move was not confirmed before capture; hiding cursor")
                restore_cursor_position_after_capture(state["warp"])
                state["warp"] = None
                warped = False
                hidden = hide_cursor_for_capture(state, time.monotonic() + 0.14)
                hidden_at = time.monotonic()

            trails_cleared_at = None
            if trails_pid:
                while True:
                    if _trails_daemon_reason() == "capture":
                        trails_cleared_at = time.monotonic()
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(0.005, remaining))
                if trails_cleared_at is not None and shutil.which("hyprctl"):
                    # The daemon unmaps its overlay. Confirm that the compositor no longer
                    # lists it, then let the compositor present the cleared frame.
                    while True:
                        remaining = deadline - time.monotonic()
                        present = _capture_trails_layer_present(max(0.005, min(0.04, remaining)))
                        if present is not True:
                            break
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            log_diagnostic("info", "cursor trails overlay is still mapped before capture")
                            break
                        time.sleep(min(0.005, remaining))
                    trails_cleared_at = time.monotonic()

            if hidden:
                # Overlap the trails and monitor query with Hyprland's cursor timer.
                frame_wait = _capture_frame_wait_s(monitors, rect)
                remaining = hidden_at + CAPTURE_CURSOR_TICK_S - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                # Let the compositor present the hidden cursor and trails.
                time.sleep(frame_wait)
            elif trails_cleared_at is not None:
                frame_wait = _capture_frame_wait_s(monitors, rect)
                remaining = trails_cleared_at + frame_wait - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
        except Exception as exc:
            log_diagnostic("info", f"could not wait for cursor or cursor trails: {exc}")
        yield
    finally:
        cleaning = True
        try:
            try:
                restore_cursor_position_after_capture(state["warp"])
            except Exception as exc:
                log_diagnostic("info", f"could not restore the cursor position after capture: {exc}")
            try:
                restore_cursor_after_capture(state["cursor"])
            except Exception as exc:
                log_diagnostic("info", f"could not restore the cursor after capture: {exc}")
            try:
                resume_trails_after_capture(trails_pid)
            except Exception as exc:
                log_diagnostic("info", f"could not resume cursor trails after capture: {exc}")
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def capture_window_frame(address, rect, *, output_path=None, timeout_ms=1000, backend=None):
    """Capture a window's region to a PNG file. Returns (ok, path_or_none, method_or_reason)."""
    ok, path, reason = _capture_window_frame(
        address, rect, output_path=output_path, timeout_ms=timeout_ms, backend=backend
    )
    if not ok:
        log_diagnostic("fallback", f"capture {normalize_address(address) or address} failed: {reason}")
    return ok, path, reason


def _capture_window_frame(address, rect, *, output_path=None, timeout_ms=1000, backend=None):
    if not rect or not rect.is_valid():
        return False, None, "invalid_rect"
    # grim -g fails when the region extends past the outputs, so keep only the visible part
    # of a partially off-screen window.
    bounds = _capture_bounds(address)
    if bounds is not None and bounds.is_valid():
        clamped = rect.clamp(bounds)
        if not clamped.is_valid():
            return False, None, "rect_outside_monitor"
        rect = clamped
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False, None, "no_wayland_display"
    tool = backend or detect_capture_backend()
    if tool == "none" or not shutil.which(tool):
        return False, None, "no_capture_backend"

    dest = output_path or cached_frame_path(address)
    if not dest:
        return False, None, "invalid_address"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cap-", suffix=".png", dir=os.path.dirname(dest))
    os.close(fd)

    region = rect.to_grim_region()
    if tool == "grim":
        # -l 0 writes an uncompressed PNG, which is much faster for large HiDPI frames.
        commands = [
            ["grim", "-l", "0", "-g", region, "-t", "png", tmp],
            ["grim", "-g", region, "-t", "png", tmp],
        ]
    else:
        commands = [["wayshot", "-s", region, "-f", tmp]]

    timeout_s = max(0.05, float(timeout_ms) / 1000.0)
    deadline = time.monotonic() + timeout_s

    def drop_tmp():
        try:
            os.unlink(tmp)
        except OSError:
            pass

    try:
        with capture_without_cursor(rect):
            for idx, cmd in enumerate(commands):
                remaining = deadline - time.monotonic()
                if idx > 0 and remaining <= 0.01:
                    drop_tmp()
                    return False, None, f"capture_timeout:{tool}"
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s if idx == 0 else max(0.01, remaining),
                    check=False,
                )
                if res.returncode == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
                    os.replace(tmp, dest)
                    return True, dest, tool
                drop_tmp()
                if idx + 1 < len(commands) and _grim_rejected_compression_flag(res):
                    log_diagnostic("info", "grim rejected -l 0; retrying capture without it")
                    continue
                detail = " ".join((res.stderr or "").split())[:200]
                return False, None, f"capture_failed:{tool}" + (f":{detail}" if detail else "")
            return False, None, f"capture_failed:{tool}"
    except subprocess.TimeoutExpired:
        drop_tmp()
        return False, None, f"capture_timeout:{tool}:{int(timeout_ms)}ms"
    except (OSError, subprocess.SubprocessError) as exc:
        drop_tmp()
        return False, None, f"capture_error:{tool}:{exc}"


# ── Per-Address Active Animation Tracking (Rapid Minimize Safety) ──────────────────────────


def _pid_file_for(address):
    addr = normalize_address(address)
    if not addr:
        return None
    return os.path.join(active_pids_dir(), f"{addr}.pid")


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _pid_is_magic_lamp(pid):
    """True only when /proc/<pid>/cmdline shows the process is magic-lamp.py.

    Guards against PID reuse: a stale pidfile must never SIGTERM an unrelated process.
    A missing or unreadable /proc/<pid> counts as not magic-lamp.
    """
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as fh:
            raw = fh.read()
    except (OSError, ValueError):
        return False
    args = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
    return any(os.path.basename(a) == "magic-lamp.py" for a in args)


def cancel_active_animation(address):
    """Stop any in-flight overlay animation for this window address."""
    pf = _pid_file_for(address)
    if not pf or not os.path.isfile(pf):
        return False
    cancelled = False
    try:
        with open(pf, "r", encoding="utf-8") as fh:
            pid = int(fh.read().strip())
        if pid != os.getpid() and _pid_alive(pid) and _pid_is_magic_lamp(pid):
            os.kill(pid, signal.SIGTERM)
            cancelled = True
    except (OSError, ValueError):
        pass
    try:
        os.unlink(pf)
    except OSError:
        pass
    return cancelled


def register_active_animation(address, pid=None):
    pf = _pid_file_for(address)
    if not pf:
        return
    os.makedirs(os.path.dirname(pf), exist_ok=True)
    with open(pf, "w", encoding="utf-8") as fh:
        fh.write(f"{pid or os.getpid()}\n")


def unregister_active_animation(address, pid=None):
    pf = _pid_file_for(address)
    if not pf or not os.path.isfile(pf):
        return
    try:
        with open(pf, "r", encoding="utf-8") as fh:
            cur = int(fh.read().strip())
        if cur == (pid or os.getpid()):
            os.unlink(pf)
    except (OSError, ValueError):
        pass


def count_active_animations():
    d = active_pids_dir()
    if not os.path.isdir(d):
        return 0
    alive = 0
    for name in os.listdir(d):
        if not name.endswith(".pid"):
            continue
        p = os.path.join(d, name)
        try:
            with open(p, "r", encoding="utf-8") as fh:
                pid = int(fh.read().strip())
            if _pid_alive(pid):
                alive += 1
            else:
                os.unlink(p)
        except (OSError, ValueError):
            try:
                os.unlink(p)
            except OSError:
                pass
    return alive


def count_cached_frames():
    d = frames_cache_dir()
    if not os.path.isdir(d):
        return 0
    return sum(1 for name in os.listdir(d) if name.endswith(".png"))


def clear_frame_cache(address=None):
    removed = 0
    if address:
        path = cached_frame_path(address)
        if path and os.path.isfile(path):
            try:
                os.unlink(path)
                removed = 1
            except OSError:
                pass
        meta_path = cached_frame_meta_path(address)
        if meta_path and os.path.isfile(meta_path):
            try:
                os.unlink(meta_path)
            except OSError:
                pass
        return removed
    d = frames_cache_dir()
    if not os.path.isdir(d):
        return 0
    for name in os.listdir(d):
        if name.endswith(".png"):
            try:
                os.unlink(os.path.join(d, name))
                removed += 1
            except OSError:
                pass
        elif name.endswith(".json"):
            try:
                os.unlink(os.path.join(d, name))
            except OSError:
                pass
    return removed


# ── Smooth Funnel Mesh (#514) ──────────────────────────────────────────────────────────────
#
# The funnel used to be painted as axis-aligned rectangular strips, one per slice, so the
# curved side walls stepped sideways at every slice boundary. Both renderers now draw the
# same triangle-strip mesh: row j sits on the boundary between slices j-1 and j, and its two
# side vertices are the average of the neighbouring slices' sides, so consecutive rows are
# joined by straight slanted edges instead of steps. The captured frame (with its border and
# rounded-corner mask baked in) is mapped onto the mesh with linear filtering.

RENDERERS = ("auto", "gl", "cairo")
RENDERER_ENV = "DEMIARCH_MAGIC_LAMP_RENDERER"


def resolve_renderer(requested=None, environ=None):
    """Renderer choice from --renderer, else DEMIARCH_MAGIC_LAMP_RENDERER, else auto."""
    environ = os.environ if environ is None else environ
    for value in (requested, environ.get(RENDERER_ENV)):
        if value is None:
            continue
        value = str(value).strip().lower()
        if value in RENDERERS:
            return value
    return "auto"


def _slice_sides(frame):
    """Return (vertical, slices) with each slice as (along0, along1, side0, side1, u0, u1)."""
    vertical = frame.get("edge", "bottom") in ("bottom", "top")
    out = []
    for sl in frame["slices"]:
        sx, sy, sw, sh = sl["src"]
        dx, dy, dw, dh = sl["dst"]
        if vertical:
            out.append((dy, dy + dh, dx, dx + dw, sy, sy + sh, sx, sx + sw))
        else:
            out.append((dx, dx + dw, dy, dy + dh, sx, sx + sw, sy, sy + sh))
    return vertical, out


def build_funnel_mesh(frame, source_size=None):
    """Triangle-strip mesh for one funnel frame.

    Returns {"vertical", "rows", "vertices", "strip"}:
      rows: one dict per boundary j = 0..n with
        along: position along the funnel axis (y for bottom/top edges, x for left/right)
        side0, side1: the two curved-wall positions across the axis
        t: texture coordinate along the funnel axis, 0..1
        c0, c1: texture coordinates across the axis at side0 and side1, 0..1
      vertices: [side0_0, side1_0, side0_1, side1_1, ...] as (x, y, u, v)
      strip: vertex indices of the triangle strip (same order as vertices)
    source_size is the logical (w, h) of the source window; texture coordinates are
    normalised, so it only matters when slices were clamped and is otherwise unused.
    """
    vertical, slices = _slice_sides(frame)
    n = len(slices)
    rows = []
    if n == 0:
        return {"vertical": vertical, "rows": rows, "vertices": [], "strip": []}

    # Texture extent along the funnel axis, from the slice source rects.
    tex_along0 = slices[0][4]
    tex_along1 = slices[-1][5]
    tex_span = tex_along1 - tex_along0

    for j in range(n + 1):
        if j == 0:
            along = slices[0][0]
            s0, s1 = slices[0][2], slices[0][3]
            tex = slices[0][4]
        elif j == n:
            along = slices[-1][1]
            s0, s1 = slices[-1][2], slices[-1][3]
            tex = slices[-1][5]
        else:
            prev, cur = slices[j - 1], slices[j]
            along = (prev[1] + cur[0]) * 0.5
            s0 = (prev[2] + cur[2]) * 0.5
            s1 = (prev[3] + cur[3]) * 0.5
            tex = (prev[5] + cur[4]) * 0.5
        t = (tex - tex_along0) / tex_span if abs(tex_span) > 1e-9 else j / n
        # Across-axis texture coordinates: the slice source spans the full window.
        ref = slices[min(j, n - 1)]
        c0, c1 = 0.0, 1.0
        rows.append({"along": along, "side0": s0, "side1": s1, "t": t, "c0": c0, "c1": c1})
        del ref

    vertices = []
    for row in rows:
        if vertical:
            vertices.append((row["side0"], row["along"], row["c0"], row["t"]))
            vertices.append((row["side1"], row["along"], row["c1"], row["t"]))
        else:
            vertices.append((row["along"], row["side0"], row["t"], row["c0"]))
            vertices.append((row["along"], row["side1"], row["t"], row["c1"]))
    return {
        "vertical": vertical,
        "rows": rows,
        "vertices": vertices,
        "strip": list(range(len(vertices))),
    }


def parse_border_pads(text):
    """Parse L,T,R,B border pads in logical pixels. Negative pads (client trimmed by the
    monitor) mean no border on that side."""
    if text is None or str(text).strip() == "":
        return None
    parts = [p.strip() for p in str(text).split(",")]
    if len(parts) != 4:
        raise ValueError(f"border pads must be L,T,R,B, got {text!r}")
    vals = tuple(float(p) for p in parts)
    if any(not math.isfinite(v) for v in vals):
        raise ValueError(f"border pads must be finite, got {text!r}")
    return tuple(max(0.0, v) for v in vals)


def _row_slopes(rows):
    n = len(rows)
    out = []
    for j in range(n):
        a, b = rows[max(0, j - 1)], rows[min(n - 1, j + 1)]
        da = b["along"] - a["along"]
        if abs(da) < 1e-9:
            out.append((0.0, 0.0))
        else:
            out.append(((b["side0"] - a["side0"]) / da, (b["side1"] - a["side1"]) / da))
    return out


def _interp_row(rows, s):
    n = len(rows)
    for j in range(n - 1):
        a, b = rows[j], rows[j + 1]
        if s <= b["along"] or j == n - 2:
            span = b["along"] - a["along"]
            f = 0.0 if abs(span) < 1e-9 else (s - a["along"]) / span
            f = _clamp01(f)
            return {k: _lerp(a[k], b[k], f) for k in ("along", "side0", "side1", "t", "m0", "m1")}
    return dict(rows[-1])


def apply_border_widths(mesh, pads, source_size):
    """Remap texture coordinates so the captured border keeps its on-screen width (#558).

    pads is (left, top, right, bottom) in logical pixels, the border thickness captured on
    each side of the frame (0 where the monitor cut the border away). source_size is the
    logical (w, h) of the captured frame.

    Each mesh row gains "cols": four (position, across-coordinate) pairs across the funnel,
    ordered from side0 to side1: outer side0, inner end of the side0 border, inner end of
    the side1 border, outer side1. The side borders are inset by their pad times
    sqrt(1 + slope^2), so the width measured perpendicular to a slanted wall stays equal to
    the pad. Rows are inserted at a fixed distance from the first and last rows so the
    borders along the funnel axis keep their pad as well, and each row's along-axis texture
    coordinate is remapped piecewise.

    When the funnel is narrower than the two opposing borders, both are scaled down by the
    same factor so they meet in the middle instead of overlapping. Without pads, or when
    every pad is 0, the mesh is returned unchanged.
    """
    if not pads or not source_size:
        return mesh
    rows = mesh.get("rows") or []
    if len(rows) < 2:
        return mesh
    try:
        src_w, src_h = float(source_size[0]), float(source_size[1])
    except (TypeError, ValueError, IndexError):
        return mesh
    if src_w <= 0.0 or src_h <= 0.0:
        return mesh
    pl, pt, pr, pb = (max(0.0, float(v)) for v in pads)
    if pl + pt + pr + pb <= 0.0:
        return mesh
    vertical = mesh["vertical"]
    if vertical:
        a0pad, a1pad, s0pad, s1pad = pt, pb, pl, pr
        across_src, along_src = src_w, src_h
    else:
        a0pad, a1pad, s0pad, s1pad = pl, pr, pt, pb
        across_src, along_src = src_h, src_w

    base = [dict(r) for r in rows]
    for r, (m0, m1) in zip(base, _row_slopes(base)):
        r["m0"], r["m1"] = m0, m1
    n = len(base)
    start, end = base[0]["along"], base[-1]["along"]
    span = end - start
    if span <= 1e-6:
        return mesh

    d0, d1 = a0pad, a1pad
    if d0 + d1 > span:
        k = span / (d0 + d1)
        d0, d1 = d0 * k, d1 * k
    f0 = min(0.49, a0pad / along_src)
    f1 = min(0.49, a1pad / along_src)

    def orig_t(s):
        return _interp_row(base, s)["t"]

    lo_s, hi_s = start + d0, end - d1
    t_lo, t_hi = orig_t(lo_s), orig_t(hi_s)

    def new_t(s):
        if d0 > 0.0 and s <= lo_s:
            return f0 * max(0.0, s - start) / d0
        if d1 > 0.0 and s >= hi_s:
            return (1.0 - f1) + f1 * min(1.0, (s - hi_s) / d1)
        if hi_s - lo_s < 1e-9 or abs(t_hi - t_lo) < 1e-9:
            return f0
        f = (orig_t(s) - t_lo) / (t_hi - t_lo)
        return f0 + (1.0 - f1 - f0) * f

    positions = [r["along"] for r in base]
    for s in (lo_s if d0 > 0.0 else None, hi_s if d1 > 0.0 else None):
        if s is not None and start < s < end and all(abs(s - p) > 1e-6 for p in positions):
            positions.append(s)
    positions.sort()

    out = []
    g0 = min(0.49, s0pad / across_src)
    g1 = min(0.49, s1pad / across_src)
    for s in positions:
        r = None
        for cand in base:
            if abs(cand["along"] - s) < 1e-6:
                r = dict(cand)
                break
        if r is None:
            r = _interp_row(base, s)
        r["t"] = new_t(s)
        width = r["side1"] - r["side0"]
        i0 = s0pad * math.sqrt(1.0 + r["m0"] ** 2)
        i1 = s1pad * math.sqrt(1.0 + r["m1"] ** 2)
        if width <= 0.0:
            i0 = i1 = 0.0
        elif i0 + i1 > width and i0 + i1 > 0.0:
            k = width / (i0 + i1)
            i0, i1 = i0 * k, i1 * k
        r["cols"] = [
            (r["side0"], 0.0),
            (r["side0"] + i0, g0),
            (r["side1"] - i1, 1.0 - g1),
            (r["side1"], 1.0),
        ]
        out.append(r)

    result = dict(mesh)
    result["rows"] = out
    result["border_columns"] = True
    return result


def mesh_column_strips(mesh):
    """Split a border-remapped mesh into column strips of two vertices per row.

    Returns a list of row lists, each row being ((pos_a, c_a), (pos_b, c_b)).
    """
    rows = mesh["rows"]
    strips = []
    for col in range(3):
        strips.append([(r["cols"][col], r["cols"][col + 1], r) for r in rows])
    return strips


def mesh_triangles(mesh):
    """Split the triangle strip into triangles, dropping degenerate ones.

    Each triangle is ((x, y, u, v), (x, y, u, v), (x, y, u, v)).
    """
    verts = mesh["vertices"]
    tris = []
    for k in range(len(verts) - 2):
        a, b, c = verts[k], verts[k + 1], verts[k + 2]
        area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        if abs(area) < 1e-9:
            continue
        tris.append((a, b, c))
    return tris


def affine_for_triangle(src, dst):
    """Cairo-style affine (xx, yx, xy, yy, x0, y0) mapping src triangle onto dst triangle."""
    (x0, y0), (x1, y1), (x2, y2) = src
    (u0, v0), (u1, v1), (u2, v2) = dst
    det = x0 * (y1 - y2) + x1 * (y2 - y0) + x2 * (y0 - y1)
    if abs(det) < 1e-12:
        return None

    def solve(r0, r1, r2):
        a = (r0 * (y1 - y2) + r1 * (y2 - y0) + r2 * (y0 - y1)) / det
        b = (r0 * (x2 - x1) + r1 * (x0 - x2) + r2 * (x1 - x0)) / det
        c = (r0 * (x1 * y2 - x2 * y1) + r1 * (x2 * y0 - x0 * y2) + r2 * (x0 * y1 - x1 * y0)) / det
        return a, b, c

    xx, xy, x0o = solve(u0, u1, u2)
    yx, yy, y0o = solve(v0, v1, v2)
    return (xx, yx, xy, yy, x0o, y0o)


CAIRO_SUBSTRIP_PX = 1.5
CAIRO_SUBSTRIP_MAX = 8


def funnel_silhouette(mesh):
    """Closed outer outline of the mesh: side0 down every row, side1 back up.

    Points are (x, y). Consecutive rows are joined by the straight slanted wall edges.
    """
    rows = mesh["rows"]
    if mesh["vertical"]:
        left = [(r["side0"], r["along"]) for r in rows]
        right = [(r["side1"], r["along"]) for r in reversed(rows)]
    else:
        left = [(r["along"], r["side0"]) for r in rows]
        right = [(r["along"], r["side1"]) for r in reversed(rows)]
    return left + right


def funnel_substrips(mesh, max_shift=CAIRO_SUBSTRIP_PX, max_split=CAIRO_SUBSTRIP_MAX):
    """Split each row span into thin axis-aligned sub-strips.

    A span whose wall moves sideways by more than max_shift px is split into
    k = min(max_split, ceil(shift / max_shift)) pieces, linearly interpolated between the
    two rows. Each piece is a dict with along0, along1, the sides at both ends, and the
    along-axis texture coordinates t0, t1.
    """
    rows = mesh["rows"]
    out = []
    for j in range(len(rows) - 1):
        a, b = rows[j], rows[j + 1]
        shift = max(abs(b["side0"] - a["side0"]), abs(b["side1"] - a["side1"]))
        k = max(1, min(int(max_split), int(math.ceil(shift / max_shift - 1e-9))))

        def at(f, a=a, b=b):
            return {key: _lerp(a[key], b[key], f) for key in ("along", "side0", "side1", "t")}

        for s in range(k):
            p, q = at(s / k), at((s + 1) / k)
            out.append({
                "along0": p["along"], "along1": q["along"],
                "side0_a": p["side0"], "side0_b": q["side0"],
                "side1_a": p["side1"], "side1_b": q["side1"],
                "t0": p["t"], "t1": q["t"],
            })
    return out


def draw_funnel_cairo(
    cairo, ctx, surface, frame, scale_x=1.0, scale_y=1.0, alpha=1.0, border_pads=None, source_size=None
):
    """Draw one funnel frame with smooth slanted side walls using Cairo (#514).

    The context is clipped once to the continuous anti-aliased silhouette polygon through
    every mesh row, so the outer walls are smooth slanted edges instead of per-slice steps.
    Inside that clip, thin axis-aligned sub-strips paint the window. Each sub-strip maps
    the source with one axis-aligned scale, so interior lines stay straight (no diagonal
    zigzag), and it is painted across the union of its two ends' extents with EXTEND_PAD,
    so the window border stays on the slanted wall instead of being clipped away where the
    wall moves outward. Strips overlap by half a pixel along the funnel axis to avoid
    hairline seams; when alpha < 1 they are drawn opaque into a group and composited once.
    """
    if alpha <= 0.0:
        return
    mesh = build_funnel_mesh(frame)
    if border_pads:
        mesh = apply_border_widths(mesh, border_pads, source_size)
    rows = mesh["rows"]
    if len(rows) < 2:
        return
    img_w = surface.get_width()
    img_h = surface.get_height()
    if img_w <= 0 or img_h <= 0:
        return
    vertical = mesh["vertical"]
    if mesh.get("border_columns"):
        _draw_funnel_cairo_columns(cairo, ctx, surface, mesh, alpha)
        return

    pattern = cairo.SurfacePattern(surface)
    pattern.set_filter(cairo.FILTER_BILINEAR)
    pattern.set_extend(cairo.EXTEND_PAD)

    grouped = alpha < 1.0
    ctx.save()
    if grouped:
        ctx.push_group()
    outline = funnel_silhouette(mesh)
    ctx.move_to(*outline[0])
    for pt in outline[1:]:
        ctx.line_to(*pt)
    ctx.close_path()
    ctx.clip()

    for st in funnel_substrips(mesh):
        a0, a1 = st["along0"], st["along1"]
        if abs(a1 - a0) < 1e-6:
            continue
        m0 = (st["side0_a"] + st["side0_b"]) * 0.5
        m1 = (st["side1_a"] + st["side1_b"]) * 0.5
        mid_span = m1 - m0
        if mid_span <= 0.01:
            continue
        lo = min(st["side0_a"], st["side0_b"]) - 0.5
        hi = max(st["side1_a"], st["side1_b"]) + 0.5
        # Along-axis overlap of half a pixel on each side.
        pa0, pa1 = min(a0, a1) - 0.5, max(a0, a1) + 0.5
        # Pattern matrix: source pixels from destination coordinates.
        across_scale = (img_w if vertical else img_h) / mid_span
        along_scale = ((img_h if vertical else img_w) * (st["t1"] - st["t0"])) / (a1 - a0)
        if vertical:
            # x_src = (x - m0) * across_scale; y_src = (t0 + (y - a0) * dt / da) * img_h
            matrix = cairo.Matrix(across_scale, 0.0, 0.0, along_scale,
                                  -m0 * across_scale, st["t0"] * img_h - a0 * along_scale)
            rect = (lo, pa0, hi - lo, pa1 - pa0)
        else:
            matrix = cairo.Matrix(along_scale, 0.0, 0.0, across_scale,
                                  st["t0"] * img_w - a0 * along_scale, -m0 * across_scale)
            rect = (pa0, lo, pa1 - pa0, hi - lo)
        pattern.set_matrix(matrix)
        ctx.set_source(pattern)
        ctx.rectangle(*rect)
        ctx.fill()

    if grouped:
        ctx.pop_group_to_source()
        ctx.paint_with_alpha(alpha)
    ctx.restore()


def _column_substrips(mesh, max_shift=CAIRO_SUBSTRIP_PX, max_split=CAIRO_SUBSTRIP_MAX):
    """Sub-strips for a border-remapped mesh, carrying the four column boundaries."""
    rows = mesh["rows"]
    out = []
    for j in range(len(rows) - 1):
        a, b = rows[j], rows[j + 1]
        shift = max(abs(b["cols"][k][0] - a["cols"][k][0]) for k in range(4))
        k = max(1, min(int(max_split), int(math.ceil(shift / max_shift - 1e-9))))

        def at(f, a=a, b=b):
            cols = [
                (_lerp(a["cols"][i][0], b["cols"][i][0], f), a["cols"][i][1])
                for i in range(4)
            ]
            return _lerp(a["along"], b["along"], f), cols, _lerp(a["t"], b["t"], f)

        for sidx in range(k):
            pa, ca, ta = at(sidx / k)
            pb, cb, tb = at((sidx + 1) / k)
            out.append({"along0": pa, "along1": pb, "cols_a": ca, "cols_b": cb, "t0": ta, "t1": tb})
    return out


def _draw_funnel_cairo_columns(cairo, ctx, surface, mesh, alpha):
    """Cairo funnel drawing with constant-width borders (#558).

    Same sub-strip approach as draw_funnel_cairo, but each sub-strip is painted as up to
    three across-axis columns (side0 border, content, side1 border), each clipped to its
    own column polygon and mapped with its own linear across-axis scale. The outer clip is
    still the continuous silhouette, so the outer walls stay smooth.
    """
    if alpha <= 0.0:
        return
    img_w = surface.get_width()
    img_h = surface.get_height()
    vertical = mesh["vertical"]
    pattern = cairo.SurfacePattern(surface)
    pattern.set_filter(cairo.FILTER_BILINEAR)
    pattern.set_extend(cairo.EXTEND_PAD)

    grouped = alpha < 1.0
    ctx.save()
    if grouped:
        ctx.push_group()
    outline = funnel_silhouette(mesh)
    ctx.move_to(*outline[0])
    for pt in outline[1:]:
        ctx.line_to(*pt)
    ctx.close_path()
    ctx.clip()

    def point(across, along):
        return (across, along) if vertical else (along, across)

    for st in _column_substrips(mesh):
        a0, a1 = st["along0"], st["along1"]
        if abs(a1 - a0) < 1e-6:
            continue
        pa0, pa1 = min(a0, a1) - 0.5, max(a0, a1) + 0.5
        along_scale = ((img_h if vertical else img_w) * (st["t1"] - st["t0"])) / (a1 - a0)
        for col in range(3):
            la, lc = st["cols_a"][col]
            ra, rc = st["cols_a"][col + 1]
            lb, _ = st["cols_b"][col]
            rb, _ = st["cols_b"][col + 1]
            m0 = (la + lb) * 0.5
            m1 = (ra + rb) * 0.5
            mid_span = m1 - m0
            if mid_span <= 0.01 or rc - lc <= 0.0:
                continue
            across_scale = ((img_w if vertical else img_h) * (rc - lc)) / mid_span
            if vertical:
                matrix = cairo.Matrix(
                    across_scale, 0.0, 0.0, along_scale,
                    lc * img_w - m0 * across_scale, st["t0"] * img_h - a0 * along_scale,
                )
            else:
                matrix = cairo.Matrix(
                    along_scale, 0.0, 0.0, across_scale,
                    st["t0"] * img_w - a0 * along_scale, lc * img_h - m0 * across_scale,
                )
            ctx.save()
            # Column polygon, extended slightly outward on internal boundaries to avoid seams.
            ext_l0 = 0.5 if col > 0 else 0.0
            ext_r0 = 0.5 if col < 2 else 0.0
            ea0, ea1 = min(a0, a1) - 0.5, max(a0, a1) + 0.5
            ctx.move_to(*point(la - ext_l0, ea0))
            ctx.line_to(*point(ra + ext_r0, ea0))
            ctx.line_to(*point(rb + ext_r0, ea1))
            ctx.line_to(*point(lb - ext_l0, ea1))
            ctx.close_path()
            ctx.clip()
            pattern.set_matrix(matrix)
            ctx.set_source(pattern)
            lo = min(la, lb) - 0.5 - ext_l0
            hi = max(ra, rb) + 0.5 + ext_r0
            if vertical:
                ctx.rectangle(lo, pa0, hi - lo, pa1 - pa0)
            else:
                ctx.rectangle(pa0, lo, pa1 - pa0, hi - lo)
            ctx.fill()
            ctx.restore()

    if grouped:
        ctx.pop_group_to_source()
        ctx.paint_with_alpha(alpha)
    ctx.restore()


def gl_mesh_attributes(mesh):
    """Vertex attributes for the GL triangle strip: (x, y, across * q, q, along).

    q is the row's across-axis extent (width for bottom/top docks, height for left/right
    docks). The across-axis texture coordinate is 0 on side0 and 1 on side1, multiplied by
    q; the along-axis coordinate is passed unweighted. The fragment shader divides by the
    interpolated q, which gives exact bilinear interpolation inside every trapezoid, so the
    two triangles of a trapezoid agree on their shared diagonal (no zigzag seam).
    """
    if mesh.get("border_columns"):
        return gl_border_attributes(mesh)[0]
    return _gl_strip_attributes(mesh, [(r["side0"], r["c0"], r["side1"], r["c1"], r) for r in mesh["rows"]])


def _gl_strip_attributes(mesh, pairs):
    out = []
    vertical = mesh["vertical"]
    for p0, c0, p1, c1, row in pairs:
        q = max(1e-4, p1 - p0)
        t = row["t"]
        if vertical:
            out.append((p0, row["along"], c0 * q, q, t))
            out.append((p1, row["along"], c1 * q, q, t))
        else:
            out.append((row["along"], p0, c0 * q, q, t))
            out.append((row["along"], p1, c1 * q, q, t))
    return out


def gl_border_attributes(mesh):
    """Vertex attributes for each column strip of a border-remapped mesh (#558).

    Each column is its own triangle strip, and q is that column's across-axis extent, so
    the shader's perspective divide keeps the across-axis texture coordinate linear inside
    every column. Columns of zero width are skipped.
    """
    strips = []
    for strip in mesh_column_strips(mesh):
        pairs = []
        for (p0, c0), (p1, c1), row in strip:
            pairs.append((p0, c0, p1, c1, row))
        if all(p1 - p0 <= 1e-6 for p0, _c0, p1, _c1, _r in pairs):
            continue
        strips.append(_gl_strip_attributes(mesh, pairs))
    return strips


# ── GPU Mesh Renderer (#514) ───────────────────────────────────────────────────────────────
#
# Gtk.GLArea draws the same triangle-strip mesh on the GPU with linear texture filtering.
# GL entry points come from libepoxy (GTK's own GL loader, which dispatches to desktop GL or
# GLES), falling back to libGLESv2 / libGL, through ctypes, so no python-opengl package is
# needed. Any failure (no GL library, no context, shader compile/link error, texture upload
# error) switches the overlay to the smooth Cairo renderer.

GL_TRIANGLE_STRIP = 0x0005
GL_TEXTURE_2D = 0x0DE1
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_LINEAR = 0x2601
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_CLAMP_TO_EDGE = 0x812F
GL_COLOR_BUFFER_BIT = 0x4000
GL_BLEND = 0x0BE2
GL_ONE = 1
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_FLOAT = 0x1406
GL_ARRAY_BUFFER = 0x8892
GL_DYNAMIC_DRAW = 0x88E8
GL_VERTEX_SHADER = 0x8B31
GL_FRAGMENT_SHADER = 0x8B30
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_UNPACK_ALIGNMENT = 0x0CF5

_GL_VERTEX_BODY = """
attribute vec2 a_pos;
attribute vec3 a_uv;
uniform vec2 u_viewport;
varying vec3 v_uv;
void main() {
  vec2 ndc = vec2(a_pos.x / u_viewport.x * 2.0 - 1.0, 1.0 - a_pos.y / u_viewport.y * 2.0);
  gl_Position = vec4(ndc, 0.0, 1.0);
  v_uv = a_uv;
}
"""

_GL_FRAGMENT_BODY = """
uniform sampler2D u_tex;
uniform float u_alpha;
uniform float u_vertical;
varying vec3 v_uv;
void main() {
  // v_uv = (across * q, q, along): undo the q weight so the across-axis coordinate is
  // the exact trapezoid (bilinear) interpolation instead of a per-triangle affine one.
  float across = v_uv.x / max(v_uv.y, 1e-4);
  float along = v_uv.z;
  vec2 uv = u_vertical > 0.5 ? vec2(across, along) : vec2(along, across);
  gl_FragColor = texture2D(u_tex, uv) * u_alpha;
}
"""

GL_SHADER_VARIANTS = (
    # highp keeps the q weights (pixel widths) and their division accurate on GLES.
    ("#version 100\nprecision highp float;\n", "#version 100\nprecision highp float;\n"),
    ("#version 100\nprecision mediump float;\n", "#version 100\nprecision mediump float;\n"),
    ("", ""),
    (
        "#version 150\n#define attribute in\n#define varying out\n",
        "#version 150\n#define varying in\n#define texture2D texture\n#define gl_FragColor fragColor\nout vec4 fragColor;\n",
    ),
)


class GLUnavailable(Exception):
    pass


def load_gl_library(loader=None):
    """Load a GL dispatch library with ctypes, or return None."""
    import ctypes

    loader = loader or (lambda name: ctypes.CDLL(name))
    for name in ("libepoxy.so.0", "libepoxy.so", "libGLESv2.so.2", "libGL.so.1"):
        try:
            return loader(name)
        except (OSError, AttributeError):
            continue
    return None


def cairo_surface_to_rgba(surface):
    """Return (width, height, bytes) of a Cairo ARGB32 surface as premultiplied RGBA."""
    surface.flush()
    w, h, stride = surface.get_width(), surface.get_height(), surface.get_stride()
    data = bytes(surface.get_data())
    out = bytearray(w * h * 4)
    for y in range(h):
        row = data[y * stride:y * stride + w * 4]
        o = y * w * 4
        # Cairo ARGB32 is native-endian 0xAARRGGBB, i.e. B, G, R, A on little-endian.
        if sys.byteorder == "little":
            out[o:o + w * 4:4] = row[2::4]
            out[o + 1:o + w * 4:4] = row[1::4]
            out[o + 2:o + w * 4:4] = row[0::4]
            out[o + 3:o + w * 4:4] = row[3::4]
        else:
            out[o:o + w * 4] = row
    return w, h, bytes(out)


class GLMeshProgram:
    """Compiled mesh shader plus texture and vertex buffer for one overlay."""

    def __init__(self, gl):
        import ctypes

        self.ct = ctypes
        self.gl = gl
        self.program = None
        self.texture = None
        self.vbo = None
        self.vao = None
        self._bind_functions()

    def _fn(self, name, restype, *argtypes):
        c = self.ct
        try:
            fn = getattr(self.gl, name)
        except AttributeError:
            # Debian/Ubuntu libepoxy exports each GL entry point as a function-pointer
            # variable named epoxy_<name> rather than as a function symbol.
            address = c.c_void_p.in_dll(self.gl, "epoxy_" + name).value
            if not address:
                raise AttributeError(name)
            fn = c.CFUNCTYPE(restype, *argtypes)(address)
            return fn
        fn.restype = restype
        fn.argtypes = list(argtypes)
        return fn

    def _bind_functions(self):
        c = self.ct
        u, i, f, e = c.c_uint, c.c_int, c.c_float, c.c_uint
        self.glCreateShader = self._fn("glCreateShader", u, e)
        self.glShaderSource = self._fn("glShaderSource", None, u, i, c.POINTER(c.c_char_p), c.POINTER(i))
        self.glCompileShader = self._fn("glCompileShader", None, u)
        self.glGetShaderiv = self._fn("glGetShaderiv", None, u, e, c.POINTER(i))
        self.glGetShaderInfoLog = self._fn("glGetShaderInfoLog", None, u, i, c.POINTER(i), c.c_char_p)
        self.glCreateProgram = self._fn("glCreateProgram", u)
        self.glAttachShader = self._fn("glAttachShader", None, u, u)
        self.glLinkProgram = self._fn("glLinkProgram", None, u)
        self.glGetProgramiv = self._fn("glGetProgramiv", None, u, e, c.POINTER(i))
        self.glGetProgramInfoLog = self._fn("glGetProgramInfoLog", None, u, i, c.POINTER(i), c.c_char_p)
        self.glDeleteShader = self._fn("glDeleteShader", None, u)
        self.glUseProgram = self._fn("glUseProgram", None, u)
        self.glGetAttribLocation = self._fn("glGetAttribLocation", i, u, c.c_char_p)
        self.glGetUniformLocation = self._fn("glGetUniformLocation", i, u, c.c_char_p)
        self.glUniform1f = self._fn("glUniform1f", None, i, f)
        self.glUniform1i = self._fn("glUniform1i", None, i, i)
        self.glUniform2f = self._fn("glUniform2f", None, i, f, f)
        self.glGenBuffers = self._fn("glGenBuffers", None, i, c.POINTER(u))
        self.glBindBuffer = self._fn("glBindBuffer", None, e, u)
        self.glBufferData = self._fn("glBufferData", None, e, c.c_ssize_t, c.c_void_p, e)
        self.glEnableVertexAttribArray = self._fn("glEnableVertexAttribArray", None, u)
        self.glVertexAttribPointer = self._fn(
            "glVertexAttribPointer", None, u, i, e, c.c_ubyte, i, c.c_void_p
        )
        self.glGenTextures = self._fn("glGenTextures", None, i, c.POINTER(u))
        self.glBindTexture = self._fn("glBindTexture", None, e, u)
        self.glTexParameteri = self._fn("glTexParameteri", None, e, e, i)
        self.glTexImage2D = self._fn(
            "glTexImage2D", None, e, i, i, i, i, i, e, e, c.c_void_p
        )
        self.glPixelStorei = self._fn("glPixelStorei", None, e, i)
        self.glClearColor = self._fn("glClearColor", None, f, f, f, f)
        self.glClear = self._fn("glClear", None, e)
        self.glViewport = self._fn("glViewport", None, i, i, i, i)
        self.glEnable = self._fn("glEnable", None, e)
        self.glBlendFunc = self._fn("glBlendFunc", None, e, e)
        self.glDrawArrays = self._fn("glDrawArrays", None, e, i, i)
        self.glGetError = self._fn("glGetError", e)
        self.glActiveTexture = self._fn("glActiveTexture", None, e)
        try:
            self.glGenVertexArrays = self._fn("glGenVertexArrays", None, i, c.POINTER(u))
            self.glBindVertexArray = self._fn("glBindVertexArray", None, u)
        except AttributeError:
            self.glGenVertexArrays = None
            self.glBindVertexArray = None

    def _compile(self, kind, source):
        c = self.ct
        shader = self.glCreateShader(kind)
        if not shader:
            raise GLUnavailable("glCreateShader failed")
        raw = source.encode("utf-8")
        arr = (c.c_char_p * 1)(raw)
        self.glShaderSource(shader, 1, arr, None)
        self.glCompileShader(shader)
        ok = c.c_int(0)
        self.glGetShaderiv(shader, GL_COMPILE_STATUS, c.byref(ok))
        if not ok.value:
            log = c.create_string_buffer(1024)
            self.glGetShaderInfoLog(shader, 1024, None, log)
            self.glDeleteShader(shader)
            raise GLUnavailable("shader compile failed: " + log.value.decode("utf-8", "replace").strip())
        return shader

    def build(self):
        c = self.ct
        errors = []
        for vs_prefix, fs_prefix in GL_SHADER_VARIANTS:
            try:
                vs = self._compile(GL_VERTEX_SHADER, vs_prefix + _GL_VERTEX_BODY)
                fs = self._compile(GL_FRAGMENT_SHADER, fs_prefix + _GL_FRAGMENT_BODY)
            except GLUnavailable as exc:
                errors.append(str(exc))
                continue
            program = self.glCreateProgram()
            self.glAttachShader(program, vs)
            self.glAttachShader(program, fs)
            self.glLinkProgram(program)
            ok = c.c_int(0)
            self.glGetProgramiv(program, GL_LINK_STATUS, c.byref(ok))
            self.glDeleteShader(vs)
            self.glDeleteShader(fs)
            if ok.value:
                self.program = program
                break
            log = c.create_string_buffer(1024)
            self.glGetProgramInfoLog(program, 1024, None, log)
            errors.append("link failed: " + log.value.decode("utf-8", "replace").strip())
        if self.program is None:
            raise GLUnavailable("; ".join(errors) or "no shader variant compiled")
        self.a_pos = self.glGetAttribLocation(self.program, b"a_pos")
        self.a_uv = self.glGetAttribLocation(self.program, b"a_uv")
        self.u_viewport = self.glGetUniformLocation(self.program, b"u_viewport")
        self.u_alpha = self.glGetUniformLocation(self.program, b"u_alpha")
        self.u_tex = self.glGetUniformLocation(self.program, b"u_tex")
        self.u_vertical = self.glGetUniformLocation(self.program, b"u_vertical")
        if self.a_pos < 0 or self.a_uv < 0:
            raise GLUnavailable("shader attributes missing")
        if self.glGenVertexArrays is not None:
            vao = c.c_uint(0)
            try:
                self.glGenVertexArrays(1, c.byref(vao))
                self.vao = vao.value or None
            except Exception:
                self.vao = None
        vbo = c.c_uint(0)
        self.glGenBuffers(1, c.byref(vbo))
        self.vbo = vbo.value
        if not self.vbo:
            raise GLUnavailable("vertex buffer creation failed")

    def upload_texture(self, surface):
        c = self.ct
        w, h, rgba = cairo_surface_to_rgba(surface)
        if w <= 0 or h <= 0:
            raise GLUnavailable("empty texture")
        tex = c.c_uint(0)
        self.glGenTextures(1, c.byref(tex))
        if not tex.value:
            raise GLUnavailable("texture creation failed")
        self.texture = tex.value
        self.glBindTexture(GL_TEXTURE_2D, self.texture)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        self.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        buf = c.create_string_buffer(rgba, len(rgba))
        self.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, buf)
        err = self.glGetError()
        if err:
            raise GLUnavailable(f"texture upload failed: GL error 0x{err:04x}")

    def draw(self, mesh, viewport, framebuffer, alpha):
        c = self.ct
        fb_w, fb_h = framebuffer
        self.glViewport(0, 0, max(1, int(fb_w)), max(1, int(fb_h)))
        self.glClearColor(0.0, 0.0, 0.0, 0.0)
        self.glClear(GL_COLOR_BUFFER_BIT)
        if mesh.get("border_columns"):
            strips = gl_border_attributes(mesh)
        else:
            strips = [gl_mesh_attributes(mesh)]
        strips = [v for v in strips if len(v) >= 3]
        if alpha <= 0.0 or not strips or self.texture is None:
            return
        import array

        if self.vao and self.glBindVertexArray is not None:
            self.glBindVertexArray(self.vao)
        self.glUseProgram(self.program)
        self.glBindBuffer(GL_ARRAY_BUFFER, self.vbo)
        stride = 5 * 4
        self.glEnableVertexAttribArray(self.a_pos)
        self.glVertexAttribPointer(self.a_pos, 2, GL_FLOAT, 0, stride, None)
        self.glEnableVertexAttribArray(self.a_uv)
        self.glVertexAttribPointer(self.a_uv, 3, GL_FLOAT, 0, stride, c.c_void_p(2 * 4))
        uploads = []
        for verts in strips:
            data = array.array("f")
            for x, y, aq, q, along in verts:
                data.extend((x, y, aq, q, along))
            raw = data.tobytes()
            uploads.append((c.create_string_buffer(raw, len(raw)), len(raw), len(verts)))
        self.glActiveTexture(0x84C0)
        self.glBindTexture(GL_TEXTURE_2D, self.texture)
        if self.u_tex >= 0:
            self.glUniform1i(self.u_tex, 0)
        if self.u_viewport >= 0:
            self.glUniform2f(self.u_viewport, max(1.0, float(viewport[0])), max(1.0, float(viewport[1])))
        if self.u_alpha >= 0:
            self.glUniform1f(self.u_alpha, float(alpha))
        if self.u_vertical >= 0:
            self.glUniform1f(self.u_vertical, 1.0 if mesh["vertical"] else 0.0)
        # Premultiplied alpha, matching Wayland buffers and Cairo ARGB32.
        self.glEnable(GL_BLEND)
        self.glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
        for buf, size, count in uploads:
            self.glBufferData(GL_ARRAY_BUFFER, size, buf, GL_DYNAMIC_DRAW)
            self.glDrawArrays(GL_TRIANGLE_STRIP, 0, count)
        err = self.glGetError()
        if err:
            raise GLUnavailable(f"draw failed: GL error 0x{err:04x}")


# ── Transparent Click-Through GTK3 + gtk-layer-shell Overlay ───────────────────────────────


def _preload_layer_shell():
    try:
        import ctypes

        for lib_name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
            try:
                ctypes.CDLL(lib_name, mode=ctypes.RTLD_GLOBAL)
                return True
            except OSError:
                continue
    except Exception:
        pass
    return False


# ── Restore Handoff Settle (#495) ──────────────────────────────────────────────────────────


def clamp_hold_settle_ms(value):
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return HANDOFF_SETTLE_MS
    return max(0, min(HANDOFF_SETTLE_MAX_MS, ms))


class HoldSettle:
    """Decide when a restore overlay may drop its held final frame.

    While waiting for the hold file the overlay stays up until the hold deadline. Once the
    hold file appears, the final frame stays for settle_ms more (and at least
    HANDOFF_MIN_FRAMES ticks), so the compositor has composited the revealed window
    underneath before the overlay goes away.
    """

    def __init__(self, deadline, settle_ms=HANDOFF_SETTLE_MS, min_frames=HANDOFF_MIN_FRAMES):
        self.deadline = float(deadline)
        self.settle_s = clamp_hold_settle_ms(settle_ms) / 1000.0
        self.min_frames = max(0, int(min_frames))
        self.released_at = None
        self.frames = 0

    @property
    def settling(self):
        return self.released_at is not None

    def step(self, now, released):
        """Advance one tick. Returns True when the overlay should close."""
        if self.released_at is None:
            if released:
                if self.settle_s <= 0.0:
                    return True
                self.released_at = now
                self.frames = 0
                return False
            return now >= self.deadline
        self.frames += 1
        elapsed = now - self.released_at
        if elapsed >= self.settle_s + HANDOFF_SETTLE_SLACK_S:
            return True
        return elapsed >= self.settle_s and self.frames >= self.min_frames


# ── Rounded-Corner Mask (#495) ─────────────────────────────────────────────────────────────


def parse_insets(text):
    """Parse L,T,R,B non-negative insets."""
    if not text:
        return (0.0, 0.0, 0.0, 0.0)
    parts = [p.strip() for p in str(text).split(",")]
    if len(parts) != 4:
        raise ValueError(f"insets must be L,T,R,B, got {text!r}")
    vals = tuple(float(p) for p in parts)
    if any((not math.isfinite(v)) or v < 0.0 for v in vals):
        raise ValueError(f"insets must be non-negative, got {text!r}")
    return vals


def corner_mask_outline(width, height, radius, power=2.0, clip=(0.0, 0.0, 0.0, 0.0), steps=24):
    """Outline of a superellipse-cornered rectangle in surface pixels.

    clip is how far the window's true outer rectangle extends past each side of the surface
    (because the capture was clamped to the monitor), so a corner cut off by the monitor
    edge is not rounded at the cut.
    """
    left, top, right, bottom = clip
    x0, y0 = -left, -top
    x1, y1 = width + right, height + bottom
    r = max(0.0, min(float(radius), (x1 - x0) * 0.5, (y1 - y0) * 0.5))
    if r <= 0.0:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    p = max(1.0, min(10.0, float(power) if power else 2.0))
    e = 2.0 / p
    n = max(4, int(steps))
    pts = []
    corners = (
        (x1 - r, y0 + r, -math.pi / 2),
        (x1 - r, y1 - r, 0.0),
        (x0 + r, y1 - r, math.pi / 2),
        (x0 + r, y0 + r, math.pi),
    )
    for cx, cy, start in corners:
        for i in range(n + 1):
            a = start + (math.pi / 2) * i / n
            c, s = math.cos(a), math.sin(a)
            px = cx + r * math.copysign(abs(c) ** e, c)
            py = cy + r * math.copysign(abs(s) ** e, s)
            pts.append((px, py))
    return pts


def mask_rounded_surface(cairo, surface, radius, power=2.0, clip=(0.0, 0.0, 0.0, 0.0), scale=(1.0, 1.0)):
    """Return a copy of surface with everything outside its rounded corners transparent.

    radius and clip are in logical pixels; scale converts them to surface pixels. The mask
    is baked into the source once, so every warped strip carries the transparent corners.
    """
    if not radius or radius <= 0.0:
        return surface
    w, h = surface.get_width(), surface.get_height()
    sx, sy = scale
    s = (sx + sy) * 0.5
    left, top, right, bottom = clip
    outline = corner_mask_outline(
        w, h, radius * s, power, (left * sx, top * sy, right * sx, bottom * sy)
    )
    masked = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(masked)
    ctx.move_to(*outline[0])
    for pt in outline[1:]:
        ctx.line_to(*pt)
    ctx.close_path()
    ctx.set_source_surface(surface, 0, 0)
    ctx.fill()
    masked.flush()
    return masked


def resolve_corner_mask(cfg, args):
    """Corner mask requested on the command line, or None when borders are off or square."""
    if not cfg.get("borders", True):
        return None
    try:
        radius = float(getattr(args, "outer_rounding", 0.0) or 0.0)
        power = float(getattr(args, "rounding_power", 2.0) or 2.0)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(radius) or radius <= 0.0:
        return None
    if not math.isfinite(power) or power <= 0.0:
        power = 2.0
    clip = parse_insets(getattr(args, "corner_clip", None))
    return {"outer_rounding": radius, "rounding_power": power, "clip": clip}


def play_gtk_overlay(
    address,
    direction,
    source,
    target,
    image_path,
    cfg,
    *,
    monitor_name=None,
    bounds=None,
    ready_file=None,
    done_file=None,
    hold_file=None,
    hold_timeout_ms=HOLD_TIMEOUT_MS,
    hold_settle_ms=HANDOFF_SETTLE_MS,
    corner_mask=None,
    renderer=None,
    border_pads=None,
):
    """Play the funnel animation on a transparent, click-through gtk-layer-shell overlay."""
    try:
        ok, reason = _play_gtk_overlay(
            address,
            direction,
            source,
            target,
            image_path,
            cfg,
            monitor_name=monitor_name,
            bounds=bounds,
            ready_file=ready_file,
            done_file=done_file,
            hold_file=hold_file,
            hold_timeout_ms=hold_timeout_ms,
            hold_settle_ms=hold_settle_ms,
            corner_mask=corner_mask,
            renderer=renderer,
            border_pads=border_pads,
        )
    except Exception as exc:  # never let an overlay error escape as a traceback
        ok, reason = False, f"overlay_error:{exc}"
    if not ok:
        log_diagnostic("fallback", f"overlay {direction} {normalize_address(address) or address} failed: {reason}")
    return ok, reason


OVERLAY_TRANSPARENT_CSS = b"""
window, window.background { background: transparent; background-color: transparent; background-image: none; box-shadow: none; }
window.csd, decoration { background: transparent; background-color: transparent; background-image: none; box-shadow: none; }
"""


def apply_transparent_background(Gtk, Gdk, screen, win):
    """Make the overlay window's background transparent before it is mapped (#481)."""
    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(OVERLAY_TRANSPARENT_CSS)
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
            )
        win.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    except Exception:
        pass
    try:
        transparent = Gdk.RGBA()
        transparent.red = transparent.green = transparent.blue = transparent.alpha = 0.0
        # Older GTK 3 still honours this for the window background.
        if hasattr(win, "override_background_color"):
            win.override_background_color(Gtk.StateFlags.NORMAL, transparent)
    except Exception:
        pass


def frame_clock_seconds(frame_clock):
    """The frame clock's monotonic frame time in seconds, or time.monotonic() without one."""
    if frame_clock is not None:
        try:
            frame_us = frame_clock.get_frame_time()
            if frame_us > 0:
                return frame_us / 1_000_000.0
        except Exception:
            pass
    return time.monotonic()


def start_frame_clock(win, on_tick, clock_holder=None):
    """Schedule on_tick on every frame-clock tick. Returns False if that is unavailable.

    clock_holder, when given, is a one-item list that receives the frame clock of each tick,
    so on_tick can read its frame time without taking arguments.
    """
    if not hasattr(win, "add_tick_callback"):
        return False

    def on_frame(_widget, frame_clock):
        try:
            if clock_holder is not None:
                clock_holder[0] = frame_clock
            return bool(on_tick())
        except Exception:
            return False

    try:
        win.add_tick_callback(on_frame)
    except Exception:
        return False
    return True


def _gdk_monitor_entries(display):
    entries = []
    for idx in range(display.get_n_monitors()):
        m = display.get_monitor(idx)
        if m is None:
            continue
        connector = None
        if hasattr(m, "get_connector"):
            try:
                connector = m.get_connector() or None
            except Exception:
                connector = None
        try:
            geo = m.get_geometry()
            rect = Rect(float(geo.x), float(geo.y), float(geo.width), float(geo.height))
        except Exception:
            rect = None
        entries.append((m, connector, rect))
    return entries


def _signal_ready_file(path):
    if not path:
        return
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("ready\n")
        os.replace(tmp, path)
    except OSError:
        pass


def _play_gtk_overlay(
    address,
    direction,
    source,
    target,
    image_path,
    cfg,
    *,
    monitor_name=None,
    bounds=None,
    ready_file=None,
    done_file=None,
    hold_file=None,
    hold_timeout_ms=HOLD_TIMEOUT_MS,
    hold_settle_ms=HANDOFF_SETTLE_MS,
    corner_mask=None,
    renderer=None,
    border_pads=None,
):
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False, "no_wayland_display"
    if not image_path or not os.path.isfile(image_path):
        return False, "no_frame_image"
    if source is None or not source.is_valid() or target is None or not target.is_valid():
        return False, "invalid_geometry"

    _preload_layer_shell()
    try:
        import cairo
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import Gdk, GLib, Gtk, GtkLayerShell
    except (ImportError, ValueError) as exc:
        return False, f"gtk_unavailable:{exc}"

    try:
        if hasattr(GtkLayerShell, "is_supported") and not GtkLayerShell.is_supported():
            return False, "layer_shell_unsupported"
    except Exception as exc:
        return False, f"layer_shell_unsupported:{exc}"

    try:
        surface = cairo.ImageSurface.create_from_png(image_path)
    except Exception as exc:
        return False, f"image_load_failed:{exc}"

    img_w = surface.get_width()
    img_h = surface.get_height()
    if img_w <= 0 or img_h <= 0:
        return False, "empty_image"

    display = Gdk.Display.get_default()
    if display is None:
        return False, "no_gdk_display"

    entries = _gdk_monitor_entries(display)
    gdk_monitor = select_overlay_monitor(
        entries, monitor_name=monitor_name, bounds=bounds, source=source
    )
    if gdk_monitor is None:
        return False, "monitor_unavailable"
    mon_geo = next(rect for m, _c, rect in entries if m is gdk_monitor)
    if mon_geo is None or not mon_geo.is_valid():
        return False, "monitor_geometry_unavailable"

    # Work in coordinates local to the overlay's own monitor.
    local_bounds = Rect(0.0, 0.0, mon_geo.w, mon_geo.h)
    local_src = to_monitor_local(source, mon_geo).clamp(local_bounds)
    local_tgt = to_monitor_local(target, mon_geo).clamp(local_bounds)
    if not local_src.is_valid():
        return False, "source_outside_monitor"
    if not local_tgt.is_valid():
        return False, "target_outside_monitor"

    scale_x = img_w / max(1.0, local_src.w)
    scale_y = img_h / max(1.0, local_src.h)

    if corner_mask and cfg.get("borders", True):
        try:
            surface = mask_rounded_surface(
                cairo,
                surface,
                corner_mask.get("outer_rounding", 0.0),
                corner_mask.get("rounding_power", 2.0),
                corner_mask.get("clip", (0.0, 0.0, 0.0, 0.0)),
                (scale_x, scale_y),
            )
        except Exception as exc:
            log_diagnostic("warning", f"corner mask skipped: {exc}")

    cancel_active_animation(address)
    register_active_animation(address)

    win = None
    state = {
        "finished": False,
        "painted": False,
        "watchdog": False,
        "ending": False,
        "final_drawn": False,
        "holding": False,
    }
    duration_s = max(0.05, float(cfg["duration_ms"]) / 1000.0)
    watchdog_s = overlay_watchdog_seconds(cfg)
    settle_ms = clamp_hold_settle_ms(hold_settle_ms)
    if hold_file:
        watchdog_s += max(0.05, float(hold_timeout_ms) / 1000.0)
        watchdog_s += settle_ms / 1000.0 + HANDOFF_SETTLE_SLACK_S
    prev_handlers = {}
    watch_stop = None

    def destroy_window():
        nonlocal win
        if win is not None:
            w, win = win, None
            try:
                w.hide()
            except Exception:
                pass
            try:
                w.destroy()
            except Exception:
                pass

    def quit_loop():
        state["finished"] = True
        try:
            if Gtk.main_level() > 0:
                Gtk.main_quit()
        except Exception:
            pass
        return False

    def on_signal(_signum, _frame):
        # Leave the GTK loop from the main loop itself; destroy happens in finally.
        try:
            GLib.idle_add(quit_loop)
        except Exception:
            pass

    def on_alarm(_signum, _frame):
        # Hard watchdog: the GTK loop did not finish in time (hung compositor or main loop).
        log_diagnostic("watchdog", f"overlay {direction} {address} exceeded {watchdog_s:.1f}s; exiting")
        destroy_window()
        unregister_active_animation(address)
        if watch_stop is not None:
            watch_stop.set()
        os._exit(0)

    try:
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_app_paintable(True)
        screen = win.get_screen()
        # GTK draws the theme's window background before the draw handler runs, and a
        # full-monitor overlay with an opaque background flashes the whole screen when it
        # maps or unmaps (#481). Force a transparent background from the first frame.
        apply_transparent_background(Gtk, Gdk, screen, win)
        visual = screen.get_rgba_visual()
        if visual is not None:
            win.set_visual(visual)

        GtkLayerShell.init_for_window(win)
        GtkLayerShell.set_layer(win, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_namespace(win, LAYER_NAMESPACE)
        GtkLayerShell.set_exclusive_zone(win, -1)
        GtkLayerShell.set_keyboard_mode(win, GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_monitor(win, gdk_monitor)
        for edge_enum in (
            GtkLayerShell.Edge.TOP,
            GtkLayerShell.Edge.BOTTOM,
            GtkLayerShell.Edge.LEFT,
            GtkLayerShell.Edge.RIGHT,
        ):
            GtkLayerShell.set_anchor(win, edge_enum, True)

        def apply_click_through(widget, *_args):
            try:
                widget.input_shape_combine_region(cairo.Region())
            except Exception:
                pass

        win.connect("realize", apply_click_through)
        win.connect("size-allocate", apply_click_through)
        win.connect("destroy", lambda *_a: quit_loop())

        fps = max(24, int(cfg["fps"]))
        interval_ms = max(4, int(round(1000.0 / fps)))
        start_time = [time.monotonic()]
        frame_clock_holder = [None]
        hold_deadline = [0.0]
        hold_settle = [None]
        current_frame = [
            compute_funnel_frame(
                local_src,
                local_tgt,
                0.0,
                direction=direction,
                slices=cfg["slices"],
                curve=cfg["curve"],
                style=cfg["style"],
                edge=cfg["edge"],
                bounds=local_bounds,
            )
        ]

        renderer_choice = resolve_renderer(renderer)
        gl_state = {"area": None, "program": None, "active": False, "failed": False}

        def mark_painted():
            if not state["painted"]:
                state["painted"] = True
                start_time[0] = frame_clock_seconds(frame_clock_holder[0])
                _signal_ready_file(ready_file)

        def note_final_drawn():
            if state["ending"] and not state["final_drawn"]:
                state["final_drawn"] = True
                GLib.idle_add(on_final_drawn)

        def fall_back_to_cairo(reason):
            if gl_state["failed"]:
                return
            gl_state["failed"] = True
            gl_state["active"] = False
            log_diagnostic("info", f"overlay {direction} {address}: GL renderer unavailable ({reason}); using Cairo")
            area = gl_state["area"]
            if area is not None:
                try:
                    area.hide()
                except Exception:
                    pass
            try:
                win.queue_draw()
            except Exception:
                pass

        def on_draw(_widget, ctx):
            try:
                ctx.set_operator(cairo.OPERATOR_SOURCE)
                ctx.set_source_rgba(0.0, 0.0, 0.0, 0.0)
                ctx.paint()
                ctx.set_operator(cairo.OPERATOR_OVER)

                if gl_state["active"]:
                    # The GLArea child paints the mesh; keep the window itself transparent.
                    # Its render handler records the painted and final frames.
                    return False

                frame = current_frame[0]
                draw_funnel_cairo(
                    cairo, ctx, surface, frame, scale_x, scale_y, frame["alpha"],
                    border_pads=border_pads, source_size=(local_src.w, local_src.h),
                )
            except Exception as exc:
                log_diagnostic("error", f"overlay draw failed: {exc}")
                GLib.idle_add(quit_loop)
                return False
            if not state["painted"]:
                state["painted"] = True
                start_time[0] = frame_clock_seconds(frame_clock_holder[0])
                _signal_ready_file(ready_file)
            if state["ending"] and not state["final_drawn"]:
                state["final_drawn"] = True
                GLib.idle_add(on_final_drawn)
            return False

        def on_gl_realize(area):
            try:
                area.make_current()
                err = area.get_error()
                if err is not None:
                    raise GLUnavailable(f"GL context: {getattr(err, 'message', err)}")
                lib = load_gl_library()
                if lib is None:
                    raise GLUnavailable("no GL library")
                program = GLMeshProgram(lib)
                program.build()
                program.upload_texture(surface)
                gl_state["program"] = program
            except Exception as exc:
                fall_back_to_cairo(exc)

        def on_gl_render(area, _context):
            if gl_state["failed"] or gl_state["program"] is None:
                return True
            try:
                area.attach_buffers()
                frame = current_frame[0]
                scale = max(1, int(area.get_scale_factor()))
                alloc = area.get_allocation()
                mesh = build_funnel_mesh(frame)
                if border_pads:
                    mesh = apply_border_widths(mesh, border_pads, (local_src.w, local_src.h))
                gl_state["program"].draw(
                    mesh,
                    (alloc.width, alloc.height),
                    (alloc.width * scale, alloc.height * scale),
                    frame["alpha"],
                )
            except Exception as exc:
                fall_back_to_cairo(exc)
                return True
            gl_state["active"] = True
            mark_painted()
            note_final_drawn()
            return True

        if renderer_choice != "cairo":
            try:
                gl_area = Gtk.GLArea()
                gl_area.set_has_alpha(True)
                gl_area.set_has_depth_buffer(False)
                gl_area.set_has_stencil_buffer(False)
                gl_area.set_auto_render(True)
                gl_area.connect("realize", on_gl_realize)
                gl_area.connect("render", on_gl_render)
                gl_state["area"] = gl_area
                # Until GL has drawn once, the window's own draw paints the Cairo mesh, so a
                # GLArea that never renders cannot leave the overlay blank.
                win.add(gl_area)
            except Exception as exc:
                gl_state["area"] = None
                fall_back_to_cairo(exc)

        def queue_gl_render(*_args):
            # Ticks and timers redraw the window; when GL paints the mesh, ask the GLArea to
            # render the new frame as well.
            area = gl_state["area"]
            if area is not None and gl_state["active"]:
                try:
                    area.queue_render()
                except Exception:
                    pass

        win.connect("draw", on_draw)
        win.connect("draw", queue_gl_render)

        def on_tick():
            if state["finished"]:
                return False
            try:
                elapsed = max(0.0, frame_clock_seconds(frame_clock_holder[0]) - start_time[0])
                progress = min(1.0, elapsed / duration_s)
                current_frame[0] = compute_funnel_frame(
                    local_src,
                    local_tgt,
                    progress,
                    direction=direction,
                    slices=cfg["slices"],
                    curve=cfg["curve"],
                    style=cfg["style"],
                    edge=cfg["edge"],
                    bounds=local_bounds,
                )
                win.queue_draw()
            except Exception as exc:
                log_diagnostic("error", f"overlay tick failed: {exc}")
                quit_loop()
                return False
            if progress >= 1.0:
                # Paint the final frame before finishing, so a restore ends on the full
                # window image instead of the previous tick's frame.
                if not state["ending"]:
                    state["ending"] = True
                    state["final_drawn"] = False
                    try:
                        win.queue_draw()
                    except Exception:
                        quit_loop()
                    GLib.timeout_add(250, finish_after_final)
                return False
            return True

        def finish_after_final():
            # The final frame was never drawn (surface gone); finish anyway.
            if not state["final_drawn"] and not state["holding"]:
                on_final_drawn()
            return False

        def on_final_drawn():
            if state["finished"] or state["holding"]:
                return False
            _signal_ready_file(done_file)
            if not hold_file:
                quit_loop()
                return False
            # Keep the final frame on screen until the caller has shown the live window
            # (hold_file appears) or the hold times out, so there is no gap between them.
            state["holding"] = True
            hold_deadline[0] = time.monotonic() + max(0.05, float(hold_timeout_ms) / 1000.0)
            hold_settle[0] = HoldSettle(hold_deadline[0], settle_ms)
            GLib.timeout_add(15, on_hold_tick)
            return False

        def on_hold_tick():
            if state["finished"]:
                return False
            # After the live window is revealed, keep the final unwarped frame (t = 1.0) on
            # screen for a short settle window, so Hyprland has composited that window with
            # no_anim and full opacity before the overlay disappears (#495).
            settle = hold_settle[0]
            if settle.step(time.monotonic(), os.path.exists(hold_file)):
                quit_loop()
                return False
            if settle.settling and win is not None:
                try:
                    win.queue_draw()
                except Exception:
                    pass
            return True

        def on_watchdog():
            if not state["finished"]:
                state["watchdog"] = True
                log_diagnostic("watchdog", f"overlay {direction} {address} did not finish in time")
                quit_loop()
            return False

        window_lost = threading.Event()
        initial_watch_rect = None
        if direction == "restore":
            try:
                _init_state = window_capture_state(address, _hyprctl_json(["clients"]))
                if _init_state and _init_state.get("present"):
                    initial_watch_rect = _init_state.get("rect")
            except Exception:
                initial_watch_rect = None

        def watch_window():
            # Runs off the main loop so a slow hyprctl never stalls the animation.
            while not watch_stop.wait(WINDOW_CHECK_INTERVAL_MS / 1000.0):
                try:
                    watch_rect = None if state["holding"] else initial_watch_rect
                    if overlay_window_lost(
                        direction,
                        window_capture_state(address, _hyprctl_json(["clients"])),
                        initial_rect=watch_rect,
                    ):
                        window_lost.set()
                        return
                except Exception:
                    pass

        def on_window_check():
            # Close the overlay when its window is destroyed, or withdrawn during a restore,
            # so a warped frame never stays drawn over whatever replaces it (#598).
            if state["finished"]:
                return False
            if window_lost.is_set():
                state["window_lost"] = True
                log_diagnostic("info", f"overlay {direction} {address} closed: window gone")
                quit_loop()
                return False
            return True

        watch_stop = threading.Event()
        threading.Thread(target=watch_window, daemon=True).start()
        GLib.timeout_add(WINDOW_CHECK_INTERVAL_MS, on_window_check)

        # SIGTERM/SIGINT/SIGHUP end the overlay promptly even when the main thread is
        # blocked, for example in a capture subprocess (#561).
        try:
            _here = os.path.dirname(os.path.realpath(__file__))
            if _here not in sys.path:
                sys.path.insert(0, _here)
            import demiarch_gtk as _dg
            _dg.install_shutdown_signals(
                on_shutdown=quit_loop,
                signals=(signal.SIGTERM, signal.SIGINT, signal.SIGHUP),
                quit_loop=False,
            )
        except Exception:
            for sig, handler in (
                (signal.SIGTERM, on_signal),
                (signal.SIGINT, on_signal),
                (signal.SIGHUP, on_signal),
            ):
                try:
                    prev_handlers[sig] = signal.signal(sig, handler)
                except (OSError, ValueError):
                    pass
        try:
            prev_handlers[signal.SIGALRM] = signal.signal(signal.SIGALRM, on_alarm)
            signal.setitimer(signal.ITIMER_REAL, watchdog_s + 1.0)
        except (OSError, ValueError, AttributeError):
            pass

        win.show_all()
        apply_click_through(win)
        start_time[0] = time.monotonic()
        # Drive frames from the window's frame clock, which fires once per compositor frame,
        # so a 1000 ms funnel advances evenly. A fixed GLib timer drifts against the
        # compositor's refresh and bunches or skips frames, which looks choppy (#481).
        # Progress is still computed from elapsed time, so the duration stays exact.
        if not start_frame_clock(win, on_tick, frame_clock_holder):
            GLib.timeout_add(interval_ms, on_tick)
        GLib.timeout_add(int(watchdog_s * 1000), on_watchdog)
        # If the first frame is never drawn (surface never mapped), do not sit until the watchdog.
        GLib.timeout_add(1500, lambda: True if state["painted"] else quit_loop())
        Gtk.main()
        if state["watchdog"]:
            return False, "overlay_watchdog"
        if not state["painted"]:
            return False, "overlay_never_painted"
        return True, "played"
    except Exception as exc:
        return False, f"overlay_error:{exc}"
    finally:
        try:
            signal.setitimer(signal.ITIMER_REAL, 0)
        except (OSError, ValueError, AttributeError):
            pass
        destroy_window()
        unregister_active_animation(address)
        if watch_stop is not None:
            watch_stop.set()


# ── Monitor-Local Target & Edge Math (#315) ─────────────────────────────────────────────────

FALLBACK_PILL_WIDTH = 120.0
FALLBACK_PILL_HEIGHT = 36.0
DEFAULT_BAR_HEIGHT = 36.0


def monitor_logical_size(mon):
    """Logical (layout) size of a hyprctl monitor entry, accounting for scale and transform.

    Hyprland reports the mode's pixel width/height; scale divides them, and 90/270 degree
    transforms (odd transform values) swap the axes.
    """
    scale = float(mon.get("scale") or 1.0) or 1.0
    if scale <= 0.0:
        scale = 1.0
    mw = float(mon.get("width", 0))
    mh = float(mon.get("height", 0))
    try:
        transform = int(mon.get("transform") or 0)
    except (TypeError, ValueError):
        transform = 0
    if transform % 2 == 1:
        mw, mh = mh, mw
    return mw / scale, mh / scale


def _monitor_rect_from_entry(mon):
    try:
        mw, mh = monitor_logical_size(mon)
        rect = Rect(float(mon.get("x", 0)), float(mon.get("y", 0)), mw, mh)
        return rect if rect.is_valid() else None
    except (TypeError, ValueError):
        return None


def bar_config_path():
    return os.path.join(config_dir(), "bar.json")


def read_bar_layout(path=None):
    """Taskbar edge and bar height from demiarch-bar's bar.json (read-only).

    The taskbar lives on the bottom bar unless that bar is hidden ("show_bottom": false)
    while the top bar is shown. Returns {"edge": "bottom"|"top", "bar_height": float}.
    """
    edge = "bottom"
    bar_height = DEFAULT_BAR_HEIGHT
    target = path or bar_config_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        data = None
    if isinstance(data, dict):
        if data.get("show_bottom") is False and data.get("show_top") is not False:
            edge = "top"
        try:
            h = float(data.get("bar_height", DEFAULT_BAR_HEIGHT))
            if math.isfinite(h) and h > 0:
                bar_height = h
        except (TypeError, ValueError):
            pass
    return {"edge": edge, "bar_height": bar_height}


def to_monitor_local(rect, bounds):
    """Translate a global layout rect into coordinates relative to the monitor origin."""
    if rect is None or bounds is None:
        return rect
    return Rect(rect.x - bounds.x, rect.y - bounds.y, rect.w, rect.h)


def _overlap_area(a, b):
    w = min(a.right, b.right) - max(a.x, b.x)
    h = min(a.bottom, b.bottom) - max(a.y, b.y)
    if w <= 0.0 or h <= 0.0:
        return 0.0
    return w * h


def edge_center_target(local_bounds, edge, bar_height=DEFAULT_BAR_HEIGHT):
    """Fallback target: a pill-sized rect centered on the given edge of the monitor."""
    if local_bounds is None or not local_bounds.is_valid():
        return None
    if edge not in ("bottom", "top", "left", "right"):
        edge = "bottom"
    thickness = bar_height if bar_height and bar_height > 0 else DEFAULT_BAR_HEIGHT
    if edge in ("bottom", "top"):
        w = min(FALLBACK_PILL_WIDTH, local_bounds.w)
        h = min(thickness, local_bounds.h)
        x = local_bounds.x + (local_bounds.w - w) * 0.5
        y = local_bounds.bottom - h if edge == "bottom" else local_bounds.y
    else:
        w = min(thickness, local_bounds.w)
        h = min(FALLBACK_PILL_WIDTH, local_bounds.h)
        x = local_bounds.right - w if edge == "right" else local_bounds.x
        y = local_bounds.y + (local_bounds.h - h) * 0.5
    rect = Rect(x, y, w, h).clamp(local_bounds)
    return rect if rect.is_valid() else None


def resolve_target(
    source,
    pill_rect,
    bounds,
    *,
    pill_monitor=None,
    monitor_name=None,
    edge_pref="auto",
    bar_layout=None,
):
    """Resolve the funnel target and bar edge in the window monitor's local coordinates.

    source, pill_rect and bounds are global layout coordinates; bounds is the window's
    monitor. Returns a dict with global "target", monitor-local "local_source",
    "local_target", "local_bounds", the resolved "edge", and "pill_source"
    ("window"/"workspace" when the pill was used, otherwise "edge_center").
    Returns None when the source or monitor bounds are unusable.
    """
    if source is None or not source.is_valid() or bounds is None or not bounds.is_valid():
        return None
    layout = bar_layout or {"edge": "bottom", "bar_height": DEFAULT_BAR_HEIGHT}
    local_bounds = Rect(0.0, 0.0, bounds.w, bounds.h)
    local_source = to_monitor_local(source, bounds).clamp(local_bounds)
    if not local_source.is_valid():
        return None

    pill_ok = pill_rect is not None and pill_rect.is_valid()
    if pill_ok and pill_monitor and monitor_name and pill_monitor != monitor_name:
        pill_ok = False
    if pill_ok and _overlap_area(pill_rect, bounds) <= 0.0:
        pill_ok = False

    local_target = None
    if pill_ok:
        cand = to_monitor_local(pill_rect, bounds).clamp(local_bounds)
        if cand.is_valid():
            local_target = cand
        else:
            pill_ok = False

    if edge_pref in ("bottom", "top", "left", "right"):
        edge = edge_pref
    elif pill_ok:
        edge = infer_edge(local_source, local_target, local_bounds)
    else:
        edge = layout.get("edge") or "bottom"

    if not pill_ok:
        local_target = edge_center_target(local_bounds, edge, layout.get("bar_height"))
        if local_target is None:
            return None

    target = Rect(local_target.x + bounds.x, local_target.y + bounds.y, local_target.w, local_target.h)
    return {
        "target": target,
        "local_source": local_source,
        "local_target": local_target,
        "local_bounds": local_bounds,
        "edge": edge,
        "pill_used": bool(pill_ok),
    }


def select_overlay_monitor(monitors, *, monitor_name=None, bounds=None, source=None):
    """Pick the Gdk.Monitor that shows the window, or None instead of guessing monitor 0.

    monitors is a list of (monitor, connector_or_None, Rect geometry). Match by connector
    name when GDK exposes it, otherwise by the monitor whose geometry overlaps the
    window's Hyprland monitor bounds most, then by the monitor containing the source
    center. A single-monitor setup uses that monitor.
    """
    mons = [m for m in monitors if m is not None and m[2] is not None]
    if not mons:
        return None
    if monitor_name:
        for m in mons:
            if m[1] and m[1] == monitor_name:
                return m[0]
    if bounds is not None and bounds.is_valid():
        best, best_area = None, 0.0
        for m in mons:
            area = _overlap_area(m[2], bounds)
            if area > best_area:
                best, best_area = m[0], area
        if best is not None:
            return best
    if source is not None and source.is_valid():
        for m in mons:
            g = m[2]
            if g.x <= source.cx < g.right and g.y <= source.cy < g.bottom:
                return m[0]
    if len(mons) == 1:
        return mons[0]
    return None


WINDOW_CHECK_INTERVAL_MS = 150


def overlay_watchdog_seconds(cfg):
    """Hard lifetime for an overlay process: animation duration plus generous slack."""
    try:
        duration = float(cfg.get("duration_ms", 1000)) / 1000.0
    except (TypeError, ValueError):
        duration = 1.0
    return max(0.5, duration) + 2.0


# ── High-Level Animation Plan & Execution ──────────────────────────────────────────────────


def plan_animation(
    direction,
    address,
    cfg,
    *,
    source_rect=None,
    target_rect=None,
    workspace=None,
    monitor_name=None,
    bounds=None,
    image_path=None,
    geometry_path=None,
    dry_run=False,
    bar_config=None,
):
    """Resolve geometry, preferences, and capture plan for an animation."""
    addr = normalize_address(address)
    if not addr:
        return {"ok": False, "reason": "invalid_address"}

    if not effective_enabled(cfg):
        return {"ok": False, "reason": "disabled"}

    if cfg.get("respect_hyprland_animations", True) and not dry_run:
        if not hyprland_animations_enabled():
            return {"ok": False, "reason": "hyprland_animations_disabled"}

    win_info = None
    if source_rect is None or workspace is None or monitor_name is None or bounds is None:
        win_info = query_window_info(addr)
        if win_info:
            if source_rect is None:
                source_rect = win_info.get("rect")
            if workspace is None:
                workspace = win_info.get("workspace")
            if monitor_name is None:
                monitor_name = win_info.get("monitor")
            if bounds is None:
                bounds = win_info.get("bounds")

    if source_rect is None or not source_rect.is_valid():
        return {"ok": False, "reason": "source_geometry_unavailable"}

    pill_source = "explicit"
    pill_monitor = None
    if target_rect is None:
        pill_rect, pill_mon, pill_kind = lookup_pill_geometry(
            addr, workspace=workspace, geometry_path=geometry_path
        )
        target_rect = pill_rect
        pill_monitor = pill_mon
        if pill_rect is not None:
            pill_source = pill_kind

    if bounds is None and monitor_name:
        bounds = query_monitor_bounds(monitor_name)
    if bounds is None and (win_info is None or not monitor_name):
        # No monitor known for the window: use the monitor containing the source, if any.
        bounds = _monitor_bounds_containing(source_rect)
    if bounds is None or not bounds.is_valid():
        if target_rect is None:
            return {"ok": False, "reason": "pill_geometry_unavailable"}
        # Without monitor bounds keep the explicit/pill target as-is (legacy behaviour).
        resolved_edge = (
            infer_edge(source_rect, target_rect, None) if cfg["edge"] == "auto" else cfg["edge"]
        )
        resolved = None
    else:
        resolved = resolve_target(
            source_rect,
            target_rect,
            bounds,
            pill_monitor=pill_monitor,
            monitor_name=monitor_name,
            edge_pref=cfg["edge"],
            bar_layout=read_bar_layout(bar_config),
        )
        if resolved is None:
            return {"ok": False, "reason": "source_outside_monitor"}
        target_rect = resolved["target"]
        if pill_source != "explicit" and not resolved["pill_used"]:
            pill_source = "edge_center"
        resolved_edge = resolved["edge"]
        source_rect = Rect(
            resolved["local_source"].x + bounds.x,
            resolved["local_source"].y + bounds.y,
            resolved["local_source"].w,
            resolved["local_source"].h,
        )

    frame_count = max(2, int(round(cfg["duration_ms"] * cfg["fps"] / 1000.0)))

    chosen_image = image_path
    if not chosen_image:
        cand = cached_frame_path(addr)
        if cand and os.path.isfile(cand):
            chosen_image = cand

    plan = {
        "ok": True,
        "address": addr,
        "direction": direction,
        "source": source_rect,
        "target": target_rect,
        "bounds": bounds,
        "monitor": monitor_name,
        "workspace": workspace,
        "pill_source": pill_source,
        "edge": resolved_edge,
        "duration_ms": cfg["duration_ms"],
        "fps": cfg["fps"],
        "frame_count": frame_count,
        "slices": cfg["slices"],
        "curve": cfg["curve"],
        "style": cfg["style"],
        "image_path": chosen_image,
    }
    if resolved is not None:
        plan["local_source"] = resolved["local_source"]
        plan["local_target"] = resolved["local_target"]
    return plan


def _monitor_bounds_containing(rect):
    """Bounds of the Hyprland monitor that overlaps rect most, or None."""
    monitors = _hyprctl_json(["monitors"])
    if not isinstance(monitors, list) or rect is None:
        return None
    best, best_area = None, 0.0
    for m in monitors:
        if not isinstance(m, dict):
            continue
        cand = _monitor_rect_from_entry(m)
        if cand is None:
            continue
        area = _overlap_area(cand, rect)
        if area > best_area:
            best, best_area = cand, area
    return best


# ── CLI Commands ───────────────────────────────────────────────────────────────────────────


def build_status(cfg):
    geom = read_bar_geometry()
    geom_windows = len(geom.get("windows", {})) if isinstance(geom, dict) else 0
    geom_workspaces = len(geom.get("workspaces", {})) if isinstance(geom, dict) else 0
    last = read_last_action()
    return {
        "enabled": cfg["enabled"],
        "duration_ms": cfg["duration_ms"],
        "fps": cfg["fps"],
        "slices": cfg["slices"],
        "curve": cfg["curve"],
        "style": cfg["style"],
        "edge": cfg["edge"],
        "capture_timeout_ms": cfg["capture_timeout_ms"],
        "cache_frames": cfg["cache_frames"],
        "respect_hyprland_animations": cfg["respect_hyprland_animations"],
        "borders": cfg.get("borders", True),
        "capture_backend": detect_capture_backend(),
        "geometry_available": geom is not None and (geom_windows > 0 or geom_workspaces > 0),
        "geometry_windows": geom_windows,
        "geometry_workspaces": geom_workspaces,
        "cached_frames": count_cached_frames(),
        "active_animations": count_active_animations(),
        "config_path": config_file_path(),
        "last_action": last,
    }


def cmd_status(args):
    cfg = load_config()
    st = build_status(cfg)
    if args.json:
        print(json.dumps(st, indent=2, sort_keys=True))
        return 0
    state_str = "enabled" if st["enabled"] else "disabled"
    print(f"magic-lamp: {state_str}")
    print(
        f"animation:  {st['duration_ms']}ms @ {st['fps']}fps "
        f"(slices={st['slices']}, style={st['style']}, curve={st['curve']}, edge={st['edge']})"
    )
    print(
        f"capture:    backend={st['capture_backend']} timeout={st['capture_timeout_ms']}ms "
        f"cached_frames={st['cached_frames']} borders={'on' if st['borders'] else 'off'}"
    )
    print(
        f"geometry:   {'ready' if st['geometry_available'] else 'unavailable'} "
        f"(windows={st['geometry_windows']}, workspaces={st['geometry_workspaces']})"
    )
    print(f"active:     {st['active_animations']}")
    if st["last_action"]:
        la = st["last_action"]
        detail = f" ({la['reason']})" if la.get("reason") else ""
        print(f"last:       {la.get('action', '?')} -> {la.get('status', '?')}{detail}")
    else:
        print("last:       none")
    return 0


def cmd_last(args):
    last = read_last_action()
    if args.json:
        print(json.dumps(last or {}, indent=2, sort_keys=True))
        return 0
    if not last:
        print("no actions recorded")
        return 0
    parts = [f"{last.get('action', '?')}: {last.get('status', '?')}"]
    for k in ("address", "direction", "edge", "reason", "capture_method", "dry_run"):
        if k in last:
            parts.append(f"{k}={last[k]}")
    print(" ".join(parts))
    return 0


def cmd_config(args):
    cfg = load_config()
    if args.json:
        print(json.dumps(cfg, indent=2, sort_keys=True))
        return 0
    for k in sorted(cfg):
        print(f"{k}={cfg[k]}")
    return 0


def cmd_enable(_args):
    cfg = set_config_key("enabled", True)
    record_last_action("enable", "ok", enabled=True)
    print(f"enabled={cfg['enabled']}")
    return 0


def cmd_disable(_args):
    cfg = set_config_key("enabled", False)
    record_last_action("disable", "ok", enabled=False)
    print(f"enabled={cfg['enabled']}")
    return 0


def cmd_toggle(_args):
    cur = load_config()
    new_val = not cur["enabled"]
    cfg = set_config_key("enabled", new_val)
    record_last_action("toggle", "ok", enabled=new_val)
    print(f"enabled={cfg['enabled']}")
    return 0


def cmd_set(args):
    try:
        cfg = set_config_key(args.key, args.value)
    except ValueError as exc:
        record_last_action("set", "error", key=args.key, reason=str(exc))
        print(f"error: {exc}", file=sys.stderr)
        return 2
    record_last_action("set", "ok", key=args.key, value=cfg[args.key])
    print(f"{args.key}={cfg[args.key]}")
    return 0


def cmd_reset(_args):
    cfg = save_config(copy.deepcopy(DEFAULT_CONFIG))
    record_last_action("reset", "ok")
    print(f"reset to defaults (enabled={cfg['enabled']}, duration_ms={cfg['duration_ms']})")
    return 0


def cmd_clear_cache(args):
    removed = clear_frame_cache(address=args.address)
    record_last_action("clear-cache", "ok", removed=removed, address=args.address)
    print(f"removed={removed}")
    return 0


def cmd_capture(args):
    cfg = load_config()
    addr = normalize_address(args.address)
    if not addr:
        print(f"error: invalid address {args.address!r}", file=sys.stderr)
        return 2
    if not effective_enabled(cfg) and not args.force:
        record_last_action("capture", "skipped", address=addr, reason="disabled")
        if args.json:
            print(json.dumps({"ok": False, "address": addr, "reason": "disabled"}))
        return 1
    if cfg.get("respect_hyprland_animations", True) and not args.dry_run and not args.force:
        if not hyprland_animations_enabled():
            record_last_action(
                "capture", "skipped", address=addr, reason="hyprland_animations_disabled"
            )
            if args.json:
                print(
                    json.dumps(
                        {"ok": False, "address": addr, "reason": "hyprland_animations_disabled"}
                    )
                )
            return 1

    rect = parse_rect(args.rect) if args.rect else None
    if rect is None:
        info = query_window_info(addr)
        rect = info.get("rect") if info else None

    if rect is None:
        record_last_action("capture", "fallback", address=addr, reason="source_geometry_unavailable")
        if args.json:
            print(json.dumps({"ok": False, "address": addr, "reason": "source_geometry_unavailable"}))
        return 1

    out_path = args.output or cached_frame_path(addr)
    if args.dry_run:
        payload = {
            "ok": True,
            "dry_run": True,
            "address": addr,
            "rect": rect.to_dict(),
            "output": out_path,
            "backend": detect_capture_backend(),
        }
        record_last_action("capture", "dry-run", address=addr, dry_run=True, rect=rect.to_dict())
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(f"dry-run capture {addr} {rect.to_grim_region()} -> {out_path}")
        return 0

    if capture_is_occluded(addr, rect):
        if not args.output:
            clear_frame_cache(address=addr)
        record_last_action("capture", "fallback", address=addr, reason="occluded")
        if args.json:
            print(json.dumps({"ok": False, "address": addr, "reason": "occluded"}, indent=2, sort_keys=True))
        # Non-zero tells minimize.sh to skip the overlay and use a plain minimize.
        return 1

    before = window_capture_state(addr, _hyprctl_json(["clients"]))
    if not args.force:
        excl = window_excluded_reason(before)
        if excl:
            if not args.output:
                clear_frame_cache(address=addr)
            log_window_trace("capture", addr, "skipped", state=before, rect=rect, reason=excl)
            record_last_action("capture", "skipped", address=addr, reason=excl)
            if args.json:
                print(json.dumps({"ok": False, "address": addr, "reason": excl}, indent=2, sort_keys=True))
            return 1

    pre_fail = None
    if before is not None:
        if not before.get("present"):
            pre_fail = "window_gone"
        elif not before.get("mapped") or before.get("hidden"):
            pre_fail = "window_unmapped"
        elif not capture_rect_matches_window(rect, before.get("rect"),
                                             title_bar_height=getattr(args, "title_bar_height", 0)):
            pre_fail = "capture_rect_mismatch"

    after = None
    if pre_fail:
        ok, saved, method = False, None, pre_fail
    else:
        ok, saved, method = capture_window_frame(
            addr, rect, output_path=out_path, timeout_ms=cfg["capture_timeout_ms"]
        )
        # Steam and other XWayland apps resize, unmap and respawn windows on their own. A frame
        # grabbed while that happened can show a torn or partial window, so drop it (#598).
        if ok:
            after = window_capture_state(addr, _hyprctl_json(["clients"]))
            changed = capture_state_changed(before, after)
            if changed:
                ok, method = False, changed
                if saved and args.output:
                    try:
                        os.unlink(saved)
                    except OSError:
                        pass
    if ok and not args.output:
        write_frame_meta(addr, capture_rect=rect, state=after or before, method=method)
    if not ok and not args.output:
        # Drop any older frame so a later restore never animates a stale image.
        clear_frame_cache(address=addr)
    log_window_trace(
        "capture",
        addr,
        "ok" if ok else "fallback",
        state=after or before,
        rect=rect,
        reason=None if ok else method,
    )
    record_last_action(
        "capture",
        "ok" if ok else "fallback",
        address=addr,
        capture_method=method if ok else None,
        reason=None if ok else method,
    )
    if args.json:
        print(
            json.dumps(
                {"ok": ok, "address": addr, "path": saved, "method": method},
                indent=2,
                sort_keys=True,
            )
        )
    # Non-zero tells minimize.sh to skip the overlay and use a plain minimize.
    return 0 if ok else 1


def cmd_animate(args):
    cfg = load_config()
    try:
        src = parse_rect(args.source) if args.source else None
        tgt = parse_rect(args.target) if args.target else None
        corner_mask = resolve_corner_mask(cfg, args)
        border_pads = parse_border_pads(getattr(args, "border_pads", None))
        if not cfg.get("borders", True):
            border_pads = None
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    plan = plan_animation(
        args.direction,
        args.address,
        cfg,
        source_rect=src,
        target_rect=tgt,
        workspace=args.workspace,
        monitor_name=args.monitor,
        image_path=args.image,
        dry_run=args.dry_run,
    )

    if not plan["ok"]:
        record_last_action(
            "animate",
            "fallback",
            direction=args.direction,
            address=normalize_address(args.address) or args.address,
            reason=plan["reason"],
            dry_run=bool(args.dry_run),
        )
        if args.json:
            print(json.dumps(plan, indent=2, sort_keys=True))
        elif args.dry_run:
            print(f"fallback ({plan['reason']})")
        return 0 if args.dry_run else 1

    if args.dry_run:
        samples = {}
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            frame = compute_funnel_frame(
                plan["source"],
                plan["target"],
                t,
                direction=plan["direction"],
                slices=plan["slices"],
                curve=plan["curve"],
                style=plan["style"],
                edge=plan["edge"],
                bounds=plan["bounds"],
            )
            samples[f"{t:.2f}"] = {
                "effective_progress": round(frame["effective_progress"], 4),
                "alpha": frame["alpha"],
                "first_slice_dst": [round(v, 2) for v in frame["slices"][0]["dst"]],
                "last_slice_dst": [round(v, 2) for v in frame["slices"][-1]["dst"]],
            }
        out = {
            "ok": True,
            "dry_run": True,
            "direction": plan["direction"],
            "address": plan["address"],
            "edge": plan["edge"],
            "pill_source": plan["pill_source"],
            "duration_ms": plan["duration_ms"],
            "fps": plan["fps"],
            "frame_count": plan["frame_count"],
            "slices": plan["slices"],
            "curve": plan["curve"],
            "style": plan["style"],
            "source": plan["source"].to_dict(),
            "target": plan["target"].to_dict(),
            "image_available": bool(plan["image_path"]),
            "corner_mask": corner_mask,
            "hold_settle_ms": clamp_hold_settle_ms(getattr(args, "hold_settle_ms", HANDOFF_SETTLE_MS)),
            "samples": samples,
        }
        record_last_action(
            "animate",
            "dry-run",
            direction=plan["direction"],
            address=plan["address"],
            edge=plan["edge"],
            duration_ms=plan["duration_ms"],
            source_rect=plan["source"].to_dict(),
            target_rect=plan["target"].to_dict(),
            dry_run=True,
        )
        if args.json:
            print(json.dumps(out, indent=2, sort_keys=True))
        else:
            print(
                f"dry-run {plan['direction']} {plan['address']} edge={plan['edge']} "
                f"pill={plan['pill_source']} {plan['duration_ms']}ms/{plan['frame_count']}f "
                f"slices={plan['slices']} style={plan['style']} curve={plan['curve']}"
            )
        return 0

    live_state = window_capture_state(plan["address"], _hyprctl_json(["clients"]))
    excl = window_excluded_reason(live_state)
    if excl:
        log_window_trace(
            "animate",
            plan["address"],
            "skipped",
            direction=plan["direction"],
            state=live_state,
            rect=plan["source"],
            reason=excl,
        )
        record_last_action(
            "animate",
            "skipped",
            direction=plan["direction"],
            address=plan["address"],
            edge=plan["edge"],
            reason=excl,
        )
        if args.json:
            print(json.dumps({"ok": False, "reason": excl}))
        return 1

    if plan["direction"] == "restore":
        restore_fail = None
        if live_state is not None:
            if not live_state.get("present"):
                restore_fail = "window_gone"
            elif not live_state.get("mapped") or live_state.get("hidden"):
                restore_fail = "window_unmapped"
        if not restore_fail and plan["image_path"] and not args.image:
            restore_fail = validate_cached_frame(
                read_frame_meta(plan["address"]), plan["source"], live_state
            )
            if restore_fail:
                clear_frame_cache(address=plan["address"])
        if restore_fail:
            log_window_trace(
                "animate",
                plan["address"],
                "fallback",
                direction="restore",
                state=live_state,
                rect=plan["source"],
                reason=restore_fail,
            )
            record_last_action(
                "animate",
                "fallback",
                direction="restore",
                address=plan["address"],
                edge=plan["edge"],
                reason=restore_fail,
            )
            if args.json:
                print(json.dumps({"ok": False, "reason": restore_fail}))
            return 1

    img = plan["image_path"]
    capture_method = "cache" if img else None
    if not img and plan["direction"] == "minimize":
        before = live_state
        ok_cap, saved, method = capture_window_frame(
            plan["address"],
            plan["source"],
            timeout_ms=cfg["capture_timeout_ms"],
        )
        after = window_capture_state(plan["address"], _hyprctl_json(["clients"])) if ok_cap else None
        if ok_cap and capture_state_changed(before, after):
            ok_cap = False
            clear_frame_cache(address=plan["address"])
        if ok_cap:
            write_frame_meta(plan["address"], capture_rect=plan["source"], state=after or before, method=method)
            img = saved
            capture_method = method

    if not img:
        log_window_trace(
            "animate",
            plan["address"],
            "fallback",
            direction=plan["direction"],
            state=live_state,
            rect=plan["source"],
            reason="no_captured_frame",
        )
        record_last_action(
            "animate",
            "fallback",
            direction=plan["direction"],
            address=plan["address"],
            edge=plan["edge"],
            reason="no_captured_frame",
        )
        if args.json:
            print(json.dumps({"ok": False, "reason": "no_captured_frame"}))
        return 1

    draw_cfg = dict(cfg)
    if plan.get("edge") in ("bottom", "top", "left", "right"):
        draw_cfg["edge"] = plan["edge"]
    req_renderer = getattr(args, "renderer", None)
    played, reason = play_gtk_overlay(
        plan["address"],
        plan["direction"],
        plan["source"],
        plan["target"],
        img,
        draw_cfg,
        monitor_name=plan["monitor"],
        bounds=plan["bounds"],
        ready_file=getattr(args, "ready_file", None),
        done_file=getattr(args, "done_file", None),
        hold_file=getattr(args, "hold_file", None),
        hold_timeout_ms=getattr(args, "hold_timeout_ms", None) or HOLD_TIMEOUT_MS,
        hold_settle_ms=clamp_hold_settle_ms(getattr(args, "hold_settle_ms", HANDOFF_SETTLE_MS)),
        corner_mask=corner_mask,
        renderer=req_renderer,
        border_pads=border_pads,
    )
    if played and plan["direction"] == "restore" and not cfg.get("cache_frames", True):
        clear_frame_cache(address=plan["address"])

    log_window_trace(
        "animate",
        plan["address"],
        "ok" if played else "fallback",
        direction=plan["direction"],
        state=live_state,
        rect=plan["source"],
        reason=None if played else reason,
        renderer=resolve_renderer(req_renderer if isinstance(req_renderer, str) else None),
    )
    record_last_action(
        "animate",
        "ok" if played else "fallback",
        direction=plan["direction"],
        address=plan["address"],
        edge=plan["edge"],
        duration_ms=plan["duration_ms"],
        capture_method=capture_method,
        reason=None if played else reason,
        source_rect=plan["source"].to_dict(),
        target_rect=plan["target"].to_dict(),
    )
    if args.json:
        print(json.dumps({"ok": played, "reason": reason}, indent=2, sort_keys=True))
    return 0 if played else 1


def build_parser():
    parser = argparse.ArgumentParser(
        prog="magic-lamp.py",
        description="Magic-lamp funnel minimize/restore animation for Hyprland",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Show current magic-lamp state")
    p_st.add_argument("--json", action="store_true", help="Output JSON")
    p_st.set_defaults(func=cmd_status)

    p_last = sub.add_parser("last", help="Show the last recorded action")
    p_last.add_argument("--json", action="store_true", help="Output JSON")
    p_last.set_defaults(func=cmd_last)

    p_cfg = sub.add_parser("config", help="Show effective configuration")
    p_cfg.add_argument("--json", action="store_true", help="Output JSON")
    p_cfg.set_defaults(func=cmd_config)

    p_en = sub.add_parser("enable", help="Enable magic-lamp animation")
    p_en.set_defaults(func=cmd_enable)

    p_dis = sub.add_parser("disable", help="Disable magic-lamp animation")
    p_dis.set_defaults(func=cmd_disable)

    p_tog = sub.add_parser("toggle", help="Toggle magic-lamp animation on/off")
    p_tog.set_defaults(func=cmd_toggle)

    p_set = sub.add_parser("set", help="Set one configuration key")
    p_set.add_argument("key", help="Config key name")
    p_set.add_argument("value", help="New value")
    p_set.set_defaults(func=cmd_set)

    p_rst = sub.add_parser("reset", help="Reset configuration to defaults")
    p_rst.set_defaults(func=cmd_reset)

    p_cc = sub.add_parser("clear-cache", help="Clear cached window frames")
    p_cc.add_argument("--address", help="Clear only one window address")
    p_cc.set_defaults(func=cmd_clear_cache)

    p_cap = sub.add_parser("capture", help="Capture and cache a window frame")
    p_cap.add_argument("address", help="Window address (0x...)")
    p_cap.add_argument("--rect", help="Window screen rect X,Y,W,H")
    p_cap.add_argument("--title-bar-height", type=int, default=0,
                       help="Height of the title bar included above the window in --rect")
    p_cap.add_argument("--output", help="Output PNG path")
    p_cap.add_argument("--dry-run", action="store_true", help="Plan capture without executing")
    p_cap.add_argument("--force", action="store_true", help="Capture even when disabled")
    p_cap.add_argument("--json", action="store_true", help="Output JSON")
    p_cap.set_defaults(func=cmd_capture)

    p_anim = sub.add_parser("animate", help="Play or dry-run a funnel minimize/restore animation")
    p_anim.add_argument("direction", choices=("minimize", "restore"))
    p_anim.add_argument("address", help="Window address (0x...)")
    p_anim.add_argument("--source", help="Window screen rect X,Y,W,H")
    p_anim.add_argument("--target", help="Taskbar pill screen rect X,Y,W,H")
    p_anim.add_argument("--workspace", help="Workspace id for pill fallback lookup")
    p_anim.add_argument("--monitor", help="Target monitor connector name")
    p_anim.add_argument("--image", help="Pre-captured window PNG path")
    p_anim.add_argument(
        "--ready-file",
        help="Path created once the overlay has painted its first frame",
    )
    p_anim.add_argument(
        "--done-file",
        help="Path created once the overlay has painted its final frame",
    )
    p_anim.add_argument(
        "--hold-file",
        help="Keep the final frame on screen until this path exists or the hold times out",
    )
    p_anim.add_argument(
        "--hold-timeout-ms",
        type=int,
        default=HOLD_TIMEOUT_MS,
        help="Maximum time to keep the final frame while waiting for --hold-file",
    )
    p_anim.add_argument(
        "--hold-settle-ms",
        type=int,
        default=HANDOFF_SETTLE_MS,
        help="Time to keep the final frame after --hold-file appears (0..1000)",
    )
    p_anim.add_argument(
        "--border-pads",
        help="Captured border thickness L,T,R,B in logical pixels; keeps that width on screen "
        "during the animation (#558)",
    )
    p_anim.add_argument(
        "--outer-rounding",
        type=float,
        default=0.0,
        help="Outer corner radius of the captured window in logical pixels; 0 disables masking",
    )
    p_anim.add_argument(
        "--rounding-power",
        type=float,
        default=2.0,
        help="Superellipse exponent of the rounded corners (decoration:rounding_power)",
    )
    p_anim.add_argument(
        "--corner-clip",
        help="L,T,R,B logical pixels of the window's outer rect cut off by the monitor edge",
    )
    p_anim.add_argument(
        "--renderer",
        choices=RENDERERS,
        default=None,
        help="Mesh renderer: auto (GL, falling back to Cairo), gl, or cairo; overrides "
        + RENDERER_ENV,
    )
    p_anim.add_argument("--dry-run", action="store_true", help="Compute funnel frames without GUI")
    p_anim.add_argument("--json", action="store_true", help="Output JSON")
    p_anim.set_defaults(func=cmd_animate)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        # Animation commands must never fail loudly; minimize.sh treats any exit as a fallback.
        log_diagnostic("error", f"{getattr(args, 'command', '?')} failed: {exc}")
        if getattr(args, "command", None) in ("capture", "animate"):
            return 1
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
