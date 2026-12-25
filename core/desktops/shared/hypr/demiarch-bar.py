#!/usr/bin/env python3
"""demiarch-bar: native GTK3 + gtk-layer-shell bar for Hyprland (demiArch #278).

Replaces Waybar with six edge-anchored Cairo/GTK3 pills (top-left settings + active title +
global app menu, top-center split date/time clock cards, top-right power, bottom-left Apps,
bottom-center workspaces 1..N with spatially ordered inline taskbar and Chrome-style
drag-and-drop, bottom-right SNI system tray + mode/updates/audio/network/Bluetooth/
notifications), exact Hyprland superellipse corners and animated gradient borders,
expanding hover previews with fixed exclusive zone, live in-place matugen reloads,
optional OLED pixel-shift burn-in protection (off by default), taskbar pill geometry API,
and a low-usage CLI.

CLI usage (also reachable through ~/.config/hypr/bar.sh):
  demiarch-bar.py run                                run the GTK3 + gtk-layer-shell bar
  demiarch-bar.py status [--json]                    current bar state, config, last action
  demiarch-bar.py last                               print the last recorded action
  demiarch-bar.py get [KEY] [--json]                 read one or all settings
  demiarch-bar.py set KEY VALUE [--dry-run] [--json] update a setting without hand-editing
  demiarch-bar.py oled [on|off|status] [OPTIONS]     inspect or toggle OLED pixel-shift mode
  demiarch-bar.py reload [--dry-run]                 reload palette & settings in-place
  demiarch-bar.py geometry [--address A] [--json]    query taskbar pill screen geometry
  demiarch-bar.py reset [--dry-run]                  reset bar settings to defaults
"""
import argparse
import copy
import ctypes
import datetime
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time


def preload_gtk_layer_shell():
    """Load libgtk-layer-shell with RTLD_GLOBAL before gi/Gtk/libwayland-client load."""
    for name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            continue
    return False


LAYER_SHELL_PRELOADED = preload_gtk_layer_shell()

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# Visual constants matching Hyprland visuals.lua & plugins.lua.
BAR_HEIGHT = 44
PREVIEW_HEADROOM = 196
SUPER_ROUNDING = 7.0
SUPER_ROUNDING_POWER = 10.0
BORDER_SIZE = 3.0
BORDERS_PLUS_PLUS_SIZE = 1.0
GROUPED_INNER_RADIUS = 1.0
ACTIVE_WORKSPACE_LIFT_PX = 4
BORDER_ANGLE_SPEED = 1.0
DEFAULT_WORKSPACE_COUNT = 5
MAX_TITLE_LEN = 60
MAX_TASKBAR_TITLE_LEN = 24
MAX_APPMENU_SLOTS = 8
TASKBAR_IGNORE_CLASSES = frozenset({"wofi", "rofi"})

NAMESPACE_TOP = "demiarch-bar-top"
NAMESPACE_BOTTOM = "demiarch-bar-bottom"

SIG_UPDATES = signal.SIGRTMIN + 8
SIG_MODE = signal.SIGRTMIN + 9
SIG_APPMENU = signal.SIGRTMIN + 10

DEFAULT_PALETTE = {
    "surface": "#131318",
    "container": "#1f1f25",
    "text": "#e4e1e9",
    "muted": "#928f99",
    "primary": "#c1c1ff",
    "tertiary": "#e9b9d3",
    "urgent": "#ffb4ab",
}

DEFAULT_CONFIG = {
    "version": 1,
    "bar_height": BAR_HEIGHT,
    "visible": True,
    "show_top": True,
    "show_bottom": True,
    "edge_flush": True,
    "rounding": SUPER_ROUNDING,
    "rounding_power": SUPER_ROUNDING_POWER,
    "border_size": BORDER_SIZE,
    "outer_border_ring": True,
    "animate_border_angle": True,
    "hover_previews": True,
    "preview_headroom": PREVIEW_HEADROOM,
    "spatial_taskbar_order": True,
    "chrome_dnd": True,
    "oled": {
        "enabled": False,
        "amplitude_px": 7,
        "interval_sec": 60,
        "padding_budget_px": 8,
    },
    "modules": {
        "top_left": ["settings", "window-title", "appmenu"],
        "top_center": ["date", "clock"],
        "top_right": ["power"],
        "bottom_left": ["start"],
        "bottom_center": ["workspaces"],
        "bottom_right": [
            "tray",
            "mode",
            "updates",
            "pulseaudio",
            "network",
            "bluetooth",
            "notifications",
        ],
    },
}

_WEEKDAYS_EN = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
_MONTHS_EN = (
    "",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


# ──────────────────────────────────────────────────────────────────── Paths & Persistence ──


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def state_home():
    return os.environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state"
    )


def runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or "/tmp"


def bar_config_path():
    return os.path.join(config_home(), "demiarch", "bar.json")


def startup_config_path():
    return os.path.join(config_home(), "demiarch", "startup.json")


def last_action_path():
    return os.path.join(state_home(), "demiarch", "bar-last")


def colors_css_path():
    return os.path.join(config_home(), "waybar", "colors.css")


def mark_svg_path():
    return os.path.join(config_home(), "waybar", "mark.svg")


def hide_file_path():
    return os.path.join(config_home(), "hypr", "bar.hide")


def bar_runtime_dir():
    return os.path.join(runtime_dir(), "demiarch-bar")


def pid_file_path():
    return os.path.join(bar_runtime_dir(), "pid")


def hidden_state_path():
    return os.path.join(runtime_dir(), "demiarch-bar.hidden")


def geometry_file_path():
    return os.path.join(bar_runtime_dir(), "geometry.json")


def runtime_state_path():
    return os.path.join(bar_runtime_dir(), "state.json")


def appmenu_dir():
    return os.path.join(runtime_dir(), "demiarch-appmenu")


def _atomic_write_text(path, text):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_last_action(action, path=None):
    target = path or last_action_path()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{stamp} {action.strip()}\n"
    _atomic_write_text(target, line)
    return line.strip()


def read_last_action(path=None):
    target = path or last_action_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _deep_merge(base, override):
    out = copy.deepcopy(base)
    if not isinstance(override, dict):
        return out
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def validate_config(cfg):
    """Clamp and validate a bar config dict, returning a clean normalized copy."""
    merged = _deep_merge(DEFAULT_CONFIG, cfg if isinstance(cfg, dict) else {})
    merged["bar_height"] = max(28, min(72, int(merged.get("bar_height", BAR_HEIGHT))))
    merged["visible"] = bool(merged.get("visible", True))
    merged["show_top"] = bool(merged.get("show_top", True))
    merged["show_bottom"] = bool(merged.get("show_bottom", True))
    merged["edge_flush"] = bool(merged.get("edge_flush", True))
    merged["rounding"] = max(0.0, min(24.0, float(merged.get("rounding", SUPER_ROUNDING))))
    merged["rounding_power"] = max(
        2.0, min(20.0, float(merged.get("rounding_power", SUPER_ROUNDING_POWER)))
    )
    merged["border_size"] = max(0.0, min(8.0, float(merged.get("border_size", BORDER_SIZE))))
    merged["outer_border_ring"] = bool(merged.get("outer_border_ring", True))
    merged["animate_border_angle"] = bool(merged.get("animate_border_angle", True))
    merged["hover_previews"] = bool(merged.get("hover_previews", True))
    merged["preview_headroom"] = max(
        64, min(360, int(merged.get("preview_headroom", PREVIEW_HEADROOM)))
    )
    merged["spatial_taskbar_order"] = bool(merged.get("spatial_taskbar_order", True))
    merged["chrome_dnd"] = bool(merged.get("chrome_dnd", True))

    oled = merged.get("oled") or {}
    oled["enabled"] = bool(oled.get("enabled", False))
    oled["padding_budget_px"] = max(2, min(16, int(oled.get("padding_budget_px", 8))))
    oled["amplitude_px"] = max(
        1, min(oled["padding_budget_px"], int(oled.get("amplitude_px", 7)))
    )
    oled["interval_sec"] = max(5, min(3600, int(oled.get("interval_sec", 60))))
    merged["oled"] = oled
    return merged


def load_config(path=None):
    target = path or bar_config_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    return validate_config(data)


def save_config(cfg, path=None):
    target = path or bar_config_path()
    clean = validate_config(cfg)
    _atomic_write_text(target, json.dumps(clean, indent=2, sort_keys=True) + "\n")
    return clean


def load_workspace_count(path=None):
    target = path or startup_config_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        n = data.get("workspace_count")
        if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 10:
            return n
    except (OSError, ValueError):
        pass
    return DEFAULT_WORKSPACE_COUNT


# ──────────────────────────────────────────────────────────────────── Matugen Palette & CSS ──


def load_palette(path=None):
    """Read matugen @define-color tokens from ~/.config/waybar/colors.css with defaults."""
    palette = dict(DEFAULT_PALETTE)
    target = path or colors_css_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return palette
    for match in re.finditer(r"@define-color\s+([a-zA-Z0-9_-]+)\s+([^;]+);", text):
        palette[match.group(1)] = match.group(2).strip()
    return palette


def hex_to_rgba(color_str, alpha=1.0):
    """Convert #RRGGBB or #RRGGBBAA to (r, g, b, a) floats in 0.0..1.0."""
    s = (color_str or "").strip()
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 6:
            return (
                int(h[0:2], 16) / 255.0,
                int(h[2:4], 16) / 255.0,
                int(h[4:6], 16) / 255.0,
                float(alpha),
            )
        if len(h) == 8:
            return (
                int(h[0:2], 16) / 255.0,
                int(h[2:4], 16) / 255.0,
                int(h[4:6], 16) / 255.0,
                (int(h[6:8], 16) / 255.0) * float(alpha),
            )
    return (0.075, 0.075, 0.094, float(alpha))


def build_bar_css(palette):
    """Generate GTK3 CSS for bar widgets using the active matugen palette."""
    p = dict(DEFAULT_PALETTE)
    p.update(palette or {})
    return f"""
@define-color surface {p['surface']};
@define-color container {p['container']};
@define-color text {p['text']};
@define-color muted {p['muted']};
@define-color primary {p['primary']};
@define-color tertiary {p['tertiary']};
@define-color urgent {p['urgent']};

window.demiarch-bar-window {{
  background-color: transparent;
  color: @text;
  font-family: "Maple Mono NF", "JetBrainsMono Nerd Font", monospace;
  font-size: 13px;
}}

.demiarch-pill-content {{
  background-color: transparent;
  color: @text;
}}

.demiarch-card {{
  background-color: alpha(@container, 0.90);
  color: @text;
  border: 1px solid alpha(@primary, 0.25);
  border-radius: 0px;
  padding: 2px 10px;
  margin: 4px 2px;
}}

.demiarch-card.active {{
  background-color: alpha(@primary, 0.22);
  border-color: alpha(@primary, 0.85);
  color: @text;
}}

.demiarch-card.urgent {{
  background-color: alpha(@urgent, 0.25);
  border-color: @urgent;
}}

.demiarch-card.minimized {{
  opacity: 0.62;
}}

.demiarch-card:hover {{
  background-color: alpha(@primary, 0.16);
}}

.demiarch-btn {{
  background: transparent;
  border: none;
  box-shadow: none;
  color: @text;
  padding: 0 8px;
  min-height: 26px;
  min-width: 0;
}}

.demiarch-btn:hover {{
  background-color: alpha(@primary, 0.16);
}}

.demiarch-settings-btn {{
  font-weight: 700;
  color: @primary;
}}

.demiarch-clock-date,
.demiarch-clock-time {{
  background-color: alpha(@container, 0.92);
  color: @text;
  border: 1px solid alpha(@primary, 0.25);
  border-radius: 0px;
  padding: 2px 10px;
  margin: 4px 2px;
}}

.demiarch-clock-time {{
  font-weight: 700;
}}

.demiarch-ws-num {{
  font-weight: 700;
  color: @muted;
  padding: 0 8px;
}}

.demiarch-ws-num.active {{
  color: @primary;
}}

.demiarch-ws-drop-new {{
  color: @muted;
  border: 1px dashed alpha(@primary, 0.45);
  padding: 0 8px;
  margin: 4px 2px;
}}

.demiarch-status-muted {{
  color: @muted;
}}

.demiarch-status-urgent {{
  color: @urgent;
  font-weight: 700;
}}
"""


# ──────────────────────────────────────────────────── Split Clock Cards (#282) ──


def ordinal_day(day):
    """Return day number with its English ordinal suffix (1st, 2nd, 3rd, 11th, 21st, ...)."""
    d = int(day)
    if 11 <= (d % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
    return f"{d}{suffix}"


def _resolve_clock_now(now=None):
    if now is not None:
        return now
    override = os.environ.get("DEMIARCH_CLOCK_NOW", "").strip()
    if override:
        try:
            return datetime.datetime.fromisoformat(override.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.datetime.now()


def format_date_card(now=None):
    """Format the top-center date card: always English with ordinal day (#282)."""
    dt = _resolve_clock_now(now)
    weekday = _WEEKDAYS_EN[dt.weekday()]
    month = _MONTHS_EN[dt.month]
    return f"{weekday}, {month} {ordinal_day(dt.day)}, {dt.year}"


def format_time_card(now=None):
    """Format the top-center time card: always 24-hour HH:MM:SS (#282)."""
    dt = _resolve_clock_now(now)
    return dt.strftime("%H:%M:%S")


def format_clock_cards(now=None):
    """Return (date_text, time_text) for the split clock pill."""
    dt = _resolve_clock_now(now)
    return (format_date_card(dt), format_time_card(dt))


# ────────────────────────────────────────── Superellipse & Hyprland Border Geometry ──


def superellipse_corner_points(cx, cy, radius, power, quadrant, segments=12):
    """Compute points along one superellipse corner arc.

    quadrant:
      0 = top-right     (angle -pi/2 -> 0)
      1 = bottom-right  (angle 0 -> pi/2)
      2 = bottom-left   (angle pi/2 -> pi)
      3 = top-left      (angle pi -> 3*pi/2)
    """
    r = float(radius)
    if r <= 0.0:
        return [(float(cx), float(cy))]
    p = max(2.0, float(power))
    exp = 2.0 / p
    start_angles = (-math.pi / 2.0, 0.0, math.pi / 2.0, math.pi)
    a0 = start_angles[quadrant]
    a1 = a0 + math.pi / 2.0
    pts = []
    for i in range(segments + 1):
        theta = a0 + (a1 - a0) * (i / segments)
        ct = math.cos(theta)
        st = math.sin(theta)
        x = cx + r * math.copysign(abs(ct) ** exp, ct)
        y = cy + r * math.copysign(abs(st) ** exp, st)
        pts.append((x, y))
    return pts


def rounded_rect_points(x, y, w, h, radii, power=SUPER_ROUNDING_POWER, segments=10):
    """Return polygon points for a rectangle with per-corner superellipse radii (tl, tr, br, bl)."""
    tl, tr, br, bl = [max(0.0, min(float(r), min(w, h) / 2.0)) for r in radii]
    pts = []
    if tl > 0:
        pts.extend(superellipse_corner_points(x + tl, y + tl, tl, power, 3, segments))
    else:
        pts.append((x, y))
    if tr > 0:
        pts.extend(superellipse_corner_points(x + w - tr, y + tr, tr, power, 0, segments))
    else:
        pts.append((x + w, y))
    if br > 0:
        pts.extend(superellipse_corner_points(x + w - br, y + h - br, br, power, 1, segments))
    else:
        pts.append((x + w, y + h))
    if bl > 0:
        pts.extend(superellipse_corner_points(x + bl, y + h - bl, bl, power, 2, segments))
    else:
        pts.append((x, y + h))
    return pts


def pill_corner_radii(edge, slot, rounding=SUPER_ROUNDING, edge_flush=True, grouped=False):
    """Return (tl, tr, br, bl) corner radii for one of the six edge-anchored pills.

    Screen-touching corners stay square (0.0) when edge_flush is True.
    Grouped inner corners facing a neighboring pill use tighter GROUPED_INNER_RADIUS.
    """
    r = float(rounding)
    g = min(r, GROUPED_INNER_RADIUS) if grouped else r
    if not edge_flush:
        return (r, r, r, r)
    if edge == "top":
        if slot == "left":
            return (0.0, 0.0, r, 0.0)
        if slot == "center":
            return (0.0, 0.0, g, g)
        if slot == "right":
            return (0.0, 0.0, 0.0, r)
    elif edge == "bottom":
        if slot == "left":
            return (0.0, r, 0.0, 0.0)
        if slot == "center":
            return (g, g, 0.0, 0.0)
        if slot == "right":
            return (r, 0.0, 0.0, 0.0)
    return (r, r, r, r)


def pill_visible_edges(edge, slot, edge_flush=True):
    """Return dict of booleans {top, right, bottom, left} for which pill borders are drawn."""
    if not edge_flush:
        return {"top": True, "right": True, "bottom": True, "left": True}
    return {
        "top": edge != "top",
        "bottom": edge != "bottom",
        "left": slot != "left",
        "right": slot != "right",
    }


def border_gradient_endpoints(width, height, angle_deg):
    """Return (x0, y0, x1, y1) for a Cairo LinearGradient rotated at angle_deg."""
    rad = math.radians(float(angle_deg) % 360.0)
    cx = width / 2.0
    cy = height / 2.0
    half_diag = math.hypot(width, height) / 2.0
    dx = math.cos(rad) * half_diag
    dy = math.sin(rad) * half_diag
    return (cx - dx, cy - dy, cx + dx, cy + dy)


# ────────────────────────────────────────────────────── OLED Pixel-Shift Mode ──


class OledPixelShifter:
    """Optional OLED burn-in protection (OFF by default).

    Slowly shifts bar elements by ~2-3x border width within a small padding budget so static
    borders and text never stay locked to the same pixels without layout jumps or clipping.
    """

    def __init__(self, enabled=False, amplitude_px=7, interval_sec=60, padding_budget_px=8):
        self.enabled = bool(enabled)
        self.padding_budget_px = max(2, min(16, int(padding_budget_px)))
        self.amplitude_px = max(1, min(self.padding_budget_px, int(amplitude_px)))
        self.interval_sec = max(5, min(3600, int(interval_sec)))

    @classmethod
    def from_config(cls, cfg):
        oled = (cfg or {}).get("oled") or {}
        return cls(
            enabled=oled.get("enabled", False),
            amplitude_px=oled.get("amplitude_px", 7),
            interval_sec=oled.get("interval_sec", 60),
            padding_budget_px=oled.get("padding_budget_px", 8),
        )

    def offset_for_time(self, timestamp_sec):
        """Return deterministic (dx, dy) pixel shift for timestamp_sec, bounded by budget."""
        if not self.enabled:
            return (0.0, 0.0)
        budget = float(min(self.amplitude_px, self.padding_budget_px))
        orbit_sec = float(self.interval_sec) * 16.0
        phase = (float(timestamp_sec) / orbit_sec) * (2.0 * math.pi)
        dx = budget * math.sin(phase)
        dy = (budget * 0.5) * math.sin(2.0 * phase)
        dx = max(-budget, min(budget, round(dx, 2)))
        dy = max(-budget, min(budget, round(dy, 2)))
        return (dx, dy)


# ─────────────────────────────────── Spatial Taskbar Ordering & Smooth Transitions ──


def _normalize_tags(tags):
    out = set()
    for t in tags or ():
        out.add(str(t).rstrip("*"))
    return out


def is_window_minimized(client):
    ws_name = ((client.get("workspace") or {}).get("name") or "")
    tags = _normalize_tags(client.get("tags"))
    return (
        ws_name == "special:minimized"
        or "demiarch-minimized" in tags
        or "demiarch-revealed" in tags
    )


def filter_taskbar_clients(clients, ignore_classes=TASKBAR_IGNORE_CLASSES):
    """Filter Hyprland clients -j entries down to taskbar-eligible windows."""
    result = []
    for c in clients or ():
        if not isinstance(c, dict):
            continue
        if not c.get("mapped", True):
            continue
        cls = (c.get("class") or "").strip().lower()
        if cls in ignore_classes:
            continue
        addr = c.get("address")
        if not addr:
            continue
        result.append(c)
    return result


def sort_windows_spatially(clients):
    """Sort windows left-to-right then top-to-bottom by Hyprland geometry at: [x, y]."""

    def key(c):
        at = c.get("at") or [0, 0]
        x = int(at[0]) if len(at) > 0 else 0
        y = int(at[1]) if len(at) > 1 else 0
        return (x, y, str(c.get("address") or ""))

    return sorted(clients, key=key)


def group_clients_by_workspace(clients, workspace_count=DEFAULT_WORKSPACE_COUNT, spatial=True):
    """Group taskbar clients into ordered workspace buckets {ws_id: [clients...]}."""
    filtered = filter_taskbar_clients(clients)
    buckets = {i: [] for i in range(1, max(1, int(workspace_count)) + 1)}
    for c in filtered:
        ws = c.get("workspace") or {}
        ws_id = ws.get("id")
        if not isinstance(ws_id, int) or ws_id <= 0:
            continue
        buckets.setdefault(ws_id, []).append(c)
    if spatial:
        for ws_id in list(buckets.keys()):
            buckets[ws_id] = sort_windows_spatially(buckets[ws_id])
    return dict(sorted(buckets.items(), key=lambda kv: kv[0]))


def truncate_title(title, max_len=MAX_TASKBAR_TITLE_LEN):
    text = (title or "").strip()
    if len(text) <= max_len:
        return text
    return text[: max(1, max_len - 1)] + "…"


class TaskbarCardAnim:
    """Smooth open/close width & opacity and horizontal slide transition state for one card."""

    def __init__(self, address, target_index, target_x=0.0):
        self.address = address
        self.target_index = target_index
        self.display_x = float(target_x)
        self.target_x = float(target_x)
        self.width_factor = 0.0
        self.opacity = 0.0
        self.closing = False

    def step(self, dt_sec, speed=10.0):
        """Advance animation by dt_sec. Returns True while still animating."""
        t = 1.0 - math.exp(-max(0.0, float(dt_sec)) * float(speed))
        target_w = 0.0 if self.closing else 1.0
        target_o = 0.0 if self.closing else 1.0
        self.display_x += (self.target_x - self.display_x) * t
        self.width_factor += (target_w - self.width_factor) * t
        self.opacity += (target_o - self.opacity) * t
        if abs(self.display_x - self.target_x) < 0.5:
            self.display_x = self.target_x
        if abs(self.width_factor - target_w) < 0.01:
            self.width_factor = target_w
        if abs(self.opacity - target_o) < 0.01:
            self.opacity = target_o
        return (
            self.display_x != self.target_x
            or self.width_factor != target_w
            or self.opacity != target_o
        )


class TaskbarTransitionState:
    """Tracks animated taskbar cards per workspace so open/close/re-sort never snap."""

    def __init__(self, card_width=148.0, card_gap=4.0):
        self.card_width = float(card_width)
        self.card_gap = float(card_gap)
        self.cards = {}

    def sync(self, ordered_addresses):
        """Reconcile tracked cards against the latest spatially ordered address list."""
        seen = set()
        for idx, addr in enumerate(ordered_addresses):
            seen.add(addr)
            tx = idx * (self.card_width + self.card_gap)
            if addr not in self.cards:
                self.cards[addr] = TaskbarCardAnim(addr, idx, target_x=tx)
            else:
                card = self.cards[addr]
                card.target_index = idx
                card.target_x = tx
                card.closing = False
        for addr, card in list(self.cards.items()):
            if addr not in seen:
                card.closing = True

    def tick(self, dt_sec):
        """Step all card animations and prune fully closed cards. Returns True if active."""
        active = False
        for addr, card in list(self.cards.items()):
            if card.step(dt_sec):
                active = True
            if card.closing and card.width_factor <= 0.01 and card.opacity <= 0.01:
                del self.cards[addr]
        return active


# ────────────────────────────────────────── Chrome-Style Drag and Drop Controller ──


class DragAction:
    """Structured result of completing a taskbar card drag."""

    def __init__(self, kind, address, target_workspace=None, swap_with=None, silent=True):
        self.kind = kind
        self.address = address
        self.target_workspace = target_workspace
        self.swap_with = swap_with
        self.silent = bool(silent)

    def hyprctl_commands(self):
        """Return list of hyprctl dispatch argument lists to execute this drag action."""
        if self.kind in ("move_workspace", "new_workspace"):
            dispatcher = "movetoworkspacesilent" if self.silent else "movetoworkspace"
            return [[dispatcher, f"{self.target_workspace},address:{self.address}"]]
        if self.kind == "reorder" and self.swap_with:
            return [
                ["focuswindow", f"address:{self.address}"],
                ["swapwindow", self.swap_with],
            ]
        return []

    def to_dict(self):
        return {
            "kind": self.kind,
            "address": self.address,
            "target_workspace": self.target_workspace,
            "swap_with": self.swap_with,
            "silent": self.silent,
            "commands": self.hyprctl_commands(),
        }


class ChromeDragController:
    """Chrome-style drag-and-drop state machine for taskbar window cards."""

    DRAG_THRESHOLD_PX = 8.0

    def __init__(self):
        self.active = False
        self.dragging = False
        self.address = None
        self.source_workspace = None
        self.start_x = 0.0
        self.start_y = 0.0
        self.current_x = 0.0
        self.current_y = 0.0
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None

    def begin(self, address, source_workspace, x, y):
        self.active = True
        self.dragging = False
        self.address = address
        self.source_workspace = int(source_workspace)
        self.start_x = float(x)
        self.start_y = float(y)
        self.current_x = float(x)
        self.current_y = float(y)
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None

    def update(self, x, y, workspace_rects, card_rects, new_ws_rect=None):
        """Update pointer position and resolve current drop target."""
        if not self.active:
            return
        self.current_x = float(x)
        self.current_y = float(y)
        if not self.dragging:
            if (
                math.hypot(self.current_x - self.start_x, self.current_y - self.start_y)
                >= self.DRAG_THRESHOLD_PX
            ):
                self.dragging = True
            else:
                return

        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None

        if new_ws_rect and _point_in_rect(self.current_x, self.current_y, new_ws_rect):
            self.hover_new_workspace = True
            return

        for ws_id, rect in (workspace_rects or {}).items():
            if _point_in_rect(self.current_x, self.current_y, rect):
                if int(ws_id) != self.source_workspace:
                    self.hover_workspace = int(ws_id)
                    return

        src_rect = (card_rects or {}).get(self.address)
        if src_rect is None:
            return
        src_cx = src_rect[0] + src_rect[2] / 2.0
        for addr, rect in (card_rects or {}).items():
            if addr == self.address:
                continue
            mid_x = rect[0] + rect[2] / 2.0
            if rect[0] <= self.current_x <= rect[0] + rect[2]:
                if self.current_x < src_cx and self.current_x <= mid_x:
                    self.hover_swap_direction = "l"
                    return
                if self.current_x > src_cx and self.current_x >= mid_x:
                    self.hover_swap_direction = "r"
                    return

    def finish(self, existing_workspaces, silent=True):
        """Finish drag and return a DragAction describing the Hyprland operation."""
        if not self.active or not self.dragging or not self.address:
            self.cancel()
            return DragAction("none", None)
        addr = self.address
        action = DragAction("none", addr)
        if self.hover_new_workspace:
            next_ws = (max(existing_workspaces) + 1) if existing_workspaces else 1
            action = DragAction(
                "new_workspace", addr, target_workspace=next_ws, silent=silent
            )
        elif self.hover_workspace is not None and self.hover_workspace != self.source_workspace:
            action = DragAction(
                "move_workspace", addr, target_workspace=self.hover_workspace, silent=silent
            )
        elif self.hover_swap_direction in ("l", "r", "u", "d"):
            action = DragAction(
                "reorder", addr, swap_with=self.hover_swap_direction, silent=silent
            )
        self.cancel()
        return action

    def cancel(self):
        self.active = False
        self.dragging = False
        self.address = None
        self.source_workspace = None
        self.hover_workspace = None
        self.hover_new_workspace = False
        self.hover_swap_direction = None


def _point_in_rect(x, y, rect):
    rx, ry, rw, rh = rect
    return rx <= x <= (rx + rw) and ry <= y <= (ry + rh)


# ────────────────────────────────────────── Taskbar Pill Screen Geometry API ──


class TaskbarGeometryRegistry:
    """Tracks screen coordinates of taskbar window cards & workspace pills for magic-lamp minimize."""

    def __init__(self):
        self.windows = {}
        self.workspaces = {}

    def set_window_rect(self, address, x, y, width, height, monitor="", workspace=0):
        self.windows[str(address)] = {
            "address": str(address),
            "x": int(round(x)),
            "y": int(round(y)),
            "width": int(round(width)),
            "height": int(round(height)),
            "monitor": str(monitor),
            "workspace": int(workspace),
        }

    def set_workspace_rect(self, ws_id, x, y, width, height, monitor=""):
        self.workspaces[str(ws_id)] = {
            "workspace": int(ws_id),
            "x": int(round(x)),
            "y": int(round(y)),
            "width": int(round(width)),
            "height": int(round(height)),
            "monitor": str(monitor),
        }

    def to_dict(self):
        return {
            "windows": self.windows,
            "workspaces": self.workspaces,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
        }

    def save(self, path=None):
        target = path or geometry_file_path()
        _atomic_write_text(target, json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n")


def read_geometry_registry(path=None):
    target = path or geometry_file_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"windows": {}, "workspaces": {}, "updated_at": None}


# ────────────────────────────────────────── Hyprland IPC Event & Monitor State ──


def parse_hyprland_event(line):
    """Parse one line from Hyprland .socket2.sock into (event_name, payload)."""
    text = (line or "").strip()
    if ">>" not in text:
        return (None, "")
    name, payload = text.split(">>", 1)
    return (name.strip(), payload)


class HyprlandState:
    """In-memory mirror of Hyprland monitors, workspaces, active window, and clients."""

    def __init__(self, workspace_count=DEFAULT_WORKSPACE_COUNT):
        self.workspace_count = int(workspace_count)
        self.monitors = {}
        self.active_workspace_by_monitor = {}
        self.focused_monitor = ""
        self.active_window_address = ""
        self.active_window_title = ""
        self.active_window_class = ""
        self.clients = []
        self.urgent_addresses = set()

    def apply_snapshot(self, monitors=None, clients=None, active_window=None):
        if monitors is not None:
            self.monitors = {}
            for m in monitors:
                name = m.get("name")
                if not name:
                    continue
                self.monitors[name] = m
                aws = (m.get("activeWorkspace") or {}).get("id")
                if isinstance(aws, int):
                    self.active_workspace_by_monitor[name] = aws
                if m.get("focused"):
                    self.focused_monitor = name
        if clients is not None:
            self.clients = list(clients)
        if active_window is not None:
            self.active_window_address = active_window.get("address") or ""
            self.active_window_title = active_window.get("title") or ""
            self.active_window_class = active_window.get("class") or ""

    def apply_event(self, line):
        """Apply a Hyprland socket2 event line. Returns a set of dirty scopes."""
        event, payload = parse_hyprland_event(line)
        if not event:
            return set()
        dirty = set()
        if event == "workspace":
            try:
                ws_id = int(payload)
                if self.focused_monitor:
                    self.active_workspace_by_monitor[self.focused_monitor] = ws_id
                dirty.add("workspaces")
            except ValueError:
                pass
        elif event == "workspacev2":
            parts = payload.split(",", 1)
            try:
                ws_id = int(parts[0])
                if self.focused_monitor:
                    self.active_workspace_by_monitor[self.focused_monitor] = ws_id
                dirty.add("workspaces")
            except ValueError:
                pass
        elif event in ("focusedmon", "focusedmonv2"):
            parts = payload.split(",", 1)
            if parts[0]:
                self.focused_monitor = parts[0]
                if len(parts) > 1:
                    try:
                        self.active_workspace_by_monitor[parts[0]] = int(parts[1])
                    except ValueError:
                        pass
                dirty.add("workspaces")
        elif event == "activewindow":
            if "," in payload:
                cls, title = payload.split(",", 1)
                self.active_window_class = cls
                self.active_window_title = title
                dirty.add("title")
        elif event == "activewindowv2":
            addr = payload.strip()
            self.active_window_address = (
                ("0x" + addr) if addr and not addr.startswith("0x") else addr
            )
            self.urgent_addresses.discard(self.active_window_address)
            dirty.update(("title", "workspaces"))
        elif event in (
            "openwindow",
            "closewindow",
            "movewindow",
            "movewindowv2",
            "windowtitle",
            "windowtitlev2",
            "changefloatingmode",
            "createworkspace",
            "destroyworkspace",
        ):
            dirty.update(("clients", "workspaces", "title"))
        elif event in ("monitoradded", "monitoraddedv2"):
            mon = (
                payload.split(",")[0].strip()
                if event == "monitoradded"
                else (payload.split(",")[1].strip() if "," in payload else payload.strip())
            )
            if mon and mon not in self.monitors:
                self.monitors[mon] = {"name": mon}
            dirty.add("monitors")
        elif event in ("monitorremoved", "monitorremovedv2"):
            mon = (
                payload.split(",")[0].strip()
                if event == "monitorremoved"
                else (payload.split(",")[1].strip() if "," in payload else payload.strip())
            )
            self.monitors.pop(mon, None)
            self.active_workspace_by_monitor.pop(mon, None)
            dirty.add("monitors")
        elif event == "urgent":
            addr = payload.strip()
            if addr:
                self.urgent_addresses.add("0x" + addr if not addr.startswith("0x") else addr)
                dirty.add("workspaces")
        return dirty


def hyprctl_json(args, timeout=2.0):
    try:
        proc = subprocess.run(
            ["hyprctl", "-j", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def hyprctl_dispatch(dispatcher, arg="", dry_run=False):
    cmd = ["hyprctl", "dispatch", dispatcher]
    if arg:
        cmd.append(str(arg))
    if dry_run:
        return {"dry_run": True, "command": cmd}
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0)
        return {"dry_run": False, "command": cmd, "ok": True}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"dry_run": False, "command": cmd, "ok": False, "error": str(exc)}


# ────────────────────────────────────────── Status Module Readers (Audio/Net/BT/etc.) ──


def read_appmenu_slot(slot):
    """Read pre-rendered appmenu slot (0..7 or 'title') from $XDG_RUNTIME_DIR/demiarch-appmenu."""
    d = appmenu_dir()
    pid_file = os.path.join(d, "daemon.pid")
    alive = False
    try:
        with open(pid_file, "r", encoding="utf-8") as fh:
            pid = int(fh.read().strip())
        os.kill(pid, 0)
        alive = True
    except (OSError, ValueError):
        alive = False
    if not alive:
        return {"text": "", "tooltip": "", "class": "empty"}
    fname = "title.json" if slot == "title" else f"slot-{slot}.json"
    try:
        with open(os.path.join(d, fname), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"text": "", "tooltip": "", "class": "empty"}


def read_mode_status():
    try:
        proc = subprocess.run(
            ["demiarch", "mode", "status", "--waybar"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {"text": "Float", "tooltip": "Desktop mode", "class": "floating"}


def read_updates_status():
    script = os.path.join(config_home(), "waybar", "updates.sh")
    if not os.path.isfile(script):
        return {"text": "", "tooltip": "", "class": "empty"}
    try:
        proc = subprocess.run(
            [script, "show"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {"text": "", "tooltip": "", "class": "empty"}


def read_audio_status():
    try:
        proc = subprocess.run(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0:
            out = proc.stdout.strip()
            muted = "[MUTED]" in out
            m = re.search(r"Volume:\s*([0-9.]+)", out)
            pct = int(round(float(m.group(1)) * 100)) if m else 0
            if muted:
                return {"text": "󰖁 muted", "volume": pct, "muted": True}
            icon = "󰕿" if pct < 34 else ("󰖀" if pct < 67 else "󰕾")
            return {"text": f"{icon} {pct}%", "volume": pct, "muted": False}
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {"text": "󰕾 --", "volume": 0, "muted": False}


def read_network_status():
    try:
        proc = subprocess.run(
            ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "device", "status"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split(":", 2)
                if len(parts) == 3 and parts[1] == "connected":
                    if parts[0] == "wifi":
                        return {"text": f"󰤨 {parts[2]}", "state": "wifi", "name": parts[2]}
                    if parts[0] == "ethernet":
                        return {"text": "󰈀 Wired", "state": "ethernet", "name": parts[2]}
    except (OSError, subprocess.SubprocessError):
        pass
    return {"text": "󰖪 Offline", "state": "disconnected", "name": ""}


def read_bluetooth_status():
    try:
        proc = subprocess.run(
            ["bluetoothctl", "show"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0:
            if "Powered: no" in proc.stdout:
                return {"text": "󰂲 Off", "powered": False}
            devs = subprocess.run(
                ["bluetoothctl", "devices", "Connected"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if devs.returncode == 0 and devs.stdout.strip():
                first = devs.stdout.strip().splitlines()[0].split(" ", 2)
                alias = first[2] if len(first) > 2 else "Connected"
                return {"text": f"󰂱 {alias}", "powered": True, "connected": alias}
            return {"text": "󰂯 On", "powered": True, "connected": ""}
    except (OSError, subprocess.SubprocessError):
        pass
    return {"text": "󰂲 Off", "powered": False}


def _spawn_detached(cmd):
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


# ────────────────────────────────────────── Process Control & CLI Helpers ──


def find_running_pid():
    """Return PID of running demiarch-bar daemon if alive, else None."""
    try:
        with open(pid_file_path(), "r", encoding="utf-8") as fh:
            pid = int(fh.read().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def signal_running_bar(sig):
    """Send signal sig to the running demiarch-bar daemon. Returns True if delivered."""
    pid = find_running_pid()
    if pid is None:
        return False
    try:
        os.kill(pid, sig)
        return True
    except OSError:
        return False


def _parse_scalar(raw):
    low = str(raw).strip().lower()
    if low in ("true", "on", "yes", "1"):
        return True
    if low in ("false", "off", "no", "0"):
        return False
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        pass
    return str(raw)


def set_config_key(cfg, key, raw_value):
    """Set a top-level or dotted config key (e.g. 'oled.enabled', 'bar_height')."""
    updated = copy.deepcopy(cfg)
    parts = [p for p in str(key).split(".") if p]
    if not parts:
        raise ValueError("empty config key")
    cur = updated
    for p in parts[:-1]:
        if p not in cur or not isinstance(cur[p], dict):
            raise KeyError(f"unknown config section: {p}")
        cur = cur[p]
    leaf = parts[-1]
    if leaf not in cur:
        raise KeyError(f"unknown config key: {key}")
    existing = cur[leaf]
    val = _parse_scalar(raw_value)
    if isinstance(existing, bool):
        if not isinstance(val, bool):
            raise ValueError(f"{key} expects a boolean (true/false/on/off)")
    elif isinstance(existing, int):
        if isinstance(val, bool):
            raise ValueError(f"{key} expects an integer")
        val = int(val)
    elif isinstance(existing, float):
        if isinstance(val, bool):
            raise ValueError(f"{key} expects a number")
        val = float(val)
    cur[leaf] = val
    return validate_config(updated)


def get_config_key(cfg, key):
    cur = cfg
    for p in [x for x in str(key).split(".") if x]:
        if not isinstance(cur, dict) or p not in cur:
            raise KeyError(f"unknown config key: {key}")
        cur = cur[p]
    return cur


def collect_status():
    cfg = load_config()
    pid = find_running_pid()
    hidden = os.path.exists(hidden_state_path()) or os.path.exists(hide_file_path())
    palette = load_palette()
    geom = read_geometry_registry()
    last = read_last_action()
    return {
        "running": pid is not None,
        "pid": pid,
        "visible": (not hidden) and bool(cfg["visible"]),
        "bar_height": cfg["bar_height"],
        "workspace_count": load_workspace_count(),
        "oled": cfg["oled"],
        "spatial_taskbar_order": cfg["spatial_taskbar_order"],
        "chrome_dnd": cfg["chrome_dnd"],
        "hover_previews": cfg["hover_previews"],
        "config_path": bar_config_path(),
        "palette_path": colors_css_path(),
        "palette_primary": palette.get("primary", DEFAULT_PALETTE["primary"]),
        "tracked_windows": len(geom.get("windows") or {}),
        "last_action": last,
    }


# ────────────────────────────────────────── GTK3 + gtk-layer-shell + Cairo Runtime ──


def _draw_superellipse_pill(cr, x, y, w, h, radii, visible_edges, cfg, palette, border_angle_deg):
    """Draw a Hyprland-matched superellipse pill with matugen border gradient & outer ring."""
    import cairo  # imported lazily so CLI/unit tests never require pycairo on headless hosts

    power = float(cfg.get("rounding_power", SUPER_ROUNDING_POWER))
    border_w = float(cfg.get("border_size", BORDER_SIZE))
    pts = rounded_rect_points(x, y, w, h, radii, power=power, segments=10)
    if not pts:
        return

    def trace_path(points):
        cr.new_path()
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.close_path()

    trace_path(pts)
    sr, sg, sb, sa = hex_to_rgba(palette.get("surface", DEFAULT_PALETTE["surface"]), 0.88)
    cr.set_source_rgba(sr, sg, sb, sa)
    cr.fill()

    cr.save()
    clip_x = x - 4.0 if visible_edges.get("left", True) else x + border_w
    clip_y = y - 4.0 if visible_edges.get("top", True) else y + border_w
    clip_r = (x + w + 4.0) if visible_edges.get("right", True) else (x + w - border_w)
    clip_b = (y + h + 4.0) if visible_edges.get("bottom", True) else (y + h - border_w)
    cr.rectangle(clip_x, clip_y, max(0.0, clip_r - clip_x), max(0.0, clip_b - clip_y))
    cr.clip()

    if cfg.get("outer_border_ring", True):
        outer_pts = rounded_rect_points(
            x - BORDERS_PLUS_PLUS_SIZE,
            y - BORDERS_PLUS_PLUS_SIZE,
            w + 2.0 * BORDERS_PLUS_PLUS_SIZE,
            h + 2.0 * BORDERS_PLUS_PLUS_SIZE,
            radii,
            power=power,
            segments=10,
        )
        trace_path(outer_pts)
        mr, mg, mb, ma = hex_to_rgba(palette.get("muted", DEFAULT_PALETTE["muted"]), 0.45)
        cr.set_source_rgba(mr, mg, mb, ma)
        cr.set_line_width(BORDERS_PLUS_PLUS_SIZE)
        cr.stroke()

    if border_w > 0:
        x0, y0, x1, y1 = border_gradient_endpoints(w, h, border_angle_deg)
        grad = cairo.LinearGradient(x + x0, y + y0, x + x1, y + y1)
        pr, pg, pb, pa = hex_to_rgba(palette.get("primary", DEFAULT_PALETTE["primary"]), 0.92)
        tr, tg, tb, ta = hex_to_rgba(palette.get("tertiary", DEFAULT_PALETTE["tertiary"]), 0.92)
        grad.add_color_stop_rgba(0.0, pr, pg, pb, pa)
        grad.add_color_stop_rgba(1.0, tr, tg, tb, ta)
        trace_path(pts)
        cr.set_source(grad)
        cr.set_line_width(border_w)
        cr.stroke()

    cr.restore()


def run_bar_daemon():
    """Run the native GTK3 + gtk-layer-shell bar across all connected monitors."""
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import Gdk, Gio, GLib, Gtk, GtkLayerShell

    if Gdk.Display.get_default() is None:
        print("demiarch-bar: no graphical display available", file=sys.stderr)
        return
    os.makedirs(bar_runtime_dir(), exist_ok=True)
    _atomic_write_text(pid_file_path(), f"{os.getpid()}\n")

    class PillFrame(Gtk.EventBox):
        """One edge-anchored pill rendered with Cairo superellipse borders."""

        def __init__(self, edge, slot, app_ref):
            super().__init__()
            self.edge = edge
            self.slot = slot
            self.app = app_ref
            self.set_app_paintable(True)
            self.set_visible_window(False)
            self.inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            self.inner.get_style_context().add_class("demiarch-pill-content")
            self.inner.set_margin_start(6)
            self.inner.set_margin_end(6)
            self.inner.set_margin_top(2)
            self.inner.set_margin_bottom(2)
            self.add(self.inner)
            self.connect("draw", self._on_draw)

        def _on_draw(self, widget, cr):
            alloc = widget.get_allocation()
            w, h = float(alloc.width), float(alloc.height)
            if w <= 1 or h <= 1:
                return False
            dx, dy = self.app.shifter.offset_for_time(time.monotonic())
            radii = pill_corner_radii(
                self.edge,
                self.slot,
                rounding=self.app.cfg["rounding"],
                edge_flush=self.app.cfg["edge_flush"],
                grouped=(self.slot == "center"),
            )
            edges = pill_visible_edges(
                self.edge, self.slot, edge_flush=self.app.cfg["edge_flush"]
            )
            _draw_superellipse_pill(
                cr,
                dx,
                dy,
                max(2.0, w - abs(dx)),
                max(2.0, h - abs(dy)),
                radii,
                edges,
                self.app.cfg,
                self.app.palette,
                self.app.border_angle_deg,
            )
            return False

    class DemiArchBarApp:
        def __init__(self):
            self.cfg = load_config()
            self.palette = load_palette()
            self.shifter = OledPixelShifter.from_config(self.cfg)
            self.hypr = HyprlandState(workspace_count=load_workspace_count())
            self.geom = TaskbarGeometryRegistry()
            self.drag = ChromeDragController()
            self.border_angle_deg = 45.0
            self.hidden = os.path.exists(hide_file_path())
            self.css_provider = Gtk.CssProvider()
            self.windows_by_monitor = {}
            self.sni_items = {}
            self._apply_css()
            self._setup_signals()
            self._setup_monitors()
            self._start_hyprland_socket_thread()
            self._start_timers()

        def _apply_css(self):
            css = build_bar_css(self.palette).encode("utf-8")
            self.css_provider.load_from_data(css)
            screen = Gdk.Screen.get_default()
            if screen:
                Gtk.StyleContext.add_provider_for_screen(
                    screen, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

        def _setup_signals(self):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_toggle_signal)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, self._on_reload_signal)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, SIG_UPDATES, self._on_updates_signal)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, SIG_MODE, self._on_mode_signal)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, SIG_APPMENU, self._on_appmenu_signal)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_quit_signal)
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_quit_signal)

        def _on_toggle_signal(self):
            self.hidden = not self.hidden
            for top_w, bot_w in self.windows_by_monitor.values():
                for w in (top_w, bot_w):
                    if w is None:
                        continue
                    w.set_visible(not self.hidden)
            if self.hidden:
                _atomic_write_text(hidden_state_path(), "hidden\n")
            else:
                try:
                    os.unlink(hidden_state_path())
                except OSError:
                    pass
            record_last_action("hide" if self.hidden else "show")
            return GLib.SOURCE_CONTINUE

        def _on_reload_signal(self):
            self.cfg = load_config()
            self.palette = load_palette()
            self.shifter = OledPixelShifter.from_config(self.cfg)
            self.hypr.workspace_count = load_workspace_count()
            self._apply_css()
            self._queue_redraw_all()
            record_last_action("reload in-place")
            return GLib.SOURCE_CONTINUE

        def _on_updates_signal(self):
            self._refresh_status_modules()
            return GLib.SOURCE_CONTINUE

        def _on_mode_signal(self):
            self._refresh_status_modules()
            return GLib.SOURCE_CONTINUE

        def _on_appmenu_signal(self):
            self._refresh_top_left()
            return GLib.SOURCE_CONTINUE

        def _on_quit_signal(self):
            try:
                os.unlink(pid_file_path())
            except OSError:
                pass
            Gtk.main_quit()
            return GLib.SOURCE_REMOVE

        def _configure_layer_window(self, win, monitor, edge):
            GtkLayerShell.init_for_window(win)
            GtkLayerShell.set_layer(win, GtkLayerShell.Layer.BOTTOM)
            GtkLayerShell.set_namespace(
                win, NAMESPACE_TOP if edge == "top" else NAMESPACE_BOTTOM
            )
            GtkLayerShell.set_monitor(win, monitor)
            GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.LEFT, True)
            GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.RIGHT, True)
            GtkLayerShell.set_anchor(
                win,
                GtkLayerShell.Edge.TOP if edge == "top" else GtkLayerShell.Edge.BOTTOM,
                True,
            )
            GtkLayerShell.set_exclusive_zone(win, int(self.cfg["bar_height"]))
            win.set_decorated(False)
            win.set_app_paintable(True)
            win.get_style_context().add_class("demiarch-bar-window")
            visual = win.get_screen().get_rgba_visual()
            if visual:
                win.set_visual(visual)

        def _build_top_bar(self, monitor):
            win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            self._configure_layer_window(win, monitor, "top")
            win.set_size_request(-1, int(self.cfg["bar_height"]))

            root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            left_pill = PillFrame("top", "left", self)
            center_pill = PillFrame("top", "center", self)
            right_pill = PillFrame("top", "right", self)

            settings_btn = Gtk.Button(label="  dA")
            settings_btn.get_style_context().add_class("demiarch-btn")
            settings_btn.get_style_context().add_class("demiarch-settings-btn")
            settings_btn.set_tooltip_text("demiArch settings")
            settings_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "settings.sh"), "--anchor", "northwest"]
                ),
            )
            left_pill.inner.pack_start(settings_btn, False, False, 0)

            title_lbl = Gtk.Label(label="")
            title_lbl.set_ellipsize(3)
            title_lbl.set_max_width_chars(MAX_TITLE_LEN)
            left_pill.inner.pack_start(title_lbl, False, False, 4)

            menu_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            left_pill.inner.pack_start(menu_box, False, False, 0)

            date_btn = Gtk.Button(label=format_date_card())
            date_btn.get_style_context().add_class("demiarch-clock-date")
            date_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "calendar-panel.py")]
                ),
            )
            time_btn = Gtk.Button(label=format_time_card())
            time_btn.get_style_context().add_class("demiarch-clock-time")
            time_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "calendar-panel.py")]
                ),
            )
            center_pill.inner.pack_start(date_btn, False, False, 0)
            center_pill.inner.pack_start(time_btn, False, False, 0)

            power_btn = Gtk.Button(label="⏻")
            power_btn.get_style_context().add_class("demiarch-btn")
            power_btn.set_tooltip_text("Lock, log out, restart or shut down")
            power_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "power.sh"), "--anchor", "northeast"]
                ),
            )
            right_pill.inner.pack_start(power_btn, False, False, 0)

            root.pack_start(left_pill, False, False, 0)
            root.set_center_widget(center_pill)
            root.pack_end(right_pill, False, False, 0)
            win.add(root)
            win._widgets = {
                "title": title_lbl,
                "menu_box": menu_box,
                "date": date_btn,
                "time": time_btn,
            }
            if not self.hidden and self.cfg["show_top"]:
                win.show_all()
            return win

        def _build_bottom_bar(self, monitor):
            win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            self._configure_layer_window(win, monitor, "bottom")
            bar_h = int(self.cfg["bar_height"])
            win.set_size_request(-1, bar_h)

            root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            left_pill = PillFrame("bottom", "left", self)
            center_pill = PillFrame("bottom", "center", self)
            right_pill = PillFrame("bottom", "right", self)

            apps_btn = Gtk.Button(label="dA")
            apps_btn.get_style_context().add_class("demiarch-btn")
            apps_btn.set_tooltip_text("All your programs (Super+Space)")
            apps_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "launcher.sh"), "--anchor", "southwest"]
                ),
            )
            left_pill.inner.pack_start(apps_btn, False, False, 0)

            ws_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            center_pill.inner.pack_start(ws_box, False, False, 0)

            tray_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            mode_btn = Gtk.Button(label="Float")
            mode_btn.get_style_context().add_class("demiarch-btn")
            mode_btn.connect("clicked", lambda *_: _spawn_detached(["demiarch", "mode", "toggle"]))

            upd_btn = Gtk.Button(label="")
            upd_btn.get_style_context().add_class("demiarch-btn")
            upd_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "waybar", "updates.sh"), "update"]
                ),
            )

            audio_btn = Gtk.Button(label="󰕾 --")
            audio_btn.get_style_context().add_class("demiarch-btn")
            audio_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "sound.sh"), "--anchor", "southeast"]
                ),
            )

            net_btn = Gtk.Button(label="󰖪 Offline")
            net_btn.get_style_context().add_class("demiarch-btn")
            net_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [
                        os.path.join(config_home(), "hypr", "network-manager.sh"),
                        "--anchor",
                        "southeast",
                    ]
                ),
            )

            bt_btn = Gtk.Button(label="󰂲 Off")
            bt_btn.get_style_context().add_class("demiarch-btn")
            bt_btn.connect(
                "clicked",
                lambda *_: _spawn_detached(
                    [os.path.join(config_home(), "hypr", "bluetooth.sh"), "--anchor", "southeast"]
                ),
            )

            notif_btn = Gtk.Button(label="󰂜")
            notif_btn.get_style_context().add_class("demiarch-btn")
            notif_btn.connect("clicked", lambda *_: _spawn_detached(["swaync-client", "-t", "-sw"]))

            for w in (tray_box, mode_btn, upd_btn, audio_btn, net_btn, bt_btn, notif_btn):
                right_pill.inner.pack_start(w, False, False, 0)

            root.pack_start(left_pill, False, False, 0)
            root.set_center_widget(center_pill)
            root.pack_end(right_pill, False, False, 0)
            win.add(root)
            win._widgets = {
                "ws_box": ws_box,
                "tray_box": tray_box,
                "mode": mode_btn,
                "updates": upd_btn,
                "audio": audio_btn,
                "network": net_btn,
                "bluetooth": bt_btn,
                "notifications": notif_btn,
            }
            if not self.hidden and self.cfg["show_bottom"]:
                win.show_all()
            return win

        def _setup_monitors(self):
            display = Gdk.Display.get_default()
            if not display:
                return
            for i in range(display.get_n_monitors()):
                mon = display.get_monitor(i)
                self._attach_monitor(mon)
            display.connect("monitor-added", lambda _d, m: self._attach_monitor(m))
            display.connect("monitor-removed", lambda _d, m: self._detach_monitor(m))

        def _attach_monitor(self, monitor):
            key = id(monitor)
            if key in self.windows_by_monitor:
                return
            top_w = self._build_top_bar(monitor)
            bot_w = self._build_bottom_bar(monitor)
            self.windows_by_monitor[key] = (top_w, bot_w)

        def _detach_monitor(self, monitor):
            key = id(monitor)
            pair = self.windows_by_monitor.pop(key, None)
            if pair:
                for w in pair:
                    if w is not None:
                        w.destroy()

        def _queue_redraw_all(self):
            for top_w, bot_w in self.windows_by_monitor.values():
                for w in (top_w, bot_w):
                    if w is not None:
                        w.queue_draw()

        def _refresh_clock(self):
            date_txt, time_txt = format_clock_cards()
            for top_w, _bot_w in self.windows_by_monitor.values():
                if top_w and hasattr(top_w, "_widgets"):
                    top_w._widgets["date"].set_label(date_txt)
                    top_w._widgets["time"].set_label(time_txt)
            return GLib.SOURCE_CONTINUE

        def _refresh_top_left(self):
            slot = read_appmenu_slot("title")
            title = slot.get("text") or truncate_title(self.hypr.active_window_title, MAX_TITLE_LEN)
            for top_w, _bot_w in self.windows_by_monitor.values():
                if top_w and hasattr(top_w, "_widgets"):
                    top_w._widgets["title"].set_text(title)

        def _refresh_status_modules(self):
            mode = read_mode_status()
            upd = read_updates_status()
            audio = read_audio_status()
            net = read_network_status()
            bt = read_bluetooth_status()
            for _top_w, bot_w in self.windows_by_monitor.values():
                if not (bot_w and hasattr(bot_w, "_widgets")):
                    continue
                w = bot_w._widgets
                w["mode"].set_label(mode.get("text") or "Float")
                w["updates"].set_label(upd.get("text") or "")
                w["updates"].set_visible(bool(upd.get("text")))
                w["audio"].set_label(audio.get("text") or "󰕾 --")
                w["network"].set_label(net.get("text") or "󰖪 Offline")
                w["bluetooth"].set_label(bt.get("text") or "󰂲 Off")
            return GLib.SOURCE_CONTINUE

        def _tick_border_angle(self):
            if self.cfg.get("animate_border_angle", True):
                self.border_angle_deg = (self.border_angle_deg + 1.8) % 360.0
                self._queue_redraw_all()
            return GLib.SOURCE_CONTINUE

        def _start_timers(self):
            GLib.timeout_add(1000, self._refresh_clock)
            GLib.timeout_add(5000, self._refresh_status_modules)
            GLib.timeout_add(33, self._tick_border_angle)
            self._refresh_clock()
            self._refresh_top_left()
            self._refresh_status_modules()

        def _start_hyprland_socket_thread(self):
            sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
            if not sig:
                return
            sock_path = os.path.join(runtime_dir(), "hypr", sig, ".socket2.sock")

            def worker():
                backoff = 0.5
                while True:
                    try:
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                            s.connect(sock_path)
                            backoff = 0.5
                            buf = ""
                            while True:
                                chunk = s.recv(4096)
                                if not chunk:
                                    break
                                buf += chunk.decode("utf-8", errors="replace")
                                while "\n" in buf:
                                    line, buf = buf.split("\n", 1)
                                    dirty = self.hypr.apply_event(line)
                                    if dirty:
                                        GLib.idle_add(self._refresh_top_left)
                    except OSError:
                        time.sleep(backoff)
                        backoff = min(5.0, backoff * 2.0)

            threading.Thread(target=worker, daemon=True).start()

    try:
        DemiArchBarApp()
        record_last_action("start")
        Gtk.main()
    finally:
        try:
            os.unlink(pid_file_path())
        except OSError:
            pass


# ──────────────────────────────────────────────────────────── CLI Entrypoint ──


def cmd_status(args):
    st = collect_status()
    if args.json:
        print(json.dumps(st, indent=2, sort_keys=True))
        return 0
    oled = st["oled"]
    oled_str = (
        f"on (amplitude={oled['amplitude_px']}px, interval={oled['interval_sec']}s)"
        if oled["enabled"]
        else "off"
    )
    print(f"running: {'yes' if st['running'] else 'no'}" + (f" (pid {st['pid']})" if st["pid"] else ""))
    print(f"visible: {'yes' if st['visible'] else 'no'}")
    print(f"height: {st['bar_height']}px")
    print(f"workspaces: {st['workspace_count']}")
    print(f"oled: {oled_str}")
    print(f"spatial_taskbar_order: {'on' if st['spatial_taskbar_order'] else 'off'}")
    print(f"chrome_dnd: {'on' if st['chrome_dnd'] else 'off'}")
    print(f"hover_previews: {'on' if st['hover_previews'] else 'off'}")
    print(f"config: {st['config_path']}")
    print(f"palette: {st['palette_path']} (primary {st['palette_primary']})")
    print(f"last: {st['last_action'] or 'none'}")
    return 0


def cmd_last(_args):
    line = read_last_action()
    print(line if line else "none")
    return 0


def cmd_get(args):
    cfg = load_config()
    if args.key:
        try:
            val = get_config_key(cfg, args.key)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({args.key: val}, sort_keys=True))
        else:
            print(json.dumps(val) if isinstance(val, (dict, list)) else str(val))
        return 0
    if args.json:
        print(json.dumps(cfg, indent=2, sort_keys=True))
    else:
        for k, v in sorted(cfg.items()):
            print(f"{k}: {json.dumps(v) if isinstance(v, (dict, list)) else v}")
    return 0


def cmd_set(args):
    cfg = load_config()
    try:
        updated = set_config_key(cfg, args.key, args.value)
    except (KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    new_val = get_config_key(updated, args.key)
    if args.dry_run:
        payload = {"dry_run": True, "key": args.key, "value": new_val, "config_path": bar_config_path()}
        if args.json:
            print(json.dumps(payload, sort_keys=True))
        else:
            print(f"dry-run: set {args.key} = {new_val}")
        return 0
    save_config(updated)
    reloaded = signal_running_bar(signal.SIGUSR2)
    record_last_action(f"set {args.key}={new_val}")
    payload = {"dry_run": False, "key": args.key, "value": new_val, "reloaded": reloaded}
    if args.json:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(f"set {args.key} = {new_val}" + (" (reloaded)" if reloaded else ""))
    return 0


def cmd_oled(args):
    cfg = load_config()
    action = (args.action or "status").lower()
    if action == "status" and args.amplitude is None and args.interval is None:
        oled = cfg["oled"]
        if args.json:
            print(json.dumps(oled, sort_keys=True))
        else:
            state = "on" if oled["enabled"] else "off"
            print(
                f"oled: {state} (amplitude={oled['amplitude_px']}px, "
                f"interval={oled['interval_sec']}s, budget={oled['padding_budget_px']}px)"
            )
        return 0

    updated = copy.deepcopy(cfg)
    if action == "on":
        updated["oled"]["enabled"] = True
    elif action == "off":
        updated["oled"]["enabled"] = False
    elif action != "status":
        print(f"unknown oled action: {action}", file=sys.stderr)
        return 2

    if args.amplitude is not None:
        updated["oled"]["amplitude_px"] = int(args.amplitude)
    if args.interval is not None:
        updated["oled"]["interval_sec"] = int(args.interval)
    updated = validate_config(updated)

    if args.dry_run:
        payload = {"dry_run": True, "oled": updated["oled"]}
        if args.json:
            print(json.dumps(payload, sort_keys=True))
        else:
            print(
                f"dry-run: oled {'on' if updated['oled']['enabled'] else 'off'} "
                f"(amplitude={updated['oled']['amplitude_px']}px, "
                f"interval={updated['oled']['interval_sec']}s)"
            )
        return 0

    save_config(updated)
    reloaded = signal_running_bar(signal.SIGUSR2)
    state_lbl = "on" if updated["oled"]["enabled"] else "off"
    record_last_action(
        f"oled {state_lbl} amplitude={updated['oled']['amplitude_px']}px "
        f"interval={updated['oled']['interval_sec']}s"
    )
    payload = {"dry_run": False, "oled": updated["oled"], "reloaded": reloaded}
    if args.json:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(
            f"oled: {state_lbl} (amplitude={updated['oled']['amplitude_px']}px, "
            f"interval={updated['oled']['interval_sec']}s)"
            + (" [reloaded]" if reloaded else "")
        )
    return 0


def cmd_reload(args):
    pid = find_running_pid()
    if args.dry_run:
        print(f"dry-run: would send SIGUSR2 to {'pid ' + str(pid) if pid else 'no running bar'}")
        return 0
    ok = signal_running_bar(signal.SIGUSR2)
    record_last_action("reload" if ok else "reload (not running)")
    print("reloaded" if ok else "not running")
    return 0


def cmd_geometry(args):
    reg = read_geometry_registry()
    if args.address:
        item = (reg.get("windows") or {}).get(args.address)
        if item is None:
            if args.json:
                print("null")
            else:
                print("not found")
            return 1
        if args.json:
            print(json.dumps(item, sort_keys=True))
        else:
            print(f"{item['address']} {item['x']},{item['y']} {item['width']}x{item['height']}")
        return 0
    if args.workspace is not None:
        item = (reg.get("workspaces") or {}).get(str(args.workspace))
        if item is None:
            if args.json:
                print("null")
            else:
                print("not found")
            return 1
        if args.json:
            print(json.dumps(item, sort_keys=True))
        else:
            print(f"ws {item['workspace']} {item['x']},{item['y']} {item['width']}x{item['height']}")
        return 0
    if args.json:
        print(json.dumps(reg, indent=2, sort_keys=True))
    else:
        wins = reg.get("windows") or {}
        wss = reg.get("workspaces") or {}
        print(f"windows: {len(wins)}, workspaces: {len(wss)}")
        for addr, item in sorted(wins.items()):
            print(f"  {addr} ws={item['workspace']} {item['x']},{item['y']} {item['width']}x{item['height']}")
    return 0


def cmd_reset(args):
    target = bar_config_path()
    if args.dry_run:
        print(f"dry-run: would reset {target} to defaults")
        return 0
    try:
        os.unlink(target)
    except FileNotFoundError:
        pass
    reloaded = signal_running_bar(signal.SIGUSR2)
    record_last_action("reset")
    print("reset to defaults" + (" (reloaded)" if reloaded else ""))
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="demiarch-bar",
        description="Native GTK3 + gtk-layer-shell bar and CLI for demiArch.",
    )
    sub = p.add_subparsers(dest="command")

    sub.add_parser("run", help="Run the GTK3 + gtk-layer-shell bar daemon")

    st = sub.add_parser("status", help="Show current bar state, settings, and last action")
    st.add_argument("--json", action="store_true", help="Output JSON")

    sub.add_parser("last", help="Print the last recorded action")

    g = sub.add_parser("get", help="Read one or all config keys")
    g.add_argument("key", nargs="?", help="Optional top-level or dotted key (e.g. oled.enabled)")
    g.add_argument("--json", action="store_true", help="Output JSON")

    s = sub.add_parser("set", help="Set a config key without hand-editing bar.json")
    s.add_argument("key", help="Top-level or dotted key (e.g. oled.enabled, bar_height)")
    s.add_argument("value", help="New value")
    s.add_argument("--dry-run", action="store_true", help="Preview change without saving")
    s.add_argument("--json", action="store_true", help="Output JSON")

    ol = sub.add_parser("oled", help="Inspect or toggle OLED pixel-shift burn-in protection")
    ol.add_argument("action", nargs="?", default="status", choices=["status", "on", "off"])
    ol.add_argument("--amplitude", type=int, help="Shift amplitude in px (1..padding_budget)")
    ol.add_argument("--interval", type=int, help="Shift interval in seconds (5..3600)")
    ol.add_argument("--dry-run", action="store_true", help="Preview change without saving")
    ol.add_argument("--json", action="store_true", help="Output JSON")

    rl = sub.add_parser("reload", help="Reload matugen palette and bar settings in-place")
    rl.add_argument("--dry-run", action="store_true", help="Preview reload without signaling")

    geo = sub.add_parser("geometry", help="Query taskbar window/workspace pill screen geometry")
    geo.add_argument("--address", help="Specific Hyprland window address (e.g. 0x1234)")
    geo.add_argument("--workspace", type=int, help="Specific workspace ID")
    geo.add_argument("--json", action="store_true", help="Output JSON")

    rs = sub.add_parser("reset", help="Reset bar settings to defaults")
    rs.add_argument("--dry-run", action="store_true", help="Preview reset without deleting")

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command or "status"
    if cmd == "run":
        run_bar_daemon()
        return 0
    handlers = {
        "status": cmd_status,
        "last": cmd_last,
        "get": cmd_get,
        "set": cmd_set,
        "oled": cmd_oled,
        "reload": cmd_reload,
        "geometry": cmd_geometry,
        "reset": cmd_reset,
    }
    return handlers[cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
